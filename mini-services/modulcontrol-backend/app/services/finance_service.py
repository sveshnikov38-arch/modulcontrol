"""Финансовая семантика (P1-4): разделение PLANNED/COMMITTED/ACTUAL/PROJECTED/BASELINE/CURRENT/VARIANCE.

Авторитетные источники (единственные — никакого второго источника истины):
  PLANNED    → Project.planned_revenue/planned_cost/planned_margin (сделка)
  BASELINE   → Budget (status=ACTIVE) — утверждённый бюджет проекта
  COMMITTED  → Cost(status=COMMITTED, source_type=PURCHASE_ORDER) — размещённый заказ
  ACTUAL     → Cost(status=ACTUAL, source_type=DELIVERY) — принятая поставка
               Revenue(source_type=ACT) — акт (фактическая выручка)
  PROJECTED  → Change Impact (/changes/{id}/analyze) — ПРОГНОЗ; никогда не
               записывается в Cost/Revenue и не меняет ACTUAL (P0-7)
  CURRENT    → канон PROJECT_CURRENT_MARGIN (finance_canon): признанная выручка −
               (факт-затраты + незакрытая часть заказов НЕТТО по поставкам).
               Ручные ACTUAL вне заказов не теряются и не «покрывают» COMMITTED
               (история потери 82 000 ₽: docs/FINANCIAL_TRUTH_AUDIT.md §5).
  FORECAST   → канон PROJECT_FORECAST_MARGIN: базис плановой выручки − (факт +
               незакрытые обязательства + оценка незаказанного остатка).
  VARIANCE   → отклонения: actual−committed (исполнение), current−planned (к плану)

Цепочка: PO → COMMITTED; Receipt/accepted delivery → ACTUAL; Act → REVENUE;
COST → MARGIN → HEALTH → CLOSURE. All upsert-хелперы идемпотентны
(dedup по source_type+source_id+status) — повторная обработка не плодит записей.
projects.actual_* не используются как источник истины (deprecated cache).

КАНОН: единственный слой расчёта показателей — app/services/finance_canon.py
(compute_project_financials); локальные пере-агрегации формул запрещены.
"""
from __future__ import annotations

import logging
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import utcnow
from app.models.finance import Budget, Cost, Revenue
from app.models.projects import Project
from app.models.procurement import PurchaseOrder

logger = logging.getLogger("modulcontrol.finance")

FINANCIAL_SEMANTICS: dict[str, dict] = {
    "PLANNED": {"source": "Project.planned_revenue/cost/margin",
                "note": "план сделки; не меняется исполнением"},
    "BASELINE": {"source": "Budget (ACTIVE)",
                 "note": "утверждённый бюджет; SUPERSEDED не учитывается"},
    "COMMITTED": {"source": "Cost COMMITTED (source_type=PURCHASE_ORDER)",
                  "note": "размещённые заказы поставщикам; CANCELLED — снимается"},
    "ACTUAL": {"source": "Cost ACTUAL (DELIVERY + ручные) + Revenue (source_type=ACT, акт APPROVED)",
               "note": "подтверждённые затраты и признанная выручка; авансы (CONTRACT) — не выручка"},
    "PROJECTED": {"source": "Change Impact (analyze)",
                  "note": "прогноз изменений; в ACTUAL не записывается"},
    "CURRENT": {"source": "finance_canon (PROJECT_CURRENT_MARGIN)",
                "note": "признанная выручка − (факт + незакрытая часть заказов нетто по поставкам); "
                        "ручные ACTUAL не теряются (82 000 ₽) и не покрывают COMMITTED"},
    "FORECAST": {"source": "finance_canon (PROJECT_FORECAST_MARGIN)",
                 "note": "базис плановой выручки − (факт + обязательства + незаказанный остаток); FORECAST ≠ FACT"},
    "VARIANCE": {"source": "formula",
                 "note": "actual−committed (исполнение); current−planned (к плану)"},
}

# Статусы заказа, при которых обязательство существует (SYNC_PO_COMMITTED_STATUSES)
PO_COMMITTED_STATUSES = ("SENT", "CONFIRMED", "PARTIALLY_RECEIVED", "RECEIVED", "CLOSED")


async def sync_po_committed_cost(session: AsyncSession, po: PurchaseOrder) -> Cost | None:
    """PO → COMMITTED COST синхронен статусу и сумме заказа (канон, сценарий «отменённые операции»).

    - статус без обязательства (DRAFT/REVIEW/APPROVAL/CANCELLED) или без проекта →
      производная Cost-запись снимается (как sync_act_revenue для не-APPROVED акта);
    - иначе — идемпотентный upsert (одна запись на заказ, amount обновляется).
    Вызывается из place-order, transition и after_write хука generic-ресурса:
    PATCH суммы/статуса заказа больше не оставляет COST рассинхронным.
    """
    if not po.project_id or po.status not in PO_COMMITTED_STATUSES:
        return await _withdraw_po_committed_cost(session, po)
    return await upsert_po_committed_cost(session, po)


