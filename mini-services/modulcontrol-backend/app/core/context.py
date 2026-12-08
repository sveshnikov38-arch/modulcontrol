"""Auth context: JWT/API-key → AuthContext (user, org, permissions) — ТЗ 5.56, 13.x."""
from __future__ import annotations

from dataclasses import dataclass, field

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import db
from app.core.errors import Forbidden, NotFound, TenantAccessDenied, Unauthorized
from app.core.permissions import has_permission
from app.core.security import decode_token
from app.models.tenancy import ApiKey, Organization, OrganizationMember, Role, RolePermission, UserRole


@dataclass
class AuthContext:
    user_id: str
    organization_id: str
    permissions: set[str] = field(default_factory=set)
    roles: list[str] = field(default_factory=list)
    is_demo: bool = False
    actor_type: str = "USER"
    # W14 Block G (R-13-010/061): возраст токена (JWT iat) — re-auth/session-timeout.
    token_issued_at: int | None = None

    def can(self, required: str) -> bool:
        return has_permission(self.permissions, required)

    def require(self, required: str) -> None:
        if not self.can(required):
            raise Forbidden(f"Недостаточно прав: {required}")

    @property
    def actor_db_id(self) -> str | None:
        """id пользователя для FK-колонок (approved_by/uploaded_by/created_by...).

        P0 INTEGRITY HARDENING: user_id API-ключа ("api:<name>") — НЕ пользователь
        (нарушение FK к users при записи в пользовательские атрибутивные колонки;
        находка S2/K5 прогона 15.10.2026: upload ключом → 500 FK). Для API-актора
        пользователь не определён → None; атрибуция операции остаётся в audit log
        (actor_type=API, user_id="api:<name>", ТЗ 13.36 auditable).
        """
        return self.user_id if self.actor_type == "USER" else None


def _bearer_token(request: Request) -> str | None:
    """JWT только из заголовка Authorization (P1-7: token в query запрещён —
    URL с токеном попадает в access-логи/прокси). Для EventSource (SSE) —
    одноразовый короткоживущий ticket: POST /realtime/ticket."""
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


