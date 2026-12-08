"""Block G (ТЗ ч.13): ABAC, видимость проектов, чувствительные данные,
re-auth, org security settings, password policy, optimistic concurrency,
security alerts, audit retention (R-13-010/013/015/016/035/052/060/061/067/069/071).

Принципы:
- WITHOUT миграций: настройки организации живут в organizations.settings JSON
  (namespace "security"), алерты — в security_logs (event_type="SECURITY_ALERT");
- fail-closed: отказ ABAC не раскрывает существование объекта (404, ТЗ 13.50);
- каждый отказ журналируется без утечки деталей закрытого объекта.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import db
from app.core.errors import AppError, Forbidden, NotFound, ValidationFailed
from app.models.system import AuditLog, SecurityLog
from app.models.tenancy import Organization

# ---------------------------------------------------------------- настройки

# Namespace organizations.settings["security"] (R-13-061/067/069/071).
# Значения по умолчанию — консервативные (выкл = совместимо с W13-контрактом).
DEFAULT_SECURITY_SETTINGS: dict[str, Any] = {
    "mfa_required": False,                      # R-13-061: логин без MFA запрещён
    "password_policy": {"min_length": 8},       # R-13-061: применяемая политика
    "session_timeout_minutes": 0,               # R-13-061: 0 = не короче JWT exp
    "ip_allowlist": [],                         # R-13-061: CIDR/IPv4; пусто = не ограничено
    "reauth_max_age_minutes": 60,               # R-13-010: окно «недавней» аутентификации
    "export_restricted": False,                 # R-13-061: экспорт только с export.run+finance.read
    "allowed_integrations": [],                 # R-13-061: whitelist типов интеграций
    "audit_retention_days": 0,                  # R-13-035: 0 = бессрочно; удаляются только operational-записи
    "audit_critical_keep_days": 0,              # R-13-035: 0 = критические НЕ удаляются никогда
    "alert_thresholds": {                       # R-13-060: пороги детектора
        "failed_logins": 5,                     # за окно
        "exports_per_day": 20,
        "downloads_per_day": 50,
        "ai_runs_per_day": 200,
    },
    "alert_window_minutes": 15,
    "ai": {                                     # R-13-069/071 (org-level AI policy)
        "allow_external_ai": False,             # Private AI only — значение по умолчанию
        "allowed_models": [],
        "blocked_models": [],
        "max_context_tokens": 0,
    },
    "sso": {                                    # R-13-006: OAuth/OIDC слот (adapter-no-creds)
        "provider": "", "issuer": "", "client_id": "", "enabled": False,
    },
}

_SETTING_KEYS = set(DEFAULT_SECURITY_SETTINGS.keys())

CRITICAL_AUDIT_ACTIONS = {  # R-13-035: критические записи переживают operational retention
    "CREATE", "APPROVE", "REJECT", "REVOKE", "DELETE", "SOFT_DELETE",
    "EXPORT", "AI_ACTION", "REGISTER",
}
CRITICAL_SECURITY_EVENTS = {  # security_logs: критические никогда не ретенятся
    "LOGIN_FAILED", "ACCESS_DENIED", "TOKEN_REVOKED", "SECURITY_ALERT",
    "API_KEY_ADMIN_SCOPE_REJECTED", "API_KEY_ADMIN_SCOPE_STRIPPED",
    "MFA_ENABLED", "MFA_DISABLED", "SECURITY_SETTINGS_CHANGED", "IP_BLOCKED",
    "ABAC_DENIED",
}


def get_security_settings(org: Organization | None) -> dict[str, Any]:
    """Эффективные security-настройки: дефолты + org.settings["security"] (merge на 2 уровня)."""
    merged = {**DEFAULT_SECURITY_SETTINGS, "ai": dict(DEFAULT_SECURITY_SETTINGS["ai"]),
              "sso": dict(DEFAULT_SECURITY_SETTINGS["sso"]),
              "password_policy": dict(DEFAULT_SECURITY_SETTINGS["password_policy"]),
              "alert_thresholds": dict(DEFAULT_SECURITY_SETTINGS["alert_thresholds"])}
    if org is not None:
        raw = dict(org.settings or {}).get("security") or {}
        for key, value in raw.items():
            if key in ("ai", "sso", "password_policy", "alert_thresholds") and isinstance(value, dict):
                merged[key].update(value)
            else:
                merged[key] = value
    return merged


def validate_settings_patch(patch: dict[str, Any]) -> dict[str, Any]:
    """Whitelist+валидация PATCH /admin/security/settings (R-13-061)."""
    if not isinstance(patch, dict) or not patch:
        raise ValidationFailed("Ожидается непустой объект настроек security")
    unknown = sorted(set(patch) - _SETTING_KEYS)
    if unknown:
        raise ValidationFailed("Неизвестные ключи security-настроек: " + ", ".join(unknown),
                               details={"unknown_keys": unknown, "allowed": sorted(_SETTING_KEYS)})
    policy = patch.get("password_policy")
    if policy is not None:
        if not isinstance(policy, dict):
            raise ValidationFailed("password_policy должен быть объектом")
        if "min_length" in policy and (not isinstance(policy["min_length"], int) or not 8 <= policy["min_length"] <= 128):
            raise ValidationFailed("password_policy.min_length — целое 8..128")
    thresholds = patch.get("alert_thresholds")
    if thresholds is not None:
        if not isinstance(thresholds, dict):
            raise ValidationFailed("alert_thresholds должен быть объектом")
        for key, value in thresholds.items():
            if key not in DEFAULT_SECURITY_SETTINGS["alert_thresholds"]:
                raise ValidationFailed(f"Неизвестный порог алертов: {key}")
            if not isinstance(value, int) or value < 1:
                raise ValidationFailed(f"Порог {key} — целое >= 1")
    allowlist = patch.get("ip_allowlist")
    if allowlist is not None:
        import ipaddress

        if not isinstance(allowlist, list):
            raise ValidationFailed("ip_allowlist — список IP/CIDR")
        for entry in allowlist:
            try:
                ipaddress.ip_network(entry, strict=False)
            except ValueError as exc:
                raise ValidationFailed(f"Некорректный IP/CIDR в ip_allowlist: {entry}") from exc
    for flag in ("mfa_required", "export_restricted"):
        if flag in patch and not isinstance(patch[flag], bool):
            raise ValidationFailed(f"{flag} — boolean")
    for num in ("session_timeout_minutes", "reauth_max_age_minutes",
                "audit_retention_days", "audit_critical_keep_days", "alert_window_minutes"):
        if num in patch and (not isinstance(patch[num], int) or patch[num] < 0):
            raise ValidationFailed(f"{num} — неотрицательное целое")
    ai = patch.get("ai")
    if ai is not None:
        if not isinstance(ai, dict):
            raise ValidationFailed("ai — объект (allow_external_ai/allowed_models/blocked_models/max_context_tokens)")
        if "allow_external_ai" in ai and not isinstance(ai["allow_external_ai"], bool):
            raise ValidationFailed("ai.allow_external_ai — boolean")
    return patch


# ---------------------------------------------------------------- R-13-061: password policy

def validate_password_policy(password: str, policy: dict[str, Any] | None) -> None:
    """R-13-061: org-политика паролей применяется при регистрации/смене пароля.

    Дефолт — только min_length=8 (совместимо с существующими учётками);
    сложность включается организацией явно.
    """
    p = policy or {}
    min_length = int(p.get("min_length") or 8)
    if len(password or "") < min_length:
        raise ValidationFailed(f"Пароль короче минимума политики организации ({min_length} символов)")
    if p.get("require_upper") and not any(c.isupper() for c in password):
        raise ValidationFailed("Политика паролей: требуется заглавная буква")
    if p.get("require_lower") and not any(c.islower() for c in password):
        raise ValidationFailed("Политика паролей: требуется строчная буква")
    if p.get("require_digit") and not any(c.isdigit() for c in password):
        raise ValidationFailed("Политика паролей: требуется цифра")
    if p.get("require_special") and not any(not c.isalnum() for c in password):
        raise ValidationFailed("Политика паролей: требуется специальный символ")


# ---------------------------------------------------------------- R-13-010: re-auth

def assert_recent_auth(auth, org_settings: dict[str, Any], *, now: dt.datetime | None = None) -> None:
    """R-13-010: критическая операция требует «недавней» аутентификации.

    Возраст токена определяется по JWT iat (app.core.context кладёт его в
    auth.token_issued_at). Просрочено → 403 REAUTH_REQUIRED (клиент повторно
    аутентифицируется: POST /auth/reauth или повторный логин).
    API-ключи (admin.* срезаны на context.py) сюда не доходят: iat отсутствует → отказ.
    """
    max_age = int(org_settings.get("reauth_max_age_minutes") or 0)
    iat = getattr(auth, "token_issued_at", None)
    if max_age <= 0:
        return  # политика выключена организацией
    if iat is None:
        raise Forbidden("Операция требует недавней аутентификации пользователя",
                        code="REAUTH_REQUIRED")
    now = now or dt.datetime.now(dt.timezone.utc)
    issued = dt.datetime.fromtimestamp(int(iat), tz=dt.timezone.utc)
    if (now - issued) > dt.timedelta(minutes=max_age):
        raise Forbidden(
            f"Требуется повторная аутентификация (токен старше {max_age} мин) — "
            "выполните POST /auth/reauth с паролем",
            code="REAUTH_REQUIRED")


# ---------------------------------------------------------------- R-13-013/015: ABAC + visibility

ADMIN_ATTR_PERMISSIONS = ("admin.settings", "admin.users")

# Видимость (ТЗ 13.19): ORGANIZATION | DEPARTMENT | PROJECT_TEAM | PRIVATE


def user_department(auth) -> str | None:
    """R-13-013 ABAC-атрибут «департамент пользователя».

    ЧЕСТНЫЙ СТАТУС: в модели users нет атрибута department (запрет миграций
    Block G) → атрибут недоступен, DEPARTMENT-видимость консервативна
    (PM + org-admin). Точка расширения: когда атрибут появится — верните его здесь.
    """
    return None


def user_in_project_team(auth, project) -> bool:
    """R-13-013 ABAC-атрибут «член проектной команды».

    ЧЕСТНЫЙ СТАТУС: таблицы проектной команды в схеме нет → False
    (консервативно); PM и org-admin проверяются отдельно.
    """
    return False


def _is_org_admin(auth) -> bool:
    return bool(ADMIN_ATTR_PERMISSIONS and any(p in auth.permissions for p in ADMIN_ATTR_PERMISSIONS))


def project_readable(auth, project, org_settings: dict[str, Any] | None = None) -> tuple[bool, str]:
    """R-13-015: может ли actor читать проект с учётом Project.visibility.

    ORGANIZATION    → все участники организации с project.read (RBAC-слой до ABAC)
    DEPARTMENT      → PM + org-admin (департаментных атрибутов в схеме нет — консервативно)
    PROJECT_TEAM    → PM + org-admin (членство команды в схеме нет — консервативно)
    PRIVATE         → PM + org-admin
    """
    visibility = getattr(project, "visibility", None) or "ORGANIZATION"
    if visibility == "ORGANIZATION":
        return True, "ORGANIZATION"
    if getattr(auth, "actor_type", "USER") == "API":
        # Интеграционный принципал — org-scoped: ограниченные видимости недоступны
        return False, f"visibility={visibility}: API-принципалу недоступен"
    if _is_org_admin(auth):
        return True, f"visibility={visibility}: org-admin"
    uid = getattr(auth, "user_id", None)
    if uid and getattr(project, "project_manager_id", None) == uid:
        return True, f"visibility={visibility}: project manager"
    if user_in_project_team(auth, project):
        return True, f"visibility={visibility}: project team"
    return False, f"visibility={visibility}: нет атрибутов доступа (PM/team/department)"


async def assert_abac(
    session: AsyncSession,
    auth,
    action: str,
    resource_type: str,
    resource: Any,
    *,
    not_found_on_deny: bool = True,
    organization_id: str | None = None,
) -> None:
    """R-13-013: единая точка атрибутной проверки «пользователь × действие × сущность».

    Атрибуты сущности (visibility, владение), пользователя (роли/права, департамент)
    и организации (security settings) проверяются здесь; отказ:
      - журналируется в security_logs (ABAC_DENIED, БЕЗ деталей объекта — только тип/действие);
      - 404 (не раскрываем существование, ТЗ 13.50) или 403 при not_found_on_deny=False.
    """
    if resource is None:
        raise NotFound("Объект не найден")
    allowed, reason = project_readable(auth, resource) if resource_type == "project" \
        else (True, "no-abac-attributes")
    if allowed:
        return
    await _log_abac_denied(session, auth, action, resource_type, reason, organization_id)
    try:
        # отказ завершает запрос исключением — журнал обязан пережить его
        await session.commit()
    except Exception:  # noqa: BLE001 — журнал не должен ломать ответ (best-effort)
        pass
    if not_found_on_deny:
        raise NotFound("Объект не найден")
    raise Forbidden("Доступ к объекту закрыт атрибутной политикой (ABAC)")


async def _log_abac_denied(session: AsyncSession, auth, action: str, resource_type: str,
                           reason: str, organization_id: str | None) -> None:
    from app.core.audit import security_event

    await security_event(
        session, event_type="ABAC_DENIED",
        user_id=auth.user_id, organization_id=organization_id or auth.organization_id,
        details={"action": action, "resource_type": resource_type, "reason": reason})


def visible_projects_condition(auth, project_model):
    """SQL-условие видимости для списков (R-13-015) — применяет project_readable."""
    from sqlalchemy import or_

    if _is_org_admin(auth) and getattr(auth, "actor_type", "USER") != "API":
        return None  # без ограничения
    cond = project_model.visibility == "ORGANIZATION"
    uid = getattr(auth, "user_id", None)
    if uid and getattr(auth, "actor_type", "USER") == "USER":
        cond = or_(cond, project_model.project_manager_id == uid)
    return cond


def visible_project_ids_subquery(auth, project_model):
    """Подзапрос видимых project.id — наследование видимости для issues (R-13-013/015)."""
    cond = visible_projects_condition(auth, project_model)
    query = select(project_model.id)
    if cond is not None:
        query = query.where(cond)
    return query


# ---------------------------------------------------------------- R-13-016: sensitive data

SENSITIVE_FIELDS: dict[str, tuple[str, ...]] = {
    # классификация RESTRICTED (закупочные/маржа) — ТЗ 13.20-13.22; право finance.read
    "quotes": ("cost", "margin", "margin_percent"),
    "projects": ("planned_cost", "planned_margin"),
}


def mask_sensitive(resource: str, data: dict, auth) -> dict:
    """Скрыть поля класса RESTRICTED от принципалов без finance.read (R-13-016).

    Возвращает НОВЫЙ dict (сериализованный ответ не мутируется); факт маскирования
    не отличим от отсутствия поля — синтаксис ответа не выдаёт наличие скрытых данных.
    """
    fields = SENSITIVE_FIELDS.get(resource)
    if not fields or auth.can("finance.read"):
        return data
    return {k: v for k, v in data.items() if k not in fields}


def strip_sensitive_write_fields(resource: str, data: dict, auth) -> dict:
    """Запись RESTRICTED-полей (закупочные цены/маржа) — только с finance.read (R-13-016)."""
    fields = SENSITIVE_FIELDS.get(resource)
    if not fields or auth.can("finance.read"):
        return data
    return {k: v for k, v in data.items() if k not in fields}


# ---------------------------------------------------------------- R-13-052: optimistic concurrency


class VersionConflict(AppError):
    """R-13-052: конкурентное изменение (version mismatch) → 409 CONFLICT."""
    status_code, code = 409, "VERSION_CONFLICT"


def check_expected_version(instance: Any, payload: dict) -> None:
    """R-13-052: entity version + expected_version → 409.

    ВАЖНО (без миграций): на project/issue/quote нет инкрементальной колонки
    version — токеном версии служит Timestamps.updated_at (onupdate=utcnow,
    обновляется при КАЖДОЙ записи). Клиент передаёт expected_updated_at =
    updated_at из последнего чтения; расхождение → 409 VERSION_CONFLICT.
    """
    expected = payload.get("expected_updated_at")
    if expected is None:
        return
    current = getattr(instance, "updated_at", None)
    if current is None:
        return
    expected_s = str(expected).strip()
    current_s = current.isoformat() if hasattr(current, "isoformat") else str(current)
    if _ts_equal(expected_s, current_s):
        return
    raise VersionConflict(
        "Объект изменён другим пользователем — обновите данные и повторите",
        details={"expected_updated_at": expected_s, "current_updated_at": current_s})


def _ts_equal(a: str, b: str) -> bool:
    """Сравнение timestamp-токенов: точное ИЛИ через парсинг (пробел/ISO-sep, offset)."""
    if a == b:
        return True
    try:
        da = dt.datetime.fromisoformat(a.replace("Z", "+00:00"))
        db_ = dt.datetime.fromisoformat(b.replace("Z", "+00:00"))
        if da.tzinfo is not None and db_.tzinfo is None:
            db_ = db_.replace(tzinfo=dt.timezone.utc)
        if db_.tzinfo is not None and da.tzinfo is None:
            da = da.replace(tzinfo=dt.timezone.utc)
        return da == db_
    except ValueError:
        return False


# ---------------------------------------------------------------- R-13-060: security alerts

ALERT_SEVERITY = {
    "MULTIPLE_FAILED_LOGINS": "HIGH",
    "UNUSUAL_EXPORT_VOLUME": "MEDIUM",
    "MASS_DOWNLOAD": "MEDIUM",
    "PERMISSION_ESCALATION": "HIGH",
    "AI_USAGE_SPIKE": "LOW",
}


async def _count_security(session: AsyncSession, org_id: str, event_type: str,
                          since: dt.datetime) -> int:
    rows = await session.execute(select(SecurityLog.id).where(
        SecurityLog.organization_id == org_id, SecurityLog.event_type == event_type,
        SecurityLog.created_at >= since))
    return len(rows.all())


async def _count_audit(session: AsyncSession, org_id: str, action: str,
                       since: dt.datetime) -> int:
    rows = await session.execute(select(AuditLog.id).where(
        AuditLog.organization_id == org_id, AuditLog.action == action,
        AuditLog.created_at >= since))
    return len(rows.all())


async def record_alert(session: AsyncSession, org_id: str, alert_type: str,
                       count: int, threshold: int, window_minutes: int,
                       extra: dict | None = None) -> bool:
    """Записать SECURITY_ALERT в security_logs с дедупликацией (один на окно)."""
    since = db.utcnow() - dt.timedelta(minutes=window_minutes)
    rows = (await session.execute(select(SecurityLog).where(
        SecurityLog.organization_id == org_id,
        SecurityLog.event_type == "SECURITY_ALERT",
        SecurityLog.created_at >= since))).scalars().all()
    for row in rows:
        details = row.details if isinstance(row.details, dict) else {}
        if details.get("alert_type") == alert_type:
            return False
    session.add(SecurityLog(
        organization_id=org_id, event_type="SECURITY_ALERT",
        details={"alert_type": alert_type, "severity": ALERT_SEVERITY.get(alert_type, "INFO"),
                 "count": count, "threshold": threshold,
                 "window_minutes": window_minutes, **(extra or {})}))
    return True


async def scan_security_alerts(session: AsyncSession, org_id: str,
                               org_settings: dict[str, Any] | None = None) -> list[dict]:
    """R-13-060: детектор security-событий по security_logs/audit_logs.

    Классы (ТЗ 13.75): multiple failed logins, unusual export, mass download,
    permission escalation (admin-скоупы API-ключей), AI usage spike.
    Возвращает список созданных/существующих алертов этого скана.
    """
    st = org_settings or {}
    thresholds = {**DEFAULT_SECURITY_SETTINGS["alert_thresholds"], **(st.get("alert_thresholds") or {})}
    window = int(st.get("alert_window_minutes") or 15)
    now = db.utcnow()
    window_since = now - dt.timedelta(minutes=window)
    day_since = now - dt.timedelta(days=1)
    raised: list[dict] = []

    async def _raise(alert_type: str, count: int, threshold: int, minutes: int, extra: dict | None = None) -> None:
        if count >= threshold and await record_alert(session, org_id, alert_type, count, threshold, minutes, extra):
            raised.append({"alert_type": alert_type, "count": count, "threshold": threshold})

    failed = await _count_security(session, org_id, "LOGIN_FAILED", window_since)
    await _raise("MULTIPLE_FAILED_LOGINS", failed, int(thresholds["failed_logins"]), window)

    exports = await _count_audit(session, org_id, "EXPORT", day_since)
    await _raise("UNUSUAL_EXPORT_VOLUME", exports, int(thresholds["exports_per_day"]), 60)

    downloads = await _count_security(session, org_id, "DOWNLOAD", day_since)
    await _raise("MASS_DOWNLOAD", downloads, int(thresholds["downloads_per_day"]), 60)

    escalation = (await _count_security(session, org_id, "API_KEY_ADMIN_SCOPE_REJECTED", day_since)
                  + await _count_security(session, org_id, "API_KEY_ADMIN_SCOPE_STRIPPED", day_since))
    await _raise("PERMISSION_ESCALATION", escalation, 1, 60)

    ai_runs = await _count_audit(session, org_id, "AI_ACTION", day_since)
    await _raise("AI_USAGE_SPIKE", ai_runs, int(thresholds["ai_runs_per_day"]), 60)
    return raised


async def check_login_failed_burst(session: AsyncSession, org_id: str | None,
                                   org_settings: dict[str, Any] | None = None) -> None:
    """On-event детектор (R-13-060): вызывается из audit.security_event на LOGIN_FAILED."""
    if not org_id:
        return
    st = org_settings or {}
    thresholds = {**DEFAULT_SECURITY_SETTINGS["alert_thresholds"], **(st.get("alert_thresholds") or {})}
    window = int(st.get("alert_window_minutes") or 15)
    since = db.utcnow() - dt.timedelta(minutes=window)
    failed = await _count_security(session, org_id, "LOGIN_FAILED", since)
    threshold = int(thresholds["failed_logins"])
    if failed >= threshold:
        await record_alert(session, org_id, "MULTIPLE_FAILED_LOGINS", failed, threshold, window)


# ---------------------------------------------------------------- R-13-035: audit retention

async def apply_audit_retention(session: AsyncSession, org_id: str,
                                org_settings: dict[str, Any],
                                *, dry_run: bool = True) -> dict:
    """R-13-035: retention аудита по org-политике; критические записи НЕ удаляются.

    - audit_retention_days (0 = бессрочно): operational-записи (UPDATE/LOGIN…) старше N дней;
    - audit_critical_keep_days (0 = никогда): критические (CREATE/APPROVE/REVOKE/EXPORT/…);
    - security_logs: некритические типы старше security-окна; критические — только
      если задан audit_critical_keep_days (_legal минимум переживает operational).
    """
    audit_days = int(org_settings.get("audit_retention_days") or 0)
    critical_days = int(org_settings.get("audit_critical_keep_days") or 0)
    now = db.utcnow()
    result: dict[str, Any] = {"dry_run": dry_run, "audit_retention_days": audit_days,
                              "audit_critical_keep_days": critical_days,
                              "audit_operational_deleted": 0, "audit_critical_deleted": 0,
                              "security_operational_deleted": 0}
    if audit_days <= 0 and critical_days <= 0:
        result["note"] = "retention не настроен (0 = бессрочно) — удаления нет"
        return result

    async def _audit_cut(days: int, critical: bool) -> list[str]:
        ids: list[str] = []
        if days <= 0:
            return ids
        cutoff = now - dt.timedelta(days=days)
        query = select(AuditLog.id).where(AuditLog.organization_id == org_id,
                                          AuditLog.created_at < cutoff)
        if critical:
            query = query.where(AuditLog.action.in_(CRITICAL_AUDIT_ACTIONS))
        else:
            query = query.where(AuditLog.action.not_in(CRITICAL_AUDIT_ACTIONS))
        rows = await session.execute(query)
        ids = [row[0] for row in rows.all()]
        return ids

    operational_ids = await _audit_cut(audit_days, critical=False) if audit_days > 0 else []
    critical_ids = await _audit_cut(critical_days, critical=True) if critical_days > 0 else []
    result["audit_operational_deleted"] = len(operational_ids)
    result["audit_critical_deleted"] = len(critical_ids)
    if not dry_run:
        for id_list in (operational_ids, critical_ids):
            if id_list:
                rows = await session.execute(select(AuditLog).where(AuditLog.id.in_(id_list)))
                for row in rows.scalars():
                    await session.delete(row)

    security_days = audit_days  # security-логи ретенятся по тому же operational-окну
    if security_days > 0:
        cutoff = now - dt.timedelta(days=security_days)
        query = select(SecurityLog).where(
            SecurityLog.organization_id == org_id, SecurityLog.created_at < cutoff,
            SecurityLog.event_type.not_in(CRITICAL_SECURITY_EVENTS))
        rows = (await session.execute(query)).scalars().all()
        result["security_operational_deleted"] = len(rows)
        if not dry_run:
            for row in rows:
                await session.delete(row)
    return result
