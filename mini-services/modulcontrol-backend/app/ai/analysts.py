"""Детерминированные Analyst-агенты (W14 Block D; ТЗ 7.8 №8/9/12/13/14/17/26, 7.36).

Каждый агент — ФУНКЦИЯ НАД БД → findings с evidence + confidence (правила над
структурированными данными), НЕ свободный LLM-текст. Регистрация в реестре —
app/ai/agents.py (AgentSpec + AGENT_RUNNERS через @runner). Вывод агента —
ai_task.output + AiFinding (REVIEW_REQUIRED при низкой уверенности) — AI не
меняет бизнес-данные (ТЗ 4.60, 7.2).

Evidence Architecture (ТЗ 7.48): evidence_rows с source_type (DIRECT/DERIVED),
source_reference (маршрут API к сущности) и quoted_text (факт-фрагмент).
"""
from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.agents import runner, save_finding
from app.core.db import utcnow


def _r2(x) -> float:
    return round(float(x or 0), 2)


async def _org_min_margin(session: AsyncSession, organization_id: str) -> float:
    from app.models.tenancy import Organization

    row = (await session.execute(select(Organization.settings).where(
        Organization.id == organization_id))).scalar_one_or_none()
    return float(dict(row or {}).get("min_margin_percent") or 0)


# ------------------------------------------------------------------ Quote Analyst (ТЗ 7.18)

@runner("QUOTE_ANALYST")
async def quote_analyst(session: AsyncSession, *, task, context: dict) -> dict:
    """Проверка КП: количества/цены/поставщики/затраты/маржа/скидки + аномалии (ТЗ 7.18)."""
    from app.models.quotes import Quote, QuoteItem, QuoteVersion

    quote = (await session.execute(select(Quote).where(
        Quote.id == task.entity_id, Quote.organization_id == task.organization_id))).scalar_one_or_none()
    if not quote:
        return {"anomalies": [], "summary": "КП не найдено"}
    version = (await session.execute(select(QuoteVersion).where(
        QuoteVersion.quote_id == quote.id).order_by(QuoteVersion.version_number.desc()).limit(1))).scalars().first()
    items = (await session.execute(select(QuoteItem).where(
        QuoteItem.quote_version_id == version.id))).scalars().all() if version else []

    floor = await _org_min_margin(session, task.organization_id)
    anomalies: list[dict] = []

    margin_pct = float(quote.margin_percent or 0)
    if margin_pct < floor:
        anomalies.append({"type": "LOW_MARGIN", "severity": "HIGH" if margin_pct < 0 else "MEDIUM",
                          "evidence": f"/quotes/{quote.id}", "fact": f"маржа {margin_pct:.1f}% ниже минимума {floor:.1f}%"})
    no_supplier = [i for i in items if not i.supplier_id]
    if no_supplier:
        anomalies.append({"type": "MISSING_SUPPLIER", "severity": "MEDIUM",
                          "evidence": f"/quotes/{quote.id} items={len(no_supplier)}",
                          "fact": f"{len(no_supplier)} позиций без поставщика"})
    zero_price = [i for i in items if float(i.unit_price or 0) == 0]
    if zero_price:
        anomalies.append({"type": "ZERO_PRICE", "severity": "HIGH",
                          "evidence": f"/quotes/{quote.id}",
                          "fact": f"{len(zero_price)} позиций с нулевой ценой продажи"})
    mismatched = [i for i in items
                  if abs(float(i.total or 0) - float(i.quantity or 0) * float(i.unit_price or 0)) > 0.01]
    if mismatched:
        anomalies.append({"type": "PRICE_INCONSISTENCY", "severity": "MEDIUM",
                          "evidence": f"/quotes/{quote.id}",
                          "fact": f"{len(mismatched)} позиций: total ≠ quantity × unit_price"})
    subtotal = float(version.subtotal or 0) if version else 0
    discount = float(version.discount or 0) if version else 0
    if subtotal > 0 and discount / subtotal > 0.2:
        anomalies.append({"type": "HIGH_DISCOUNT", "severity": "MEDIUM",
                          "evidence": f"/quotes/{quote.id}",
                          "fact": f"скидка {discount / subtotal * 100:.1f}% > 20% субтотала"})

    if anomalies:
        worst = max(anomalies, key=lambda a: {"HIGH": 3, "CRITICAL": 4, "MEDIUM": 2, "LOW": 1}.get(a["severity"], 1))
        await save_finding(
            session, organization_id=task.organization_id, agent_code="QUOTE_ANALYST",
            finding_type="QUOTE_ANOMALY", entity_type="quote", entity_id=quote.id,
            title=f"Аномалии КП {quote.number}: {len(anomalies)}",
            description="; ".join(f"{a['type']}: {a['fact']}" for a in anomalies[:5]),
            severity=worst["severity"], confidence=0.9, evidence_level="DERIVED",
            ai_task_id=task.id, project_id=None, payload={"anomalies": anomalies},
            evidence_rows=[{"source_type": "DIRECT", "source_reference": f"/quotes/{quote.id}",
                            "quoted_text": a["fact"]} for a in anomalies[:5]],
        )
    summary = (f"Позиций: {len(items)}; маржа {margin_pct:.1f}% (минимум {floor:.1f}%); "
               f"аномалий: {len(anomalies)}.") if items else "КП без позиций."
    return {"anomalies": anomalies, "summary": summary, "quote_id": quote.id,
            "margin_percent": margin_pct}