async def _withdraw_po_committed_cost(session: AsyncSession, po: PurchaseOrder) -> Cost | None:
    """Снятие производной COMMITTED-записи (отмена/черновик заказа/нет проекта)."""
    existing = (await session.execute(
        select(Cost).where(Cost.source_type == "PURCHASE_ORDER", Cost.source_id == po.id,
                           Cost.status == "COMMITTED"))).scalars().first()
    if existing:
        await session.delete(existing)
        await session.flush()
        logger.info("finance_committed_cost_withdrawn",
                    extra={"props": {"po": po.number, "status": po.status}})
    return None


async def ensure_po_total_consistent(session: AsyncSession, po: PurchaseOrder) -> None:
    """Валидация канона «PO.total = Σ позиций» (расхождение 753 340 vs 763 340).

    Проверяется только при наличии позиций: заказ без позиций (ручной) несёт
    total как обязательство по документу. Нарушение → ValidationFailed (422)
    с обеими суммами — расхождение не выбирается молча (аудит D-10).
    """
    from app.models.procurement import PurchaseOrderItem
    from app.core.errors import ValidationFailed

    items = (await session.execute(select(PurchaseOrderItem).where(
        PurchaseOrderItem.purchase_order_id == po.id))).scalars().all()
    if not items:
        return
    items_total = sum(float(i.unit_price or 0) * float(i.quantity or 0) for i in items)
    total = float(po.total or 0)
    if abs(total - items_total) > 0.01:
        raise ValidationFailed(
            f"Сумма заказа {po.number or ''} ({total:,.2f}) не равна сумме позиций "
            f"({items_total:,.2f}); разница {total - items_total:,.2f}. Исправьте позиции "
            f"или сумму заказа — расхождение заголовка и позиций недопустимо (канон PO.total).")


async def upsert_po_committed_cost(session: AsyncSession, po: PurchaseOrder) -> Cost | None:
    """PO → COMMITTED COST (идемпотентно: один Cost на заказ, amount обновляется)."""
    if not po.project_id:
        return None
    existing = (await session.execute(
        select(Cost).where(Cost.source_type == "PURCHASE_ORDER", Cost.source_id == po.id,
                           Cost.status == "COMMITTED"))).scalars().first()
    amount = float(po.total or 0)
    if existing:
        if float(existing.amount or 0) != amount:
            existing.amount = amount
            logger.info("finance_committed_cost_updated",
                        extra={"props": {"po": po.number, "amount": amount}})
        # Канон D-10: производная запись следует за заказом и при перепривязке
        # проекта (иначе старый проект держит устаревшее обязательство).
        if po.project_id and existing.project_id != po.project_id:
            existing.project_id = po.project_id
            logger.info("finance_committed_cost_reattributed",
                        extra={"props": {"po": po.number, "project": po.project_id}})
        return existing
    cost = Cost(organization_id=po.organization_id, project_id=po.project_id,
                category="EQUIPMENT", amount=amount, currency=po.currency or "RUB",
                source_type="PURCHASE_ORDER", source_id=po.id,
                date=po.order_date or date.today(), status="COMMITTED",
                description=f"Заказ поставщику {po.number}")
    session.add(cost)
    await session.flush()
    logger.info("finance_committed_cost_created",
                extra={"props": {"po": po.number, "amount": amount}})
    return cost


async def upsert_delivery_actual_costs(session: AsyncSession, delivery) -> int:
    """Accepted delivery → ACTUAL COST (идемпотентно, per item; пересчёт накопительным итогом).

    Цена позиции: факт unit_price накладной (P0-6) → плановая цена позиции заказа;
    если цена неизвестна — запись не создаётся (значение не выдумывается, UNKNOWN).
    Повторная приёмка (PARTIALLY_ACCEPTED → ACCEPTED) обновляет amount, не дублируя записи.
    """
    from app.models.procurement import PurchaseOrderItem
    from app.models.supply import DeliveryItem

    items = (await session.execute(
        select(DeliveryItem).where(DeliveryItem.delivery_id == delivery.id))).scalars().all()
    updated = 0
    for item in items:
        qty = float(item.accepted_quantity or 0)
        if qty <= 0:
            continue
        price: float | None = None
        if item.unit_price is not None:
            price = float(item.unit_price)
        elif item.purchase_order_item_id:
            po_item = (await session.execute(select(PurchaseOrderItem).where(
                PurchaseOrderItem.id == item.purchase_order_item_id))).scalars().first()
            if po_item is not None and po_item.unit_price is not None:
                price = float(po_item.unit_price)
        if price is None:
            continue  # цена неизвестна — ACTUAL не выдумываем
        amount = round(qty * price, 2)
        existing = (await session.execute(
            select(Cost).where(Cost.source_type == "DELIVERY", Cost.source_id == item.id,
                               Cost.status == "ACTUAL"))).scalars().first()
        if existing:
            if float(existing.amount or 0) != amount:
                existing.amount = amount
                updated += 1
            continue
        session.add(Cost(organization_id=delivery.organization_id,
                         project_id=delivery.project_id, category="EQUIPMENT",
                         amount=amount, currency=getattr(delivery, "currency", None) or "RUB",
                         source_type="DELIVERY", source_id=item.id,
                         date=delivery.delivery_date or date.today(), status="ACTUAL",
                         description=f"Принятая поставка {delivery.number}"))
        updated += 1
    if updated:
        await session.flush()
        logger.info("finance_actual_costs_synced",
                    extra={"props": {"delivery": delivery.number, "entries": updated}})
    return updated


