"""Contract Intelligence: детерминированная сверка договора с утверждённым КП
(ТЗ 10.28, 20-21 ч.2; REQ-055/056; срез C-3, критерий приёмки №3).

Принципы (задание C-3):
- Единый контур Document Intelligence: извлечение строк договора переиспользует
  helpers CONTRACT_AUDITOR (app/ai/runners.py: _contract_documents,
  _document_page_text, _contract_rows_from_text, _line_deviations) и
  document_service (extract_rows_from_tables, classify_document). Параллельной
  системы распознавания не создаётся; таблицы документов — через штатный
  read-инструмент get_document_tables (app/ai/tools.py).
- Сравнивается УТВЕРЖДЁННАЯ версия КП (QuoteVersion.status=APPROVED, наибольший
  номер), а не последняя: сопоставление с правильной базой — тест-матрица C-3 №5.
  Утверждённой версии нет → прогон честно фиксирует NO_APPROVED_VERSION,
  отклонения не выдумываются.
- Сравниваются только сопоставимые значения (тест №8): отсутствующее значение —
  NOT_DETECTED/NOT_COMPARED, не ноль и не «успешное сравнение». Термины
  (оплата/гарантия/ответственность/доп.обязательства) извлекаются детерминированными
  правилами с источником (страница документа) и уверенностью; AI-выводы не
  становятся утверждёнными данными автоматически (ТЗ 10.28).
- Отклонения фиксируются в contract_deviations (REQ-056) в статусе
  REVIEW_REQUIRED: с типом, обеими сторонами значения, источниками каждого
  значения и предполагаемым (НЕ проводочным) финансовым влиянием. Повторный
  прогон не создаёт дубликатов (fingerprint + частичный уникальный индекс),
  невоспроизводимые открытые отклонения получают SUPERSEDED (тест №10, №12).
- Договор остаётся источником истины о собственных условиях; baseline КП
  не переписывается (изменения — через версии договора/Change Request).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service, events
from app.models.documents import Document, DocumentPage, DocumentVersion
from app.models.projects import (
    Contract, ContractDeviation, ContractIntelligenceRun,
    Specification, SpecificationItem,
)
from app.models.quotes import Quote, QuoteItem, QuoteVersion

# Извлечение строк договора — переиспользование существующего Document Intelligence
# (единый контур; вызовы приватных helpers внутри одного приложения сознательны)
from app.ai.runners import (  # noqa: E501 — reuse, не дубль
    _contract_documents,
    _contract_rows_from_text,
    _document_page_text,
    _line_deviations,
    _norm_article,
    _norm_name,
)
from app.services.document_service import classify_document, extract_rows_from_tables

logger = logging.getLogger("modulcontrol.contract_intelligence")

# --- 10 параметров сверки (REQ-055; задание C-3) ---
P_QUANTITY = "QUANTITY"                    # позиции и количество
P_PRICE = "PRICE"                          # цены
P_AMOUNT = "AMOUNT"                        # сумма и валюта договора
P_DEADLINE = "DEADLINE"                    # сроки
P_PAYMENT_TERMS = "PAYMENT_TERMS"          # условия оплаты
P_WARRANTY = "WARRANTY"                    # гарантии
P_LIABILITY = "LIABILITY"                  # ответственность/штрафы
P_ADDITIONAL = "ADDITIONAL_OBLIGATION"     # дополнительные обязательства
P_ATTACHMENTS = "ATTACHMENTS"              # приложения
P_SPECIFICATIONS = "SPECIFICATIONS"        # спецификации

PARAMETERS: tuple[str, ...] = (
    P_QUANTITY, P_PRICE, P_AMOUNT, P_DEADLINE, P_PAYMENT_TERMS,
    P_WARRANTY, P_LIABILITY, P_ADDITIONAL, P_ATTACHMENTS, P_SPECIFICATIONS,
)

# Параметры, для которых детерминированная база сравнения существует:
# отклонения создаются ТОЛЬКО по ним. Остальные — извлекаются и показываются
# (NOT_COMPARED при отсутствии сопоставимой базы в утверждённом КП).
DEVIATION_PARAMETERS = {P_QUANTITY, P_PRICE, P_AMOUNT, P_DEADLINE, P_ATTACHMENTS, P_SPECIFICATIONS}

MATCH_THRESHOLD = 0.6  # семантика CONTRACT_AUDITOR: порог нечёткого сопоставления

# --- Детерминированные правила извлечения условий (ТЗ 10.28) ---
_PAYMENT_DAYS_RE = re.compile(
    r"оплата\s+(?:в\s+течение|в\s+течении|не\s+позднее)\s+(\d{1,3})\s*(?:банковских\s*)?(?:календарных\s*)?дн", re.IGNORECASE)
_PREPAYMENT_RE = re.compile(
    r"(?:предоплата|аванс(?:ирование)?)\D{0,40}?(\d{1,3})\s*%", re.IGNORECASE)
_WARRANTY_RE = re.compile(
    r"гаранти\w*\D{0,60}?(\d{1,3})\s*(?:месяц|мес\.?|м-цев)", re.IGNORECASE)
_PENALTY_RE = re.compile(
    r"(?:штраф|пен[ияю]|неустойка)\D{0,80}?(\d+(?:[.,]\d+)?)\s*%", re.IGNORECASE)
_ADDITIONAL_RE = re.compile(
    r"дополнительн\w+\s+(?:обязательств\w+|работы|услуги|расходы)", re.IGNORECASE)


def _fingerprint(contract_id: str, parameter: str, subject: str,
                 expected: object, actual: object) -> str:
    material = "|".join([contract_id, parameter, subject,
                         repr(expected), repr(actual)])
    return hashlib.sha256(material.encode()).hexdigest()[:64]


def _money(value: object) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


async def pick_approved_quote_version(session: AsyncSession, quote_id: str) -> QuoteVersion | None:
    """Утверждённая версия КП: status=APPROVED, наибольший номер версии.

    SUPERSEDED/DRAFT/SENT не считаются утверждёнными — сверка с неподтверждённой
    базой запрещена заданием C-3 («сопоставляй только сопоставимые значения»).
    """
    return (await session.execute(
        select(QuoteVersion)
        .where(QuoteVersion.quote_id == quote_id, QuoteVersion.status == "APPROVED")
        .order_by(QuoteVersion.version_number.desc())
        .limit(1)
    )).scalars().first()


async def _document_tables(session: AsyncSession, doc: Document) -> list[dict]:
    """Таблицы документа — штатный механизм Document Intelligence (app/ai/tools.get_document_tables)."""
    from app.ai.tools import get_document_tables

    try:
        tables = await get_document_tables(session, doc.id)
        return tables if isinstance(tables, list) else []
    except Exception:  # noqa: BLE001 — отсутствие таблиц не ломает текстовый путь
        return []


async def _contract_lines(session: AsyncSession, contract: Contract) -> tuple[list[dict], list[dict]]:
    """Строки позиций договора из связанных документов (таблицы → текст страниц).

    Возвращает (rows, documents_meta). Документ фильтруется по организации
    договора (tenant isolation) и классификации CONTRACT (семантика раннера).
    """
    rows: list[dict] = []
    documents_meta: list[dict] = []
    for doc in await _contract_documents(session, contract):
        if doc.organization_id != contract.organization_id:
            continue  # защита от мусорной связи: чужой документ не читается
        page_text = await _document_page_text(session, doc)
        if doc.document_type != "CONTRACT":
            if classify_document(page_text, doc.name).get("type") != "CONTRACT":
                continue  # акт/as-built/прочее — не договор (как в CONTRACT_AUDITOR)
        doc_rows: list[dict] = []
        tables = await _document_tables(session, doc)
        if tables:
            doc_rows = extract_rows_from_tables(tables)
            doc_rows = [{"article": r.get("article"),
                         "articles": [r["article"]] if r.get("article") else [],
                         "name": r.get("name") or "", "qty": r.get("quantity"),
                         "price": r.get("unit_price"), "source": "table"}
                        for r in doc_rows if r.get("name")]
        if not doc_rows:
            doc_rows = _contract_rows_from_text(page_text)
        if doc_rows:
            version_id = doc.current_version_id
            rows.extend({**r, "document_id": doc.id, "document_version_id": version_id}
                        for r in doc_rows)
            documents_meta.append({"id": doc.id, "name": doc.name,
                                   "document_version_id": version_id, "rows": len(doc_rows)})
    return rows, documents_meta


def _match_lines(quote_items: list[QuoteItem], contract_rows: list[dict],
                 equipment_articles: dict[str, set[str]]) -> tuple[
        list[tuple[QuoteItem, dict, float]], list[QuoteItem], list[dict]]:
    """Сопоставление позиций КП со строками договора.

    Семантика CONTRACT_AUDITOR: точное совпадение артикула (через каталог),
    иначе нечёткое по нормализованному наименованию (difflib ≥ 0.6).
    Возвращает (пары, позиции КП без строки, лишние строки договора).
    """
    import difflib

    rows_left = list(contract_rows)
    pairs: list[tuple[QuoteItem, dict, float]] = []
    missing: list[QuoteItem] = []
    for qi in quote_items:
        qi_articles = set(equipment_articles.get(qi.equipment_id) or set())
        qi_articles.discard(None)
        best, best_score = None, 0.0
        for row in rows_left:
            row_articles = {_norm_article(row.get("article"))} | {
                _norm_article(a) for a in row.get("articles", [])}
            row_articles.discard(None)
            if qi_articles and row_articles & qi_articles:
                best, best_score = row, 1.0
                break
            ratio = difflib.SequenceMatcher(None, _norm_name(qi.description),
                                            _norm_name(row.get("name"))).ratio()
            if ratio > best_score:
                best, best_score = row, ratio
        qi_total = float(qi.total or 0) or float(qi.quantity or 0) * float(qi.unit_price or 0)
        if best is not None and best_score >= MATCH_THRESHOLD:
            rows_left.remove(best)
            pairs.append((qi, best, qi_total))
        else:
            missing.append(qi)
    return pairs, missing, rows_left


async def extract_terms(session: AsyncSession, contract: Contract) -> list[dict]:
    """Условия договора из текста страниц: оплата/предоплата/гарантия/штрафы/доп.обязательства.

    Каждая находка несёт источник (документ, версия, страница) и уверенность
    правила. Отсутствие находок — честное отсутствие, а не UNKNOWN-ноль.
    """
    found: list[dict] = []
    for doc in await _contract_documents(session, contract):
        if doc.organization_id != contract.organization_id:
            continue
        if not doc.current_version_id:
            continue
        pages = (await session.execute(
            select(DocumentPage)
            .where(DocumentPage.document_version_id == doc.current_version_id)
            .order_by(DocumentPage.page_number))).scalars().all()
        for page in pages:
            text = page.text or ""
            if not text:
                continue
            snippet = text[:160].replace("\n", " ")
            if (m := _PAYMENT_DAYS_RE.search(text)):
                found.append({"kind": "PAYMENT_DAYS", "value": int(m.group(1)),
                              "document_id": doc.id, "document_version_id": doc.current_version_id,
                              "page": page.page_number, "confidence": 0.8, "snippet": snippet})
            if (m := _PREPAYMENT_RE.search(text)):
                found.append({"kind": "PREPAYMENT_PERCENT", "value": int(m.group(1)),
                              "document_id": doc.id, "document_version_id": doc.current_version_id,
                              "page": page.page_number, "confidence": 0.8, "snippet": snippet})
            if (m := _WARRANTY_RE.search(text)):
                found.append({"kind": "WARRANTY_MONTHS", "value": int(m.group(1)),
                              "document_id": doc.id, "document_version_id": doc.current_version_id,
                              "page": page.page_number, "confidence": 0.75, "snippet": snippet})
            if (m := _PENALTY_RE.search(text)):
                found.append({"kind": "PENALTY_PERCENT", "value": float(m.group(1).replace(",", ".")),
                              "document_id": doc.id, "document_version_id": doc.current_version_id,
                              "page": page.page_number, "confidence": 0.7, "snippet": snippet})
            if _ADDITIONAL_RE.search(text):
                found.append({"kind": "ADDITIONAL_OBLIGATION_MENTION", "value": None,
                              "document_id": doc.id, "document_version_id": doc.current_version_id,
                              "page": page.page_number, "confidence": 0.6, "snippet": snippet})
    return found


async def _quote_documents(session: AsyncSession, contract: Contract, quote_id: str) -> list[Document]:
    """Документы-приложения утверждённого КП (для параметра ATTACHMENTS)."""
    return list((await session.execute(
        select(Document).where(
            Document.organization_id == contract.organization_id,
            Document.deleted_at.is_(None),
            Document.entity_type == "QUOTE", Document.entity_id == quote_id,
        ))).scalars().all())


async def _document_sha(session: AsyncSession, doc: Document) -> str | None:
    if not doc.current_version_id:
        return None
    return (await session.execute(
        select(DocumentVersion.sha256).where(DocumentVersion.id == doc.current_version_id))).scalar_one_or_none()


async def _specification_items(session: AsyncSession, contract: Contract) -> tuple[dict | None, list[SpecificationItem]]:
    """Утверждённая спецификация проекта договора (для параметра SPECIFICATIONS)."""
    if not contract.project_id:
        return None, []
    spec = (await session.execute(
        select(Specification).where(
            Specification.project_id == contract.project_id,
            Specification.status.in_(["APPROVED", "LOCKED"]),
            Specification.deleted_at.is_(None) if hasattr(Specification, "deleted_at") else True,
        ).order_by(Specification.created_at.desc()).limit(1))).scalars().first()
    if not spec or not spec.current_version_id:
        return None, []
    from app.models.projects import SpecificationVersion

    version = (await session.execute(
        select(SpecificationVersion).where(
            SpecificationVersion.id == spec.current_version_id))).scalars().first()
    if not version:
        return {"id": spec.id, "name": spec.name, "version": None}, []
    items = list((await session.execute(
        select(SpecificationItem).where(
            SpecificationItem.specification_version_id == version.id,
            SpecificationItem.status == "ACTIVE"))).scalars().all())
    return {"id": spec.id, "name": spec.name, "version_id": version.id,
            "version_number": version.version_number}, items


def _match_spec_lines(items: list[SpecificationItem], contract_rows: list[dict]) -> tuple[
        list[tuple[SpecificationItem, dict]], list[SpecificationItem]]:
    """Сопоставление позиций спецификации со строками договора (артикул → difflib)."""
    import difflib

    rows_left = list(contract_rows)
    pairs: list[tuple[SpecificationItem, dict]] = []
    missing: list[SpecificationItem] = []
    for item in items:
        item_article = _norm_article(item.part_number)
        best, best_score = None, 0.0
        for row in rows_left:
            row_articles = {_norm_article(row.get("article"))} | {
                _norm_article(a) for a in row.get("articles", [])}
            row_articles.discard(None)
            if item_article and item_article in row_articles:
                best, best_score = row, 1.0
                break
            ratio = difflib.SequenceMatcher(None, _norm_name(item.name),
                                            _norm_name(row.get("name"))).ratio()
            if ratio > best_score:
                best, best_score = row, ratio
        if best is not None and best_score >= MATCH_THRESHOLD:
            rows_left.remove(best)
            pairs.append((item, best))
        else:
            missing.append(item)
    return pairs, missing


async def run_contract_intelligence(session: AsyncSession, *, contract: Contract,
                                    actor_id: str | None = None) -> dict:
    """Полный прогон сверки: результат + фиксация Contract Deviations (REVIEW_REQUIRED).

    Идемпотентность повторов: отклонения с тем же fingerprint не дублируются;
    открытые отклонения, не воспроизведённые прогоном, получают SUPERSEDED
    (история сохраняется — «не удалять историю договоров и отклонений»).
    """
    org_id = contract.organization_id

    # --- 0. База сравнения: утверждённая версия КП ---
    approved: QuoteVersion | None = None
    quote: Quote | None = None
    if contract.quote_id:
        quote = (await session.execute(select(Quote).where(
            Quote.id == contract.quote_id))).scalars().first()
        if quote:
            approved = await pick_approved_quote_version(session, contract.quote_id)
    if not approved:
        result = {
            "mode": "NO_APPROVED_VERSION",
            "contract_id": contract.id,
            "quote_id": contract.quote_id,
            "quote_status": quote.status if quote else None,
            "note": "Утверждённая версия КП не найдена — сравнение не выполнялось "
                    "(сверка ведётся только с утверждённым КП)",
            "parameters": [{ "parameter": p, "status": "NOT_COMPARED",
                             "detail": "Нет утверждённой версии КП"} for p in PARAMETERS],
            "deviations": [], "documents": [], "extracted_terms": [],
        }
        run = ContractIntelligenceRun(organization_id=org_id, contract_id=contract.id,
                                      quote_version_id=None, mode=result["mode"],
                                      result=result, deviations_found=0, created_by=actor_id)
        session.add(run)
        await session.flush()
        await audit_service.audit(session, entity_type="contract", entity_id=contract.id,
                                  action="CONTRACT_INTELLIGENCE_RUN",
                                  new_value={"mode": result["mode"], "run_id": run.id},
                                  organization_id=org_id)
        await session.commit()
        return {"run_id": run.id, **result}

    # --- 1. Строки договора (единый контур Document Intelligence) ---
    contract_rows, documents_meta = await _contract_lines(session, contract)
    quote_items = list((await session.execute(
        select(QuoteItem).where(QuoteItem.quote_version_id == approved.id))).scalars().all())

    # --- 2. Артикулы позиций КП через каталог ---
    equipment_articles: dict[str, set[str]] = {}
    eq_ids = {qi.equipment_id for qi in quote_items if qi.equipment_id}
    if eq_ids:
        from app.models.equipment import Equipment

        for e in (await session.execute(
                select(Equipment).where(Equipment.id.in_(eq_ids)))).scalars().all():
            article = _norm_article(getattr(e, "part_number", None))
            if article:
                equipment_articles[e.id] = {article}

    deviations_payload: list[dict] = []

    # --- 3. Параметры QUANTITY/PRICE: построчная сверка ---
    if contract_rows and quote_items:
        pairs, missing, extra = _match_lines(quote_items, contract_rows, equipment_articles)
        matched_lines = len(pairs)
        for qi, row, qi_total in pairs:
            for dev in _line_deviations(qi, row, qi_total):
                parameter = P_PRICE if dev["type"] == "PRICE_DEVIATION" else P_QUANTITY
                deviations_payload.append({
                    "parameter": parameter,
                    "type": dev["type"],
                    "expected": dev["expected"],
                    "actual": dev["actual"],
                    "difference": dev.get("difference"),
                    "severity": dev["severity"],
                    "expected_ref": {"kind": "quote_item", "id": qi.id,
                                     "detail": f"КП версия {approved.version_number}: {qi.description}"},
                    "actual_ref": {"kind": "document_row", "id": row.get("document_id"),
                                   "document_version_id": row.get("document_version_id"),
                                   "detail": (row.get("name") or "")[:200]},
                    "quote_item_id": qi.id,
                    "document_id": row.get("document_id"),
                    "document_version_id": row.get("document_version_id"),
                    "unit": qi.unit,
                    "estimated_impact": _money(dev.get("deviation_amount")),
                    "confidence": 0.9 if row.get("source") == "table" else 0.75,
                    "subject": qi.id,
                })
        for qi in missing:
            deviations_payload.append({
                "parameter": P_QUANTITY, "type": "MISSING_IN_CONTRACT",
                "expected": float(qi.quantity or 0), "actual": None, "difference": None,
                "severity": "HIGH",
                "expected_ref": {"kind": "quote_item", "id": qi.id,
                                 "detail": f"КП версия {approved.version_number}: {qi.description}"},
                "actual_ref": None,
                "quote_item_id": qi.id, "document_id": None, "document_version_id": None,
                "unit": qi.unit,
                "estimated_impact": _money(float(qi.total or 0)),
                "impact_note": "Позиция утверждённого КП не обнаружена в документе договора — "
                               "требуется проверка включения в предмет договора",
                "confidence": 0.85, "subject": qi.id,
            })
        for row in extra:
            row_total = (float(row["qty"]) * float(row["price"])
                         if row.get("qty") is not None and row.get("price") is not None else None)
            deviations_payload.append({
                "parameter": P_QUANTITY, "type": "EXTRA_IN_CONTRACT",
                "expected": None, "actual": row.get("qty"), "difference": None,
                "severity": "HIGH" if row_total else "MEDIUM",
                "expected_ref": None,
                "actual_ref": {"kind": "document_row", "id": row.get("document_id"),
                               "document_version_id": row.get("document_version_id"),
                               "detail": (row.get("name") or "")[:200]},
                "quote_item_id": None,
                "document_id": row.get("document_id"),
                "document_version_id": row.get("document_version_id"),
                "unit": None,
                "estimated_impact": _money(row_total),
                "impact_note": "Строка договора без пары в утверждённом КП — возможное "
                               "дополнительное обязательство",
                "confidence": 0.8, "subject": (row.get("name") or "")[:120],
            })
    else:
        matched_lines = 0

    # --- 4. Параметр AMOUNT: сумма и валюта ---
    amount_delta = None
    if contract.contract_value is not None and approved.total is not None:
        amount_delta = round(float(contract.contract_value) - float(approved.total), 2)
        if abs(amount_delta) > 0.01:
            deviations_payload.append({
                "parameter": P_AMOUNT, "type": "AMOUNT_DEVIATION",
                "expected": float(approved.total), "actual": float(contract.contract_value),
                "difference": amount_delta, "severity":
                    "HIGH" if abs(amount_delta) > float(approved.total or 0) * 0.05 else "MEDIUM",
                "expected_ref": {"kind": "quote_version", "id": approved.id,
                                 "detail": f"КП версия {approved.version_number} (утверждена)"},
                "actual_ref": {"kind": "contract", "id": contract.id, "detail": contract.number},
                "unit": None,
                "estimated_impact": amount_delta,
                "impact_note": "Разница суммы договора и утверждённого КП",
                "confidence": 0.95, "subject": "contract_value",
            })
    currency_mismatch = bool(
        contract.currency and quote and quote.currency
        and contract.currency != quote.currency)

    # --- 5. Параметр DEADLINE: договор vs дедлайн RFQ клиента ---
    deadline_status = "NOT_DETECTED"
    deadline_detail = "Нет сопоставимых данных о сроках (дедлайн RFQ/дата окончания договора)"
    if quote and quote.rfq_id:
        from app.models.commercial import Rfq

        rfq = (await session.execute(select(Rfq).where(Rfq.id == quote.rfq_id))).scalars().first()
        # D-C3-1 (фикс до верификации): Rfq.deadline — DATETIME, contract.end_date — DATE;
        # сравнение/арифметика date↔datetime дают TypeError и роняют сверку (422).
        # Нормализуем дедлайн к дате до сопоставления.
        rfq_deadline: dt.date | None = None
        if isinstance(rfq.deadline, dt.datetime):
            rfq_deadline = rfq.deadline.date()
        elif isinstance(rfq.deadline, dt.date):
            rfq_deadline = rfq.deadline
        if rfq and rfq_deadline and contract.end_date:
            deadline_status = "MATCHED"
            deadline_detail = (f"Дедлайн RFQ {rfq_deadline.isoformat()} / "
                               f"конец договора {contract.end_date.isoformat()}")
            if contract.end_date > rfq_deadline:
                deadline_status = "DEVIATION"
                deviations_payload.append({
                    "parameter": P_DEADLINE, "type": "DEADLINE_DEVIATION",
                    "expected": rfq_deadline.isoformat(), "actual": contract.end_date.isoformat(),
                    "difference": (contract.end_date - rfq_deadline).days,
                    "severity": "HIGH",
                    "expected_ref": {"kind": "rfq", "id": rfq.id,
                                     "detail": f"Дедлайн RFQ {rfq.number}"},
                    "actual_ref": {"kind": "contract", "id": contract.id,
                                   "detail": "end_date договора"},
                    "unit": "дн",
                    "estimated_impact": None,
                    "impact_note": "Календарный риск: окончание договора позже дедлайна клиента",
                    "confidence": 0.9, "subject": "end_date",
                })
        elif rfq and rfq.deadline and not contract.end_date:
            deadline_status = "NOT_DETECTED"
            deadline_detail = "Дедлайн RFQ известен, срок окончания договора не указан"

    # --- 6. Параметр ATTACHMENTS: приложения КП, отсутствующие у договора ---
    quote_docs = await _quote_documents(session, contract, contract.quote_id) if contract.quote_id else []
    contract_docs = await _contract_documents(session, contract)
    contract_doc_names = {re.sub(r"\s+", " ", (d.name or "").lower()).strip() for d in contract_docs}
    contract_doc_shas = set()
    for d in contract_docs:
        sha = await _document_sha(session, d)
        if sha:
            contract_doc_shas.add(sha)
    attachments_missing = 0
    for qd in quote_docs:
        if qd.document_type == "CONTRACT":
            continue  # сам договор не считается приложением
        sha = await _document_sha(session, qd)
        name_norm = re.sub(r"\s+", " ", (qd.name or "").lower()).strip()
        if (sha and sha in contract_doc_shas) or name_norm in contract_doc_names:
            continue
        attachments_missing += 1
        deviations_payload.append({
            "parameter": P_ATTACHMENTS, "type": "MISSING_IN_CONTRACT",
            "expected": qd.name, "actual": None, "difference": None,
            "severity": "MEDIUM",
            "expected_ref": {"kind": "document", "id": qd.id,
                             "detail": f"Приложение КП: {qd.name}"},
            "actual_ref": None,
            "quote_item_id": None, "document_id": qd.id, "document_version_id": qd.current_version_id,
            "unit": None, "estimated_impact": None,
            "impact_note": "Документ-приложение КП не найден среди документов договора "
                           "(совпадение по sha256 или имени)",
            "confidence": 0.6, "subject": f"attachment:{qd.id}",
        })

    # --- 7. Параметр SPECIFICATIONS: утверждённая спецификация проекта ---
    spec_meta, spec_items = await _specification_items(session, contract)
    spec_status = "NOT_COMPARED"
    spec_detail = "Утверждённая спецификация проекта недоступна"
    if spec_meta and spec_items and contract_rows:
        spec_pairs, spec_missing = _match_spec_lines(spec_items, contract_rows)
        spec_status = "MATCHED" if not spec_missing else "DEVIATION"
        spec_detail = (f"Спецификация «{spec_meta['name']}» v{spec_meta.get('version_number')}: "
                       f"{len(spec_pairs)} позиций сопоставлено, {len(spec_missing)} без пары")
        for item in spec_missing:
            deviations_payload.append({
                "parameter": P_SPECIFICATIONS, "type": "MISSING_IN_CONTRACT",
                "expected": float(item.quantity or 0), "actual": None, "difference": None,
                "severity": "MEDIUM",
                "expected_ref": {"kind": "specification_item", "id": item.id,
                                 "detail": f"{spec_meta['name']}: {item.name}"},
                "actual_ref": None,
                "quote_item_id": None, "document_id": None, "document_version_id": None,
                "unit": item.unit,
                "estimated_impact": _money(float(item.quantity or 0) * float(item.unit_price or 0))
                if item.unit_price is not None else None,
                "impact_note": "Позиция утверждённой спецификации не найдена в договоре",
                "confidence": 0.7, "subject": f"spec:{item.id}",
            })
    elif spec_meta:
        spec_status = "NOT_COMPARED"
        spec_detail = "Спецификация есть, строки договора не распознаны"

    # --- 8. Условия (PAYMENT_TERMS/WARRANTY/LIABILITY/ADDITIONAL): извлечение с источниками ---
    extracted_terms = await extract_terms(session, contract)
    terms_by_param: dict[str, list[dict]] = {
        P_PAYMENT_TERMS: [], P_WARRANTY: [], P_LIABILITY: [], P_ADDITIONAL: []}
    for t in extracted_terms:
        if t["kind"] in ("PAYMENT_DAYS", "PREPAYMENT_PERCENT"):
            terms_by_param[P_PAYMENT_TERMS].append(t)
        elif t["kind"] == "WARRANTY_MONTHS":
            terms_by_param[P_WARRANTY].append(t)
        elif t["kind"] == "PENALTY_PERCENT":
            terms_by_param[P_LIABILITY].append(t)
        elif t["kind"] == "ADDITIONAL_OBLIGATION_MENTION":
            terms_by_param[P_ADDITIONAL].append(t)

    # --- 9. Сводный отчёт по 10 параметрам ---
    param_deviations: dict[str, list[dict]] = {}
    for d in deviations_payload:
        param_deviations.setdefault(d["parameter"], []).append(d)

    parameters_report: list[dict] = []
    for p in PARAMETERS:
        if p in param_deviations:
            parameters_report.append({
                "parameter": p, "status": "DEVIATION",
                "detail": f"Отклонений: {len(param_deviations[p])}",
                "deviations": param_deviations[p],
            })
        elif p == P_QUANTITY:
            parameters_report.append({
                "parameter": p,
                "status": "MATCHED" if matched_lines else ("NOT_DETECTED" if not contract_rows else "MATCHED"),
                "detail": f"Сопоставлено строк: {matched_lines} из {len(quote_items)}",
            })
        elif p == P_PRICE:
            parameters_report.append({
                "parameter": p,
                "status": "MATCHED" if matched_lines else "NOT_DETECTED",
                "detail": f"Цены проверены по сопоставленным строкам: {matched_lines}",
            })
        elif p == P_AMOUNT:
            parameters_report.append({
                "parameter": p, "status": "MATCHED",
                "detail": f"Сумма договора {contract.contract_value} vs КП {approved.total}"
                + (f"; валюта договора {contract.currency} / КП {quote.currency}" if currency_mismatch else ""),
            })
        elif p == P_DEADLINE:
            parameters_report.append({"parameter": p, "status": deadline_status, "detail": deadline_detail})
        elif p == P_ATTACHMENTS:
            parameters_report.append({
                "parameter": p,
                "status": "MATCHED" if not attachments_missing else "DEVIATION",
                "detail": f"Приложений КП без пары в договоре: {attachments_missing}",
            })
        elif p == P_SPECIFICATIONS:
            parameters_report.append({"parameter": p, "status": spec_status, "detail": spec_detail})
        else:  # термины: извлечённые значения показываются, сравнение — только при сопоставимой базе
            found = terms_by_param.get(p, [])
            parameters_report.append({
                "parameter": p,
                "status": "NOT_COMPARED",
                "detail": ("Условия в КП не структурированы — сравнение не выполнялось; "
                           "извлечённые из договора значения ниже требуют проверки человеком"
                           if found else "Условие в документе договора не обнаружено"),
                "extracted": found,
            })

    mode = "LINE_BY_LINE" if contract_rows else ("TOTAL_ONLY" if quote_items else "NO_DOCUMENTS")
    result = {
        "mode": mode,
        "contract_id": contract.id,
        "contract_number": contract.number,
        "quote_id": contract.quote_id,
        "quote_version": {"id": approved.id, "version_number": approved.version_number,
                          "status": approved.status, "total": float(approved.total or 0)},
        "checked_positions": len(quote_items),
        "matched_lines": matched_lines,
        "currency_mismatch": currency_mismatch,
        "parameters": parameters_report,
        "deviations": deviations_payload,
        "documents": documents_meta,
        "extracted_terms": extracted_terms,
        "specification": spec_meta,
    }

    # --- 10. Персистентность отклонений: дедуп + SUPERSEDED ---
    open_existing = list((await session.execute(
        select(ContractDeviation).where(
            ContractDeviation.contract_id == contract.id,
            ContractDeviation.status == "REVIEW_REQUIRED"))).scalars().all())
    resolved_fps = set((await session.execute(
        select(ContractDeviation.fingerprint).where(
            ContractDeviation.contract_id == contract.id,
            ContractDeviation.status == "RESOLVED"))).scalars().all())
    open_by_fp = {d.fingerprint: d for d in open_existing if d.fingerprint}

    run = ContractIntelligenceRun(organization_id=org_id, contract_id=contract.id,
                                  quote_version_id=approved.id, mode=mode,
                                  result={}, deviations_found=0, created_by=actor_id)
    session.add(run)
    await session.flush()

    fresh_fps: set[str] = set()
    created_count = 0
    skipped_dup = 0
    skipped_resolved = 0
    for d in deviations_payload:
        fp = _fingerprint(contract.id, d["parameter"], d.get("subject") or "",
                          d.get("expected"), d.get("actual"))
        fresh_fps.add(fp)
        if fp in open_by_fp:
            skipped_dup += 1  # тест №12: повторный прогон не плодит дубликаты
            continue
        if fp in resolved_fps:
            skipped_resolved += 1  # решение уже принято человеком — не переспрашиваем
            continue
        session.add(ContractDeviation(
            organization_id=org_id,
            contract_id=contract.id,
            run_id=run.id,
            quote_version_id=approved.id,
            quote_item_id=d.get("quote_item_id"),
            document_id=d.get("document_id"),
            document_version_id=d.get("document_version_id"),
            parameter=d["parameter"],
            deviation_type=d["type"],
            expected_value={"value": d.get("expected"), "difference": d.get("difference"),
                            "severity": d.get("severity")} if d.get("expected") is not None else None,
            actual_value={"value": d.get("actual")} if d.get("actual") is not None else None,
            expected_ref=d.get("expected_ref"),
            actual_ref=d.get("actual_ref"),
            unit=d.get("unit"),
            currency=contract.currency,
            estimated_impact=d.get("estimated_impact"),
            impact_currency=contract.currency if d.get("estimated_impact") is not None else None,
            impact_note=d.get("impact_note"),
            confidence=d.get("confidence"),
            status="REVIEW_REQUIRED",
            fingerprint=fp,
        ))
        created_count += 1

    superseded = 0
    for dev in open_existing:
        if dev.fingerprint not in fresh_fps:
            dev.status = "SUPERSEDED"  # тест №10: документ изменился — старое отклонение не «актуально молча»
            dev.resolution_note = (dev.resolution_note or "")
            superseded += 1

    run.deviations_found = created_count
    run.result = {**result,
                  "created_deviations": created_count,
                  "skipped_duplicates": skipped_dup,
                  "skipped_resolved": skipped_resolved,
                  "superseded": superseded}

    await events.emit_event(session, event_type="CONTRACT_INTELLIGENCE_COMPARED",
                            entity_type="contract", entity_id=contract.id,
                            payload={"run_id": run.id, "mode": mode,
                                     "deviations_created": created_count,
                                     "quote_version": approved.version_number},
                            organization_id=org_id)
    await audit_service.audit(session, entity_type="contract", entity_id=contract.id,
                              action="CONTRACT_INTELLIGENCE_RUN",
                              old_value={"quote_version": approved.version_number},
                              new_value={"mode": mode, "run_id": run.id,
                                         "created": created_count, "superseded": superseded},
                              organization_id=org_id)
    await session.commit()
    return {"run_id": run.id, **result}


def estimate_impact_summary(deviations: list[ContractDeviation]) -> dict:
    """Сводка предполагаемого влияния открытых отклонений (НЕ финансовая проводка)."""
    total = 0.0
    has_unknown = False
    for d in deviations:
        if d.estimated_impact is None:
            has_unknown = True
            continue
        total += float(d.estimated_impact)
    return {"estimated_total": round(total, 2),
            "has_unknown_impact": has_unknown}
