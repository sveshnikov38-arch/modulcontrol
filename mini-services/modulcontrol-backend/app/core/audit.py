"""Сервисы аудита, activity, уведомлений и событий — единая точка записи «что произошло» (ТЗ 20 ч.1, 5.57, 5.61)."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import db
from app.models.integrations import Notification
from app.models.system import AuditLog, EntityActivity, EventRecord, OutboxEvent, SecurityLog

logger = logging.getLogger("modulcontrol.audit")


async def audit(
    session: AsyncSession,
    *,
    entity_type: str,
    entity_id: str,
    action: str,
    old_value: dict | None = None,
    new_value: dict | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
    actor_type: str | None = None,
    source: str | None = None,
    ai_run_id: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> None:
    """Каждая операция CREATE/UPDATE/DELETE/APPROVE/REJECT/AI_ACTION пишет audit (ТЗ 5.57).

    P0 INTEGRITY HARDENING: источник по умолчанию выводится из контекста запроса —
    запросы API-ключей (actor_type=API) атрибутируются source="API" (ТЗ 13.36
    "auditable"), пользовательские — "WEB_UI". Явно переданный source имеет приоритет.
    """
    resolved_source = source or (
        "API" if db.current_actor_type.get() == "API" else "WEB_UI")
    session.add(AuditLog(
        organization_id=organization_id or db.current_organization_id.get() or "",
        user_id=user_id or db.current_user_id.get(),
        actor_type=actor_type or db.current_actor_type.get(),
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        old_value=old_value,
        new_value=new_value,
        source=resolved_source,
        ai_run_id=ai_run_id,
        request_id=db.current_request_id.get(),
        ip_address=ip_address,
        user_agent=user_agent,
    ))


async def activity(
    session: AsyncSession,
    *,
    entity_type: str,
    entity_id: str,
    activity_type: str,
    payload: dict | None = None,
    organization_id: str | None = None,
    actor_type: str | None = None,
) -> None:
    session.add(EntityActivity(
        organization_id=organization_id or db.current_organization_id.get() or "",
        entity_type=entity_type,
        entity_id=entity_id,
        activity_type=activity_type,
        actor_type=actor_type or db.current_actor_type.get(),
        actor_id=db.current_user_id.get(),
        payload=payload or {},
    ))


async def emit_event(
    session: AsyncSession,
    *,
    event_type: str,
    entity_type: str,
    entity_id: str,
    payload: dict | None = None,
    organization_id: str | None = None,
) -> None:
    """Событие пишется в транзакции операции + в outbox (ТЗ 5.61-5.62, 9.118)."""
    org = organization_id or db.current_organization_id.get() or ""
    session.add(EventRecord(
        organization_id=org,
        event_type=event_type,
        entity_type=entity_type,
        entity_id=entity_id,
        payload=payload or {},
    ))
    session.add(OutboxEvent(
        organization_id=org,
        event_type=event_type,
        aggregate_type=entity_type,
        aggregate_id=entity_id,
        payload=payload or {},
    ))


async def notify(
    session: AsyncSession,
    *,
    user_id: str,
    type: str,
    title: str,
    message: str | None = None,
    severity: str = "INFO",
    entity_type: str | None = None,
    entity_id: str | None = None,
    organization_id: str | None = None,
) -> None:
    """In-app уведомление с уважением пользовательских предпочтений (ТЗ 6.43; задача 26-g).

    Если у пользователя есть NotificationPreference с type в muted_types — уведомление
    НЕ создаётся (silent skip). Сбой чтения префов не должен ломать notify:
    обёрнуто в try/except, в этом случае уведомление доставляется как обычно.
    """
    try:
        from app.models.notifications import NotificationPreference

        pref = (await session.execute(
            select(NotificationPreference).where(NotificationPreference.user_id == user_id)
        )).scalars().first()
        if pref and (pref.muted_types or []) and type in pref.muted_types:
            return
    except Exception:  # noqa: BLE001 — сбой префов не должен ломать доставку
        logger.exception("notify_preference_check_failed",
                         extra={"props": {"user_id": user_id, "type": type}})

    session.add(Notification(
        organization_id=organization_id or db.current_organization_id.get() or "",
        user_id=user_id,
        type=type,
        title=title,
        message=message,
        severity=severity,
        entity_type=entity_type,
        entity_id=entity_id,
    ))

    # H-5 (MASTER SPEC W2): постановка доставки во внешние каналы (email/
    # Telegram/webhook), если они настроены для организации. Отправка — вне
    # бизнес-транзакции (воркер notification.deliver); сбой постановки не
    # должен ломать бизнес-операцию.
    org_id = organization_id or db.current_organization_id.get() or ""
    if org_id:
        try:
            from app.services.notification_channels import queue_channel_deliveries

            await queue_channel_deliveries(
                session, organization_id=org_id, ntype=type, title=title,
                message=message, severity=severity,
                entity_type=entity_type, entity_id=entity_id)
        except Exception:  # noqa: BLE001 — каналы не должны ломать in-app доставку
            logger.exception("notify_channel_enqueue_failed",
                             extra={"props": {"type": type, "org": org_id}})


async def security_event(
    session: AsyncSession,
    *,
    event_type: str,
    details: dict | None = None,
    user_id: str | None = None,
    organization_id: str | None = None,
    ip_address: str | None = None,
) -> None:
    row = SecurityLog(
        organization_id=organization_id,
        user_id=user_id,
        event_type=event_type,
        details=details or {},
        ip_address=ip_address,
    )
    session.add(row)
    # W14 Block G (R-13-060): on-event детектор — серия LOGIN_FAILED поднимает
    # SECURITY_ALERT (dedup в security_service). Сбой детектора не влияет на
    # запись события (best-effort).
    if event_type == "LOGIN_FAILED":
        try:
            from app.services.security_service import check_login_failed_burst

            org_id = organization_id or db.current_organization_id.get()
            if not org_id and details:
                # Логин-отказ до выбора организации: привязываем к org по email/логину
                email = str(details.get("email") or details.get("login") or "").strip().lower()
                if email:
                    from app.models.tenancy import OrganizationMember as _OM, User as _User

                    r = await session.execute(
                        select(_OM.organization_id)
                        .join(_User, _User.id == _OM.user_id)
                        .where(or_(func.lower(_User.email) == email,
                                   func.lower(_User.username) == email)))
                    org_id = r.scalars().first()
            if org_id:
                # атрибуция лог-записи организации (иначе детектор по org её не видит)
                row.organization_id = org_id
                from app.models.tenancy import Organization as _Org

                org = (await session.execute(
                    select(_Org).where(_Org.id == org_id))).scalar_one_or_none()
                await check_login_failed_burst(
                    session, org_id,
                    get_security_settings_stub(org))
        except Exception:  # noqa: BLE001 — алертинг не должен ломать security_event
            logger.warning("security_alert_burst_check_failed", extra={"props": {
                "event_type": event_type, "org": organization_id}})


def get_security_settings_stub(org):
    """Локальная обёртка (без цикла импорта на уровне модуля)."""
    from app.services.security_service import get_security_settings

    return get_security_settings(org)
