"""Полосы согласования КП (roadmap B-4/C-4, ТЗ 10.26) — W2-4.

ТЗ 10.26 «Quote Approval»:

    Margin >= 25%  → no approval
    18–25%         → manager approval
    10–18%         → director approval
    <10%           → blocked

    «Диапазоны являются настройками организации.»

Единая точка расчёта полосы (детерминированная, журналится в margin_checks.band —
roadmap B-4 кр.2). Документированные значения ТЗ (25/18/10) — дефолты настроек
организации (roadmap B-4 кр.1: «25/18/10 как дефолт»); отсутствие настройки
означает поведение ТЗ, а не «выдуманный» порог.

Слой полос РАЗДЕЛЁН с Margin Guard (единственная точка защиты APPROVED, контракт
P0-2/FROZEN — не ослабляется): Guard решает, блокирована ли маржа ниже критической
(<10% без override); полоса решает, требуется ли согласование для 10–25% и в какую
полосу попадает КП. BLOCKED-полоса совпадает с Guard-зоной и не добавляет правил.

Привязка ролей к полосам (roadmap B-4 GAP «нет привязки ролей к порогам»):
org-настройка approval_lane_roles = {"MANAGER": [роли], "DIRECTOR": [роли]}.
Дефолт — текущий состав согласующих (ADMIN/OWNER): права существующих ролей НЕ
расширяются (пересмотр матрицы прав — решение владельца В15/Roadmap); полосы
manager/director становятся фактически различными, когда владелец настроит роли.

Согласующие шаги:
- NO_APPROVAL: согласование не требуется (ТЗ 10.26) — прямой путь к APPROVED
  с quote.approve остаётся легальным; явный submit-approval не запрещён
  (опциональное согласование контрактно допустимо, p15_pilot_trace).
- MANAGER/DIRECTOR: согласование обязательно; прямой переход в APPROVED
  (transition/PATCH — единый сервис apply_quote_status_change) блокируется,
  пока нет утверждённого решением Approval Engine согласования, привязанного
  к актуальной версии КП (P1-5).
- BLOCKED: submit-approval запрещён (как и раньше — Margin Guard).
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BusinessRuleBlocked, ValidationFailed
from app.models.finance import ApprovalRequest
from app.models.quotes import Quote, QuoteVersion
from app.models.tenancy import Organization

# Ключи org-настроек (Organization.settings — существующее хранилище, ТЗ 10.89)
LANES_SETTINGS_KEY = "quote_approval_lanes"
LANE_ROLES_SETTINGS_KEY = "approval_lane_roles"

# Документированные значения ТЗ 10.26 (roadmap B-4 кр.1: дефолты настроек)
DEFAULT_LANES = {"no_approval_above": 25.0, "manager_threshold": 18.0, "director_threshold": 10.0}

# Дефолтная привязка полос к ролям — тот же состав согласующих, что и до W2-4
# (ADMIN/OWNER): права ролей не расширяются (В15), различие полос включается настройкой
DEFAULT_LANE_ROLES = {"MANAGER": ["ADMIN", "OWNER"], "DIRECTOR": ["ADMIN", "OWNER"]}

BAND_NO_APPROVAL = "NO_APPROVAL"
BAND_MANAGER = "MANAGER"
BAND_DIRECTOR = "DIRECTOR"
BAND_BLOCKED = "BLOCKED"

LANE_KEYS = ("no_approval_above", "manager_threshold", "director_threshold")


def _as_float(value) -> float | None:
    """Числовое значение или None (bool/нечисловой/None — не порог)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def parse_lane_config(settings: dict | None) -> tuple[dict | None, str | None]:
    """Разбор org-настройки полос. Возвращает (config|None, reason|None).

    - настройки отсутствуют → (дефолты ТЗ 10.26, None) — отсутствие настройки
      означает документированное поведение ТЗ, а не «скрытый дефолт»;
    - структурно неверная конфигурация (нечисловой порог, нарушение порядка
      director < manager < no_approval) → (None, причина) — вызывающий код
      обязан отработать fail-closed (ошибкой), НЕ подменяя конфигурацию дефолтом.
    """
    raw = (settings or {}).get(LANES_SETTINGS_KEY)
    if raw is None:
        return dict(DEFAULT_LANES), None
    if not isinstance(raw, dict):
        return None, f"Настройка {LANES_SETTINGS_KEY} должна быть объектом с ключами {', '.join(LANE_KEYS)}"
    config = {}
    for key in LANE_KEYS:
        value = _as_float(raw.get(key))
        if value is None:
            return None, f"Настройка {LANES_SETTINGS_KEY}.{key}: порог должен быть числом"
        config[key] = value
    if not (config["director_threshold"] < config["manager_threshold"] < config["no_approval_above"]):
        return None, (f"Настройка {LANES_SETTINGS_KEY}: нарушен порядок порогов "
                      f"(требуется director < manager < no_approval, получено "
                      f"{config['director_threshold']} / {config['manager_threshold']} / "
                      f"{config['no_approval_above']})")
    return config, None


