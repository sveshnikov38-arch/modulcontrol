"""Email MIME normalizer + attachment extractor (R-08-019, ТЗ 8.21-8.23).

Конвейер ТЗ 8.21: Mailbox → Email Connector → Message Normalizer →
Attachment Extractor → Document Pipeline. Живые IMAP/SMTP — внешний остаток
(инфраструктуры нет); ЗДЕСЬ — внутренняя полнота:

  - normalize_mime(raw: bytes) → InboundMessage-структуру:
    message_id / sender / sender_name / recipients / subject / body_text /
    body_html / headers / attachments[{filename, content_type, content_base64,
    size}] / date. Заголовки декодируются (RFC2047, =?utf-8?B?...?=), body
    выбирается из multipart (text/plain приоритет, text/html сохраняется);
  - attachment extractor: бинарные части (не inline-текст) → base64 →
    СОХРАНЕНИЕ ЧЕРЕЗ СУЩЕСТВУЮЩИЙ сервис inbox_attachments.save_email_attachments
    (тот вызывает document_service.create_document — document_service.py НЕ
    редактируется, используется как есть);
  - дедуп Message-ID: повторная доставка того же Message-ID не создаёт дубль
    (проверка external_id до ingest_email; sha256-дедуп email_pipeline остаётся
    вторым рубежом).

Всё честно: кривое MIME → ValueError с причиной; вложение, отвергнутое
document-слоем, фиксируется в notes, но не роняет письмо.
"""
from __future__ import annotations

import base64
import binascii
import logging
from dataclasses import dataclass, field
from email import policy
from email.header import decode_header, make_header
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime

from sqlalchemy import select

logger = logging.getLogger("modulcontrol.import_parsers.email_mime")

MAX_MIME_BYTES = 20 * 1024 * 1024
MAX_ATTACHMENTS = 10
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # единый лимит с inbox_attachments

#: заголовки, которые нормализатор выносит в структуру (ТЗ 8.23 InboundMessage)
KEY_HEADERS = ("Message-ID", "In-Reply-To", "References", "Date", "From", "To",
               "Cc", "Subject", "Reply-To", "X-Priority", "Thread-Index")


@dataclass
class NormalizedEmail:
    """InboundMessage (ТЗ 8.23): единая внутренняя модель письма."""
    message_id: str | None = None
    sender: str | None = None
    sender_name: str | None = None
    recipients: list[str] = field(default_factory=list)
    subject: str | None = None
    body_text: str = ""
    body_html: str = ""
    headers: dict = field(default_factory=dict)
    attachments: list[dict] = field(default_factory=list)
    date: str | None = None


def _decode(value: str | None) -> str:
    """RFC2047-декодирование заголовка (=?utf-8?B?...?= → текст)."""
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:  # noqa: BLE001 — кривая кодировка не роняет письмо
        return value or ""


