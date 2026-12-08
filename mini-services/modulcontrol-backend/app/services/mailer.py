"""Исходящая почта организации через подключённый почтовый ящик (интеграция provider=mailbox).

Ящик настраивается в Настройки → Интеграции → «Почтовый ящик (SMTP)»; секреты хранятся
зашифрованными (Fernet). Отправка реальная: SMTP + TLS + вложения (DOCX КП).
Не подключён — вызывающий код честно работает в режиме черновика (DRAFT_ONLY).
"""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import utcnow
from app.models.integrations import Integration, IntegrationEvent
from app.services import connectors

logger = logging.getLogger("modulcontrol.mailer")


class MailDeliveryError(RuntimeError):
    """SMTP-сбой доставки — сообщение человекочитаемо и уходит пользователю как есть."""


async def org_mailbox(session: AsyncSession, org_id: str) -> Integration | None:
    """Подключённый ящик организации: CONNECTED имеет приоритет, иначе последний добавленный."""
    rows = (await session.execute(select(Integration).where(
        Integration.organization_id == org_id,
        Integration.provider == "mailbox",
    ).order_by(Integration.created_at))).scalars().all()
    if not rows:
        return None
    for row in rows:
        if row.health == "CONNECTED":
            return row
    return rows[-1]


async def _audit_send(session: AsyncSession, integration: Integration, *,
                      action: str, new_value: dict) -> None:
    """Audit-запись об отправке (без секретов: только получатели/subject/message-id)."""
    from app.core import audit as audit_service

    await audit_service.audit(session, entity_type="integration",
                              entity_id=integration.id, action=action,
                              new_value=new_value, source="INTEGRATION",
                              organization_id=integration.organization_id)


async def send_with(integration: Integration, *, to_addrs: list[str], subject: str,
                    body_text: str, attachments: list[tuple[str, bytes]] | None = None,
                    session: AsyncSession | None = None) -> dict:
    """Реальная отправка письма через указанный ящик. MailDeliveryError при любой SMTP-ошибке.

    W17 block C (R-08-064): ретрай transient-сбоев делает smtp_send_sync (3 попытки,
    экспоненциальная пауза). Каждая отправка журналируется — IntegrationEvent(OUT,
    EMAIL_SEND, PROCESSED/FAILED) + audit — БЕЗ секретов (пароли в журнал не
    попадают никогда). session опционален: журналы пишутся в транзакцию
    вызывающего (коммит остаётся за ним); без session — только отправка.
    """
    config = integration.configuration or {}
    creds = connectors.decrypt_credentials(integration.credentials_encrypted)
    from_email = (config.get("from_email") or creds.get("username") or "").strip()
    journal_meta: dict = {"to": [a for a in to_addrs if a],
                          "subject": (subject or "")[:128]}
    try:
        message_id = await asyncio.to_thread(
            connectors.smtp_send_sync, config, creds,
            to_addrs=to_addrs, subject=subject, body_text=body_text, attachments=attachments)
    except Exception as e:  # noqa: BLE001 — причина отдаётся пользователю человекочитаемо
        logger.warning("smtp send failed (integration %s): %s", integration.id, e)
        if session is not None:
            session.add(IntegrationEvent(
                organization_id=integration.organization_id, integration_id=integration.id,
                direction="OUT", event_type="EMAIL_SEND", status="FAILED",
                error=str(e)[:500], request_metadata=journal_meta))
            await _audit_send(session, integration, action="EMAIL_SEND_FAILED",
                              new_value={**journal_meta, "error": str(e)[:200]})
        raise MailDeliveryError(str(e)) from e
    if session is not None:
        session.add(IntegrationEvent(
            organization_id=integration.organization_id, integration_id=integration.id,
            direction="OUT", event_type="EMAIL_SEND", status="PROCESSED",
            external_id=str(message_id)[:128],
            request_metadata={**journal_meta, "message_id": str(message_id)[:255]},
            processed_at=utcnow()))
        await _audit_send(session, integration, action="EMAIL_SEND",
                          new_value={**journal_meta, "message_id": str(message_id)[:255]})
    return {"from": from_email, "message_id": message_id, "integration_id": integration.id}
