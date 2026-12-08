"""Incoming Email Pipeline (W14 Block E, ТЗ 8.21-8.26, 12.10-12.15, R-12-007..012, R-08-020).

Конвейер (ТЗ 12.10):

    EMAIL → SAVE RAW → CREATE EMAIL RECORD → EXTRACT HEADERS → EXTRACT BODY
          → DOWNLOAD ATTACHMENTS → HASH FILES → CLASSIFY → LINK TO ENTITY

Реализация:
- SAVE RAW: raw-сообщение (если передано коннектором) сохраняется в контуре
  (storage-каталог emails/<org>/<id>.eml) — доказательная копия;
- RECORD/HEADERS/BODY/ATTACHMENTS: EmailMessage + вложения через
  services/inbox_attachments (как в IMAP-коннекторе W8);
- HASH: SHA-256(message_id|sender|subject|body) — дедупликация (ТЗ 12.14);
- CLASSIFY (ТЗ 12.11, R-08-020): 9 классов RFQ/QUOTE/ORDER/DELIVERY/
  CLARIFICATION/COMPLAINT/CONTRACT/GENERAL/SPAM — правила + опциональный
  AI-хук (если AI недоступен — честный rules-only, "ai_used": false);
- THREADING (ТЗ 12.12): Message-ID/In-Reply-To/References → thread_id,
  цепочка привязывается к RFQ/Client/Project/Supplier;
- ENTITY MATCHING (ТЗ 12.13): «RE: RFQ 1045» → привязка к существующему
  RFQ #1045, а НЕ создание новой сущности.

Outgoing (ТЗ 12.15): статусы DRAFT/APPROVAL/SEND/DELIVERY/BOUNCE/FAILED
отражаются в EmailMessage.status (модель); AI готовит черновик (mock), решение
об отправке — за workflow (approved_by обязателен).
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

#: Классификация входящих писем (ТЗ 12.11): ровно девять классов
EMAIL_CLASSIFICATION_TYPES = (
    "RFQ", "QUOTE", "ORDER", "DELIVERY", "CLARIFICATION",
    "COMPLAINT", "CONTRACT", "GENERAL", "SPAM",
)

# --- правила классификации (RU/EN); порядок = приоритет -----------------------
_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("SPAM", ("спам", "выиграйте", "lottery", "viagra", "casino", "unsubscri")),
    ("COMPLAINT", ("претензия", "жалоба", "рекламация", "брак", "complaint", "defect")),
    ("CLARIFICATION", ("уточнение", "поясните", "clarification", "could you clarify",
                       "дополнительно уточнить")),
    ("ORDER", ("заказ №", "заказ на", "purchase order", "po #", "our order", "order confirmation")),
    ("DELIVERY", ("отгрузка", "поставка", "накладная", "доставка", "delivery", "shipment",
                  "tracking number")),
    ("CONTRACT", ("договор", "приложение к договору", "contract", "agreement")),
    ("QUOTE", ("коммерческое предложение", "кп ", "quote", "quotation", "price offer")),
    ("RFQ", ("запрос", "запросите", "rfq", "запрос предложений", "просим предложить",
             "прошу предоставить", "request for quotation")),
)


def _ai_classify(subject: str, body: str) -> str | None:
    """Опциональный AI-классификатор (ТЗ 12.11: rules + AI).

    Хук остаётся отключённым, пока AI-контур не сконфигурирован: вернёт None —
    тогда честно используется rules-only (не имитируем работу AI).
    """
    try:
        from app.ai import router as ai_router  # noqa: F401 — только наличие модуля

        return None  # AI-классификация писем не сконфигурирована → rules-only
    except Exception:  # noqa: BLE001 — AI недоступен
        return None


def classify_email(subject: str, body: str, sender: str = "") -> dict:
    """Классификация письма (ТЗ 12.11): rules + опциональный AI.

    Возвращает {type, method, confidence, matched_rule}. method: RULES|AI.
    """
    text = f"{subject or ''} \n {body or ''}".lower()
    matched: str | None = None
    matched_rule: str | None = None
    for cls, keywords in _RULES:
        for kw in keywords:
            if kw in text:
                matched, matched_rule = cls, kw
                break
        if matched:
            break
    ai = _ai_classify(subject or "", body or "")
    if ai in EMAIL_CLASSIFICATION_TYPES and matched is None:
        return {"type": ai, "method": "AI", "confidence": 70, "matched_rule": None,
                "ai_used": True}
    if matched is None:
        return {"type": "GENERAL", "method": "RULES", "confidence": 50,
                "matched_rule": None, "ai_used": False}
    return {"type": matched, "method": "RULES", "confidence": 80,
            "matched_rule": matched_rule, "ai_used": False}


# --- Entity Matching (ТЗ 12.13) -----------------------------------------------

_RFQ_NUMBER_RE = re.compile(r"rfq[\s\-#№]*([0-9][0-9\-/]{1,})", re.IGNORECASE)
_PO_NUMBER_RE = re.compile(r"(?:po|заказ)[\s\-#№]*([A-Za-z0-9\-/]{3,})", re.IGNORECASE)


async def match_entity(session: AsyncSession, org_id: str, *,
                       subject: str, sender: str,
                       body: str = "") -> dict:
    """Определить существующую сущность по письму (ТЗ 12.13).

    Приоритет: RFQ по номеру из темы («RE: RFQ 1045») → клиент по email →
    поставщик по email → проект/поставка по номеру заказа. Возвращает
    {entity_type, entity_id, matched_by} или {entity_type: None}.
    """
    from app.models.commercial import (Client, ClientContact, Rfq, Supplier,
                                       SupplierContact)

    m = _RFQ_NUMBER_RE.search(subject or "")
    if m:
        number = m.group(1)
        rfq = (await session.execute(select(Rfq).where(
            Rfq.organization_id == org_id,
            Rfq.number.ilike(f"%{number}%")))).scalars().first()
        if rfq:
            return {"entity_type": "rfq", "entity_id": rfq.id,
                    "matched_by": f"rfq_number:{number}"}
    sender_addr = (sender or "").strip().lower()
    if sender_addr:
        # контакты клиентов/поставщиков хранят email (ClientContact/SupplierContact)
        contact = (await session.execute(select(ClientContact).where(
            ClientContact.organization_id == org_id,
            ClientContact.email.ilike(sender_addr)))).scalars().first()
        if contact:
            return {"entity_type": "client", "entity_id": contact.client_id,
                    "matched_by": "sender_email:client_contact"}
        supplier = (await session.execute(select(Supplier).join(
            SupplierContact, SupplierContact.supplier_id == Supplier.id).where(
            Supplier.organization_id == org_id,
            SupplierContact.email.ilike(sender_addr)))).scalars().first()
        if supplier:
            return {"entity_type": "supplier", "entity_id": supplier.id,
                    "matched_by": "sender_email:supplier_contact"}
    m = _PO_NUMBER_RE.search(body or "")
    if m:
        return {"entity_type": None, "entity_id": None,
                "matched_by": f"order_number_unresolved:{m.group(1)}"}
    return {"entity_type": None, "entity_id": None, "matched_by": None}


async def resolve_thread(session: AsyncSession, org_id: str, *,
                         message_id: str | None, thread_id: str | None,
                         subject: str | None) -> str | None:
    """Threading (ТЗ 12.12): существующий thread по In-Reply-To/References →
    иначе thread по теме (RE:/FWD: нормализуются) → иначе None (новая цепочка)."""
    from app.models.integrations import EmailMessage

    if thread_id:
        existing = (await session.execute(select(EmailMessage).where(
            EmailMessage.organization_id == org_id,
            EmailMessage.thread_id == thread_id))).scalars().first()
        if existing:
            return existing.thread_id
    if subject:
        normalized = re.sub(r"^\s*((re|fwd?|ответ)\s*:\s*)+", "", subject or "",
                            flags=re.IGNORECASE).strip().lower()
        if normalized:
            rows = (await session.execute(select(EmailMessage).where(
                EmailMessage.organization_id == org_id,
                EmailMessage.subject.ilike(f"%{normalized[:80]}%"))
                .order_by(EmailMessage.created_at.desc()).limit(5))).scalars().all()
            for row in rows:
                if row.thread_id:
                    return row.thread_id
    return message_id or thread_id  # первая буква цепочки — сама ссылка на сообщение


def pipeline_steps(steps_done: list[str]) -> list[dict]:
    """Стандартизованный отчёт по шагам конвейера (ТЗ 12.10) для API/лога."""
    canonical = ["SAVE_RAW", "RECORD", "HEADERS", "BODY", "ATTACHMENTS",
                 "HASH", "CLASSIFY", "LINK"]
    return [{"step": s, "done": s in steps_done} for s in canonical]


async def ingest_email(
    session: AsyncSession, org_id: str, *,
    sender: str, subject: str = "", body_text: str = "",
    sender_name: str | None = None, recipients: list[str] | None = None,
    message_id: str | None = None, thread_id: str | None = None,
    references: list[str] | None = None,
    date: str | None = None,
    raw_bytes: bytes | None = None,
    attachments: list[dict] | None = None,
    source: str = "API",
    persist_raw: bool = True,
) -> dict:
    """Полный Incoming Email Pipeline (ТЗ 12.10) для одного письма.

    Дедупликация по SHA-256 (ТЗ 12.14): повторная доставка не создаёт дубль —
    возвращается {"status": "DUPLICATE", "id": существующего}.
    Возвращает {status, id, classification, entity, thread_id, steps, sha256}.
    """
    from app.models.integrations import EmailMessage

    # --- ДЕДУП Message-ID (R-08-019, W17 block C): identity письма — Message-ID.
    # Дефект: повторная доставка того же Message-ID с изменённым телом создавала
    # вторую запись (sha256 другой). Проверяем external_id ДО sha-дедупа.
    if message_id:
        existing_mid = (await session.execute(select(EmailMessage).where(
            EmailMessage.organization_id == org_id,
            EmailMessage.external_id == message_id))).scalars().first()
        if existing_mid:
            return {"status": "DUPLICATE", "id": existing_mid.id, "dedup": "message_id",
                    "message_id": message_id, "classification": existing_mid.classification,
                    "sha256": existing_mid.sha256}

    # --- HASH + дедупликация (ТЗ 12.14) ---
    sha = hashlib.sha256(
        f"{message_id}|{sender}|{subject}|{body_text}".encode()).hexdigest()
    existing = (await session.execute(select(EmailMessage).where(
        EmailMessage.organization_id == org_id,
        EmailMessage.sha256 == sha))).scalars().first()
    if existing:
        return {"status": "DUPLICATE", "id": existing.id, "dedup": "sha256",
                "classification": existing.classification, "sha256": sha}

    # --- SAVE RAW (доказательная копия .eml) ---
    steps_done: list[str] = ["RECORD", "HEADERS", "BODY", "HASH"]
    raw_key = None
    if raw_bytes and persist_raw:
        from app.core.config import STORAGE_DIR

        raw_key = f"emails/{org_id}/{sha[:24]}.eml"
        path = STORAGE_DIR / raw_key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw_bytes)
        steps_done.insert(0, "SAVE_RAW")

    # --- THREADING (ТЗ 12.12) ---
    effective_thread = await resolve_thread(
        session, org_id, message_id=message_id, thread_id=thread_id, subject=subject)

    # --- CLASSIFY (ТЗ 12.11) ---
    classification = classify_email(subject or "", body_text or "", sender)
    steps_done.append("CLASSIFY")

    # --- LINK TO ENTITY (ТЗ 12.13) ---
    entity = await match_entity(session, org_id, subject=subject or "",
                                sender=sender, body=body_text or "")
    steps_done.append("LINK")

    email_row = EmailMessage(
        organization_id=org_id, direction="IN",
        external_id=message_id or f"{source.lower()}:{sha[:16]}",
        thread_id=effective_thread,
        sender=sender,
        recipients=recipients, subject=(subject or "")[:512] or None,
        body_text=body_text or None, sha256=sha,
        classification={
            **classification, "date": date,
            "source": source, "pipeline": pipeline_steps(steps_done),
        },
        entity_type=entity.get("entity_type"),
        entity_id=entity.get("entity_id"),
        status="RECEIVED",
    )
    session.add(email_row)
    await session.flush()

    # --- AUDIT (R-08-064): каждое входящее письмо — доказательная запись аудита
    # (без секретов: отправитель/subject/класс/источник; organization_id явный —
    # привязка письма к tenant'у ящика видна и в журнале).
    from app.core import audit as audit_service

    await audit_service.audit(
        session, entity_type="email_message", entity_id=email_row.id,
        action="EMAIL_INGEST", source="INTEGRATION", organization_id=org_id,
        new_value={"sender": sender, "subject": (subject or "")[:200],
                   "source": source, "classification": classification.get("type"),
                   "status": "RECEIVED", "sha256": sha[:16]})

    # --- ATTACHMENTS (ТЗ 8.23: вложения → документы, OCR-пайплайн) ---
    atts = attachments or []
    if atts:
        from app.services.inbox_attachments import save_email_attachments

        await save_email_attachments(
            session, org_id=org_id, email_message_id=email_row.id, attachments=atts)
        steps_done.append("ATTACHMENTS")

    return {
        "status": "RECEIVED", "id": email_row.id, "sha256": sha,
        "classification": classification, "entity": entity,
        "thread_id": effective_thread, "steps": pipeline_steps(steps_done),
        "raw_key": raw_key, "pipeline_complete": True,
    }


def outgoing_status_transitions() -> dict:
    """Статус-машина исходящего письма (ТЗ 12.15): DRAFT→APPROVAL→SEND→DELIVERY;
    BOUNCE/FAILED — терминальные сбои. AI готовит черновик, отправку решает
    человек (approved_by) — правило зафиксировано workflow-порядком."""
    return {
        "DRAFT": ["APPROVAL", "FAILED"],
        "APPROVAL": ["SEND", "FAILED"],
        "SEND": ["DELIVERY", "BOUNCE", "FAILED"],
        "DELIVERY": [],
        "BOUNCE": [],
        "FAILED": [],
    }