# ------------------------------------------------------------------ Margin Analyst (ТЗ 7.19)

@runner("MARGIN_ANALYST")
async def margin_analyst(session: AsyncSession, *, task, context: dict) -> dict:
    """Анализ Revenue/Cost/Margin%/рисков маржи; цену НЕ устанавливает (ТЗ 7.19)."""
    from app.services.finance_canon import compute_project_financials

    canon = await compute_project_financials(session, task.entity_id)
    if canon is None:
        return {"margin": 0, "margin_percent": None, "factors": [], "summary": "Проект не найден"}
    rev, cost, mg = canon.revenue, canon.cost, canon.margins
    floor = await _org_min_margin(session, task.organization_id)
    margin, margin_pct = mg["current"]["amount"], mg["current"]["percent"]
    factors = [
        {"factor": "признанная выручка (акты APPROVED)", "value": _r2(rev["recognized"]),
         "source": "finance_canon"},
        {"factor": "факт-затраты", "value": _r2(cost["actual_total"]), "source": "finance_canon"},
        {"factor": "незакрытые обязательства заказов", "value": _r2(cost["committed_open"]),
         "source": "finance_canon"},
        {"factor": "минимальная маржа организации", "value": floor, "source": "org.settings"},
    ]
    signals = []
    if margin_pct is not None and margin_pct < floor:
        signals.append(f"текущая маржа {margin_pct:.1f}% ниже минимума {floor:.1f}%")
    if mg["actual"]["amount"] < 0:
        signals.append("факт-маржа отрицательная (по принятым актам)")
    if signals:
        await save_finding(
            session, organization_id=task.organization_id, agent_code="MARGIN_ANALYST",
            finding_type="MARGIN_RISK", entity_type="project", entity_id=task.entity_id,
            title="Риск маржи проекта", description="; ".join(signals),
            severity="HIGH" if margin_pct is not None and margin_pct < 0 else "MEDIUM",
            confidence=0.9, evidence_level="DERIVED", ai_task_id=task.id, project_id=task.entity_id,
            payload={"margin": _r2(margin), "margin_percent": margin_pct},
            evidence_rows=[{"source_type": "DERIVED", "source_reference": f"/projects/{task.entity_id}/finance",
                            "quoted_text": s} for s in signals],
        )
    return {"margin": _r2(margin), "margin_percent": margin_pct,
            "actual_margin": _r2(mg["actual"]["amount"]),
            "forecast_margin": _r2(mg["forecast"]["amount"]),
            "factors": factors, "signals": signals,
            "summary": (f"Маржа {_r2(margin):,.0f} ({margin_pct:.1f}%) при минимуме {floor:.1f}%; "
                        f"сигналов: {len(signals)}.") if margin_pct is not None else "Маржа не рассчитана"}