def normalize_mime(raw: bytes) -> NormalizedEmail:
    """MIME-байты → NormalizedEmail (Message Normalizer, ТЗ 8.21-8.23)."""
    if not raw or not raw.strip():
        raise ValueError("Пустое письмо (нет MIME-данных)")
    if len(raw) > MAX_MIME_BYTES:
        raise ValueError(f"Письмо больше {MAX_MIME_BYTES} байт — отклонено")
    try:
        msg = BytesParser(policy=policy.default).parsebytes(raw)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Некорректный MIME: {type(exc).__name__}: {exc}") from exc
    if msg.defects:
        # серьёзные структурные дефекты фиксируем, но разбор продолжаем честно
        logger.info("mime_defects: %s", [d.__class__.__name__ for d in msg.defects])

    norm = NormalizedEmail()
    norm.message_id = (msg.get("Message-ID") or "").strip() or None
    from_name, from_addr = parseaddr(_decode(msg.get("From")))
    norm.sender = from_addr or None
    norm.sender_name = from_name or None
    recipients: list[str] = []
    for header in ("To", "Cc"):
        for chunk in (msg.get(header) or "").split(","):
            _name, addr = parseaddr(_decode(chunk))
            if addr:
                recipients.append(addr)
    norm.recipients = recipients
    norm.subject = _decode(msg.get("Subject")) or None
    try:
        norm.date = parsedate_to_datetime(msg.get("Date")).isoformat() if msg.get("Date") else None
    except (TypeError, ValueError):
        norm.date = None
    for key in KEY_HEADERS:
        value = msg.get(key)
        if value:
            norm.headers[key] = _decode(str(value))
    norm.headers["X-Header-Count"] = str(sum(1 for _ in msg.keys()))

    body_text, body_html = "", ""
    attachments: list[dict] = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        content_type = part.get_content_type()
        disposition = (part.get_content_disposition() or "").lower()
        filename = _decode(part.get_filename() or "")
        try:
            payload = part.get_payload(decode=True) or b""
        except Exception:  # noqa: BLE001 — битая base64-часть
            payload = b""
        is_attachment = disposition == "attachment" or bool(filename)
        if content_type == "text/plain" and not is_attachment:
            body_text = payload.decode(part.get_content_charset() or "utf-8",
                                       errors="replace")
        elif content_type == "text/html" and not is_attachment:
            body_html = payload.decode(part.get_content_charset() or "utf-8",
                                       errors="replace")
        elif is_attachment and len(attachments) < MAX_ATTACHMENTS:
            attachments.append({
                "filename": filename or "attachment.bin",
                "content_type": content_type,
                "content_base64": base64.b64encode(payload).decode("ascii"),
                "size": len(payload),
            })
        elif is_attachment:
            logger.warning("attachment_limit: больше %d вложений — часть «%s» пропущена",
                           MAX_ATTACHMENTS, filename)
    if not body_text and body_html:
        # text/plain нет — честно выводим текст из html (без парсера-заглушек)
        import re as _re

        body_text = _re.sub(r"<[^>]+>", " ", body_html)
        body_text = _re.sub(r"\s+", " ", body_text).strip()
    if not body_text and not body_html and not attachments and not norm.message_id:
        raise ValueError("MIME не содержит ни тела, ни вложений, ни Message-ID")
    norm.body_text = body_text
    norm.body_html = body_html
    norm.attachments = attachments
    return norm


async def ingest_mime_email(session, org_id: str, raw: bytes, *,
                            source: str = "EMAIL") -> dict:
    """Полный вход по .eml: normalize → дедуп Message-ID → существующий pipeline.

    Использует ТОЛЬКО существующие функции: email_pipeline.ingest_email
    (HASH-дедуп/threading/classify/link) + inbox_attachments.save_email_attachments
    (вложения → document_service.create_document). Возвращает отчёт pipeline.
    """
    from app.models.integrations import EmailMessage
    from app.services import email_pipeline

    norm = normalize_mime(raw)

    # --- Дедуп Message-ID (R-08-019): повторная доставка того же письма ---
    if norm.message_id:
        existing = (await session.execute(
            select(EmailMessage).where(
                EmailMessage.organization_id == org_id,
                EmailMessage.external_id == norm.message_id))).scalars().first()
        if existing:
            return {"status": "DUPLICATE", "id": existing.id,
                    "dedup": "message_id", "message_id": norm.message_id}

    result = await email_pipeline.ingest_email(
        session, org_id,
        sender=norm.sender or "unknown@unknown",
        subject=norm.subject or "",
        body_text=norm.body_text,
        sender_name=norm.sender_name,
        recipients=norm.recipients,
        message_id=norm.message_id,
        thread_id=None,
        date=norm.date,
        raw_bytes=raw,
        attachments=norm.attachments,
        source=source,
    )
    result["normalized"] = {
        "message_id": norm.message_id,
        "sender": norm.sender,
        "sender_name": norm.sender_name,
        "recipients": norm.recipients,
        "subject": norm.subject,
        "body_text_chars": len(norm.body_text),
        "body_html_chars": len(norm.body_html),
        "headers": norm.headers,
        "attachments_count": len(norm.attachments),
        "attachments_meta": [{k: a[k] for k in ("filename", "content_type", "size")}
                             for a in norm.attachments],
    }
    return result


def decode_attachment_base64(content_base64: str) -> bytes:
    """base64 → bytes (для проверок); битая base64 → ValueError."""
    try:
        return base64.b64decode(content_base64, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"битая base64 вложения: {exc}") from exc
