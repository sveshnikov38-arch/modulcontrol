"""Обработчик входящих событий интеграций (Inbox pattern → бизнес-эффект).

До волны события внешних систем копились в PENDING и никуда не шли
(потребителя не было). MASTER SPEC W8: планировщик обрабатывает PENDING-события
(inbox_process, каждый тик), маршрутизация по event_type:

  EMAIL_RECEIVED  — письмо внешней системы → EmailMessage (дедуп по sha256),
                    вложения → документы (пайплайн OCR/извлечения), при
                    auto_create_rfq=true и разбором позиций → черновик RFQ;
  CRM_LEAD_UPSERT — лид из CRM → Lead (дедуп по external_ref);
  прочие          — FAILED с точной причиной (не маскируются как успех).

Каждое событие обрабатывается в собственной транзакции: ошибка одного события
не рушит партию. Статусы честные: PROCESSED (маршрутизировано), FAILED (с
error), DUPLICATE (дедуп на приёме — не сюда).
"""
from __future__ import annotations

import base64
import hashlib
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("modulcontrol.inbox")

MAX_ATTACHMENTS_PER_EMAIL = 5
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024


async def process_pending_inbox(session: AsyncSession, batch_size: int = 50) -> dict:
    """Обработать партию PENDING-событий (по одной транзакции на событие)."""
    from app.models.system import InboxEvent

    rows = (await session.execute(
        select(InboxEvent).where(InboxEvent.status == "PENDING")
        .order_by(InboxEvent.received_at).limit(batch_size))).scalars().all()
    processed = failed = 0
    for event in rows:
        try:
            outcome = await _route_event(session, event)
            event.status = "PROCESSED"
            event.processed_at = _utcnow()
            event.error = outcome.get("note") or None
            processed += 1
        except Exception as exc:  # noqa: BLE001 — событие не рушит партию
            logger.warning("inbox_event_failed: %s %s: %s",
                           event.source, event.event_type, exc)
            event.status = "FAILED"
            event.processed_at = _utcnow()
            event.error = f"{type(exc).__name__}: {exc}"[:2000]
            failed += 1
        await session.commit()
    return {"processed": processed, "failed": failed, "scanned": len(rows)}


def _utcnow():
    from app.core.db import utcnow

    return utcnow()


async def _route_event(session: AsyncSession, event) -> dict:
    etype = (event.event_type or "").upper()
    org_id = event.organization_id
    payload = event.payload or {}
    if etype == "EMAIL_RECEIVED":
        return await _route_email(session, org_id, event, payload)
    if etype in ("CRM_LEAD_UPSERT", "CRM_LEAD"):
        return await _route_crm_lead(session, org_id, payload)
    raise ValueError(f"неподдерживаемый event_type: {event.event_type!r} "
                     "(поддерживаются EMAIL_RECEIVED, CRM_LEAD_UPSERT)")


async def _route_email(session: AsyncSession, org_id: str, event, payload: dict) -> dict:
    """Письмо → EmailMessage (+ вложения → документы; опционально черновик RFQ)."""
    from app.models.integrations import EmailMessage

    sender = str(payload.get("sender") or payload.get("from") or "")[:255] or None
    subject = str(payload.get("subject") or "")[:512] or None
    body = str(payload.get("body") or payload.get("body_text") or "")
    external_id = str(payload.get("message_id") or event.external_event_id)[:255]
    sha = hashlib.sha256(
        f"{payload.get('message_id')}|{sender}|{subject}|{body}".encode()).hexdigest()

    existing = (await session.execute(select(EmailMessage).where(
        EmailMessage.organization_id == org_id, EmailMessage.sha256 == sha))
        ).scalars().first()
    if existing:
        return {"note": "дубликат письма (sha256) — событие поглощено"}

    email_msg = EmailMessage(
        organization_id=org_id, direction="IN", external_id=external_id,
        sender=sender, subject=subject, body_text=body or None, sha256=sha,
        classification={"type": "GENERAL", "source": "INBOX",
                        "inbox_source": event.source},
        status="RECEIVED")
    session.add(email_msg)
    await session.flush()

    notes: list[str] = []
    attachments = payload.get("attachments") or []
    if attachments:
        from app.services.inbox_attachments import save_email_attachments

        saved = await save_email_attachments(
            session, org_id=org_id, email_message_id=email_msg.id,
            attachments=attachments)
        notes.append(f"вложений-документов: {saved}")

    # Опциональный черновик RFQ из текста письма (ТЗ 8 ч.1: получение RFQ)
    if payload.get("auto_create_rfq") and body.strip():
        from types import SimpleNamespace

        from app.services.rfq_import import create_rfq_from_rows, parse_rfq_email_text

        rows = parse_rfq_email_text(body)
        if rows:
            # контекст без пользователя: системное создание из инбокса
            # (аудит	source=INBOX через источник события; owner_user_id=None)
            shim = SimpleNamespace(organization_id=org_id, user_id=None)
            fragment_rows = [{**r, "source_fragment": f"Письмо «{subject}»: строка {r.get('row')}"}
                             for r in rows]
            rfq, _reqs = await create_rfq_from_rows(
                session, shim, fragment_rows,
                title=(subject or "RFQ из письма")[:255],
                source_channel="EMAIL",
                description=f"Из письма (inbox {event.source}): {subject}")
            email_msg.entity_type = "rfq"
            email_msg.entity_id = rfq.id
            notes.append(f"RFQ создан ({len(rows)} позиций)")
        else:
            notes.append("позиции RFQ из текста не распознаны")

    email_msg.status = "PROCESSED"
    return {"note": "; ".join(notes) or "письмо зафиксировано"}


async def _route_crm_lead(session: AsyncSession, org_id: str, payload: dict) -> dict:
    """Лид из CRM → Lead с дедупликацией по external_ref."""
    from app.services.connectors import _upsert_lead

    provider = str(payload.get("provider") or "inbox")
    ref = str(payload.get("external_ref") or "").strip()
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("CRM_LEAD_UPSERT: name обязателен")
    if not ref:
        ref = f"{provider}:{hashlib.sha256(name.encode()).hexdigest()[:16]}"
    stats: dict = {"imported": 0, "updated": 0, "skipped": 0, "errors": []}
    value = payload.get("estimated_value")
    await _upsert_lead(
        session, org_id, ref, name,
        description=(str(payload["description"])[:2000] if payload.get("description") else None),
        estimated_value=float(value) if value not in (None, "") else None,
        currency=str(payload.get("currency") or "RUB"),
        source=provider, stats=stats)
    action = "updated" if stats["updated"] else ("imported" if stats["imported"] else "skipped")
    return {"note": f"лид {ref}: {action}"}


def decode_attachment(data_b64: str) -> bytes:
    """base64-вложение → байты (строгая валидация размера выше по стеку)."""
    return base64.b64decode(data_b64, validate=False)