# ------------------------------------------------------------------ Change Analyst (ТЗ 7.22)

@runner("CHANGE_ANALYST")
async def change_analyst(session: AsyncSession, *, task, context: dict) -> dict:
    """Что/почему/кто + финансовый и сроковый impact; утверждение — Workflow Engine (ТЗ 7.22)."""
    from app.models.projects import ChangeRequest
    from app.services.change_impact_service import analyze_change_request

    cr = (await session.execute(select(ChangeRequest).where(
        ChangeRequest.id == task.entity_id,
        ChangeRequest.organization_id == task.organization_id))).scalar_one_or_none()
    if not cr:
        return {"impact": {}, "summary": "Изменение не найдено"}
    impact = await analyze_change_request(
        session, change_request=cr, organization_id=task.organization_id,
        user_id=task.requested_by, auto_issues=False)
    financial = impact.get("financial_impact") or cr.financial_impact
    schedule = impact.get("schedule_impact_days") or cr.schedule_impact_days
    summary = (f"Изменение {cr.number} ({cr.type}, статус {cr.status}): "
               f"фин. влияние {financial if financial is not None else 'не рассчитано'}, "
               f"сроковое влияние {schedule if schedule is not None else 'не рассчитано'} дн. "
               "Утверждение — через Workflow Engine, не через AI.")
    await save_finding(
        session, organization_id=task.organization_id, agent_code="CHANGE_ANALYST",
        finding_type="CHANGE_IMPACT", entity_type="change_request", entity_id=cr.id,
        title=f"Impact-анализ изменения {cr.number}",
        description=summary, severity="MEDIUM", confidence=0.85, evidence_level="DERIVED",
        ai_task_id=task.id, project_id=cr.project_id, payload={"impact": impact},
        evidence_rows=[{"source_type": "DERIVED", "source_reference": f"/change-requests/{cr.id}",
                        "quoted_text": summary[:200]}],
    )
    return {"impact": impact, "summary": summary, "change_request_id": cr.id}


# ------------------------------------------------------------------ Procurement Analyst (ТЗ 7.23)

@runner("PROCUREMENT_ANALYST")
async def procurement_analyst(session: AsyncSession, *, task, context: dict) -> dict:
    """missing/duplicate/late purchase, price anomaly, supplier risk (ТЗ 7.23)."""
    from app.models.procurement import PurchaseOrder, PurchaseOrderItem

    project_id = task.entity_id
    q = select(PurchaseOrder).where(PurchaseOrder.organization_id == task.organization_id,
                                    PurchaseOrder.status.notin_(["DRAFT", "CANCELLED", "CLOSED"]))
    if project_id:
        q = q.where(PurchaseOrder.project_id == project_id)
    orders = (await session.execute(q)).scalars().all()
    today = utcnow().date()
    anomalies: list[dict] = []
    for po in orders:
        if po.expected_delivery_date and po.expected_delivery_date < today:
            anomalies.append({"type": "LATE_ORDER", "severity": "HIGH",
                              "evidence": f"/purchase-orders/{po.id}",
                              "fact": f"заказ {po.number}: ожидание {po.expected_delivery_date.isoformat()} прошло, статус {po.status}"})
        items = (await session.execute(select(PurchaseOrderItem).where(
            PurchaseOrderItem.purchase_order_id == po.id))).scalars().all()
        for it in items:
            if it.equipment_id:
                from app.models.equipment import Equipment

                eq_price = (await session.execute(select(Equipment.default_price).where(
                    Equipment.id == it.equipment_id))).scalar_one_or_none()
                if eq_price and float(it.unit_price or 0) > 2 * float(eq_price):
                    anomalies.append({"type": "PRICE_ANOMALY", "severity": "MEDIUM",
                                      "evidence": f"/purchase-orders/{po.id}",
                                      "fact": f"заказ {po.number}: цена {float(it.unit_price):,.0f} > 2× каталога {float(eq_price):,.0f}"})
    if anomalies:
        await save_finding(
            session, organization_id=task.organization_id, agent_code="PROCUREMENT_ANALYST",
            finding_type="PROCUREMENT_ANOMALY", entity_type="project", entity_id=project_id or "",
            title=f"Аномалии закупок: {len(anomalies)}",
            description="; ".join(f"{a['type']}: {a['fact']}" for a in anomalies[:5]),
            severity="HIGH", confidence=0.9, evidence_level="DIRECT",
            ai_task_id=task.id, project_id=project_id, payload={"anomalies": anomalies},
            evidence_rows=[{"source_type": "DIRECT", "source_reference": a["evidence"],
                            "quoted_text": a["fact"]} for a in anomalies[:5]],
        )
    return {"anomalies": anomalies, "orders_total": len(orders),
            "summary": f"Заказов в работе: {len(orders)}; аномалий: {len(anomalies)}."}


