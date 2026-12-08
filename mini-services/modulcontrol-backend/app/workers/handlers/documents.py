"""Воркер обработки документов: пайплайн со статусами этапов (ТЗ 5.27, 14.51-14.52).

FILE=READY / OCR=READY / EXTRACTION=FAILED допустимы одновременно — частичный отказ не рушит всё.
C-9 (roadmap §C-9): извлечённые строки сохраняются типизированно
(document_extracted_rows, основа Compare View/Viewer); entity detection
добавляет ПРЕДЛОЖЕНИЯ привязки (не привязывает сам).

W14 Block H (R-14-008, ТЗ 14.11): каждая стадия пайплайна с фактической
длительностью пишется в trace (correlation = _request_id запроса, выставившего
job) — GET /admin/observability/trace/{correlation_id} показывает
RFQ→OCR→EXTRACT→INDEX→MATCH с длительностями.
"""
from __future__ import annotations

import time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import events, jobs, observability
from app.core.db import utcnow
from app.models.commercial import Requirement, RequirementParameter
from app.models.documents import Document, DocumentChunk, DocumentExtractedRow, DocumentPage, DocumentVersion, Evidence
from app.models.ai import AiTask
from app.services.document_service import (chunk_text, classify_document, detect_entity_candidates,
                                           extract_rows_from_tables, extract_text_and_pages)
from app.services.matching_service import candidate_to_dict, match_requirement
from app.domain.matching import extract_articles_from_text


async def _save_extracted_rows(session: AsyncSession, doc: Document, version: DocumentVersion,
                               items: list[dict]) -> int:
    """Идемпотентное сохранение извлечённых строк версии (C-9).

    UNIQUE (document_version_id, row_index): повторная обработка той же версии
    не создаёт дублей; существующие строки не перезаписываются (история
    извлечения стабильна). page_number фиксируется, если позиция пришла из
    листа книги Excel (sheet → страница 1:N соответствие листов).
    """
    existing = (await session.execute(select(DocumentExtractedRow.row_index).where(
        DocumentExtractedRow.document_version_id == version.id))).scalars().all()
    if existing:
        return 0
    rows = []
    for idx, item in enumerate(items):
        rows.append(DocumentExtractedRow(
            organization_id=doc.organization_id, document_id=doc.id,
            document_version_id=version.id, row_index=idx,
            sheet=(item.get("sheet") or None), page_number=item.get("page_number"),
            article=item.get("article") or None, name=(item.get("name") or "")[:300],
            quantity=item.get("quantity"), unit=item.get("unit") or None,
            unit_price=item.get("unit_price"), origin=item.get("origin") or "TABLE",
        ))
    if rows:
        session.add_all(rows)
        await session.flush()
    return len(rows)


