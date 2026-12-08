"""Аналитика: executive dashboard, коммерческая, закупочная, Intelligence (ТЗ 46-49 ч.2, 48-49 ч.1, Part 6 §6.40-6.41)."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.commercial import Client, Lead, Rfq, Supplier
from app.models.execution import AsBuiltDocument, Task, WorkPackage
from app.models.finance import Issue, Risk
from app.models.projects import Contract, Project
from app.models.procurement import PurchaseOrder, PurchaseOrderItem, SupplierQuote
from app.models.quotes import Quote, QuoteVersion
from app.models.supply import Delivery, DeliveryItem, Shortage
# Единая семантика открытого дефицита (как в search_service/attention_center)
from app.services.demand_service import SHORTAGE_OPEN_STATUSES

# Открытый статус Issue: не терминальный (ср. ISSUE_STATUSES, ТЗ 13 ч.1)
OPEN_ISSUE_EXCLUDED = ("CLOSED", "REJECTED", "RESOLVED")
# Типы Issue, связанные с поставками (ISSUE_TYPES, ТЗ 13 ч.1) — методика claims_count
SUPPLY_ISSUE_TYPES = ("SHORTAGE", "WRONG_ITEM", "UNAUTHORIZED_SUBSTITUTION",
                      "QUANTITY_DEVIATION", "MISSING_ITEM", "PRICE_DEVIATION",
                      # P0-6: новые типы аудита поставок учитываются в claims поставщика
                      "OVERDELIVERY", "LATE_DELIVERY")


def _rfq_active_filter():
    """Rfq.deleted_at может добавляться параллельной задачей — фильтр применяется, когда колонка есть."""
    col = getattr(Rfq, "deleted_at", None)
    return col.is_(None) if col is not None else None


async def analytics_overview(session: AsyncSession, organization_id: str) -> dict:
    """Руководитель: продажи, проекты, закупки, финансы (ТЗ 65 ч.2)."""
    projects = (await session.execute(select(Project).where(
        Project.organization_id == organization_id, Project.deleted_at.is_(None)))).scalars().all()
    active = [p for p in projects if p.status == "ACTIVE"]
    overdue = [p for p in active if p.planned_end_date and p.planned_end_date < date.today()]
    issues_open = (await session.execute(select(func.count(Issue.id)).where(
        Issue.organization_id == organization_id,
        Issue.status.notin_(["CLOSED", "REJECTED", "RESOLVED"])))).scalar() or 0
    risks_open = (await session.execute(select(func.count(Risk.id)).where(
        Risk.organization_id == organization_id, Risk.status != "CLOSED"))).scalar() or 0
    # P1.5 + ФИНАНСОВЫЙ КАНОН: финансы дашборда — только из единого канона
    # (finance_canon): признанная выручка (акты APPROVED), затраты = факт +
    # незакрытая часть заказов (нетто по поставкам). Deprecated projects.actual_*
    # не читаются; при отсутствии фактов честно показываем PLANNED с меткой.
    project_ids = [p.id for p in projects]
    revenue = 0.0
    cost = 0.0
    kind = "PLANNED"
    if project_ids:
        from app.services.finance_canon import (compute_projects_financials,
                                                has_financial_facts)

        canons = await compute_projects_financials(session, projects)
        facts_present = any(has_financial_facts(c) for c in canons.values())
        if facts_present:
            # Σ по проектам канонической ТЕКУЩЕЙ оценки (PROJECT_CURRENT_MARGIN)
            revenue = sum(c.revenue["recognized"] for c in canons.values())
            cost = sum(c.cost["current_cost"] for c in canons.values())
            kind = "ACTUAL_BASED"
        else:
            revenue = sum(float(p.planned_revenue or 0) for p in projects)
            cost = sum(float(p.planned_cost or 0) for p in projects)
    return {
        "projects": {"total": len(projects), "active": len(active), "overdue": len(overdue),
                     "critical": sum(1 for p in projects if p.health_status == "CRITICAL")},
        "issues_open": int(issues_open), "risks_open": int(risks_open),
        "finance": {"revenue": revenue, "cost": cost, "margin": revenue - cost,
                    "margin_percent": ((revenue - cost) / revenue * 100) if revenue else None,
                    "kind": kind,
                    "source": ("канон: Σ по проектам (признанная выручка − факт − незакрытые "
                               "обязательства заказов, нетто по поставкам)" if kind == "ACTUAL_BASED"
                               else "Project.planned_* (фактов ещё нет)" if kind == "PLANNED"
                               else "канон" )},
    }


async def commercial_analytics(session: AsyncSession, organization_id: str) -> dict:
    """Win rate, конверсия, цикл сделки, причины проигрышей (ТЗ 47 ч.2, 6.40).

    Soft-deleted записи исключены — единообразно со списками (crud list) и
    биллингом (billing._count); иначе метрики противоречат составу разделов
    (демо-триаж T-03).
    """
    leads = (await session.execute(select(Lead).where(
        Lead.organization_id == organization_id, Lead.deleted_at.is_(None)))).scalars().all()
    won = [l for l in leads if l.status == "WON"]
    lost = [l for l in leads if l.status == "LOST"]
    quotes = (await session.execute(select(Quote).where(
        Quote.organization_id == organization_id, Quote.deleted_at.is_(None)))).scalars().all()
    won_quotes = [q for q in quotes if q.status == "WON"]
    margins = [float(q.margin_percent or 0) for q in won_quotes if q.margin_percent is not None]
    loss_reasons: dict[str, int] = {}
    for q in quotes:
        if q.status == "LOST" and q.loss_reason:
            loss_reasons[q.loss_reason] = loss_reasons.get(q.loss_reason, 0) + 1
    return {
        "leads_total": len(leads), "leads_won": len(won), "leads_lost": len(lost),
        "win_rate_percent": round(100 * len(won) / len(leads), 1) if leads else None,
        "quotes_total": len(quotes), "quotes_won": len(won_quotes),
        "avg_margin_percent": round(sum(margins) / len(margins), 1) if margins else None,
        "avg_won_value": (sum(float(q.total or 0) for q in won_quotes) / len(won_quotes)) if won_quotes else None,
        "loss_reasons": loss_reasons,
        "note": "Выборка: текущая база организации. Причины проигрышей — из полей loss_reason",
    }


async def execution_analytics(session: AsyncSession, organization_id: str) -> dict:
    """Исполнение: прогресс, проблемы, готовность к сдаче (ТЗ 65 ч.2 раздел «Исполнение»;
    roadmap C-14 кр.3 — 4-й раздел дашборда руководителя).

    Методика (зафиксирована, детерминированно из существующих данных):
    - прогресс: распределение WorkPackage по статусам машины (ТЗ 10.40) и средний
      progress_percent активных (не COMPLETED/ACCEPTED) пакетов работ;
    - проблемы: открытые Issues по severity (не CLOSED/REJECTED/RESOLVED — та же
      выборка, что у analytics_overview/attention_center) и открытые дефициты
      (SHORTAGE_OPEN_STATUSES — единая семантика системы);
    - готовность к сдаче: активные проекты с planned_end_date ≤ 30 дней;
      исполнительная документация по статусам (RECEIVED|CHECKED|CONFLICT|APPROVED);
      конфликтные as-built требуют разбора до сдачи;
    - просроченные задачи: Task.due_date < now, не DONE/CANCELLED (та же выборка,
      что у attention_center).
    """
    today = date.today()

    wp_status_rows = (await session.execute(
        select(WorkPackage.status, func.count(WorkPackage.id)).where(
            WorkPackage.organization_id == organization_id)
        .group_by(WorkPackage.status))).all()
    wp_by_status = {s: int(n) for s, n in wp_status_rows}
    active_wp_statuses = ("PLANNED", "READY", "IN_PROGRESS", "BLOCKED")
    avg_progress = None
    if any(wp_by_status.get(s) for s in active_wp_statuses):
        avg_progress = (await session.execute(
            select(func.avg(WorkPackage.progress_percent)).where(
                WorkPackage.organization_id == organization_id,
                WorkPackage.status.in_(active_wp_statuses)))).scalar()
        avg_progress = round(float(avg_progress), 1) if avg_progress is not None else None

    issue_rows = (await session.execute(
        select(Issue.severity, func.count(Issue.id)).where(
            Issue.organization_id == organization_id,
            Issue.status.notin_(OPEN_ISSUE_EXCLUDED))
        .group_by(Issue.severity))).all()
    issues_by_severity = {s: int(n) for s, n in issue_rows}

    open_shortages = (await session.execute(select(func.count(Shortage.id)).where(
        Shortage.organization_id == organization_id,
        Shortage.status.in_(SHORTAGE_OPEN_STATUSES)))).scalar() or 0

    overdue_tasks = (await session.execute(select(func.count(Task.id)).where(
        Task.organization_id == organization_id, Task.status.notin_(["DONE", "CANCELLED"]),
        Task.due_date.is_not(None), Task.due_date < func.now()))).scalar() or 0

    handover_window = (await session.execute(select(func.count(Project.id)).where(
        Project.organization_id == organization_id, Project.deleted_at.is_(None),
        Project.status == "ACTIVE", Project.planned_end_date.is_not(None),
        Project.planned_end_date <= today + timedelta(days=30)))).scalar() or 0

    ab_rows = (await session.execute(
        select(AsBuiltDocument.status, func.count(AsBuiltDocument.id)).where(
            AsBuiltDocument.organization_id == organization_id)
        .group_by(AsBuiltDocument.status))).all()
    as_built_by_status = {s: int(n) for s, n in ab_rows}

    return {
        "work_packages": {"by_status": wp_by_status,
                          "blocked": wp_by_status.get("BLOCKED", 0),
                          "avg_active_progress_percent": avg_progress},
        "issues_by_severity": issues_by_severity,
        "open_shortages": int(open_shortages),
        "overdue_tasks": int(overdue_tasks),
        "handover_window_projects": int(handover_window),
        "as_built": {"by_status": as_built_by_status,
                     "conflicts": as_built_by_status.get("CONFLICT", 0)},
        "note": "Выборка: текущая база организации; открытые Issues/дефициты — та же "
                "семантика, что у attention_center (SHORTAGE_OPEN_STATUSES); "
                "фактические показатели, без прогнозов",
    }


async def procurement_analytics(session: AsyncSession, organization_id: str) -> dict:
    """Закупки: объём, отклонения, недопоставки (ТЗ 48 ч.2, 6.23)."""
    pos = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.organization_id == organization_id))).scalars().all()
    supplier_quotes = (await session.execute(select(func.count(SupplierQuote.id)).where(
        SupplierQuote.organization_id == organization_id))).scalar() or 0
    shortages = (await session.execute(select(func.count(Shortage.id)).where(
        Shortage.organization_id == organization_id, Shortage.status == "OPEN"))).scalar() or 0
    return {
        "orders_total": len(pos),
        # Документная метрика поставщика: Σ заголовков PO (headers), НЕ канонические
        # финансовые обязательства (по утверждённому D-10 обязательство = Σ позиций).
        # Держится отдельно от финансового канона, смешивание недопустимо.
        "orders_total_amount": sum(float(p.total or 0) for p in pos),
        "orders_total_amount_basis": "DOCUMENT_TOTAL",
        "orders_total_amount_note": "сумма заголовков заказов (документная метрика "
                                    "поставщика); канонические обязательства считаются "
                                    "по позициям заказов (D-10) и здесь не смешиваются",
        "orders_delayed": sum(1 for p in pos if p.expected_delivery_date and p.status not in ("RECEIVED", "CLOSED")
                              and p.expected_delivery_date < date.today()),
        "supplier_quotes_total": int(supplier_quotes),
        "open_shortages": int(shortages),
    }


def _pct(numerator: int, denominator: int) -> float | None:
    """Доля в процентах; None, если нет данных."""
    return round(100.0 * numerator / denominator, 1) if denominator else None


async def supply_analytics(session: AsyncSession, organization_id: str) -> dict:
    """Wave-3 D1: сводка поставок организации (ТЗ 48 ч.2).

    on_time_rate — та же методика, что supplier_intelligence: % поставок с
    известными датами (delivery_date и expected_delivery_date заказа), где
    поставка не позже обещанной. deliveries_total/by_status — честные счётчики.
    """
    deliveries = (await session.execute(select(Delivery).where(
        Delivery.organization_id == organization_id))).scalars().all()
    po_ids = {d.purchase_order_id for d in deliveries if d.purchase_order_id}
    pos = {p.id: p for p in (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.organization_id == organization_id,
        PurchaseOrder.id.in_(po_ids)))).scalars().all()} if po_ids else {}
    by_status: dict[str, int] = {}
    for d in deliveries:
        by_status[d.status] = by_status.get(d.status, 0) + 1
    on_time = evaluable = 0
    for d in deliveries:
        po = pos.get(d.purchase_order_id) if d.purchase_order_id else None
        if d.delivery_date is None or po is None or po.expected_delivery_date is None:
            continue
        evaluable += 1
        if (d.delivery_date - po.expected_delivery_date).days <= 0:
            on_time += 1
    return {
        "deliveries_total": len(deliveries),
        "by_status": by_status,
        "on_time_rate": _pct(on_time, evaluable),
        "on_time_evaluable": evaluable,
        "methodology": {
            "by_status": "счётчик поставок по статусу (машина DELIVERY)",
            "on_time_rate": "% поставок с известными датами, где delivery_date ≤ "
                            "expected_delivery_date заказа (обещанная дата из PO)",
        },
    }


async def suppliers_analytics(session: AsyncSession, organization_id: str) -> dict:
    """Wave-3 D2: реестр поставщиков с метриками надёжности (ТЗ 48 ч.1).

    Метрики по supplier_intelligence (та же методика): orders_count,
    deliveries_count, on_time_rate, shortage_rate. Только поставщики организации.
    """
    suppliers = (await session.execute(select(Supplier).where(
        Supplier.organization_id == organization_id))).scalars().all()
    pos = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.organization_id == organization_id))).scalars().all()
    orders_by_sup: dict[str, int] = {}
    for p in pos:
        orders_by_sup[p.supplier_id] = orders_by_sup.get(p.supplier_id, 0) + 1
    deliveries = (await session.execute(select(Delivery).where(
        Delivery.organization_id == organization_id))).scalars().all()
    po_by_id = {p.id: p for p in pos}
    deliv_by_sup: dict[str, list] = {}
    for d in deliveries:
        deliv_by_sup.setdefault(d.supplier_id, []).append(d)
    delivery_ids = [d.id for d in deliveries]
    items = (await session.execute(select(DeliveryItem).where(
        DeliveryItem.delivery_id.in_(delivery_ids)))).scalars().all() if delivery_ids else []
    short_by_sup: dict[str, list[int]] = {}
    den_by_sup: dict[str, list[int]] = {}
    for it in items:
        d = next((x for x in deliveries if x.id == it.delivery_id), None)
        if d is None or d.supplier_id is None:
            continue
        ordered = float(it.ordered_quantity or 0)
        if ordered <= 0:
            continue
        den_by_sup.setdefault(d.supplier_id, []).append(it.id)
        short_by_sup.setdefault(d.supplier_id, []).append(
            1 if float(it.delivered_quantity or 0) < ordered else 0)
    rows = []
    for s in suppliers:
        ds = deliv_by_sup.get(s.id, [])
        on_time = evaluable = 0
        for d in ds:
            po = po_by_id.get(d.purchase_order_id) if d.purchase_order_id else None
            if d.delivery_date is None or po is None or po.expected_delivery_date is None:
                continue
            evaluable += 1
            if (d.delivery_date - po.expected_delivery_date).days <= 0:
                on_time += 1
        den = len(den_by_sup.get(s.id, []))
        shorts = sum(short_by_sup.get(s.id, []))
        rows.append({
            "supplier_id": s.id,
            "supplier_name": s.name,
            "orders_count": orders_by_sup.get(s.id, 0),
            "deliveries_count": len(ds),
            "on_time_rate": _pct(on_time, evaluable),
            "shortage_rate": _pct(shorts, den),
        })
    return {
        "rows": rows,
        "suppliers_total": len(rows),
        "methodology": {
            "on_time_rate": "% поставок с известными датами, где delivery_date ≤ "
                            "expected_delivery_date заказа",
            "shortage_rate": "% позиций поставок, где delivered_quantity < ordered_quantity",
        },
    }


async def clients_analytics(session: AsyncSession, organization_id: str) -> dict:
    """Wave-3 D2: реестр клиентов с воронкой (ТЗ 44-45 ч.2).

    win_rate — % КП клиента в терминальном APPROVED (упрощённая договорная
    метрика раздела; методика описана честно в ответе). clients_with_activity —
    клиенты, у которых есть хотя бы один лид/КП/договор.
    """
    clients = (await session.execute(select(Client).where(
        Client.organization_id == organization_id))).scalars().all()
    leads = (await session.execute(select(func.count(Lead.id)).where(
        Lead.organization_id == organization_id))).scalar() or 0
    quotes = (await session.execute(select(Quote.client_id, Quote.status).where(
        Quote.organization_id == organization_id))).all()
    q_by_client: dict[str, list[str]] = {}
    for cid, st in quotes:
        q_by_client.setdefault(cid, []).append(st)
    contracts = (await session.execute(select(func.count(Contract.id)).where(
        Contract.organization_id == organization_id))).scalar() or 0
    rows = []
    active = 0
    for c in clients:
        qst = q_by_client.get(c.id, [])
        won = sum(1 for st in qst if st == "APPROVED")
        if qst:
            active += 1
        rows.append({
            "client_id": c.id,
            "client_name": c.name,
            "quotes_total": len(qst),
            "quotes_won": won,
            "win_rate": _pct(won, len(qst)),
        })
    return {
        "rows": rows,
        "clients_total": len(rows),
        "clients_with_activity": active,
        "leads_total": int(leads),
        "contracts_total": int(contracts),
        "methodology": {
            "win_rate": "% КП клиента в статусе APPROVED от общего числа КП клиента",
            "clients_with_activity": "клиенты с хотя бы одним КП",
        },
    }


async def supplier_intelligence(session: AsyncSession, organization_id: str, supplier_id: str) -> dict:
    """Supplier Intelligence — полные метрики надёжности поставщика (ТЗ 48 ч.1, 7.24).

    Методика (зафиксирована):
    - on_time_rate: % поставок с известными delivery_date и expected_delivery_date заказа,
      где delivery_date ≤ expected_delivery_date (обещанная дата берётся из PurchaseOrder).
    - avg_delay_days: среднее превышение обещанной даты по тем же поставкам, max(0, задержка).
    - shortage_rate: % позиций поставки (DeliveryItem), где delivered_quantity < ordered_quantity.
    - substitution_rate: % сопоставимых позиций, где condition=REPLACED либо оборудование
      поставки ≠ оборудованию позиции заказа (DeliveryItem.equipment_id vs PurchaseOrderItem.equipment_id).
    - claims_count: открытые Issues (не CLOSED/REJECTED/RESOLVED), связанные с поставщиком:
      по entity (purchase_order/delivery/delivery_item) ИЛИ по типам поставок (SUPPLY_ISSUE_TYPES)
      на проектах, где у поставщика есть заказы.
    - price_index: средняя цена позиции закупки поставщика / средняя цена тех же позиций
      (equipment_id) у других поставщиков, по purchase_order_items; null, если пересечений нет.
    """
    pos = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.organization_id == organization_id,
        PurchaseOrder.supplier_id == supplier_id))).scalars().all()
    po_by_id = {p.id: p for p in pos}
    po_ids = list(po_by_id)
    deliveries = (await session.execute(select(Delivery).where(
        Delivery.organization_id == organization_id,
        Delivery.supplier_id == supplier_id))).scalars().all()
    delivery_ids = [d.id for d in deliveries]

    # --- своевременность поставок ---
    on_time = evaluable = 0
    delays: list[float] = []
    for d in deliveries:
        po = po_by_id.get(d.purchase_order_id) if d.purchase_order_id else None
        if d.delivery_date is None or po is None or po.expected_delivery_date is None:
            continue
        evaluable += 1
        delay = (d.delivery_date - po.expected_delivery_date).days
        if delay <= 0:
            on_time += 1
        delays.append(float(max(0, delay)))
    on_time_rate = _pct(on_time, evaluable)
    avg_delay_days = round(sum(delays) / len(delays), 1) if evaluable else None

    # --- позиции поставок: недопоставки и замены ---
    items: list[DeliveryItem] = []
    if delivery_ids:
        items = (await session.execute(select(DeliveryItem).where(
            DeliveryItem.delivery_id.in_(delivery_ids)))).scalars().all()
    po_items = (await session.execute(select(PurchaseOrderItem).where(
        PurchaseOrderItem.purchase_order_id.in_(po_ids)))).scalars().all() if po_ids else []
    poi_by_id = {i.id: i for i in po_items}

    shortage_den = short_items = 0
    for it in items:
        ordered = float(it.ordered_quantity or 0)
        if ordered > 0:
            shortage_den += 1
            if float(it.delivered_quantity or 0) < ordered:
                short_items += 1
    shortage_rate = _pct(short_items, shortage_den)

    subst_den = substituted = 0
    for it in items:
        poi = poi_by_id.get(it.purchase_order_item_id) if it.purchase_order_item_id else None
        comparable = poi is not None or it.condition == "REPLACED"
        if not comparable:
            continue
        subst_den += 1
        mismatch = bool(it.equipment_id and poi is not None and poi.equipment_id and
                        it.equipment_id != poi.equipment_id)
        if it.condition == "REPLACED" or mismatch:
            substituted += 1
    substitution_rate = _pct(substituted, subst_den)

    # --- claims: открытые Issues, связанные с поставками поставщика ---
    linked_ids = po_ids + delivery_ids
    claims: set[str] = set()
    if linked_ids:
        entity_issues = (await session.execute(select(Issue.id).where(
            Issue.organization_id == organization_id,
            Issue.status.notin_(OPEN_ISSUE_EXCLUDED),
            Issue.entity_type.in_(["purchase_order", "delivery", "delivery_item"]),
            Issue.entity_id.in_(linked_ids)))).scalars().all()
        claims.update(entity_issues)
    project_ids = list({p.project_id for p in pos if p.project_id})
    if project_ids:
        typed_issues = (await session.execute(select(Issue.id).where(
            Issue.organization_id == organization_id,
            Issue.status.notin_(OPEN_ISSUE_EXCLUDED),
            Issue.type.in_(SUPPLY_ISSUE_TYPES),
            Issue.project_id.in_(project_ids)))).scalars().all()
        claims.update(typed_issues)
    claims_count = len(claims)

    # --- price_index: цены поставщика против цен других поставщиков на те же позиции ---
    supplier_prices: dict[str, list[float]] = {}
    for it in po_items:
        if it.equipment_id and float(it.unit_price or 0) > 0:
            supplier_prices.setdefault(it.equipment_id, []).append(float(it.unit_price))
    price_index: float | None = None
    if supplier_prices:
        equipment_ids = list(supplier_prices)
        other_rows = (await session.execute(
            select(PurchaseOrderItem.equipment_id, PurchaseOrderItem.unit_price)
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
            .where(PurchaseOrder.organization_id == organization_id,
                   PurchaseOrder.supplier_id != supplier_id,
                   PurchaseOrderItem.equipment_id.in_(equipment_ids),
                   PurchaseOrderItem.unit_price > 0))).all()
        other_prices: dict[str, list[float]] = {}
        for eq_id, unit_price in other_rows:
            other_prices.setdefault(eq_id, []).append(float(unit_price))
        ratios = []
        for eq_id, prices in supplier_prices.items():
            others = other_prices.get(eq_id)
            if others:
                ratios.append((sum(prices) / len(prices)) / (sum(others) / len(others)))
        price_index = round(sum(ratios) / len(ratios), 3) if ratios else None

    return {
        "orders_count": len(pos),
        "deliveries_count": len(deliveries),
        "total_value": round(sum(float(p.total or 0) for p in pos), 2),
        "on_time_rate": on_time_rate,
        "avg_delay_days": avg_delay_days,
        "shortage_rate": shortage_rate,
        "substitution_rate": substitution_rate,
        "claims_count": claims_count,
        "price_index": price_index,
        "methodology": {
            "on_time_rate": "поставки с delivery_date ≤ PO.expected_delivery_date, % от поставок с обеими датами",
            "avg_delay_days": "среднее max(0, delivery_date − expected_delivery_date) в днях",
            "shortage_rate": "DeliveryItem: delivered_quantity < ordered_quantity, % позиций",
            "substitution_rate": "DeliveryItem: condition=REPLACED или equipment_id ≠ позиции заказа, % сопоставимых",
            "claims_count": "открытые Issues по PO/поставкам поставщика или типов поставок на его проектах",
            "price_index": "средняя цена позиций закупки поставщика / средняя цена тех же позиций у других поставщиков",
        },
    }


async def client_intelligence(session: AsyncSession, organization_id: str, client_id: str) -> dict:
    """Client Intelligence — полные метрики клиента (ТЗ 49 ч.1).

    Методика (зафиксирована):
    - win_rate: % КП клиента, по которым заключён договор (Contract.quote_id → Quote).
    - avg_quote_amount: средний total последней версии каждого КП (QuoteVersion, max version_number).
    - avg_deal_cycle_days: среднее дней от created_at RFQ до created_at договора
      (цепочка Contract → Quote.rfq_id → Rfq); null, если цепочек нет.
    - open_issues: Issues (не CLOSED/REJECTED/RESOLVED) по проектам клиента.
    - last_activity: max(created_at) по RFQ/КП/договорам клиента.
    """
    rfq_query = select(Rfq).where(Rfq.organization_id == organization_id, Rfq.client_id == client_id)
    rfq_filter = _rfq_active_filter()
    if rfq_filter is not None:
        rfq_query = rfq_query.where(rfq_filter)
    rfqs = (await session.execute(rfq_query)).scalars().all()
    quotes = (await session.execute(select(Quote).where(
        Quote.organization_id == organization_id, Quote.client_id == client_id))).scalars().all()
    contracts = (await session.execute(select(Contract).where(
        Contract.organization_id == organization_id, Contract.client_id == client_id,
        Contract.deleted_at.is_(None)))).scalars().all()

    quote_ids = [q.id for q in quotes]
    contract_quote_ids = {c.quote_id for c in contracts if c.quote_id}
    won_quotes = sum(1 for q in quote_ids if q in contract_quote_ids)

    # средний чек: последняя версия каждого КП (ТЗ 19 ч.2 — суммы агрегирует последняя версия)
    avg_quote_amount: float | None = None
    if quote_ids:
        versions = (await session.execute(select(QuoteVersion).where(
            QuoteVersion.quote_id.in_(quote_ids)).order_by(QuoteVersion.version_number))).scalars().all()
        latest: dict[str, float] = {}
        for v in versions:
            latest[v.quote_id] = float(v.total or 0)
        if latest:
            avg_quote_amount = round(sum(latest.values()) / len(latest), 2)

    # проекты клиента → открытые issues
    project_ids = (await session.execute(select(Project.id).where(
        Project.client_id == client_id, Project.organization_id == organization_id))).scalars().all()
    open_issues = 0
    if project_ids:
        open_issues = (await session.execute(select(func.count(Issue.id)).where(
            Issue.organization_id == organization_id,
            Issue.status.notin_(OPEN_ISSUE_EXCLUDED),
            Issue.project_id.in_(project_ids)))).scalar() or 0

    # цикл сделки: RFQ → КП → договор
    cycle_days: list[float] = []
    rfq_by_id = {r.id: r for r in rfqs}
    quotes_by_id = {q.id: q for q in quotes}
    for c in contracts:
        q = quotes_by_id.get(c.quote_id) if c.quote_id else None
        r = rfq_by_id.get(q.rfq_id) if q and q.rfq_id else None
        if c.created_at and r and r.created_at:
            days = (c.created_at - r.created_at).days
            if days >= 0:
                cycle_days.append(float(days))
    last_activity = None
    stamps = [e.created_at for e in (*rfqs, *quotes, *contracts) if e.created_at]
    if stamps:
        last_activity = max(stamps).isoformat()

    return {
        "rfq_count": len(rfqs),
        "quote_count": len(quotes),
        "contracts_count": len(contracts),
        "win_rate_percent": _pct(won_quotes, len(quotes)),
        "avg_quote_amount": avg_quote_amount,
        "total_contract_value": round(sum(float(c.contract_value or 0) for c in contracts), 2),
        "open_issues": int(open_issues),
        "last_activity": last_activity,
        "avg_deal_cycle_days": round(sum(cycle_days) / len(cycle_days), 1) if cycle_days else None,
        "methodology": {
            "win_rate": "КП клиента, по которым есть договор (Contract.quote_id), % от всех КП",
            "avg_quote_amount": "средний total последней версии КП (QuoteVersion)",
            "avg_deal_cycle_days": "среднее дней от created_at RFQ до created_at договора (Contract→Quote→RFQ)",
            "open_issues": "Issues проектов клиента в статусах кроме CLOSED/REJECTED/RESOLVED",
        },
    }