# ------------------------------------------------------------------ Supplier Analyst (ТЗ 7.24)

@runner("SUPPLIER_ANALYST")
async def supplier_analyst(session: AsyncSession, *, task, context: dict) -> dict:
    """Supplier Intelligence: цены/сроки/качество/надёжность поверх статистики (ТЗ 7.24).

    Детерминированная статистика хранится отдельно от AI-интерпретации:
    сигналы строятся из фактов PO/Delivery, вывод — finding, не автоматика.
    """
    from app.models.commercial import Supplier
    from app.models.procurement import PurchaseOrder
    from app.models.supply import Delivery

    supplier = (await session.execute(select(Supplier).where(
        Supplier.id == task.entity_id, Supplier.organization_id == task.organization_id))).scalar_one_or_none()
    if not supplier:
        return {"profile": {}, "signals": [], "summary": "Поставщик не найден"}
    orders = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.supplier_id == supplier.id,
        PurchaseOrder.organization_id == task.organization_id))).scalars().all()
    today = utcnow().date()
    open_orders = [o for o in orders if o.status not in ("DRAFT", "CANCELLED", "CLOSED")]
    late = [o for o in open_orders
            if o.expected_delivery_date and o.expected_delivery_date < today]
    deliveries = (await session.execute(select(Delivery).where(
        Delivery.supplier_id == supplier.id,
        Delivery.organization_id == task.organization_id))).scalars().all()
    on_time = [d for d in deliveries
               if d.purchase_order_id and next((o for o in orders if o.id == d.purchase_order_id), None)
               and (next(o for o in orders if o.id == d.purchase_order_id).expected_delivery_date is None
                    or (d.created_at.date() if d.created_at else today)
                    <= next(o for o in orders if o.id == d.purchase_order_id).expected_delivery_date)]
    late_share = (len(late) / len(open_orders)) if open_orders else 0.0
    avg_value = (sum(float(o.total or 0) for o in orders) / len(orders)) if orders else 0.0
    profile = {
        "orders_total": len(orders), "open_orders": len(open_orders),
        "late_orders": len(late), "late_share": round(late_share, 3),
        "deliveries_total": len(deliveries), "on_time_deliveries": len(on_time),
        "avg_order_value": _r2(avg_value), "rating": float(supplier.rating) if supplier.rating is not None else None,
        "source": "purchase_orders/deliveries (детерминированная статистика)",
    }
    signals: list[dict] = []
    if late_share >= 0.3:
        signals.append({"signal": "HIGH_LATE_SHARE", "severity": "HIGH",
                        "evidence": f"/suppliers/{supplier.id}",
                        "fact": f"доля просроченных заказов {late_share * 100:.0f}% ≥ 30%"})
    if supplier.rating is not None and float(supplier.rating) < 3.0:
        signals.append({"signal": "LOW_RATING", "severity": "MEDIUM",
                        "evidence": f"/suppliers/{supplier.id}",
                        "fact": f"рейтинг поставщика {supplier.rating} < 3.0"})
    if signals:
        await save_finding(
            session, organization_id=task.organization_id, agent_code="SUPPLIER_ANALYST",
            finding_type="SUPPLIER_RISK", entity_type="supplier", entity_id=supplier.id,
            title=f"Риски поставщика {supplier.name}",
            description="; ".join(s["fact"] for s in signals),
            severity=max(s["severity"] for s in signals), confidence=0.85,
            evidence_level="DIRECT", ai_task_id=task.id, payload={"profile": profile},
            evidence_rows=[{"source_type": "DIRECT", "source_reference": s["evidence"],
                            "quoted_text": s["fact"]} for s in signals],
        )
    return {"profile": profile, "signals": signals,
            "summary": f"Заказов: {len(orders)} (открыто {len(open_orders)}, просрочено {len(late)}). "
                       f"Сигналов риска: {len(signals)}."}


