"""Demand Coverage Service (P0-5): агрегация покрытия потребности по БД.

Расширяет существующий Demand Engine (domain/demand.py), НЕ создаёт новый:
единственный расчёт потребности — GET /projects/{id}/demand, а POST
/recalculate дополнительно синхронизирует Issues по уже используемому
механизму Issue Engine (issue_service.create_issue, дедупликация по
fingerprint — повторный пересчёт не плодит дубли).

Каждое число строки объяснимо: sources содержит первоисточники
(спецификация → заявки → заказы → поставки → issues) — drill-down без
отдельного экрана.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.demand import (
    DELIVERY_ACCEPTED_STATUSES,
    DELIVERY_PENDING_STATUSES,
    PO_ACTIVE_STATUSES,
    PO_CONFIRMED_STATUSES,
    PO_ORDERED_EXCLUDED,
    DemandRow,
    eta_risk_flags,
    q,
)
from app.models.commercial import Supplier
from app.models.equipment import Equipment
from app.models.finance import Issue
from app.models.procurement import (
    ProcurementRequest,
    ProcurementRequestItem,
    PurchaseOrder,
    PurchaseOrderItem,
)
from app.models.projects import Project, Specification, SpecificationItem
from app.models.execution import InstalledEquipment
from app.models.supply import Delivery, DeliveryItem, Shortage, StockItem, Warehouse
from app.services.issue_service import (
    AUTO_RESOLVABLE_STATUSES,
    OPEN_STATUSES,
    create_issue,
    resolve_issue,
)

# Открытые недопоставки влияют на риск (Shortage.status)
SHORTAGE_OPEN_STATUSES = ("OPEN", "PARTIALLY_CLOSED")

# Типы Issue, которыми Issue Engine управляет АВТОМАТИЧЕСКИ (P0-5 lifecycle).
# Авто-close применяется ТОЛЬКО к Issue, созданным самим Demand Engine
# (source_type=DEMAND_COVERAGE), либо к Issue конкретной недопоставки
# (source_type=DELIVERY_AUDIT, связка Shortage.issue_id) — и только из
# статусов AUTO_RESOLVABLE_STATUSES. Ручные Issues (source_type=USER)
# и финальные решения человека не перезаписываются никогда.
DEMAND_ISSUE_TYPES = ("SUPPLY_SHORTAGE", "SUPPLY_DELAY")


async def build_demand_coverage(session: AsyncSession, *, project_id: str,
                                organization_id: str) -> list[dict]:
    """Собирает строки покрытия потребности проекта (без побочных эффектов).

    Порядок строк — порядок позиций спецификации; позиции агрегируются по
    equipment_id (дубли в спецификации суммируются, а не удваивают заказы).
    """
    project = (await session.execute(select(Project).where(
        Project.id == project_id, Project.organization_id == organization_id))).scalars().first()
    if not project:
        return []
    spec = (await session.execute(select(Specification).where(
        Specification.project_id == project_id))).scalars().first()

    # 1) REQUIRED: позиции текущей версии спецификации, агрегированы по equipment
    required_by_eq: dict[str, float] = {}
    spec_sources: dict[str, list[dict]] = {}
    order_of_equipment: list[str] = []
    spec_items = []
    if spec and spec.current_version_id:
        spec_items = (await session.execute(select(SpecificationItem).where(
            SpecificationItem.specification_version_id == spec.current_version_id)
            .order_by(SpecificationItem.line_number))).scalars().all()
    for item in spec_items:
        if not item.equipment_id:
            continue  # позиция без справочника не попадает в закупочный контур
        if item.equipment_id not in required_by_eq:
            required_by_eq[item.equipment_id] = 0.0
            spec_sources[item.equipment_id] = []
            order_of_equipment.append(item.equipment_id)
        required_by_eq[item.equipment_id] += float(item.quantity or 0)
        spec_sources[item.equipment_id].append({
            "specification_item_id": item.id, "name": item.name,
            "quantity": q(item.quantity), "line_number": item.line_number,
        })
    if not order_of_equipment:
        return []

    eq_ids = list(order_of_equipment)

    # 2) Названия/артикулы оборудования (один запрос)
    eq_rows = (await session.execute(select(Equipment).where(Equipment.id.in_(eq_ids)))).scalars().all()
    eq_by_id = {e.id: e for e in eq_rows}

    # 3) STOCK/RESERVED: Σ по всем складам org (раньше бралась произвольная первая строка)
    stock_rows = (await session.execute(
        select(StockItem, Warehouse.name)
        .join(Warehouse, Warehouse.id == StockItem.warehouse_id, isouter=True)
        .where(StockItem.equipment_id.in_(eq_ids),
               (StockItem.organization_id == organization_id) | (StockItem.organization_id.is_(None)))
    )).all()
    stock_by_eq: dict[str, float] = {eq: 0.0 for eq in eq_ids}
    reserved_by_eq: dict[str, float] = {eq: 0.0 for eq in eq_ids}
    stock_sources: dict[str, list[dict]] = {eq: [] for eq in eq_ids}
    for s, wh_name in stock_rows:
        stock_by_eq[s.equipment_id] += float(s.quantity or 0)
        reserved_by_eq[s.equipment_id] += float(s.reserved_quantity or 0)
        stock_sources[s.equipment_id].append({
            "warehouse_id": s.warehouse_id, "warehouse": wh_name or "—",
            "quantity": q(s.quantity), "reserved": q(s.reserved_quantity),
        })

    # 4) ORDERED / CONFIRMED / EXPECTED: позиции заказов проекта (один запрос)
    po_rows = (await session.execute(
        select(PurchaseOrderItem, PurchaseOrder)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
        .where(PurchaseOrder.project_id == project_id,
               PurchaseOrderItem.equipment_id.in_(eq_ids),
               PurchaseOrder.status.notin_(list(PO_ORDERED_EXCLUDED)))
    )).all()
    supplier_ids = {po.supplier_id for _, po in po_rows if po.supplier_id}
    supplier_names: dict[str, str] = {}
    if supplier_ids:
        sup_rows = (await session.execute(select(Supplier).where(Supplier.id.in_(supplier_ids)))).scalars().all()
        supplier_names = {s.id: s.name for s in sup_rows}

    ordered_by_eq: dict[str, float] = {eq: 0.0 for eq in eq_ids}
    confirmed_by_eq: dict[str, float] = {eq: 0.0 for eq in eq_ids}
    expected_by_eq: dict[str, float] = {eq: 0.0 for eq in eq_ids}
    eta_by_eq: dict[str, str | None] = {eq: None for eq in eq_ids}
    order_sources: dict[str, list[dict]] = {eq: [] for eq in eq_ids}
    for poi, po in po_rows:
        eq = poi.equipment_id
        qty = float(poi.quantity or 0)
        received = float(poi.received_quantity or 0)
        ordered_by_eq[eq] += qty
        if po.status in PO_CONFIRMED_STATUSES:
            confirmed_by_eq[eq] += qty
        remaining = 0.0
        if po.status in PO_ACTIVE_STATUSES:
            remaining = max(qty - received, 0.0)
            expected_by_eq[eq] += remaining
            item_eta = poi.expected_date or po.expected_delivery_date
            if remaining > 0 and item_eta:
                iso = item_eta.isoformat()
                if eta_by_eq[eq] is None or iso < eta_by_eq[eq]:
                    eta_by_eq[eq] = iso
        order_sources[eq].append({
            "po_id": po.id, "po_number": po.number, "po_status": po.status,
            "supplier_id": po.supplier_id, "supplier_name": supplier_names.get(po.supplier_id, "—"),
            "quantity": q(qty), "received_quantity": q(received),
            "expected_date": (poi.expected_date or po.expected_delivery_date).isoformat()
            if (poi.expected_date or po.expected_delivery_date) else None,
        })

    # 5) RECEIVED / RECEIVED_PENDING: поставки проекта (по project_id ИЛИ по PO проекта)
    po_ids = [po.id for _, po in po_rows]
    del_query = select(Delivery).where(
        (Delivery.project_id == project_id) | (Delivery.purchase_order_id.in_(po_ids)),
        Delivery.status.in_(list(DELIVERY_ACCEPTED_STATUSES) + list(DELIVERY_PENDING_STATUSES)))
    deliveries = (await session.execute(del_query)).scalars().all()
    dlv_by_id = {d.id: d for d in deliveries}
    received_by_eq: dict[str, float] = {eq: 0.0 for eq in eq_ids}
    pending_by_eq: dict[str, float] = {eq: 0.0 for eq in eq_ids}
    received_sources: dict[str, list[dict]] = {eq: [] for eq in eq_ids}
    pending_sources: dict[str, list[dict]] = {eq: [] for eq in eq_ids}
    if deliveries:
        dlv_items = (await session.execute(select(DeliveryItem).where(
            DeliveryItem.delivery_id.in_(list(dlv_by_id.keys())),
            DeliveryItem.equipment_id.in_(eq_ids)))).scalars().all()
        for di in dlv_items:
            dlv = dlv_by_id[di.delivery_id]
            bucket_qty, bucket = (
                (float(di.accepted_quantity or 0), received_sources)
                if dlv.status in DELIVERY_ACCEPTED_STATUSES
                else (float(di.delivered_quantity or 0), pending_sources)
            )
            target = received_by_eq if dlv.status in DELIVERY_ACCEPTED_STATUSES else pending_by_eq
            target[di.equipment_id] += bucket_qty
            bucket[di.equipment_id].append({
                "delivery_id": dlv.id, "delivery_number": dlv.number,
                "delivery_status": dlv.status,
                "delivery_date": dlv.delivery_date.isoformat() if dlv.delivery_date else None,
                "quantity": q(bucket_qty),
                "waybill_number": dlv.waybill_number, "document_id": dlv.document_id,
                "purchase_order_id": dlv.purchase_order_id,
            })

    # 6) INSTALLED: смонтировано по проекту (финал цепочки Truth)
    installed_by_eq: dict[str, float] = {eq: 0.0 for eq in eq_ids}
    inst_rows = (await session.execute(select(InstalledEquipment).where(
        InstalledEquipment.project_id == project_id,
        InstalledEquipment.equipment_id.in_(eq_ids)))).scalars().all()
    for inst in inst_rows:
        installed_by_eq[inst.equipment_id] += float(inst.quantity or 0)

    # 7) REQUIRED_DATE: самая ранняя дата потребности из позиций заявок проекта
    pr_rows = (await session.execute(
        select(ProcurementRequestItem, ProcurementRequest)
        .join(ProcurementRequest, ProcurementRequest.id == ProcurementRequestItem.procurement_request_id)
        .where(ProcurementRequest.project_id == project_id,
               ProcurementRequestItem.equipment_id.in_(eq_ids))
        .order_by(ProcurementRequestItem.required_date)
    )).all()
    req_date_by_eq: dict[str, str | None] = {eq: None for eq in eq_ids}
    pr_sources: dict[str, list[dict]] = {eq: [] for eq in eq_ids}
    for pri, pr in pr_rows:
        eq = pri.equipment_id
        eff_date = (pri.required_date or pr.required_date)
        if eff_date:
            iso = eff_date.isoformat()
            if req_date_by_eq[eq] is None or iso < req_date_by_eq[eq]:
                req_date_by_eq[eq] = iso
        pr_sources[eq].append({
            "procurement_request_id": pr.id, "pr_number": pr.number, "pr_status": pr.status,
            "quantity": q(pri.quantity), "required_date": eff_date.isoformat() if eff_date else None,
        })

    # 8) Открытые недопоставки и открытые Issues по позициям (drill-down + риск)
    shortage_rows = (await session.execute(select(Shortage).where(
        Shortage.project_id == project_id,
        Shortage.equipment_id.in_(eq_ids),
        Shortage.status.in_(SHORTAGE_OPEN_STATUSES)))).scalars().all()
    has_shortage_rows_by_eq: dict[str, bool] = {eq: False for eq in eq_ids}
    shortage_sources: dict[str, list[dict]] = {eq: [] for eq in eq_ids}
    linked_issue_ids: set[str] = set()
    for sh in shortage_rows:
        if sh.equipment_id:
            has_shortage_rows_by_eq[sh.equipment_id] = True
            shortage_sources[sh.equipment_id].append({
                "shortage_id": sh.id, "status": sh.status,
                "ordered_quantity": q(sh.ordered_quantity), "delivered_quantity": q(sh.delivered_quantity),
                "shortage_quantity": q(sh.shortage_quantity),
                "expected_delivery_date": sh.expected_delivery_date.isoformat() if sh.expected_delivery_date else None,
                "issue_id": sh.issue_id,
            })
            if sh.issue_id:
                linked_issue_ids.add(sh.issue_id)

    issue_cond = (Issue.entity_type == "equipment") & (Issue.entity_id.in_(eq_ids))
    if linked_issue_ids:
        issue_cond = issue_cond | (Issue.id.in_(linked_issue_ids))
    issue_rows = (await session.execute(select(Issue).where(
        Issue.project_id == project_id,
        Issue.status.in_(OPEN_STATUSES),
        issue_cond,
    ))).scalars().all()
    issue_sources: dict[str, list[dict]] = {eq: [] for eq in eq_ids}
    eq_id_set = set(eq_ids)
    for iss in issue_rows:
        eq_key = iss.entity_id if (iss.entity_type == "equipment" and iss.entity_id in eq_id_set) else None
        if eq_key is None:
            # issue от недопоставки: привязываем к позиции недопоставки
            for eq, lst in shortage_sources.items():
                if any(s.get("issue_id") == iss.id for s in lst):
                    eq_key = eq
                    break
        if eq_key:
            issue_sources[eq_key].append({
                "issue_id": iss.id, "number": iss.number, "type": iss.type,
                "severity": iss.severity, "status": iss.status, "title": iss.title,
            })

    # 9) Сборка строк через доменные правила (формула GAP, row_status, risk-флаги)
    out: list[dict] = []
    for eq in order_of_equipment:
        eq_row = eq_by_id.get(eq)
        row = DemandRow(
            equipment_id=eq,
            name=eq_row.name if eq_row else (spec_sources[eq][0]["name"] if spec_sources[eq] else "Позиция"),
            part_number=eq_row.part_number if eq_row else None,
            required=required_by_eq[eq],
            stock=stock_by_eq[eq],
            reserved=reserved_by_eq[eq],
            ordered=ordered_by_eq[eq],
            confirmed=confirmed_by_eq[eq],
            expected=expected_by_eq[eq],
            received=received_by_eq[eq],
            received_pending=pending_by_eq[eq],
            installed=installed_by_eq[eq],
            required_date=req_date_by_eq[eq],
            expected_date=eta_by_eq[eq],
        )
        # OPEN_SHORTAGE — только при РЕАЛЬНОМ остатке недопоставки: записи Shortage
        # создаёт аудит поставок на каждую частичную поставку и хранит их OPEN до
        # ручного закрытия; если заказанный объём уже покрыт (принято/на приёмке/
        # в пути), записи устарели и риском остановки не являются (Case F: 4+6 из 10).
        actual_shortfall = max(
            ordered_by_eq[eq] - received_by_eq[eq] - pending_by_eq[eq] - expected_by_eq[eq], 0.0)
        open_shortage = has_shortage_rows_by_eq[eq] and actual_shortfall > 0
        row.risk_flags = eta_risk_flags(
            required_date=row.required_date, expected_date=row.expected_date,
            gap=row.gap, expected=row.expected, open_shortage=open_shortage,
        )
        row.sources = {
            "demand": (spec_sources[eq] + pr_sources[eq]),
            "stock": stock_sources[eq],
            "orders": order_sources[eq],
            "received": received_sources[eq],
            "pending": pending_sources[eq],
            "shortages": shortage_sources[eq],
            "issues": issue_sources[eq],
        }
        out.append(row.as_dict())
    return out


async def sync_demand_issues(session: AsyncSession, *, organization_id: str, project_id: str,
                             rows: list[dict]) -> dict:
    """Синхронизация Issues по результатам пересчёта Demand (P0-5 lifecycle, зафиксирован).

    Полный жизненный цикл автоматической проблемы дефицита:
      GAP > 0            → Issue SUPPLY_SHORTAGE открыт (HIGH при полном отсутствии
                           покрытия, иначе MEDIUM; severity следует за текущим GAP);
      GAP уменьшился     → существующий Issue ОБНОВЛЯЕТСЯ (заголовок/описание/
                           expected/actual/difference отражают актуальный GAP) +
                           occurrence_count++ с записью в audit (история сохраняется);
      GAP = 0            → авто-Issue переводится в RESOLVED (resolved_at/resolution
                           фиксируют кто — система (Demand Engine) — и когда; запись,
                           evidence и occurrence history СОХРАНЯЮТСЯ, ничего не
                           удаляется);
      ETA_AFTER_REQUIRED → Issue SUPPLY_DELAY (риск остановки); флаг исчез
                           (поставка пришла / ETA исправлен) → авто-Issue RESOLVED.

    Повторный пересчёт НЕ создаёт дубли: create_issue находит ОТКРЫТЫЙ Issue по
    fingerprint (project, type, equipment); RESOLVED-запись дедупом не считается —
    возврат дефицита после решения создаёт НОВЫЙ Issue (GAP>0 обязан иметь открытую
    проблему), прежний цикл остаётся в истории RESOLVED-записи.

    Автоматически закрываются ТОЛЬКО Issues, созданные самим Demand Engine
    (source_type=DEMAND_COVERAGE, типы SUPPLY_SHORTAGE/SUPPLY_DELAY, entity=equipment)
    и только из статусов AUTO_RESOLVABLE_STATUSES. Ручные Issues (source_type=USER),
    Issues аудита поставок/AI и финальные решения человека не затрагиваются.
    """
    created: list[dict] = []
    updated: list[dict] = []
    resolved: list[dict] = []
    for row in rows:
        eq_id = row["equipment_id"]
        name = row["name"]
        if float(row.get("gap") or 0) > 0:
            gap = float(row["gap"])
            severity = "HIGH" if gap >= float(row.get("required") or 0) else "MEDIUM"
            description = "; ".join([
                f"Требуется: {float(row.get('required') or 0):g}",
                f"Покрытие: {float(row.get('effective_coverage') or 0):g}",
                f"Дефицит: {gap:g}",
                f"Статус: {row.get('row_status')}",
            ])
            title = f"Недопокрытие потребности: {name} (дефицит {gap:g})"
            issue, is_new = await create_issue(
                session,
                organization_id=organization_id,
                project_id=project_id,
                title=title,
                issue_type="SUPPLY_SHORTAGE",
                description=description,
                severity=severity,
                source_type="DEMAND_COVERAGE",
                source_id=project_id,
                entity_type="equipment",
                entity_id=eq_id,
                expected_value={"required": row.get("required")},
                actual_value={"effective_coverage": row.get("effective_coverage")},
                difference={"gap": gap},
                # GAP изменился с прошлого пересчёта → Issue отражает актуальное
                # состояние (снимки/заголовок/критичность; delta попадает в audit OCCURRENCE)
                refresh={"title": title, "description": description, "severity": severity,
                         "expected_value": {"required": row.get("required")},
                         "actual_value": {"effective_coverage": row.get("effective_coverage")},
                         "difference": {"gap": gap}},
            )
            (created if is_new else updated).append({"issue_id": issue.id, "number": issue.number,
                                                     "type": issue.type, "equipment_id": eq_id,
                                                     "status": issue.status})
        for flag in row.get("risk_flags") or []:
            if flag.get("code") == "ETA_AFTER_REQUIRED":
                days_late = int(flag.get("days_late") or 0)
                title = f"Риск остановки: {name} — поставка позже срока на {days_late} дн."
                issue, is_new = await create_issue(
                    session,
                    organization_id=organization_id,
                    project_id=project_id,
                    title=title,
                    issue_type="SUPPLY_DELAY",
                    description=flag.get("message"),
                    severity="HIGH",
                    source_type="DEMAND_COVERAGE",
                    source_id=project_id,
                    entity_type="equipment",
                    entity_id=eq_id,
                    schedule_impact_days=days_late,
                    expected_value={"required_date": row.get("required_date")},
                    actual_value={"expected_date": row.get("expected_date")},
                    refresh={"title": title, "description": flag.get("message"),
                             "schedule_impact_days": days_late,
                             "expected_value": {"required_date": row.get("required_date")},
                             "actual_value": {"expected_date": row.get("expected_date")}},
                )
                (created if is_new else updated).append({"issue_id": issue.id, "number": issue.number,
                                                         "type": issue.type, "equipment_id": eq_id,
                                                         "status": issue.status})

    # --- Авто-resolve: причина устранена → собственный авто-Issue закрывается ---
    # Условие смерти условия: SHORTAGE — GAP строки стал 0; DELAY — флаг
    # ETA_AFTER_REQUIRED больше не возникает для строки.
    open_auto = (await session.execute(select(Issue).where(
        Issue.organization_id == organization_id,
        Issue.project_id == project_id,
        Issue.source_type == "DEMAND_COVERAGE",
        Issue.type.in_(list(DEMAND_ISSUE_TYPES)),
        Issue.entity_type == "equipment",
        Issue.status.in_(AUTO_RESOLVABLE_STATUSES),
    ))).scalars().all()
    open_by_key: dict[tuple[str, str], Issue] = {
        (iss.type, iss.entity_id or ""): iss for iss in open_auto
    }
    for row in rows:
        eq_id = row["equipment_id"]
        flags = {f.get("code") for f in (row.get("risk_flags") or [])}
        coverage = float(row.get("effective_coverage") or 0)
        required_v = float(row.get("required") or 0)
        shortage_issue = open_by_key.get(("SUPPLY_SHORTAGE", eq_id))
        if shortage_issue and float(row.get("gap") or 0) <= 0:
            await resolve_issue(
                session, shortage_issue, auto=True,
                resolution=("Автоматически закрыто при пересчёте потребности (Demand Engine): "
                            f"дефицит устранён — покрытие {coverage:g} из {required_v:g}, GAP = 0."),
            )
            resolved.append({"issue_id": shortage_issue.id, "number": shortage_issue.number,
                             "type": shortage_issue.type, "equipment_id": eq_id})
        delay_issue = open_by_key.get(("SUPPLY_DELAY", eq_id))
        if delay_issue and "ETA_AFTER_REQUIRED" not in flags:
            await resolve_issue(
                session, delay_issue, auto=True,
                resolution=("Автоматически закрыто при пересчёте потребности (Demand Engine): "
                            "риск остановки устранён — признак ETA_AFTER_REQUIRED больше не возникает."),
            )
            resolved.append({"issue_id": delay_issue.id, "number": delay_issue.number,
                             "type": delay_issue.type, "equipment_id": eq_id})
    return {"created": created, "updated": updated, "resolved": resolved}


async def sync_shortage_lifecycle(session: AsyncSession, *, project_id: str,
                                  rows: list[dict]) -> dict:
    """Жизненный цикл записей Shortage (недопоставок аудита поставок) — P0-5, п.2/3 ТЗ-приёмки.

    Delivery Audit создаёт Shortage при каждой частичной поставке и хранит его
    OPEN до ручного закрытия — после фактического устранения дефицита запись
    продолжала считаться активной проблемой (Control Center «shortages»,
    Closure Gate SHORTAGE, Demand-флаг OPEN_SHORTAGE). Правила синхронизации
    (зафиксированы, вызывается ТОЛЬКО из POST /demand/recalculate), условие —
    ФИЗИЧЕСКОЕ покрытие потребности позиции (received + received_pending
    против REQUIRED строки Demand — работает и для поставок по заказам, и для
    проектных поставок без заказа):

      принято + на приёмке ≥ требуется по позиции    → CLOSED
        (дефицит устранён ФИЗИЧЕСКИ; связанный Issue аудита поставки
         (Shortage.issue_id, source_type=DELIVERY_AUDIT) авто-resolve);
      GAP = 0 при физическом покрытии меньше требуемого
        (остаток компенсирован EXPECTED активных заказов)  → PARTIALLY_CLOSED
        (прогресс: недопоставка ожидается к поступлению; из активных findings
         исчезает — счётчики считают только OPEN; Issue НЕ закрывается —
         поставка ещё не принята);
      GAP > 0 (реальный дефицит)                     → статус не меняется
        (Case G: заказ закрыт после частичной поставки — реальный дефицит
         остаётся активным блокером).

    Записи НЕ удаляются: смена статуса + audit (AUTO_PROGRESS/AUTO_CLOSE,
    source=DEMAND_COVERAGE) + событие SHORTAGE_RESOLVED; evidence поставок
    сохраняется. Ручные статусы (CANCELLED/CLOSED) не перезаписываются.
    """
    from app.core import audit as audit_service
    from app.core import events

    eq_ids = [row["equipment_id"] for row in rows]
    if not eq_ids:
        return {"closed": [], "partially_closed": [], "issues_resolved": []}
    shortages = (await session.execute(select(Shortage).where(
        Shortage.project_id == project_id,
        Shortage.equipment_id.in_(eq_ids),
        Shortage.status.in_(SHORTAGE_OPEN_STATUSES),
    ))).scalars().all()
    row_by_eq = {row["equipment_id"]: row for row in rows}
    closed: list[dict] = []
    partially: list[dict] = []
    issues_resolved: list[dict] = []
    for sh in shortages:
        row = row_by_eq.get(sh.equipment_id or "")
        if not row:
            continue
        required_v = float(row.get("required") or 0)
        physical = float(row.get("received") or 0) + float(row.get("received_pending") or 0)
        gap = float(row.get("gap") or 0)
        if required_v > 0 and physical >= required_v:
            old_status = sh.status
            sh.status = "CLOSED"
            await audit_service.audit(
                session, entity_type="shortage", entity_id=sh.id, action="AUTO_CLOSE",
                old_value={"status": old_status}, new_value={"status": "CLOSED"},
                source="DEMAND_COVERAGE", organization_id=sh.organization_id)
            await events.emit_event(
                session, event_type="SHORTAGE_RESOLVED", entity_type="shortage",
                entity_id=sh.id, payload={"equipment_id": sh.equipment_id,
                                          "required": required_v, "received": physical},
                organization_id=sh.organization_id)
            closed.append({"shortage_id": sh.id, "equipment_id": sh.equipment_id,
                           "old_status": old_status})
            # Issue конкретной недопоставки (аудит поставки) закрывается вслед за
            # записью — только системный (DELIVERY_AUDIT) и только открытый.
            if sh.issue_id:
                linked = (await session.execute(select(Issue).where(
                    Issue.id == sh.issue_id,
                    Issue.source_type == "DELIVERY_AUDIT",
                    Issue.status.in_(AUTO_RESOLVABLE_STATUSES),
                ))).scalars().first()
                if linked:
                    await resolve_issue(
                        session, linked, auto=True,
                        resolution=("Автоматически закрыто при пересчёте потребности: "
                                    f"недопоставка покрыта — принято {physical:g} из {required_v:g}."),
                    )
                    issues_resolved.append({"issue_id": linked.id, "number": linked.number,
                                            "type": linked.type})
        elif gap <= 0 and physical < required_v:
            old_status = sh.status
            sh.status = "PARTIALLY_CLOSED"
            await audit_service.audit(
                session, entity_type="shortage", entity_id=sh.id, action="AUTO_PROGRESS",
                old_value={"status": old_status}, new_value={"status": "PARTIALLY_CLOSED"},
                source="DEMAND_COVERAGE", organization_id=sh.organization_id)
            partially.append({"shortage_id": sh.id, "equipment_id": sh.equipment_id,
                              "old_status": old_status})
    return {"closed": closed, "partially_closed": partially, "issues_resolved": issues_resolved}
