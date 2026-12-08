"""Управление каналами уведомлений (H-5, MASTER SPEC W2; ТЗ 52 ч.1/ч.2, 60 ч.1).

Администратор настраивает внешние каналы доставки уведомлений (EMAIL/TELEGRAM/
WEBHOOK). Секреты конфигурации (password/bot_token/secret) шифруются Fernet при
записи и маскируются в ответах — открытое значение не возвращается никогда
(в отличие от webhook-интеграций, здесь нет «показать один раз»: значение
задаётся повторной записью).

Журнал доставок (GET /{id}/deliveries) — факты SENT/FAILED/SKIPPED с ошибками;
SKIPPED означает незавершённую внешнюю настройку (credentials отсутствуют) и
виден пользователю — успех не имитируется.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok, paginated
from app.core.errors import NotFound, ValidationFailed
from app.core import audit as audit_service
from app.models.integrations import NotificationChannel, NotificationDelivery
from app.services.notification_channels import (
    CHANNEL_TYPES,
    encrypt_sensitive,
    mask_configuration,
)

logger = logging.getLogger("modulcontrol.api.notification_channels")

router = APIRouter()


async def _get_channel(session: AsyncSession, channel_id: str, org_id: str) -> NotificationChannel:
    ch = (await session.execute(select(NotificationChannel).where(
        NotificationChannel.id == channel_id,
        NotificationChannel.organization_id == org_id))).scalars().first()
    if ch is None:
        raise NotFound("Канал уведомлений не найден")
    return ch


def _validate_configuration(channel_type: str, configuration: dict) -> None:
    if channel_type == "EMAIL":
        has_integration = bool(str(configuration.get("integration_id") or "").strip())
        has_host = bool(str(configuration.get("host") or "").strip())
        has_addrs = bool([a for a in (configuration.get("to_addrs") or []) if a])
        if not (has_integration or (has_host and has_addrs)):
            raise ValidationFailed(
                "EMAIL-канал: укажите integration_id mailbox-интеграции либо "
                "host и to_addrs (иначе доставка будет честно SKIPPED)")
        if has_host and not has_addrs:
            raise ValidationFailed("EMAIL-канал: to_addrs обязателен при inline-настройке")
    elif channel_type == "TELEGRAM":
        if not str(configuration.get("chat_id") or "").strip():
            raise ValidationFailed("TELEGRAM-канал: chat_id обязателен "
                                   "(bot_token можно добавить позже — доставка будет SKIPPED)")
    elif channel_type in ("SLACK", "TEAMS"):
        # W15-E (R-12-037): Slack Incoming Webhook / Teams Connector Card —
        # адрес вебхука обязателен; секрет не используется (webhook URL сам является
        # токеном, хранится в configuration без маскирования секретного ключа).
        if not str(configuration.get("url") or "").strip():
            raise ValidationFailed(
                f"{channel_type}-канал: url вебхука обязателен "
                "(Slack Incoming Webhook / Teams Office 365 Connector Card)")
    elif channel_type == "WEBHOOK":
        if not str(configuration.get("url") or "").strip():
            raise ValidationFailed("WEBHOOK-канал: url обязателен")
    else:
        raise ValidationFailed(
            f"Тип канала {channel_type} не поддерживается; доступные: {', '.join(CHANNEL_TYPES)}")


@router.get("/notification-channels")
async def list_channels(session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    auth.require("integration.read")
    rows = (await session.execute(select(NotificationChannel).where(
        NotificationChannel.organization_id == auth.organization_id)
        .order_by(NotificationChannel.created_at))).scalars().all()
    return ok([{
        "id": ch.id, "type": ch.type, "status": ch.status,
        "configuration": mask_configuration(ch.configuration),
        "categories": ch.categories or [],
        "created_at": str(ch.created_at or ""),
    } for ch in rows])


@router.post("/notification-channels")
async def create_channel(payload: dict, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    auth.require("integration.manage")
    ctype = str(payload.get("type") or "").upper()
    configuration = payload.get("configuration") or {}
    _validate_configuration(ctype, configuration)
    categories = [str(c).upper() for c in (payload.get("categories") or [])]
    ch = NotificationChannel(
        organization_id=auth.organization_id,
        type=ctype,
        configuration=encrypt_sensitive(configuration),
        status="ACTIVE" if payload.get("enabled", True) else "DISABLED",
        categories=categories,
    )
    session.add(ch)
    await session.flush()  # id до аудита (audit_logs.entity_id NOT NULL)
    await audit_service.audit(
        session, entity_type="notification_channel", entity_id=ch.id,
        action="CREATE", new_value={"type": ctype, "categories": categories},
        organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": ch.id, "type": ch.type, "status": ch.status})


@router.patch("/notification-channels/{channel_id}")
async def update_channel(channel_id: str, payload: dict,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    auth.require("integration.manage")
    ch = await _get_channel(session, channel_id, auth.organization_id)
    old: dict = {"status": ch.status, "categories": ch.categories or []}
    if "configuration" in payload:
        merged = {**(ch.configuration or {}), **(payload.get("configuration") or {})}
        _validate_configuration(ch.type, merged)
        ch.configuration = encrypt_sensitive(merged)
        old["configuration_changed"] = True
    if "enabled" in payload:
        ch.status = "ACTIVE" if payload.get("enabled") else "DISABLED"
    if "categories" in payload:
        ch.categories = [str(c).upper() for c in (payload.get("categories") or [])]
    await audit_service.audit(
        session, entity_type="notification_channel", entity_id=ch.id,
        action="UPDATE", old_value=old,
        new_value={"status": ch.status, "categories": ch.categories or []},
        organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": ch.id, "type": ch.type, "status": ch.status,
               "configuration": mask_configuration(ch.configuration),
               "categories": ch.categories or []})


@router.delete("/notification-channels/{channel_id}")
async def delete_channel(channel_id: str, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    auth.require("integration.manage")
    ch = await _get_channel(session, channel_id, auth.organization_id)
    await audit_service.audit(
        session, entity_type="notification_channel", entity_id=ch.id,
        action="DELETE", old_value={"type": ch.type},
        organization_id=auth.organization_id)
    await session.delete(ch)
    await session.commit()
    return ok({"deleted": True, "id": channel_id})


@router.get("/notification-channels/{channel_id}/deliveries")
async def list_deliveries(channel_id: str, page: int = 1, page_size: int = 50,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    auth.require("integration.read")
    await _get_channel(session, channel_id, auth.organization_id)
    rows = (await session.execute(
        select(NotificationDelivery).where(
            NotificationDelivery.organization_id == auth.organization_id,
            NotificationDelivery.channel_id == channel_id)
        .order_by(NotificationDelivery.created_at.desc())
        .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return paginated([{
        "id": d.id, "notification_type": d.notification_type,
        "severity": d.severity, "title": d.title,
        "entity_type": d.entity_type, "entity_id": d.entity_id,
        "status": d.status, "error": d.error, "created_at": str(d.created_at or ""),
    } for d in rows], total=len(rows), page=page, page_size=page_size)