# ------------------------------------------------------------------ Execution Analyst (ТЗ 7.27)

@runner("EXECUTION_ANALYST")
async def execution_analyst(session: AsyncSession, *, task, context: dict) -> dict:
    """Planned vs installed (работы/акты/задачи) поверх спецификации и монтажа (ТЗ 7.27)."""
    from app.models.execution import InstalledEquipment
    from app.models.projects import Specification, SpecificationItem

    project_id = task.entity_id
    spec = (await session.execute(select(Specification).where(
        Specification.project_id == project_id,
        Specification.organization_id == task.organization_id))).scalars().first()
    installed = (await session.execute(select(InstalledEquipment).where(
        InstalledEquipment.project_id == project_id))).scalars().all()
    installed_by_item: dict[str, float] = {}
    for inst in installed:
        if inst.specification_item_id:
            installed_by_item[inst.specification_item_id] = (
                installed_by_item.get(inst.specification_item_id, 0.0) + float(inst.quantity or 0))
    gaps: list[dict] = []
    if spec and spec.current_version_id:
        items = (await session.execute(select(SpecificationItem).where(
            SpecificationItem.specification_version_id == spec.current_version_id,
            SpecificationItem.status == "ACTIVE"))).scalars().all()
        for it in items:
            planned = float(it.quantity or 0)
            done = installed_by_item.get(it.id, 0.0)
            if done == 0:
                gaps.append({"type": "NOT_INSTALLED", "specification_item_id": it.id,
                             "name": it.name, "planned": planned, "installed": 0.0,
                             "evidence": f"/projects/{project_id}/truth"})
            elif done < planned:
                gaps.append({"type": "PARTIAL_INSTALLATION", "specification_item_id": it.id,
                             "name": it.name, "planned": planned, "installed": done,
                             "evidence": f"/projects/{project_id}/truth"})
    unmatched = [i for i in installed if not i.specification_item_id]
    if unmatched:
        gaps.append({"type": "UNPLANNED_INSTALLATION", "count": len(unmatched),
                     "evidence": f"/projects/{project_id}/execution",
                     "fact": f"{len(unmatched)} установленных позиций без привязки к спецификации"})
    if gaps:
        await save_finding(
            session, organization_id=task.organization_id, agent_code="EXECUTION_ANALYST",
            finding_type="EXECUTION_GAP", entity_type="project", entity_id=project_id,
            title=f"Расхождения план/монтаж: {len(gaps)}",
            description="; ".join(g.get("type") for g in gaps[:5]),
            severity="MEDIUM", confidence=0.9, evidence_level="DIRECT",
            ai_task_id=task.id, project_id=project_id, payload={"gaps": gaps},
            evidence_rows=[{"source_type": "DIRECT", "source_reference": g.get("evidence", ""),
                            "quoted_text": f"{g.get('name') or g.get('type')}: план {g.get('planned')} / монтаж {g.get('installed', g.get('count'))}"}
                           for g in gaps[:5] if g.get("planned") is not None or g.get("fact")],
        )
    return {"gaps": gaps, "installed_total": len(installed),
            "summary": f"Установленных позиций: {len(installed)}; расхождений с планом: {len(gaps)}."}


