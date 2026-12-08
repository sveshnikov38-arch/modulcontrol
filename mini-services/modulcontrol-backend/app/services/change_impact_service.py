"""Change Impact Propagation (P0-7): расчётный слой последствий изменения.

ЗАФИКСИРОВАННЫЕ ПРИНЦИПЫ (аудит перед кодом, ТЗ P0-7):

1. РАСЧЁТНЫЙ СЛОЙ ПОВЕРХ СУЩЕСТВУЮЩИХ СУЩНОСТЕЙ — второй источник истины
   не создаётся. Спецификация, demand, PO, delivery, costs, margin остаются
   единственными источниками своих фактов; Change Impact только читает их и
   вычисляет последствия (прецедент: delivery_audit_service).

2. IMPACT ANALYSIS ≠ APPLY CHANGE. Анализ (analyze_change_request) НЕ меняет
   ни спецификацию, ни PO, ни стоимость, ни маржу, ни сроки — он создаёт
   только снимок прогона (ChangeImpactRun/Finding) и, по флагу, дедуплициро-
   ванные Issues. Применение (apply_change_request) — отдельная операция,
   доступная ТОЛЬКО для CR в статусе APPROVED (после approval/workflow).

3. БЫЛО → СТАЛО → ПОСЛЕДСТВИЯ. Каждое существенное последствие несёт
   before (baseline/current факт), after (proposed) и delta (Δ в деньгах,
   штуках, днях, п.п. маржи) + evidence (первоисточники: спецификация,
   baseline, PO, поставка, расчёт).

4. UNKNOWN БЕЗ ВЫДУМОК. Недостаточно данных (нет цены, нет выручки-базы,
   нерезолвимая позиция CR) → kind="NO_DATA", значения null (ТЗ 6.x:
   итоговые финансовые значения опираются только на структурированные данные).

5. BASELINE vs CURRENT vs PROPOSED. Сравнение относительно последнего
   APPROVED ProjectBaseline (immutable) — что было согласовано, что
   изменилось, что станет после применения.

6. Issues — через существующий Issue Engine (fingerprint-дедуп, ТЗ 10.48):
   повторный анализ того же CR НЕ создаёт дублей (occurrence_count++,
   снимки обновляются). Fingerprint стабилен: entity_id = "<cr_id>:<category>".

7. Delivery Audit = факт отклонения поставки; Demand Coverage = фактическое
   покрытие потребности (P0-6 фиксация). Change Impact — третье измерение
   (последствия изменения) и не объединяется с ними в одну сущность.
"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit, events
from app.core.db import utcnow
from app.domain.demand import PO_ACTIVE_STATUSES, PO_ORDERED_EXCLUDED
from app.domain import workflows
from app.core.errors import BusinessRuleBlocked
from app.models.execution import InstalledEquipment
from app.models.finance import Budget
from app.models.procurement import (
    ProcurementRequest,
    ProcurementRequestItem,
    PurchaseOrder,
    PurchaseOrderItem,
)
from app.models.projects import (
    ChangeImpactFinding,
    ChangeImpactRun,
    ChangeRequest,
    ChangeRequestItem,
    Project,
    ProjectBaseline,
    ProjectBaselineItem,
    Specification,
    SpecificationItem,
)
from app.services.issue_service import create_issue

CATEGORIES = ("TECHNICAL", "PROCUREMENT", "SUPPLY", "COST", "REVENUE", "MARGIN", "SCHEDULE", "RISK", "WORK")

SEVERITY_RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
ISSUE_WORTHY_SEVERITIES = ("HIGH", "CRITICAL")

# Правила severity (на основе существующих конвенций: Issue severity LOW..CRITICAL,
# Margin Guard порог, ETA-риск Demand Coverage). Второй системы приоритетов нет.
MARGIN_PP_HIGH = -5.0      # п.п. маржи: хуже −5 → HIGH (согласовано с Margin Guard-конвенцией)
MARGIN_PP_CRITICAL = -10.0  # хуже −10 п.п. → CRITICAL
SCHEDULE_HIGH_DAYS = 14     # сдвиг срока ≥ 14 дней → HIGH


def _r2(x) -> float | None:
    if x is None:
        return None
    return round(float(x), 2)


def _r3(x) -> float | None:
    if x is None:
        return None
    return round(float(x), 3)


def _sev(*candidates: str) -> str:
    """Максимальная severity из кандидатов (существующая конвенция LOW..CRITICAL)."""
    best = "LOW"
    for c in candidates:
        if c in SEVERITY_RANK and SEVERITY_RANK[c] > SEVERITY_RANK[best]:
            best = c
    return best


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


class _ProcAgg:
    """Агрегат закупочного контура по equipment_id проекта (структурированные факты)."""

    __slots__ = ("ordered", "received", "in_transit", "last_price", "promised_date",
                 "po_numbers", "po_ids", "cancelable_unreceived")

    def __init__(self) -> None:
        self.ordered = 0.0
        self.received = 0.0
        self.in_transit = 0.0
        self.last_price: float | None = None
        self.promised_date: date | None = None
        self.po_numbers: list[str] = []
        self.po_ids: list[str] = []
        self.cancelable_unreceived = 0.0


async def _procurement_aggregates(session: AsyncSession, project_id: str) -> dict[str, _ProcAgg]:
    """ORDERED / RECEIVED / IN_TRANSIT / последняя цена / обещанная дата — по equipment_id.

    Семантика заимствована у Demand Engine (domain/demand.py) без изменений:
    ORDERED — PO не в {DRAFT, CANCELLED}; IN_TRANSIT — остаток активных PO
    (SENT/CONFIRMED/PARTIALLY_RECEIVED); promised — min(expected_date) позиций
    с остатком > 0 (fallback PO.expected_delivery_date).
    """
    rows = (await session.execute(
        select(PurchaseOrderItem, PurchaseOrder)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
        .where(PurchaseOrder.project_id == project_id,
               PurchaseOrder.status.notin_(list(PO_ORDERED_EXCLUDED)))
        .order_by(PurchaseOrder.created_at)
    )).all()
    aggs: dict[str, _ProcAgg] = {}
    for poi, po in rows:
        eq = poi.equipment_id
        if not eq:
            continue
        agg = aggs.setdefault(eq, _ProcAgg())
        qty = float(poi.quantity or 0)
        received = float(poi.received_quantity or 0)
        agg.ordered += qty
        agg.received += received
        if po.status in PO_ACTIVE_STATUSES:
            remaining = max(qty - received, 0.0)
            agg.in_transit += remaining
            eta = poi.expected_date or po.expected_delivery_date
            if remaining > 0 and eta:
                if agg.promised_date is None or eta < agg.promised_date:
                    agg.promised_date = eta
        if poi.unit_price is not None and float(poi.unit_price) > 0:
            agg.last_price = float(poi.unit_price)
        if po.number and po.number not in agg.po_numbers:
            agg.po_numbers.append(po.number)
        if po.id not in agg.po_ids:
            agg.po_ids.append(po.id)
    return aggs


async def _baseline_facts(session: AsyncSession, project_id: str) -> dict:
    """Последний APPROVED baseline: количества по equipment + стоимость договора."""
    baseline = (await session.execute(select(ProjectBaseline).where(
        ProjectBaseline.project_id == project_id, ProjectBaseline.status == "APPROVED")
        .order_by(ProjectBaseline.version_number.desc()).limit(1))).scalars().first()
    if not baseline:
        return {"available": False}
    items = (await session.execute(select(ProjectBaselineItem).where(
        ProjectBaselineItem.baseline_id == baseline.id))).scalars().all()
    qty_by_eq: dict[str, float] = {}
    contract_value: float | None = None
    deadline: str | None = None
    for it in items:
        snap = it.snapshot or {}
        if it.entity_type == "SPECIFICATION_ITEM" and it.entity_id:
            agreed = snap.get("agreed")
            if agreed is not None:
                qty_by_eq[it.entity_id] = qty_by_eq.get(it.entity_id, 0.0) + float(agreed)
        elif it.entity_type == "CONTRACT_VALUE":
            contract_value = float(snap.get("value") or 0)
        elif it.entity_type == "DEADLINE":
            deadline = str(snap.get("date") or "") or None
    return {"available": True, "id": baseline.id, "version_number": baseline.version_number,
            "qty_by_equipment": qty_by_eq, "contract_value": contract_value, "deadline": deadline}


async def _revenue_base(session: AsyncSession, project: Project) -> tuple[float | None, str]:
    """База выручки для п.п. маржи: договорная стоимость проекта → бюджет."""
    if project.planned_revenue is not None and float(project.planned_revenue) > 0:
        return float(project.planned_revenue), "project.planned_revenue"
    budget = (await session.execute(select(Budget).where(
        Budget.project_id == project.id, Budget.status == "ACTIVE")
        .order_by(Budget.created_at.desc()).limit(1))).scalars().first()
    if budget and float(budget.planned_revenue or 0) > 0:
        return float(budget.planned_revenue), f"budget:{budget.name}"
    return None, "unknown"


def _spec_item_current(si: SpecificationItem) -> dict:
    return {
        "quantity": _r3(si.quantity),
        "unit_price": _r2(si.unit_price),
        "name": si.name,
        "manufacturer": si.manufacturer,
        "part_number": si.part_number,
    }


def _finding(run_id: str, cr: ChangeRequest, category: str, kind: str, severity: str,
             title: str, *, description: str | None = None, before: dict | None = None,
             after: dict | None = None, delta: dict | None = None,
             evidence: list[dict] | None = None, action: str | None = None) -> ChangeImpactFinding:
    return ChangeImpactFinding(
        run_id=run_id, change_request_id=cr.id, project_id=cr.project_id,
        category=category, kind=kind, severity=severity, title=title,
        description=description, before=before, after=after, delta=delta,
        evidence=evidence or [], action=action,
    )


def _issue_fingerprint_id(cr: ChangeRequest, category: str) -> str:
    """Стабильный ключ дедупа Issues: "<cr_id>:<category>" (повторный анализ не плодит дубли)."""
    return f"{cr.id}:{category}"


async def analyze_change_request(
    session: AsyncSession, *, change_request: ChangeRequest, organization_id: str,
    user_id: str | None = None, auto_issues: bool = False,
) -> dict:
    """IMPACT ANALYSIS: вычислить последствия CR и сохранить снимок прогона.

    НЕ меняет спецификацию/PO/стоимость/маржу/сроки (только собственные
    таблицы прогона + Issues по флагу). Возвращает payload для API.
    """
    cr = change_request
    project = (await session.execute(select(Project).where(
        Project.id == cr.project_id, Project.organization_id == organization_id))).scalars().first()
    if not project:
        raise BusinessRuleBlocked("Проект изменения не найден")

    cr_items = (await session.execute(select(ChangeRequestItem).where(
        ChangeRequestItem.change_request_id == cr.id))).scalars().all()

    # --- Спецификация: current-версия (единственный источник CURRENT фактов)
    spec = (await session.execute(select(Specification).where(
        Specification.project_id == project.id))).scalars().first()
    spec_items: list[SpecificationItem] = []
    if spec and spec.current_version_id:
        spec_items = (await session.execute(select(SpecificationItem).where(
            SpecificationItem.specification_version_id == spec.current_version_id))).scalars().all()
    items_by_id = {si.id: si for si in spec_items}
    items_by_eq: dict[str, SpecificationItem] = {}
    for si in spec_items:
        if si.equipment_id and si.equipment_id not in items_by_eq:
            items_by_eq[si.equipment_id] = si

    async def _resolve_spec_item(entity_id: str) -> tuple[SpecificationItem | None, bool]:
        """Резолв позиции CR в текущей версии спецификации.

        1) прямой id; 2) remap по equipment_id: apply создаёт НОВУЮ версию
        (новые id позиций) — логическая позиция та же (тот же equipment);
        исходная позиция ищется по id в старых версиях. Выдумывать привязку
        нельзя: remap только при точном совпадении equipment_id.
        """
        direct = items_by_id.get(entity_id)
        if direct is not None:
            return direct, False
        legacy = (await session.execute(select(SpecificationItem).where(
            SpecificationItem.id == entity_id))).scalars().first()
        if legacy is not None and legacy.equipment_id:
            remapped = items_by_eq.get(legacy.equipment_id)
            if remapped is not None:
                return remapped, True
        return None, False

    # --- Baseline / закупки / монтаж / выручка
    baseline = await _baseline_facts(session, project.id)
    proc_aggs = await _procurement_aggregates(session, project.id)
    installed_rows = (await session.execute(select(InstalledEquipment).where(
        InstalledEquipment.project_id == project.id))).scalars().all()
    installed_by_eq: dict[str, float] = {}
    for ie in installed_rows:
        if ie.equipment_id:
            installed_by_eq[ie.equipment_id] = installed_by_eq.get(ie.equipment_id, 0.0) + float(ie.quantity or 0)
    open_pr_rows = (await session.execute(
        select(ProcurementRequestItem, ProcurementRequest)
        .join(ProcurementRequest, ProcurementRequest.id == ProcurementRequestItem.procurement_request_id)
        .where(ProcurementRequest.project_id == project.id,
               ProcurementRequestItem.status.in_(["OPEN", "QUOTED"])))).all()
    open_pr_by_spec_item: dict[str, dict] = {}
    for pri, pr in open_pr_rows:
        if pri.specification_item_id:
            open_pr_by_spec_item.setdefault(pri.specification_item_id, {
                "pr_id": pr.id, "pr_number": pr.number, "quantity": 0.0})
            open_pr_by_spec_item[pri.specification_item_id]["quantity"] += float(pri.quantity or 0)
    revenue_base, revenue_source = await _revenue_base(session, project)

    run = ChangeImpactRun(
        organization_id=organization_id, change_request_id=cr.id, project_id=project.id,
        status="COMPLETED", created_by=user_id, totals={}, params={})
    session.add(run)
    await session.flush()

    findings: list[ChangeImpactFinding] = []
    items_resolved = 0
    items_unresolved = 0
    total_delta_cost = 0.0
    cost_known = True
    additional_qty_total = 0.0
    schedule_days_total = 0.0
    margin_pp: float | None = None
    max_severity = "LOW"

    def add(f: ChangeImpactFinding) -> None:
        nonlocal max_severity
        findings.append(f)
        if SEVERITY_RANK.get(f.severity, 0) > SEVERITY_RANK.get(max_severity, 0):
            max_severity = f.severity

    for ci in cr_items:
        si = None
        remapped = False
        if ci.entity_type == "specification_item":
            si, remapped = await _resolve_spec_item(ci.entity_id)

        if si is None:
            # Нерезолвимая позиция: честный UNKNOWN (seed CR-2025-0021 ссылается
            # на не-UUID entity_id — не падаем и не выдумываем привязку).
            items_unresolved += 1
            add(_finding(run.id, cr, "TECHNICAL", "NO_DATA", "MEDIUM",
                         f"Позиция CR не найдена в текущей спецификации ({ci.entity_id})",
                         description="Ссылка ChangeRequestItem не резолвится в позицию текущей "
                                     "версии спецификации — последствия не вычисляются.",
                         before={"entity_type": ci.entity_type, "entity_id": ci.entity_id},
                         evidence=[{"source_type": "CHANGE_REQUEST_ITEM",
                                    "source_id": ci.id, "ref": ci.entity_id}],
                         action="Уточнить ссылку позиции в запросе на изменение"))
            continue

        items_resolved += 1
        current = _spec_item_current(si)
        eq_id = si.equipment_id
        agg = proc_aggs.get(eq_id) if eq_id else None
        new_val = ci.new_value or {}
        old_val = ci.old_value or {}

        # Proposed-состояние позиции: current + заявленные изменения из CR item.
        proposed = dict(current)
        for f in ("quantity", "unit_price"):
            if f in new_val and new_val[f] is not None:
                try:
                    proposed[f] = round(float(new_val[f]), 3) if f == "quantity" else round(float(new_val[f]), 2)
                except (TypeError, ValueError):
                    pass

        baseline_qty = baseline["qty_by_equipment"].get(eq_id) if baseline["available"] and eq_id else None
        ordered = _r3(agg.ordered) if agg else 0.0
        received = _r3(agg.received) if agg else 0.0
        in_transit = _r3(agg.in_transit) if agg else 0.0
        installed_qty = _r3(installed_by_eq.get(eq_id, 0.0)) if eq_id else 0.0
        qty_delta = (proposed["quantity"] - current["quantity"]) if (
            proposed["quantity"] is not None and current["quantity"] is not None) else None
        price_delta = (proposed["unit_price"] - current["unit_price"]) if (
            proposed["unit_price"] is not None and current["unit_price"] is not None) else None

        ev_spec = [{"source_type": "SPECIFICATION_ITEM", "source_id": si.id,
                    "ref": si.name, "note": "текущая версия спецификации"}]
        if baseline["available"]:
            ev_spec.append({"source_type": "PROJECT_BASELINE", "source_id": baseline["id"],
                            "ref": f"Базлайн v{baseline['version_number']}",
                            "note": f"согласовано: {_r3(baseline_qty) if baseline_qty is not None else 'UNKNOWN'}"})

        # ---------- TECHNICAL: что изменяется технически ----------
        if remapped:
            add(_finding(run.id, cr, "TECHNICAL", "INFO", "LOW",
                         f"{si.name}: позиция применена ранее (remap по equipment)",
                         description="Позиция CR ссылается на предыдущую версию спецификации; "
                                     "в текущей версии логическая позиция найдена по equipment.",
                         before=current, after=proposed, evidence=ev_spec))
        if qty_delta not in (None, 0) or price_delta not in (None, 0):
            kind = "QUANTITY_CHANGE" if qty_delta not in (None, 0) else "PRICE_CHANGE"
            sev = "MEDIUM"
            add(_finding(run.id, cr, "TECHNICAL", kind, sev,
                         f"{si.name}: {_r3(current['quantity'])} → {_r3(proposed['quantity'])} "
                         f"{si.unit or ''}".rstrip(),
                         description=f"Заявленное изменение ({ci.field_name or 'quantity'}); "
                                     f"причина: {ci.reason or cr.reason or '—'}",
                         before={**current, "baseline_quantity": _r3(baseline_qty),
                                 "declared_old": old_val or None},
                         after=proposed,
                         delta={"quantity": qty_delta, "unit_price": price_delta},
                         evidence=ev_spec,
                         action="Подтвердить техническое изменение спецификации"))
        else:
            add(_finding(run.id, cr, "TECHNICAL", "INFO", "LOW",
                         f"{si.name}: числовые поля не изменяются",
                         description="CR item не содержит изменений количества/цены.",
                         before=current, after=proposed, evidence=ev_spec))

        # ---------- PROCUREMENT: затронутые закупки ----------
        if proposed["quantity"] is not None:
            add_need = max(proposed["quantity"] - ordered, 0.0) if agg else _r3(proposed["quantity"])
            cancel_unreceived = 0.0
            if agg:
                cancel_unreceived = max(min(ordered - received, ordered - proposed["quantity"]), 0.0)
            if add_need and add_need > 0:
                additional_qty_total += add_need
                unit_for_extra = (agg.last_price if agg and agg.last_price is not None
                                  else current["unit_price"])
                add(_finding(run.id, cr, "PROCUREMENT", "ADDITIONAL_ORDER", "MEDIUM",
                             f"Дополнительная потребность: +{_r3(add_need)} {si.unit or 'шт'}",
                             description="Потребность превышает заказанное — требуется "
                                         "новый закупочный цикл (автоматически не размещается).",
                             before={"ordered": ordered, "received": received, "in_transit": in_transit},
                             after={"required": proposed["quantity"]},
                             delta={"additional_need": _r3(add_need),
                                    "planned_cost": _r2(add_need * unit_for_extra)
                                    if unit_for_extra is not None else None},
                             evidence=ev_spec + ([{"source_type": "PURCHASE_ORDER",
                                                   "source_id": agg.po_ids[0],
                                                   "ref": ", ".join(agg.po_numbers) or "—",
                                                   "note": "заказано по текущим PO"}] if agg else []),
                             action="Разместить дополнительную заявку/заказ после применения изменения"))
            if cancel_unreceived > 0:
                unit_ref = agg.last_price if agg and agg.last_price is not None else current["unit_price"]
                add(_finding(run.id, cr, "PROCUREMENT", "CANCELLATION", "MEDIUM",
                             f"Избыточно заказано: {_r3(cancel_unreceived)} {si.unit or 'шт'} "
                             "не получено",
                             description="Заказанное количество превышает потребность после "
                                         "изменения; полученное не затрагивается.",
                             before={"ordered": ordered, "received": received},
                             after={"required": proposed["quantity"]},
                             delta={"cancelable_unreceived": _r3(cancel_unreceived),
                                    "refund_potential": _r2(cancel_unreceived * unit_ref)
                                    if unit_ref is not None else None},
                             evidence=ev_spec + ([{"source_type": "PURCHASE_ORDER",
                                                   "source_id": agg.po_ids[0],
                                                   "ref": ", ".join(agg.po_numbers) or "—"}] if agg else []),
                             action="Бизнес-решение: отмена/перезаказ через закупочный контур "
                                    "(автоматически не выполняется)"))
            if agg is None and open_pr_by_spec_item.get(si.id):
                add(_finding(run.id, cr, "PROCUREMENT", "INFO", "LOW",
                             "Затронута открытая заявка (PR)",
                             description="Позиция есть в открытой заявке, но ещё не заказана.",
                             before={"open_pr_quantity": _r3(open_pr_by_spec_item[si.id]["quantity"])},
                             after={"required": proposed["quantity"]},
                             evidence=[{"source_type": "PROCUREMENT_REQUEST",
                                        "source_id": open_pr_by_spec_item[si.id]["pr_id"],
                                        "ref": open_pr_by_spec_item[si.id]["pr_number"] or "—"}],
                             action="Скорректировать заявку после применения изменения"))

        # ---------- SUPPLY: кейсы A/B/C/D ----------
        if agg is None or agg.ordered <= 0:
            add(_finding(run.id, cr, "SUPPLY", "INFO", "LOW",
                         "Кейс A: позиция ещё не заказана",
                         description="Поставка не затронута — меняется только потребность (Demand).",
                         before={"ordered": 0.0, "installed": installed_qty},
                         after={"required": proposed["quantity"]}, evidence=ev_spec))
        elif agg.received <= 0:
            add(_finding(run.id, cr, "SUPPLY", "INFO", "MEDIUM",
                         "Кейс B: позиция заказана, поставок нет",
                         description="Появляется закупочное влияние: изменение количества "
                                     "требует корректировки заказа/дозаказа.",
                         before={"ordered": ordered, "in_transit": in_transit},
                         after={"required": proposed["quantity"]},
                         delta={"quantity": qty_delta}, evidence=ev_spec,
                         action="Согласовать изменение с поставщиком или дозаказать"))
        elif agg.received < agg.ordered:
            add(_finding(run.id, cr, "SUPPLY", "PARTIAL_RECEIVED", "HIGH",
                         f"Кейс C: позиция получена частично ({_r3(agg.received)} из {_r3(agg.ordered)})",
                         description="Частичная приёмка + изменение объёма — дополнительный "
                                     "риск поставки и финансов.",
                         before={"ordered": ordered, "received": received, "in_transit": in_transit},
                         after={"required": proposed["quantity"]},
                         delta={"quantity": qty_delta},
                         evidence=ev_spec + [{"source_type": "PURCHASE_ORDER",
                                              "source_id": agg.po_ids[0] if agg.po_ids else None,
                                              "ref": ", ".join(agg.po_numbers) or "—",
                                              "note": "частичная приёмка зафиксирована"}],
                         action="Требуется отдельное согласование остатка поставки"))
        else:
            add(_finding(run.id, cr, "SUPPLY", "INFO", "LOW",
                         "Позиция получена полностью",
                         description=f"Заказано и получено {_r3(agg.ordered)} — изменение "
                                     "создаёт потребность сверх поставленного.",
                         before={"ordered": ordered, "received": received},
                         after={"required": proposed["quantity"]}, evidence=ev_spec))

        # ---------- COST: Δ затрат ----------
        if current["unit_price"] is not None and proposed["unit_price"] is not None \
                and current["quantity"] is not None and proposed["quantity"] is not None:
            before_cost = round(current["quantity"] * current["unit_price"], 2)
            after_cost = round(proposed["quantity"] * proposed["unit_price"], 2)
            delta_cost = round(after_cost - before_cost, 2)
            total_delta_cost = round(total_delta_cost + delta_cost, 2)
            add(_finding(run.id, cr, "COST", "PRICE_CHANGE" if price_delta else "QUANTITY_CHANGE",
                         "MEDIUM" if abs(delta_cost) > 0 else "LOW",
                         f"Себестоимость: {before_cost:,.2f} → {after_cost:,.2f} ₽".replace(",", " "),
                         description="Расчёт: количество × плановая цена (спецификация).",
                         before={"cost": before_cost, "quantity": current["quantity"],
                                 "unit_price": current["unit_price"]},
                         after={"cost": after_cost, "quantity": proposed["quantity"],
                                "unit_price": proposed["unit_price"]},
                         delta={"cost": delta_cost, "quantity": qty_delta, "unit_price": price_delta},
                         evidence=ev_spec + [{"source_type": "CALCULATION", "source_id": run.id,
                                              "ref": "qty × unit_price",
                                              "note": "структурированный расчёт, не AI"}]))
        else:
            cost_known = False
            add(_finding(run.id, cr, "COST", "NO_DATA", "LOW",
                         "Финансовое влияние: UNKNOWN",
                         description="Плановая цена позиции отсутствует — Δ себестоимости "
                                     "не вычисляется (значение не выдумывается).",
                         before={"unit_price": current["unit_price"]},
                         after={"quantity": proposed["quantity"]},
                         delta={"cost": None},
                         evidence=ev_spec,
                         action="Заполнить плановую цену позиции спецификации"))

        # ---------- SCHEDULE: Baseline/Current/Proposed даты ----------
        proposed_date_raw = new_val.get("required_date") or new_val.get("date")
        proposed_date: date | None = None
        if isinstance(proposed_date_raw, str) and proposed_date_raw:
            try:
                proposed_date = date.fromisoformat(proposed_date_raw[:10])
            except ValueError:
                proposed_date = None
        days_shift: float | None = None
        if agg and agg.promised_date and proposed_date:
            days_shift = (proposed_date - agg.promised_date).days
        if proposed_date is None and cr.schedule_impact_days:
            base_date = agg.promised_date if agg and agg.promised_date else (
                project.planned_end_date if project.planned_end_date else None)
            if base_date:
                proposed_date = base_date + timedelta(days=cr.schedule_impact_days)
                days_shift = float(cr.schedule_impact_days)
        if proposed_date is not None:
            if days_shift is None and agg and agg.promised_date:
                days_shift = (proposed_date - agg.promised_date).days
            current_date = agg.promised_date if agg and agg.promised_date else project.planned_end_date
            if days_shift:
                schedule_days_total += days_shift
            add(_finding(run.id, cr, "SCHEDULE", "DATE_SHIFT" if days_shift else "INFO",
                         _sev("HIGH" if (days_shift or 0) >= SCHEDULE_HIGH_DAYS else
                              "MEDIUM" if (days_shift or 0) > 0 else "LOW"),
                         f"Срок: {_iso(current_date) or 'UNKNOWN'} → {_iso(proposed_date)}",
                         description="Baseline дата — обещание поставщика (PO); "
                                     "Proposed — из изменения/ручной оценки CR.",
                         before={"current_date": _iso(current_date),
                                 "baseline_date": _iso(agg.promised_date) if agg else None,
                                 "baseline_deadline": baseline.get("deadline")},
                         after={"proposed_date": _iso(proposed_date)},
                         delta={"days": days_shift,
                                "schedule_impact_days_cr": cr.schedule_impact_days},
                         evidence=ev_spec + ([{"source_type": "PURCHASE_ORDER",
                                               "source_id": agg.po_ids[0],
                                               "ref": ", ".join(agg.po_numbers) or "—",
                                               "note": "обещанная дата поставки"}] if agg else [])))

        # ---------- WORK: пересмотр работ ----------
        if installed_qty > 0:
            add(_finding(run.id, cr, "WORK", "INSTALLED_CONFLICT", "MEDIUM",
                         f"Позиция уже смонтирована ({_r3(installed_qty)}) — требуется "
                         "пересмотр работ",
                         description="Execution impact: изменение затрагивает установленное "
                                     "оборудование (демонтаж/замена/пересмотр пакета работ).",
                         before={"installed": installed_qty},
                         after={"required": proposed["quantity"]},
                         delta={"quantity": qty_delta},
                         evidence=[{"source_type": "INSTALLED_EQUIPMENT", "source_id": project.id,
                                    "ref": si.name, "note": "реестр установленного оборудования"}],
                         action="Пересмотреть пакеты работ после применения изменения"))
        else:
            add(_finding(run.id, cr, "WORK", "INFO", "LOW",
                         "Работы не затронуты",
                         description="Позиция не смонтирована; прямой связи "
                                     "WorkPackage↔спецификация в модели нет.",
                         before={"installed": 0.0}, evidence=ev_spec))

    # ---------- MARGIN: Δ маржи (по агрегату, не по позиции) ----------
    if cr_items:
        delta_margin = round(-total_delta_cost, 2) if cost_known else None
        if not cost_known:
            add(_finding(run.id, cr, "MARGIN", "NO_DATA", "LOW",
                         "Влияние на маржу: UNKNOWN",
                         description="Δ себестоимости не вычислима (нет плановой цены) — "
                                     "влияние на маржу не выдумывается.",
                         delta={"margin": None, "margin_pp": None},
                         evidence=[{"source_type": "CALCULATION", "source_id": run.id,
                                    "ref": "Δmargin = −Δcost; Δcost UNKNOWN"}]))
        elif revenue_base:
            margin_pp = round((-total_delta_cost / revenue_base * 100), 2) if revenue_base else None
            sev = _sev("CRITICAL" if margin_pp is not None and margin_pp <= MARGIN_PP_CRITICAL else
                       "HIGH" if margin_pp is not None and margin_pp <= MARGIN_PP_HIGH else
                       "LOW" if abs(total_delta_cost) < 0.01 else "MEDIUM")
            revenue_txt = f"{revenue_base:,.2f} ₽".replace(",", " ")
            delta_margin_txt = f"{delta_margin:+,.2f} ₽".replace(",", " ")
            add(_finding(run.id, cr, "MARGIN", "INFO", sev,
                         f"Маржа: {delta_margin_txt}"
                         + (f" ({margin_pp:+.2f} п.п.)" if margin_pp is not None else ""),
                         description=f"При неизменной выручке ({revenue_source}: {revenue_txt}).",
                         before={"margin_delta_base": revenue_base, "revenue_source": revenue_source},
                         after=None,
                         delta={"margin": delta_margin, "margin_pp": margin_pp},
                         evidence=[{"source_type": "PROJECT", "source_id": project.id,
                                    "ref": revenue_source, "note": "база выручки"},
                                   {"source_type": "CALCULATION", "source_id": run.id,
                                    "ref": "Δmargin = −Δcost"}],
                         action="Проверить порог маржи (Margin Guard) при утверждении" if sev in ("HIGH", "CRITICAL") else None))
        else:
            add(_finding(run.id, cr, "MARGIN", "NO_DATA", "LOW",
                         "Влияние на маржу: UNKNOWN",
                         description="Нет базы выручки (project.planned_revenue / бюджет) — "
                                     "п.п. маржи не вычисляются.",
                         delta={"margin": delta_margin, "margin_pp": None},
                         evidence=[{"source_type": "CALCULATION", "source_id": run.id,
                                    "ref": "Δmargin = −Δcost (без % базы)"}]))
    # ---------- REVENUE: честный UNKNOWN ----------
    if cr_items:
        add(_finding(run.id, cr, "REVENUE", "NO_DATA", "LOW",
                     "Влияние на доход: UNKNOWN",
                     description="Договорная стоимость определяется КП/договором; спецификация "
                                 "закупок не связана с выручкой напрямую.",
                     delta={"revenue": None},
                     evidence=[{"source_type": "CONTRACT", "source_id": project.contract_id or "—",
                                "ref": "договор проекта", "note": "источник договорной стоимости"}],
                     action="При изменении договорной стоимости оформить отдельный CR типа PRICE"))

    # ---------- RISK: правила поверх фактов ----------
    if cr_items:
        risk_rules: list[tuple[str, str, str]] = []  # (severity, title, description)
        margin_pp_for_risk = margin_pp
        if margin_pp_for_risk is not None and margin_pp_for_risk <= MARGIN_PP_CRITICAL:
            risk_rules.append(("CRITICAL", "Финансовый риск: маржа проекта",
                               f"Изменение снижает маржу на {abs(margin_pp_for_risk):.2f} п.п. "
                               "(≥ порога CRITICAL)."))
        elif margin_pp_for_risk is not None and margin_pp_for_risk <= MARGIN_PP_HIGH:
            risk_rules.append(("HIGH", "Финансовый риск: маржа проекта",
                               f"Изменение снижает маржу на {abs(margin_pp_for_risk):.2f} п.п. "
                               "(≥ порога HIGH)."))
        if schedule_days_total >= SCHEDULE_HIGH_DAYS:
            risk_rules.append(("HIGH", "Риск срока проекта",
                               f"Совокупный сдвиг сроков +{schedule_days_total:.0f} дн. "
                               "превышает порог HIGH."))
        elif schedule_days_total > 0:
            risk_rules.append(("MEDIUM", "Риск срока проекта",
                               f"Совокупный сдвиг сроков +{schedule_days_total:.0f} дн."))
        for ci in cr_items:
            risk_si = None
            if ci.entity_type == "specification_item":
                risk_si, _ = await _resolve_spec_item(ci.entity_id)
            if not risk_si or not risk_si.equipment_id:
                continue
            agg = proc_aggs.get(risk_si.equipment_id)
            inst = installed_by_eq.get(risk_si.equipment_id, 0.0)
            new_val = ci.new_value or {}
            try:
                proposed_qty = float(new_val.get("quantity", risk_si.quantity))
            except (TypeError, ValueError):
                proposed_qty = float(risk_si.quantity)
            if inst > 0 and proposed_qty < inst:
                risk_rules.append(("CRITICAL", "Исполнение: изменение затрагивает смонтированное "
                                               "оборудование",
                                   f"Смонтировано {inst}, предложено {proposed_qty} — требуется "
                                   "демонтаж/замена или пересмотр решения."))
            if agg and 0 < agg.received < agg.ordered:
                risk_rules.append(("HIGH", "Поставка: частичная приёмка затронутой позиции",
                                   "Изменение объёма при незавершённой поставке создаёт риск "
                                   "расхождения заказ-поставка-спецификация."))
        seen_rules: set[tuple[str, str]] = set()
        for sev, title, desc in risk_rules:
            key = (sev, title)
            if key in seen_rules:
                continue
            seen_rules.add(key)
            add(_finding(run.id, cr, "RISK", "INFO", sev, title,
                         description=desc,
                         evidence=[{"source_type": "CALCULATION", "source_id": run.id,
                                    "ref": "rule-based severity (конвенции Issue/Margin Guard)"}],
                         action="Создать/обновить риск проекта при утверждении изменения"))

    # ---------- Persist findings + Issues (дедуп через Issue Engine) ----------
    issues_created: list[str] = []
    issues_updated: list[str] = []
    for f in findings:
        if auto_issues and f.severity in ISSUE_WORTHY_SEVERITIES and f.category != "RISK":
            delta_days = (f.delta or {}).get("days")
            delta_cost = (f.delta or {}).get("cost")
            issue, created = await create_issue(
                session,
                organization_id=organization_id,
                project_id=cr.project_id,
                title=f"[{cr.number}] {f.title}",
                issue_type="CHANGE_IMPACT",
                description=f.description or f.title,
                severity=f.severity,
                source_type="CHANGE_IMPACT",
                source_id=cr.id,
                entity_type="change_request",
                entity_id=_issue_fingerprint_id(cr, f.category),
                expected_value=f.before,
                actual_value=f.after,
                difference=f.delta,
                financial_impact=delta_cost,
                schedule_impact_days=int(delta_days) if delta_days else None,
                refresh={"title": f"[{cr.number}] {f.title}",
                         "description": f.description or f.title,
                         "severity": f.severity,
                         "expected_value": f.before, "actual_value": f.after,
                         "difference": f.delta},
            )
            f.issue_id = issue.id
            (issues_created if created else issues_updated).append(issue.id)
        session.add(f)

    run.totals = {
        "items_total": len(cr_items),
        "items_resolved": items_resolved,
        "items_unresolved": items_unresolved,
        "delta_cost": total_delta_cost if cost_known else None,
        "delta_cost_unknown": not cost_known,
        "additional_quantity": _r3(additional_qty_total),
        "schedule_days": _r3(schedule_days_total) if schedule_days_total else 0.0,
        "delta_margin": round(-total_delta_cost, 2) if cost_known else None,
        "margin_pp": margin_pp,
        "revenue_delta": None,  # честный UNKNOWN
        "max_severity": max_severity,
        "baseline": {"available": baseline["available"],
                     "version_number": baseline.get("version_number"),
                     "contract_value": baseline.get("contract_value"),
                     "current_planned_revenue": _r2(project.planned_revenue)},
    }
    run.params = {"auto_issues": auto_issues, "revenue_source": revenue_source}

    await audit.audit(session, entity_type="change_request", entity_id=cr.id, action="ANALYZE",
                      new_value={"run_id": run.id, "findings": len(findings),
                                 "max_severity": max_severity,
                                 "delta_cost": run.totals["delta_cost"],
                                 "auto_issues": auto_issues},
                      organization_id=organization_id)

    return {
        "run": {"id": run.id, "status": run.status, "created_at": run.created_at,
                "totals": run.totals, "params": run.params},
        "findings": [_serialize_finding(f) for f in findings],
        "totals": run.totals,
        "issues": {"created": issues_created, "updated": issues_updated},
    }


def _serialize_finding(f: ChangeImpactFinding) -> dict:
    return {
        "id": f.id, "category": f.category, "kind": f.kind, "severity": f.severity,
        "title": f.title, "description": f.description,
        "before": f.before, "after": f.after, "delta": f.delta,
        "evidence": f.evidence or [], "action": f.action, "issue_id": f.issue_id,
        "created_at": f.created_at,
    }


async def get_latest_impact(session: AsyncSession, change_request: ChangeRequest) -> dict | None:
    """Последний снимок анализа CR (run + findings); None — анализ не выполнялся."""
    run = (await session.execute(select(ChangeImpactRun).where(
        ChangeImpactRun.change_request_id == change_request.id)
        .order_by(ChangeImpactRun.created_at.desc()).limit(1))).scalars().first()
    if not run:
        return None
    rows = (await session.execute(select(ChangeImpactFinding).where(
        ChangeImpactFinding.run_id == run.id))).scalars().all()
    return {"run": {"id": run.id, "status": run.status, "created_at": run.created_at,
                    "totals": run.totals, "params": run.params},
            "findings": [_serialize_finding(f) for f in rows],
            "totals": run.totals}


async def apply_change_request(
    session: AsyncSession, *, change_request: ChangeRequest, organization_id: str,
    user_id: str | None = None,
) -> dict:
    """APPLY CHANGE: применить APPROVED-изменение к спецификации.

    Только после approval (статус APPROVED) через легальный переход
    APPROVED → IMPLEMENTED. Применение = НОВАЯ версия спецификации через
    существующий specification_service.create_version_with_items (прежние
    версии не переписываются); PO/Costs/Baseline НЕ изменяются (отмена/
    перезаказ — бизнес-решения в закупочном контуре).

    Применённая версия создаётся со статусом APPROVED: согласование уже
    произошло на уровне Change Request (submit → approve), APPLY — исполнение
    согласованного изменения, а не новый черновик. Поэтому downstream-контуры,
    читающие согласованный факт (Project Truth: agreed, gate готовности WP),
    сразу видят новое состояние; Demand видит версию через current_version_id.
    """
    from app.services.specification_service import compare_versions, create_version_with_items

    cr = change_request
    if cr.status != "APPROVED":
        raise BusinessRuleBlocked(
            f"Применение изменения возможно только после согласования (статус {cr.status})")
    workflows.assert_transition("CHANGE_REQUEST", cr.status, "IMPLEMENTED")

    spec = (await session.execute(select(Specification).where(
        Specification.project_id == cr.project_id))).scalars().first()
    if not spec or not spec.current_version_id:
        raise BusinessRuleBlocked("У проекта нет текущей версии спецификации")

    current_items = (await session.execute(select(SpecificationItem).where(
        SpecificationItem.specification_version_id == spec.current_version_id)
        .order_by(SpecificationItem.line_number))).scalars().all()
    items_by_id = {si.id: si for si in current_items}
    cr_items = (await session.execute(select(ChangeRequestItem).where(
        ChangeRequestItem.change_request_id == cr.id))).scalars().all()

    overrides: dict[str, dict] = {}
    unresolved: list[str] = []
    for ci in cr_items:
        si = items_by_id.get(ci.entity_id) if ci.entity_type == "specification_item" else None
        if si is None:
            unresolved.append(ci.entity_id)
            continue
        patch = overrides.setdefault(si.id, {})
        nv = ci.new_value or {}
        if nv.get("quantity") is not None:
            patch["quantity"] = float(nv["quantity"])
        if nv.get("unit_price") is not None:
            patch["unit_price"] = float(nv["unit_price"])

    removed_ids = {si.id for si in current_items if si.id in overrides
                   and overrides[si.id].get("quantity") == 0}
    new_items: list[dict] = []
    applied_changed = 0
    for si in current_items:
        if si.status == "REMOVED" or si.id in removed_ids:
            continue  # удалённая позиция не попадает в новую версию (diff покажет REMOVED)
        entry = {
            "line_number": si.line_number, "equipment_id": si.equipment_id,
            "name": si.name, "manufacturer": si.manufacturer, "model": si.model,
            "part_number": si.part_number, "quantity": float(si.quantity or 0),
            "unit": si.unit, "unit_price": float(si.unit_price) if si.unit_price is not None else None,
            "technical_attributes": si.technical_attributes or {},
            "required": si.required,
            "source_requirement_id": si.source_requirement_id,
        }
        patch = overrides.get(si.id)
        if patch:
            entry.update(patch)
            applied_changed += 1
        new_items.append(entry)

    old_version_id = spec.current_version_id
    version = await create_version_with_items(
        session, organization_id=organization_id, specification=spec,
        items=new_items, created_by=user_id, status="APPROVED",
        change_note=f"Applied {cr.number}: {cr.title}")
    # Согласование произошло на уровне CR — фиксируем автора/время утверждения
    # версии (та же семантика, что у POST /specification-versions/{id}/approve).
    version.approved_by = user_id
    version.approved_at = utcnow()
    spec.status = "APPROVED"
    diff = await compare_versions(session, organization_id, old_version_id, version.id)

    cr.status = "IMPLEMENTED"
    await events.emit_event(session, event_type="CHANGE_IMPLEMENTED", entity_type="change_request",
                            entity_id=cr.id,
                            payload={"version_id": version.id,
                                     "version_number": version.version_number,
                                     "changed": applied_changed, "unresolved": len(unresolved)},
                            organization_id=organization_id)
    await events.emit_event(session, event_type="SPECIFICATION_CHANGED", entity_type="specification",
                            entity_id=spec.id,
                            payload={"version": version.version_number,
                                     "changes": len([d for d in diff if d.get("change_type") != "UNCHANGED"]),
                                     "source": "CHANGE_APPLY", "change_request": cr.number},
                            organization_id=organization_id)
    await events.emit_event(session, event_type="SPECIFICATION_APPROVED", entity_type="specification",
                            entity_id=spec.id,
                            payload={"version": version.version_number, "items": len(new_items),
                                     "source": "CHANGE_APPLY", "change_request": cr.number},
                            organization_id=organization_id)
    await audit.audit(session, entity_type="change_request", entity_id=cr.id, action="APPLY",
                      old_value={"status": "APPROVED"}, new_value={"status": "IMPLEMENTED",
                      "version_id": version.id, "changed": applied_changed,
                      "unresolved": unresolved},
                      organization_id=organization_id)

    return {
        "applied": True, "change_request": cr.number, "status": cr.status,
        "version_id": version.id, "version_number": version.version_number,
        "items_total": len(new_items), "items_changed": applied_changed,
        "items_removed": len(removed_ids), "unresolved": unresolved,
        "diff_changes": len([d for d in diff if d.get("change_type") != "UNCHANGED"]),
    }