async def upsert_act_revenue(session: AsyncSession, act) -> Revenue | None:
    """Act → REVENUE (фактическая выручка; идемпотентно по source_type=ACT, source_id).

    P1.5: выручка создаётся ТОЛЬКО для APPROVED-акта (подтверждённый факт),
    статус производной записи — ACTUAL. Вызов — через sync_act_revenue
    (после создания/изменения акта, before_delete при удалении).
    """
    if not act.project_id or act.amount is None:
        return None
    if getattr(act, "status", None) != "APPROVED":
        return None
    existing = (await session.execute(
        select(Revenue).where(Revenue.source_type == "ACT", Revenue.source_id == act.id))).scalars().first()
    amount = float(act.amount or 0)
    if existing:
        if float(existing.amount or 0) != amount:
            existing.amount = amount
        return existing
    revenue = Revenue(organization_id=act.organization_id, project_id=act.project_id,
                      amount=amount, currency=getattr(act, "currency", None) or "RUB",
                      source_type="ACT", source_id=act.id,
                      date=getattr(act, "act_date", None) or date.today(), status="ACTUAL",
                      description=f"Акт {getattr(act, 'number', '') or ''}".strip())
    session.add(revenue)
    await session.flush()
    return revenue


async def sync_act_revenue(session: AsyncSession, act) -> None:
    """P1.5: производная Revenue-запись акта синхронна с его авторитетным источником.

    APPROVED + amount + project → Revenue(status=ACTUAL, source_type=ACT) существует
    и равен amount (идемпотентно, amount обновляется). Любое иное состояние акта
    (DRAFT/SUBMITTED/REJECTED, нет суммы) → производная запись снимается: выручка,
    не подтверждённая актом, не является фактом (никакого второго источника истины).
    """
    if act.status == "APPROVED" and act.project_id and act.amount is not None:
        await upsert_act_revenue(session, act)
        return
    existing = (await session.execute(
        select(Revenue).where(Revenue.source_type == "ACT", Revenue.source_id == act.id))).scalars().first()
    if existing:
        await session.delete(existing)
        await session.flush()
        logger.info("finance_act_revenue_withdrawn", extra={"props": {"act": getattr(act, "number", "")}})


async def derived_project_actuals(session: AsyncSession, project_id: str) -> dict:
    """Сырые суммы проекта: committed / actual_cost / recorded_revenue.

    ВНИМАНИЕ (канон): revenue здесь — ВСЯ записанная ACTUAL-выручка
    (включая авансы по договору). Для показателей используйте канон
    app.services.finance_canon.compute_project_financials: признанная выручка
    (акты APPROVED) отделена от авансов, затраты считаются нетто-схемой.
    Хелпер оставлен для legacy-фактов правил/аналитики, не для маржи.
    """
    committed = (await session.execute(
        select(func.coalesce(func.sum(Cost.amount), 0)).where(
            Cost.project_id == project_id, Cost.status == "COMMITTED"))).scalar() or 0
    actual = (await session.execute(
        select(func.coalesce(func.sum(Cost.amount), 0)).where(
            Cost.project_id == project_id, Cost.status == "ACTUAL"))).scalar() or 0
    revenue = (await session.execute(
        select(func.coalesce(func.sum(Revenue.amount), 0)).where(
            Revenue.project_id == project_id, Revenue.status == "ACTUAL"))).scalar() or 0
    return {"committed": float(committed), "actual_cost": float(actual), "revenue": float(revenue)}