async def load_lane_config(session: AsyncSession, organization_id: str) -> dict:
    """Пороги полос организации; неверная настройка → ValidationFailed (fail-closed).

    Ошибка конфигурации НИКОГДА не подменяется дефолтом и не трактуется в пользу
    «без согласования»: расчёт полосы невозможен → операция, требующая полосы,
    отклоняется с объяснением (исправит владелец организации).
    """
    org = (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()
    config, reason = parse_lane_config((org.settings or {}) if org else {})
    if config is None:
        raise ValidationFailed(f"{reason}. Полоса согласования не может быть вычислена — "
                               "исправьте настройки организации.")
    return config


def resolve_lane(margin_percent: float, config: dict) -> dict:
    """Детерминированная полоса по марже (ТЗ 10.26). Границы: >= верх — без согласования.

    BLOCKED-полоса (< director_threshold) не добавляет правил сверх Margin Guard:
    единственная защита — Guard (запрет APPROVED без override), здесь она лишь
    именуется для журнала и очереди.
    """
    margin = float(margin_percent or 0)
    if margin >= config["no_approval_above"]:
        band = BAND_NO_APPROVAL
    elif margin >= config["manager_threshold"]:
        band = BAND_MANAGER
    elif margin >= config["director_threshold"]:
        band = BAND_DIRECTOR
    else:
        band = BAND_BLOCKED
    return {"band": band, "approval_required": band in (BAND_MANAGER, BAND_DIRECTOR)}


def parse_lane_roles(settings: dict | None) -> dict:
    """Привязка полос к ролям: approval_lane_roles, дефолт — ADMIN/OWNER (как до W2-4).

    Роли — СУЩЕСТВУЮЩИЕ системные роли (каталог кода); новые роли не вводятся
    (В15). Структурно неверная настройка (не объект/не списки) → дефолт не
    подменяет её молча: неверная настройка трактуется как отсутствие значения
    для соответствующей полосы → дефолтные роли этой полосы.
    """
    raw = (settings or {}).get(LANE_ROLES_SETTINGS_KEY)
    result = {band: list(roles) for band, roles in DEFAULT_LANE_ROLES.items()}
    if not isinstance(raw, dict):
        return result
    for band in (BAND_MANAGER, BAND_DIRECTOR):
        roles = raw.get(band)
        if isinstance(roles, list) and roles and all(isinstance(r, str) and r.strip() for r in roles):
            result[band] = [r.strip().upper() for r in roles]
    return result


async def latest_version_and_lane(session: AsyncSession, quote: Quote) -> tuple[QuoteVersion | None, dict]:
    """Последняя версия КП + её полоса (единая точка расчёта для гейта и журнала)."""
    version = (await session.execute(select(QuoteVersion).where(QuoteVersion.quote_id == quote.id)
                                     .order_by(QuoteVersion.version_number.desc()).limit(1))).scalars().first()
    config = await load_lane_config(session, quote.organization_id)
    margin = float(version.margin_percent or 0) if version else 0.0
    return version, resolve_lane(margin, config)


async def has_approved_lane_decision(session: AsyncSession, organization_id: str, quote_id: str,
                                     quote_version_id: str) -> bool:
    """Есть ли утверждённое движком согласование, привязанное к АКТУАЛЬНОЙ версии КП.

    P1-5: решение по прежней версии не считается одобрением изменённой версии —
    гейт принимает только APPROVED-заявку с payload.quote_version_id == версии.
    """
    rows = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.organization_id == organization_id,
        ApprovalRequest.entity_type == "quote", ApprovalRequest.entity_id == quote_id,
        ApprovalRequest.status == "APPROVED"))).scalars().all()
    for approval in rows:
        if (approval.payload or {}).get("quote_version_id") == quote_version_id:
            return True
    return False


async def enforce_approval_lane(session: AsyncSession, auth, quote: Quote) -> dict:
    """Гейт прямого пути к APPROVED (transition/PATCH → apply_quote_status_change).

    Вызывается ПОСЛЕ Margin Guard (Guard остаётся единственной защитой критической
    зоны). Полоса MANAGER/DIRECTOR требует решения Approval Engine: прямой переход
    в APPROVED без утверждённого согласования по актуальной версии → 409
    BusinessRuleBlocked с легальным путём (submit-approval → решение движка).

    NO_APPROVAL и BLOCKED(+override) проходят без изменений (контракты сохранены).
    """
    version, lane = await latest_version_and_lane(session, quote)
    if not lane["approval_required"]:
        return {"lane": lane["band"], "gate": "PASSED"}
    version_id = version.id if version else None
    if version_id and await has_approved_lane_decision(session, auth.organization_id, quote.id, version_id):
        return {"lane": lane["band"], "gate": "APPROVED_DECISION_PRESENT"}
    raise BusinessRuleBlocked(
        f"Полоса согласования {lane['band']} (маржа {float(version.margin_percent or 0):.1f}%): "
        "прямой переход в APPROVED без решения согласования запрещён (ТЗ 10.26). "
        "Легальный путь: POST /quotes/{id}/submit-approval → решение "
        "POST /approval-requests/{id}/approve|reject; либо исправьте маржу версии.")
