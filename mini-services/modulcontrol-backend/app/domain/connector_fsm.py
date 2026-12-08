"""Integration state machine (ТЗ 14.54, R-14-045).

Каноническая машина состояний коннектора:

    CONFIGURED → CONNECTING → CONNECTED → SYNCING → CONNECTED
                              CONNECTED → DEGRADED (частичный сбой sync)
                              CONNECTED → AUTH_ERROR | RATE_LIMITED
                              *         → DISCONNECTED
                              DEGRADED/AUTH_ERROR/RATE_LIMITED → SYNCING (повтор)

Столбец Integration.status (String(32), миграция не требуется) хранит состояние;
health (8.50) — сопутствующий индикатор CONNECTED|WARNING|ERROR|DISCONNECTED.
Переходы применяются ФАКТИЧЕСКИМИ результатами sync/health_check
(app/services/integration_sync.py); каждая смена состояния аудируется.
"""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.db import utcnow

STATES: tuple[str, ...] = (
    "CONFIGURED", "CONNECTING", "CONNECTED", "SYNCING",
    "DEGRADED", "AUTH_ERROR", "RATE_LIMITED", "DISCONNECTED",
)

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "CONFIGURED": {"CONNECTING", "CONNECTED", "DISCONNECTED"},
    "CONNECTING": {"CONNECTED", "DEGRADED", "AUTH_ERROR", "RATE_LIMITED", "DISCONNECTED"},
    "CONNECTED": {"SYNCING", "DEGRADED", "AUTH_ERROR", "RATE_LIMITED", "DISCONNECTED"},
    "SYNCING": {"CONNECTED", "DEGRADED", "AUTH_ERROR", "RATE_LIMITED", "DISCONNECTED"},
    "DEGRADED": {"SYNCING", "CONNECTED", "AUTH_ERROR", "RATE_LIMITED", "DISCONNECTED"},
    "AUTH_ERROR": {"SYNCING", "CONNECTING", "CONNECTED", "DISCONNECTED"},
    "RATE_LIMITED": {"SYNCING", "CONNECTED", "DEGRADED", "DISCONNECTED"},
    "DISCONNECTED": {"CONNECTING", "CONFIGURED", "CONNECTED", "SYNCING"},
}

_HEALTH_BY_STATE = {
    "CONNECTED": "CONNECTED", "SYNCING": "CONNECTED", "DEGRADED": "WARNING",
    "AUTH_ERROR": "ERROR", "RATE_LIMITED": "WARNING", "DISCONNECTED": "DISCONNECTED",
    "CONFIGURED": "UNKNOWN", "CONNECTING": "UNKNOWN",
}


def can_transition(current: str, target: str) -> bool:
    return target in ALLOWED_TRANSITIONS.get(current, set())


def classify_error(message: str, error_code: str | None = None) -> str:
    """Результат sync/health_check → состояние машины (детерминированно)."""
    text = f"{error_code or ''} {message or ''}".lower()
    if "rate limit" in text or "rate_limit" in text or error_code == "RATE_LIMITED":
        return "RATE_LIMITED"
    if any(k in text for k in ("auth", "credential", "token", "401", "password", "login")):
        return "AUTH_ERROR"
    return "DEGRADED"


async def mark_state(session: AsyncSession, integration, target: str, *,
                     reason: str = "", actor_type: str = "SYSTEM",
                     organization_id: str | None = None) -> str:
    """Перевести коннектор в target с валидацией перехода + аудит.

    Недопустимый переход НЕ роняет операцию: фиксируется текущее состояние
    (честность важнее принудительной смены), решение видно в аудите.
    """
    current = integration.status or "CONFIGURED"
    if current == target:
        return current
    # Некаталожное текущее состояние (например «ERROR» из старого кода) —
    # нормализация: любой переход разрешён (recovery), честно видно в аудите.
    if current not in ALLOWED_TRANSITIONS:
        integration.status = target
        integration.health = _HEALTH_BY_STATE.get(target, "UNKNOWN")
        await audit_service.audit(
            session, entity_type="integration", entity_id=integration.id,
            action="CONNECTOR_STATE", old_value={"state": current, "normalized": True},
            new_value={"state": target, "reason": reason[:200]},
            source="WORKER" if actor_type == "SYSTEM" else "API",
            actor_type=actor_type, organization_id=organization_id)
        return target
    if not can_transition(current, target):
        await audit_service.audit(
            session, entity_type="integration", entity_id=integration.id,
            action="CONNECTOR_STATE_REJECTED",
            old_value={"state": current}, new_value={"requested": target, "reason": reason[:200]},
            source="WORKER" if actor_type == "SYSTEM" else "API",
            actor_type=actor_type, organization_id=organization_id)
        return current
    integration.status = target
    integration.health = _HEALTH_BY_STATE.get(target, "UNKNOWN")
    if reason:
        integration.last_error = reason[:2000]
    await audit_service.audit(
        session, entity_type="integration", entity_id=integration.id,
        action="CONNECTOR_STATE", old_value={"state": current},
        new_value={"state": target, "reason": reason[:200]},
        source="WORKER" if actor_type == "SYSTEM" else "API",
        actor_type=actor_type, organization_id=organization_id)
    return target


async def apply_sync_result(session: AsyncSession, integration, *, ok: bool,
                            errors: list[str] | None = None,
                            operation: str = "sync",
                            organization_id: str | None = None) -> str:
    """Применить фактический результат sync/health_check к машине (R-14-045).

    ok=True → CONNECTED (+ last_sync_at); ok=False → классификация причины:
    RATE_LIMITED / AUTH_ERROR / DEGRADED. health сопутствующе.
    """
    errors = errors or []
    if ok:
        integration.last_sync_at = utcnow()
        integration.error_count = 0
        return await mark_state(session, integration, "CONNECTED",
                                reason=f"{operation} ok", organization_id=organization_id)
    integration.error_count = (integration.error_count or 0) + 1
    message = "; ".join(errors)[:500] or f"{operation} failed"
    target = classify_error(message)
    return await mark_state(session, integration, target,
                            reason=message, organization_id=organization_id)


def describe() -> dict:
    """Самоописание машины — для admin-эндпоинтов наблюдаемости."""
    return {
        "states": list(STATES),
        "allowed_transitions": {k: sorted(v) for k, v in ALLOWED_TRANSITIONS.items()},
        "tz_reference": "ТЗ 14.54",
    }