# ------------------------------------------------------------------ Reporting Agent (ТЗ 7.36)

@runner("REPORTING_AGENT")
async def reporting_agent(session: AsyncSession, *, task, context: dict) -> dict:
    """Отчёт из structured data + evidence — каждая секция с источником (ТЗ 7.36).

    Никакого свободного AI-текста: секции собираются из Project Truth,
    финансового канона и открытых проблем; forecast-секция всегда помечена
    FORECAST (ТЗ 7.34).
    """
    from app.models.finance import Issue
    from app.services.finance_canon import compute_project_financials
    from app.services.truth_service import build_project_truth, compute_project_health

    project_id = task.entity_id
    truth = await build_project_truth(session, project_id)
    canon = await compute_project_financials(session, project_id)
    open_issues = (await session.execute(select(Issue).where(
        Issue.project_id == project_id, Issue.organization_id == task.organization_id,
        Issue.status.notin_(["CLOSED", "REJECTED", "RESOLVED"])).limit(50))).scalars().all()
    health = await compute_project_health(session, project_id)
    fin = canon.margins if canon else {}

    report = {
        "truth": {"totals": truth.totals, "health": health.get("overall", {}),
                  "source": f"build_project_truth(/projects/{project_id}/truth)"},
        "financials": {
            "recognized_revenue": _r2(canon.revenue["recognized"]) if canon else 0,
            "actual_cost": _r2(canon.cost["actual_total"]) if canon else 0,
            "margin_current": _r2(fin.get("current", {}).get("amount", 0)),
            "margin_percent": fin.get("current", {}).get("percent") if canon else None,
            "source": "finance_canon (признанная выручка — акты APPROVED)"},
        "issues": {"count": len(open_issues),
                   "top": [{"number": i.number, "title": i.title, "severity": i.severity}
                           for i in open_issues[:5]],
                   "source": f"/projects/{project_id}/issues"},
        "forecast": {"completion_percent": round(truth.totals["approved"] / truth.totals["agreed"] * 100, 1)
                     if truth.totals["agreed"] else None,
                     "kind": "FORECAST", "is_forecast": True,
                     "disclaimer": "Оценка готовности по приёмке; прогноз, не факт.",
                     "source": f"Project Truth totals (/projects/{project_id})"},
        "meta": {"generated_by": "REPORTING_AGENT (deterministic)", "as_of": str(utcnow().date())},
    }
    evidence_rows = [
        {"source_type": "DERIVED", "source_reference": f"/projects/{project_id}/truth",
         "quoted_text": f"health={json.dumps(health.get('overall', {}), ensure_ascii=False)[:120]}; agreed={truth.totals['agreed']}; approved={truth.totals['approved']}"},
        {"source_type": "DERIVED", "source_reference": f"/projects/{project_id}/finance",
         "quoted_text": f"margin_current={report['financials']['margin_current']}"},
        {"source_type": "DIRECT", "source_reference": f"/projects/{project_id}/issues",
         "quoted_text": f"open_issues={len(open_issues)}"},
    ]
    await save_finding(
        session, organization_id=task.organization_id, agent_code="REPORTING_AGENT",
        finding_type="PROJECT_REPORT", entity_type="project", entity_id=project_id,
        title=f"Структурированный отчёт по проекту (от {utcnow().date()})",
        description=f"Секции: truth/financials/issues/forecast; открытых проблем: {len(open_issues)}.",
        severity="INFO", confidence=0.95, evidence_level="DERIVED",
        ai_task_id=task.id, project_id=project_id, payload={"report": report},
        evidence_rows=evidence_rows,
    )
    summary = (f"Отчёт по проекту: health={json.dumps(health.get('overall', {}), ensure_ascii=False)[:60]}, маржа "
               f"{report['financials']['margin_percent'] if canon else '—'}%, "
               f"открытых проблем {len(open_issues)}; forecast помечен FORECAST.")
    return {"report": report, "summary": summary, "project_id": project_id}