async def _load_permissions(session: AsyncSession, user_id: str, organization_id: str) -> tuple[set[str], list[str]]:
    from app.models.tenancy import Permission

    rows = await session.execute(
        select(Role.name, Permission.code)
        .join(UserRole, UserRole.role_id == Role.id)
        .join(RolePermission, RolePermission.role_id == Role.id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(UserRole.user_id == user_id, UserRole.organization_id == organization_id)
    )
    role_names: list[str] = []
    permission_ids: list[str] = []
    for role_name, permission_code in rows:
        if role_name not in role_names:
            role_names.append(role_name)
        permission_ids.append(permission_code)
    return set(permission_ids), role_names


async def get_auth(request: Request, session: AsyncSession = Depends(db.get_session)) -> AuthContext:
    """Аутентификация: JWT (user) или X-API-Key (интеграция). Порядок проверок ТЗ 5.56."""
    token = _bearer_token(request)
    api_key = request.headers.get("X-API-Key")
    if token:
        payload = decode_token(token)
        if not payload or payload.get("typ") != "access":
            raise Unauthorized("Сессия недействительна или истекла")
        user_id = payload["sub"]
        organization_id = payload["org"]
        # W14 Block G (R-13-061): org-настройки безопасности применяются к КАЖДОЙ
        # сессии — session timeout и IP-ограничения. Дефолты нейтральны (0/[]),
        # поэтому поведение без настроек не меняется (совместимость W13-7).
        org = (await session.execute(select(Organization).where(
            Organization.id == organization_id))).scalar_one_or_none()
        if not org or org.status != "ACTIVE":
            raise Unauthorized("Организация сессии недействительна")
        from app.services.security_service import get_security_settings

        org_security = get_security_settings(org)
        iat = payload.get("iat")
        timeout_minutes = int(org_security.get("session_timeout_minutes") or 0)
        if timeout_minutes > 0 and iat:
            import datetime as _dt

            issued = _dt.datetime.fromtimestamp(int(iat), tz=_dt.timezone.utc)
            if _dt.datetime.now(_dt.timezone.utc) - issued > _dt.timedelta(minutes=timeout_minutes):
                from app.core.audit import security_event as _sec

                await _sec(session, event_type="SESSION_EXPIRED_POLICY", user_id=user_id,
                           organization_id=organization_id,
                           details={"session_timeout_minutes": timeout_minutes})
                await session.commit()
                raise Unauthorized("Сессия истекла по политике организации — войдите заново")
        allowlist = org_security.get("ip_allowlist") or []
        if allowlist:
            import ipaddress as _ip

            client_ip = request.client.host if request.client else ""
            allowed = False
            try:
                addr = _ip.ip_address(client_ip)
                for entry in allowlist:
                    if addr in _ip.ip_network(entry, strict=False):
                        allowed = True
                        break
            except ValueError:
                allowed = False
            if not allowed:
                from app.core.audit import security_event as _sec

                await _sec(session, event_type="IP_BLOCKED", user_id=user_id,
                           organization_id=organization_id,
                           details={"source": "auth_context"})
                await session.commit()
                raise Forbidden("IP-адрес не входит в разрешённый список организации",
                                code="IP_NOT_ALLOWED")
        permissions, roles = await _load_permissions(session, user_id, organization_id)
        return AuthContext(user_id=user_id, organization_id=organization_id, permissions=permissions,
                           roles=roles, token_issued_at=iat)
    if api_key:
        import hashlib

        key_hash = hashlib.sha256(api_key.encode()).hexdigest()
        row = await session.execute(select(ApiKey).where(ApiKey.key_hash == key_hash, ApiKey.status == "ACTIVE"))
        api_key_row = row.scalar_one_or_none()
        if not api_key_row:
            raise Unauthorized("Недействительный API key")
        # P0 INTEGRITY HARDENING (дефект 2, 15.10.2026): API-ключ получает
        # однозначный, проверенный org-контекст — fail-closed (ТЗ 13.7 Layer 2
        # Tenant Resolution, 8.55): несуществующая/неактивная организация и
        # истёкший ключ — отказ, а не неявный доступ.
        now = db.utcnow()
        if api_key_row.expires_at is not None:
            expires = api_key_row.expires_at
            if expires.tzinfo is not None:
                expires = expires.replace(tzinfo=None)
            if expires < now:
                raise Unauthorized("Срок действия API key истёк")
        if not api_key_row.organization_id:
            raise Unauthorized("API key не привязан к организации")
        org = (await session.execute(select(Organization).where(
            Organization.id == api_key_row.organization_id))).scalar_one_or_none()
        if not org or org.status != "ACTIVE":
            raise Unauthorized("Организация API key недействительна")
        # W14 Block G (R-13-061): IP-ограничения организации действуют и на API-ключи.
        _allowlist = (org.settings or {}).get("security", {}).get("ip_allowlist") or []
        if _allowlist:
            import ipaddress as _ipa

            _client_ip = request.client.host if request.client else ""
            _allowed = False
            try:
                _addr = _ipa.ip_address(_client_ip)
                for _entry in _allowlist:
                    if _addr in _ipa.ip_network(_entry, strict=False):
                        _allowed = True
                        break
            except ValueError:
                _allowed = False
            if not _allowed:
                from app.core.audit import security_event as _sec_event

                await _sec_event(session, event_type="IP_BLOCKED",
                                 user_id=f"api:{api_key_row.name}",
                                 organization_id=org.id,
                                 details={"source": "api_key"})
                await session.commit()
                raise Forbidden("IP-адрес не входит в разрешённый список организации",
                                code="IP_NOT_ALLOWED")
        # W1-2/DEF-023 (GAP-045): административные скоупы admin.* запрещены для
        # API-ключей. Создание — 422 (apikeys.py); существующие ключи с admin.*
        # (созданные до запрета) нейтрализуются fail-closed на каждом запросе:
        # admin.-скоупы срезаются, попытка журнаируется в security_logs.
        # Это делает ключ инертным БЕЗ записи в БД (миграция отзыва — отдельная
        # процедура; см. отчёт W1-2 и ревизию ключей).
        key_scopes = set(api_key_row.scopes or [])
        stripped_admin = sorted(s for s in key_scopes if s.startswith("admin."))
        if stripped_admin:
            from app.core.audit import security_event

            await security_event(
                session, event_type="API_KEY_ADMIN_SCOPE_STRIPPED",
                details={"key_prefix": api_key_row.key_prefix, "stripped": stripped_admin},
                user_id=f"api:{api_key_row.name}", organization_id=api_key_row.organization_id)
            key_scopes -= set(stripped_admin)
        ctx = AuthContext(
            user_id=f"api:{api_key_row.name}",
            organization_id=api_key_row.organization_id,
            permissions=key_scopes,
            roles=["API"],
            actor_type="API",
        )
        # Однозначный tenant-контекст: tenant_guard (cross-tenant write block +
        # autofill) и аудит видят организацию/актора запроса (раньше contextvar
        # не выставлялся вовсе — guard выходил рано на пустом контексте).
        tenant_filter(ctx)
        # ТЗ 8.55: last_used_at — живой след использования ключа
        api_key_row.last_used_at = now
        await session.commit()
        return ctx
    raise Unauthorized("Требуется аутентификация")


async def get_optional_auth(request: Request, session: AsyncSession = Depends(db.get_session)) -> AuthContext | None:
    try:
        return await get_auth(request, session)
    except (Unauthorized, Forbidden):
        return None


def tenant_filter(auth: AuthContext) -> None:
    """Tenant context для всех запросов (ТЗ Part 3 §10)."""
    db.current_organization_id.set(auth.organization_id)
    db.current_user_id.set(auth.user_id)
    db.current_actor_type.set(auth.actor_type)


async def verify_member(session: AsyncSession, user_id: str, organization_id: str) -> None:
    row = await session.execute(
        select(OrganizationMember).where(
            OrganizationMember.user_id == user_id, OrganizationMember.organization_id == organization_id
        )
    )
    if row.scalar_one_or_none() is None:
        raise TenantAccessDenied("Пользователь не является участником организации")
