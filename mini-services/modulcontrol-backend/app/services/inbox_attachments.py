"""Вложения email → документы (MASTER SPEC W8; ТЗ 12.10-12.13, 15 ч.2).

Письма (IMAP или inbox) несут вложения: сканы КП/спецификаций/актов. Каждое
допустимое вложение сохраняется как Document(source=EMAIL) с привязкой к
письму и попадает в стандартный пайплайн обработки (OCR → классификация →
извлечение → review). Валидация содержимого/размера — та же, что у upload
(document_service.validate_upload внутри create_document); недопустимое
вложение не рушит письмо — пропускается с причиной (честно, в notes).
"""
from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("modulcontrol.inbox_attachments")

MAX_ATTACHMENTS_PER_EMAIL = 5
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024


async def save_email_attachments(session: AsyncSession, *, org_id: str,
                                 email_message_id: str,
                                 attachments: list) -> int:
    """Сохранить вложения письма как документы. Возвращает число сохранённых.

    attachments: [{filename, content_base64}] — содержимое в base64 (JSON-
    транспорт inbox-события). Лимиты: 5 вложений на письмо, 10 МБ на файл.
    """
    import base64
    import binascii

    from app.services.document_service import create_document

    saved = 0
    for att in attachments[:MAX_ATTACHMENTS_PER_EMAIL]:
        filename = str((att or {}).get("filename") or "attachment.bin")[:255]
        raw = (att or {}).get("content_base64") or ""
        try:
            data = base64.b64decode(raw, validate=False)
        except (binascii.Error, ValueError) as exc:
            logger.warning("attachment_decode_failed: %s: %s", filename, exc)
            continue
        if not data:
            continue
        if len(data) > MAX_ATTACHMENT_BYTES:
            logger.warning("attachment_too_large: %s (%d bytes) — пропущен",
                           filename, len(data))
            continue
        try:
            await create_document(
                session, organization_id=org_id, uploaded_by=None,
                file_name=filename, data=data, document_type="OTHER",
                entity_type="email_message", entity_id=email_message_id,
                name=filename, source="EMAIL")
            saved += 1
        except Exception as exc:  # noqa: BLE001 — недопустимое вложение не рушит письмо
            logger.warning("attachment_rejected: %s: %s", filename, exc)
    return saved