async def build_financial_summary(session: AsyncSession, project_id: str, organization_id: str) -> dict:
    """PLANNED / BASELINE / COMMITTED / ACTUAL / CURRENT / FORECAST / VARIANCE — из канона.

    Единственная точка расчёта — finance_canon.compute_project_financials:
    признанная выручка отделена от авансов, незакрытая часть заказов считается
    нетто по поставкам, ручные ACTUAL не теряются (аудит 82 000 ₽).
    PROJECTED (MASTER SPEC S2, ТЗ 6.1 нового промпта): проекция последнего
    Change Impact прогона поверх CURRENT (current + delta последнего анализа
    изменения) — отдельное измерение, никогда не смешивается с ACTUAL (P1-4).
    """
    project = (await session.execute(select(Project).where(
        Project.id == project_id, Project.organization_id == organization_id))).scalars().first()
    if not project:
        return {}
    from app.services.finance_canon import FINANCIAL_KINDS, compute_project_financials

    canon = await compute_project_financials(session, project_id, project=project)
    if canon is None:
        return {}
    rev, cost, mg = canon.revenue, canon.cost, canon.margins
    planned = {
        "revenue": canon.planned["revenue"],
        "cost": canon.planned["cost"],
        "margin": canon.planned["margin"],
        "percent": canon.planned["percent"],
        "kind": "PROJECT_PLANNED_MARGIN",
    }
    baseline = (dict(canon.baseline) if canon.baseline else None)
    summary = {
        "semantics": FINANCIAL_SEMANTICS,
        "kinds": FINANCIAL_KINDS,
        "planned": planned,
        "baseline": baseline,
        "committed": cost["committed_total"],
        "actual": {"cost": cost["actual_total"], "revenue": rev["recognized"],
                   "margin": mg["actual"]["amount"], "percent": mg["actual"]["percent"],
                   "complete": mg["actual"]["complete"],
                   "revenue_recorded": rev["recorded_total"],
                   "kind": "PROJECT_ACTUAL_MARGIN"},
        "current": {"cost": cost["current_cost"], "margin": mg["current"]["amount"],
                    "revenue": rev["recognized"], "percent": mg["current"]["percent"],
                    "committed_open": cost["committed_open"],
                    "kind": "PROJECT_CURRENT_MARGIN"},
        "revenue_breakdown": rev,
        "cost_breakdown": cost,
        "forecast": mg["forecast"],
        "variance": {
            "actual_vs_committed": cost["actual_total"] - cost["committed_total"],  # исполнение обязательств
            "current_vs_planned_cost": cost["current_cost"] - planned["cost"],  # к плану
            "margin_current_vs_planned": mg["current"]["amount"] - planned["margin"],
        },
        "warnings": canon.warnings,
    }
    # MASTER SPEC S2: PROJECTED — проекция последнего Change Impact прогона.
    # Источник — фактический расчёт системы (ChangeImpactRun), не догадка;
    # projected никогда не смешивается с ACTUAL (P1-4), всегда со ссылкой на прогон.
    from app.models.projects import ChangeImpactRun

    latest_run = (await session.execute(
        select(ChangeImpactRun)
        .where(ChangeImpactRun.project_id == project_id,
               ChangeImpactRun.organization_id == organization_id,
               ChangeImpactRun.status == "COMPLETED")
        .order_by(ChangeImpactRun.created_at.desc()).limit(1))).scalars().first()
    if latest_run is not None:
        run_totals = latest_run.totals or {}
        delta_cost = run_totals.get("delta_cost")
        known = delta_cost is not None
        summary["projected"] = {
            "available": bool(known),
            "basis": "latest_change_impact_run",
            "run_id": latest_run.id,
            "change_request_id": latest_run.change_request_id,
            "run_created_at": latest_run.created_at,
            "delta_cost": delta_cost,
            "delta_margin": run_totals.get("delta_margin") if known else None,
            "margin_pp": run_totals.get("margin_pp"),
            "schedule_days": run_totals.get("schedule_days"),
            # revenue_delta канонически UNKNOWN в impact — не выдумываем число
            "revenue_delta": run_totals.get("revenue_delta"),
            "projected_cost": round(cost["current_cost"] + delta_cost, 2) if known else None,
            "projected_margin": (round(mg["current"]["amount"] + run_totals["delta_margin"], 2)
                                 if known and run_totals.get("delta_margin") is not None else None),
            "items_unresolved": run_totals.get("items_unresolved"),
            "semantics": "PROJECTED = CURRENT + последствия последнего анализа изменения; "
                         "не смешивается с ACTUAL (P1-4); прогноз по выручке —"
                         " честный UNKNOWN пока изменения не утверждены",
        }
    else:
        summary["projected"] = {
            "available": False, "basis": "latest_change_impact_run",
            "semantics": "Прогонов анализа изменений нет — проекция недоступна "
                         "без фактов (P1-4: без догадок). Запустите анализ CR.",
        }
    return summary