@jobs.job_handler("DOCUMENT_PROCESSING")
async def process_document(session: AsyncSession, job) -> dict:
    document_id = job.payload["document_id"]
    corr = (job.payload or {}).get("_request_id") or f"job-{job.id[:8]}"
    _t0 = time.perf_counter()

    def _stage(stage: str, since: float, *, status: str = "OK", meta: dict | None = None) -> None:
        try:
            observability.trace_stage(corr, stage, (time.perf_counter() - since) * 1000,
                                      status=status,
                                      meta={"document_id": document_id, **(meta or {})})
        except Exception:  # noqa: BLE001 — телеметрия не влияет на пайплайн
            pass

    doc = (await session.execute(select(Document).where(Document.id == document_id))).scalar_one()
    version = (await session.execute(select(DocumentVersion).where(DocumentVersion.id == doc.current_version_id))).scalar_one()
    storage = get_storage = __import__("app.services.storage", fromlist=["get_storage"]).get_storage()

    # 1) VALIDATE → 2) SAVE (файл уже сохранён при загрузке)
    doc.status = "PROCESSING"
    await session.commit()

    # 3) CLASSIFY (предварительно по имени; текстовая классификация после extraction)
    data = await storage.read(version.storage_key)

    # 4) OCR / TEXT EXTRACTION (ТЗ 15 ч.2: OCR — обязательный этап пайплайна
    # для изображений и сканов; недоступный провайдер = SKIPPED с причиной,
    # документ-скан НЕ получает READY — уходит в REVIEW_REQUIRED)
    from app.services.ocr import run_ocr

    doc.status = "OCR"
    version.ocr_status = "RUNNING"
    await session.commit()
    _ocr_t = time.perf_counter()
    try:
        pages, tables = extract_text_and_pages(version.file_name, data)
    except Exception as exc:
        doc.status = "FAILED"
        version.ocr_status = "FAILED"
        await session.commit()
        _stage("OCR", _ocr_t, status="FAILED", meta={"error": str(exc)[:120]})
        raise RuntimeError(f"Не удалось извлечь текст: {exc}") from exc

    ocr = await run_ocr(version.file_name, version.mime_type, data, pages)
    _stage("OCR", _ocr_t, meta={"needed": ocr.needed, "provider": ocr.provider, "pages": len(pages)})
    if ocr.needed and ocr.status == "READY":
        # OCR выполнен: текст страниц заменяется распознанным (скан/изображение)
        pages = sorted(ocr.pages.items())
    page_default_status = "READY" if not ocr.needed else ocr.status
    version.ocr_status = "READY" if not ocr.needed else ocr.status
    ocr_note = {"needed": ocr.needed, "status": ocr.status,
                "provider": ocr.provider, "reason": ocr.reason}

    full_text = "\n\n".join(t for _, t in pages)
    for page_no, text in pages:
        page_status = ocr.page_status.get(page_no, page_default_status)
        session.add(DocumentPage(document_version_id=version.id, page_number=page_no,
                                 text=text, ocr_status=page_status))
    version.page_count = len(pages)
    await session.commit()

    # 5) CLASSIFICATION (текстовая, origin=RULES + основание; C-9)
    doc.status = "EXTRACTING"
    _extract_t = time.perf_counter()
    classification = classify_document(full_text, version.file_name)
    previous_classification = doc.classification if isinstance(doc.classification, dict) else None
    # подтверждение человека переживает повторную обработку: ручная классификация
    # приоритетна (REQ-A040) — RULES-результат не затирает confirmed/исправление
    if previous_classification and previous_classification.get("confirmed"):
        classification = {**classification, "confirmed": previous_classification["confirmed"]}
        if previous_classification.get("type") and previous_classification["confirmed"].get("action") == "CORRECTED":
            # исправленный человеком тип не переписывается автоматикой
            classification["type"] = previous_classification["type"]
            classification["probabilities"] = previous_classification.get("probabilities") or classification.get("probabilities")
            classification["confidence"] = previous_classification.get("confidence", classification["confidence"])
            classification["basis"] = {"preserved_from_review": True, "schema_version": 2}
    doc.classification = classification
    doc.classification_confidence = classification["confidence"]
    doc.review_required = classification.get("review_required", False) and not bool(classification.get("confirmed"))
    if doc.document_type == "OTHER" and classification["type"] != "UNKNOWN":
        doc.document_type = classification["type"]
    # W5: документ-скан с невыполненным (SKIPPED/FAILED) OCR не получает
    # успешный статус обработки — обязательный этап не выполнен; причина видна
    if ocr.needed and ocr.status != "READY":
        doc.review_required = True
        doc.classification = {**classification, "ocr": ocr_note}
    if doc.review_required:
        doc.status = "REVIEW_REQUIRED"

    # 5b) ENTITY DETECTION (C-9): предложения привязки — НЕ привязка
    if full_text:
        candidates = await detect_entity_candidates(session, doc.organization_id, full_text)
        if candidates:
            doc.classification = {**classification, "entity_candidates": candidates}

    # 6) TABLE EXTRACTION + structured rows (+ fallback: текстовые письма без таблиц)
    extracted_items = extract_rows_from_tables(tables)
    row_origin = "TABLE"
    if not extracted_items and full_text:
        from app.services.document_service import extract_items_from_text

        extracted_items = extract_items_from_text(full_text)
        row_origin = "TEXT_LETTER"
    # лист книги → страница: страницы XLSX соответствуют листам 1:1 (extract_text_and_pages),
    # порядковый номер листа = порядковый номер таблицы
    sheet_pages = {t.get("sheet"): i + 1 for i, t in enumerate(tables) if t.get("sheet")}
    for item in extracted_items:
        item["origin"] = row_origin
        if item.get("sheet") and not item.get("page_number"):
            item["page_number"] = sheet_pages.get(item["sheet"])

    # 6b) C-9: типизированные извлечённые строки версии (основа Compare View / Viewer)
    rows_saved = await _save_extracted_rows(session, doc, version, extracted_items)
    _stage("EXTRACT", _extract_t, meta={"items": len(extracted_items), "rows_saved": rows_saved})

    # 7) Чанки для RAG (ТЗ 4.27) — статус REVIEW_REQUIRED не затирается
    # (C-9: неопределённая классификация не теряет требование проверки)
    if doc.status != "REVIEW_REQUIRED":
        doc.status = "INDEXING"
    _index_t = time.perf_counter()
    mock_ai = __import__("app.ai.gateway", fromlist=["mock_provider"]).mock_provider
    for chunk in chunk_text(pages):
        embedding = await mock_ai.embed(chunk["text"][:2000])
        session.add(DocumentChunk(
            organization_id=doc.organization_id, document_version_id=version.id,
            page_number=chunk["page_number"], chunk_index=chunk["chunk_index"],
            text=chunk["text"], embedding_json=embedding,
        ))
    await session.commit()
    _stage("INDEX", _index_t)

    # 8) MATCHING для позиций + AI-задача на извлечение требований для RFQ-документов
    matched_summary = []
    if doc.entity_type == "RFQ" and doc.entity_id and extracted_items:
        doc.status = "MATCHING"
        await session.commit()
        _match_t = time.perf_counter()
        from app.services.document_extractor import extract_requirements_from_items

        created = await extract_requirements_from_items(
            session, organization_id=doc.organization_id, rfq_id=doc.entity_id,
            items=extracted_items, document_id=doc.id, document_version_id=version.id,
        )
        matched_summary = created
        _stage("MATCH", _match_t, meta={"requirements": len(created), "rfq_id": doc.entity_id})
        await events.emit_event(session, event_type="REQUIREMENT_EXTRACTED", entity_type="rfq",
                                entity_id=doc.entity_id, payload={"count": len(created)},
                                organization_id=doc.organization_id)

    # 9) Evidence: ссылка на фрагмент классификации (ТЗ 4.28)
    if pages and pages[0][1]:
        session.add(Evidence(
            organization_id=doc.organization_id, document_id=doc.id, document_version_id=version.id,
            page_number=1, quoted_text=pages[0][1][:300], entity_type=doc.entity_type, entity_id=doc.entity_id,
            source_type="DIRECT", source_reference={"classification": classification["type"],
                                                    "classification_origin": classification.get("origin", "RULES")},
        ))

    # 10) READY
    if doc.status != "REVIEW_REQUIRED":
        doc.status = "READY"
    version.extraction_status = "READY" if extracted_items or full_text.strip() else "EMPTY"
    await events.emit_event(session, event_type="DOCUMENT_PROCESSED", entity_type="document",
                            entity_id=doc.id, payload={"status": doc.status,
                                                       "pages": len(pages), "items": len(extracted_items),
                                                       "rows_saved": rows_saved,
                                                       "ocr": ocr_note},
                            organization_id=doc.organization_id)
    await session.commit()
    _stage("PIPELINE", _t0, meta={"status": doc.status})
    return {"pages": len(pages), "tables": len(tables), "items": len(extracted_items),
            "classification": classification["type"], "confidence": float(classification["confidence"]),
            "rows_saved": rows_saved, "requirements_created": len(matched_summary),
            "ocr": ocr_note}
