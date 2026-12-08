"""W15 Block C: недостающие детерминированные AI-раннеры (ТЗ §11.4, R-11-004).

Каждый агент — ФУНКЦИЯ НАД БД (факты проекта/КП/требований), НЕ свободный
LLM-текст: без ключей LLM результат честный и воспроизводимый (тот же контракт,
что у app/ai/analysts.py). Регистрация: AgentSpec в app/ai/agents.py +
side-effect импорт в app/ai/__init__.py. Покрытие 19 типов ТЗ §11.4 —
app/ai/task_coverage.py.

  PROJECT_SUMMARIZER   — PROJECT_SUMMARY: сводка проекта из Project Truth.
  REQUIREMENT_ANALYST  — REQUIREMENT_ANALYSIS: полнота требований RFQ.
  QUOTE_ASSISTANT      — QUOTE_ASSISTANCE: пробелы КП перед отправкой (draft-only).
  LOSS_ANALYST         — LOSS_ANALYSIS: разбор проигранной сделки по фактам.
  WIN_ANALYST          — WIN_ANALYSIS: разбор выигранной сделки по фактам.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.agents import runner, save_finding
from app.ai.runners import _requirement_gap_params  # noqa: PLC2701 — общий честный хелпер пробелов


# ------------------------------------------------------------------ PROJECT_SUMMARY (ТЗ 11.4)

@runner("PROJECT_SUMMARIZER")
async def project_summarizer(session: AsyncSession, *, task, context: dict) -> dict:
    """Сводка состояния проекта: согласовано/заказано/поставлено/установлено/принято,
    открытые проблемы, финансы — всё из Project Truth (детерминированно)."""
    from app.services.truth_service import build_project_truth

    project_id = task.entity_id
    truth = await build_project_truth(session, project_id)
    t = truth.totals
    installation_gap = sum(l.installation_gap for l in truth.lines)
    facts = {
        "agreed": t["agreed"], "ordered": t["ordered"], "delivered": t["delivered"],
        "installed": t["installed"], "approved": t["approved"],
        "shortage": t["shortage"], "installation_gap": installation_gap,
        "open_issues": truth.open_issues,
        "documents_missing": list(truth.documents_missing or []),
        "financial": truth.financial,
    }
    parts = [f"Согласовано {t['agreed']:g}, заказано {t['ordered']:g}, поставлено {t['delivered']:g}, "
             f"установлено {t['installed']:g}, принято {t['approved']:g}."]
    if t["shortage"]:
        parts.append(f"Недопоставка: {t['shortage']:g}.")
    if installation_gap:
        parts.append(f"Не установлено из поставленного: {installation_gap:g}.")
    if truth.open_issues:
        parts.append(f"Открытых проблем: {truth.open_issues}.")
    if truth.financial.get("revenue") is not None:
        parts.append(f"Финансы: выручка {truth.financial['revenue']:,.0f}, "
                     f"затраты {truth.financial['cost']:,.0f}.")
    if truth.documents_missing:
        parts.append(f"Отсутствуют документы: {', '.join(truth.documents_missing[:5])}.")
    summary = " ".join(parts)
    if t["shortage"] or installation_gap or truth.open_issues:
        await save_finding(
            session, organization_id=task.organization_id, agent_code="PROJECT_SUMMARIZER",
            finding_type="QUANTITY_DEVIATION" if (t["shortage"] or installation_gap) else "PROJECT_ISSUE",
            entity_type="project", entity_id=project_id,
            title=f"Сводка проекта: отклонения ({int(bool(t['shortage'])) + int(bool(installation_gap)) + int(bool(truth.open_issues))})",
            description=summary, severity="MEDIUM", confidence=0.9,
            evidence_level="DERIVED", ai_task_id=task.id, project_id=project_id,
            payload={"facts": facts})
    return {"summary": summary, "totals": t, "financial": truth.financial,
            "open_issues": truth.open_issues, "documents_missing": facts["documents_missing"],
            "project_id": project_id}


# ------------------------------------------------------------------ REQUIREMENT_ANALYSIS (ТЗ 11.4)

@runner("REQUIREMENT_ANALYST")
async def requirement_analyst(session: AsyncSession, *, task, context: dict) -> dict:
    """Анализ полноты требований RFQ: по каждой позиции — отсутствующие обязательные
    параметры; completeness_percent = доля позиций без пробелов (детерминированно)."""
    from app.models.commercial import Requirement, Rfq

    rfq = (await session.execute(select(Rfq).where(
        Rfq.id == task.entity_id))).scalar_one_or_none()
    if not rfq:
        return {"requirements_total": 0, "requirements_with_gaps": 0,
                "completeness_percent": None, "gaps": [], "note": "RFQ не найден"}
    reqs = (await session.execute(select(Requirement).where(
        Requirement.rfq_id == rfq.id))).scalars().all()
    gaps = []
    for req in reqs:
        missing = await _requirement_gap_params(session, req)
        if missing:
            gaps.append({"requirement_id": req.id, "name": req.name, "missing_parameters": missing})
    total = len(reqs)
    clean = total - len(gaps)
    return {"rfq_id": rfq.id, "requirements_total": total,
            "requirements_with_gaps": len(gaps), "gaps": gaps,
            "completeness_percent": round(clean / total * 100, 1) if total else None}


# ------------------------------------------------------------------ QUOTE_ASSISTANCE (ТЗ 11.4)

@runner("QUOTE_ASSISTANT")
async def quote_assistant(session: AsyncSession, *, task, context: dict) -> dict:
    """Подготовка КП к отправке (draft-only, ничего не меняет): позиции без поставщика,
    с нулевой ценой, расхождения total = quantity × unit_price → вопросы менеджеру."""
    from app.models.quotes import Quote, QuoteItem, QuoteVersion

    quote = (await session.execute(select(Quote).where(
        Quote.id == task.entity_id))).scalar_one_or_none()
    if not quote:
        return {"items_total": 0, "questions": [], "note": "КП не найдено"}
    version = (await session.execute(select(QuoteVersion).where(
        QuoteVersion.quote_id == quote.id).order_by(QuoteVersion.version_number.desc())
        .limit(1))).scalars().first()
    items = (await session.execute(select(QuoteItem).where(
        QuoteItem.quote_version_id == version.id))).scalars().all() if version else []
    questions: list[dict] = []
    no_supplier = [i for i in items if not i.supplier_id]
    if no_supplier:
        questions.append({"topic": "SUPPLIER",
                          "text": f"{len(no_supplier)} позиций без поставщика — подтвердите источник закупки",
                          "items": [i.description for i in no_supplier[:5]]})
    zero_price = [i for i in items if float(i.unit_price or 0) == 0]
    if zero_price:
        questions.append({"topic": "PRICE",
                          "text": f"{len(zero_price)} позиций с нулевой ценой продажи",
                          "items": [i.description for i in zero_price[:5]]})
    mismatched = [i for i in items
                  if abs(float(i.total or 0) - float(i.quantity or 0) * float(i.unit_price or 0)) > 0.01]
    if mismatched:
        questions.append({"topic": "TOTAL_MISMATCH",
                          "text": "сумма строки не равна quantity × unit_price",
                          "items": [i.description for i in mismatched[:5]]})
    if not items:
        questions.append({"topic": "EMPTY", "text": "КП без позиций — заполните перед отправкой", "items": []})
    return {"quote_id": quote.id, "number": quote.number, "status": quote.status,
            "items_total": len(items), "items_without_supplier": len(no_supplier),
            "items_zero_price": len(zero_price), "questions": questions,
            "ready_for_review": not questions}


# ------------------------------------------------------------------ LOSS / WIN ANALYSIS (ТЗ 11.4)

def _quote_factors(quote, items_count: int) -> dict:
    return {"status": quote.status, "margin": float(quote.margin or 0),
            "margin_percent": float(quote.margin_percent or 0),
            "total": float(quote.total or 0), "items_total": items_count}


async def _quote_items_count(session: AsyncSession, quote_id: str) -> int:
    from app.models.quotes import QuoteVersion

    version = (await session.execute(select(QuoteVersion.id).where(
        QuoteVersion.quote_id == quote_id).order_by(QuoteVersion.version_number.desc())
        .limit(1))).scalars().first()
    if not version:
        return 0
    from app.models.quotes import QuoteItem
    from sqlalchemy import func
    return int((await session.execute(select(func.count()).select_from(QuoteItem).where(
        QuoteItem.quote_version_id == version))).scalar() or 0)


async def _deal_analysis(session: AsyncSession, *, task, expected_status: str) -> dict:
    from app.models.quotes import Quote

    quote = (await session.execute(select(Quote).where(
        Quote.id == task.entity_id))).scalar_one_or_none()
    if not quote:
        return {"outcome": "NOT_DETERMINED", "reasons": [], "note": "КП не найдено"}
    if quote.status != expected_status:
        return {"outcome": "NOT_DETERMINED", "quote_id": quote.id, "quote_status": quote.status,
                "reasons": [f"Статус КП «{quote.status}» — исход сделки не {expected_status}"],
                "factors": _quote_factors(quote, await _quote_items_count(session, quote.id))}
    items_count = await _quote_items_count(session, quote.id)
    factors = _quote_factors(quote, items_count)
    reasons: list[str] = []
    if expected_status == "LOST":
        if factors["margin_percent"] < 0:
            reasons.append(f"отрицательная маржа ({factors['margin_percent']:.1f}%)")
        if items_count == 0:
            reasons.append("КП без позиций")
        if not reasons:
            reasons.append("сделка проиграна; определяющих факторов в фактах не зафиксировано — "
                           "требуется разбор с клиентом (не выдумываем причину)")
    else:
        if factors["margin_percent"] > 0:
            reasons.append(f"положительная маржа ({factors['margin_percent']:.1f}%)")
        if items_count > 0:
            reasons.append(f"позиций в КП: {items_count}")
        if not reasons:
            reasons.append("сделка выиграна; определяющих факторов в фактах не зафиксировано")
    return {"outcome": expected_status, "quote_id": quote.id, "quote_status": quote.status,
            "factors": factors, "reasons": reasons}


@runner("LOSS_ANALYST")
async def loss_analyst(session: AsyncSession, *, task, context: dict) -> dict:
    """Разбор проигранной сделки: только факты КП (статус/маржа/состав);
    статус не LOST → честный NOT_DETERMINED."""
    return await _deal_analysis(session, task=task, expected_status="LOST")


@runner("WIN_ANALYST")
async def win_analyst(session: AsyncSession, *, task, context: dict) -> dict:
    """Разбор выигранной сделки: только факты КП (статус/маржа/состав)."""
    return await _deal_analysis(session, task=task, expected_status="WON")
