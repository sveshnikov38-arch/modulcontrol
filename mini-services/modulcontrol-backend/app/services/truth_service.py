"""Сервисные функции Project Truth, Issue Engine, Project Health, Delivery Audit.

Связывают доменную логику с БД. Меняют состояние только через детерминированные правила.
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit, events
from app.domain.source_priority import TruthFact, conflict_id as _conflict_id, resolve_facts
from app.domain.truth import ProjectTruth, TruthLine, handover_scores
from app.models.documents import Document
from app.models.equipment import Equipment as _Eq
from app.models.execution import AsBuiltDocument, AsBuiltItem, HandoverCheck, HandoverCheckItem, InstalledEquipment, WorkPackage
from app.models.finance import Cost, Issue, Revenue, Risk
from app.models.projects import Project, ProjectBaseline, ProjectBaselineItem, Specification, SpecificationItem, SpecificationVersion
from app.models.procurement import PurchaseOrder, PurchaseOrderItem
from app.models.supply import Delivery, DeliveryItem


async def build_project_truth(session: AsyncSession, project_id: str) -> ProjectTruth:
    """Собирает производную модель из связанных сущностей (ТЗ 9.108).

    P1-3: факты сверяются по Source Priority (app/domain/source_priority.py).
    Минимум: CONTRACT (подписанный) vs APPROVED_SPECIFICATION (текущая утверждённая
    версия, деньги). Расхождение → truth.conflicts (CONFLICT, UNRESOLVED) — система
    не выбирает значение молча; AI конфликт не разрешает.
    """
    truth = ProjectTruth(project_id=project_id)
    lines: dict[str, TruthLine] = {}
    truth_facts: list[TruthFact] = []  # P1-3: факты для сверки источников

    def line_for(key: str, name: str, equipment_id: str | None = None, manufacturer: str | None = None) -> TruthLine:
        if key not in lines:
            lines[key] = TruthLine(key=key, name=name, equipment_id=equipment_id, manufacturer=manufacturer)
        return lines[key]

    def merge_key(equipment_id: str | None, part_number: str | None, row_key: str) -> str:
        """Единый ключ связки стадий — ТОЛЬКО доказуемые идентификаторы
        (ACTIVATION §3A: совпадение описания/цены НЕ доказывает тождество позиции):
        equipment_id (FK) приоритетен, иначе артикул (part_number — уникальный
        подтверждённый идентификатор). Позиции без устойчивого идентификатора
        НЕ связываются: каждая получает собственный ключ un:{row_key} (id строки
        стадии) — ни склейки по названию, ни подстановок."""
        if equipment_id:
            return f"eq:{equipment_id}"
        pn = (part_number or "").strip().lower()
        if pn:
            return f"pn:{pn}"
        return f"un:{row_key}"

    def merge_basis(equipment_id: str | None, part_number: str | None) -> str:
        """FINALIZATION §5 + ACTIVATION §3A: честная пометка основы связки строки.
        Только EQUIPMENT_ID (FK) / PART_NUMBER (артикул) / UNMATCHED (связь не
        доказана). DESCRIPTION_FALLBACK удалён: связывание по совпадению
        описания/цены запрещено как недоказанное."""
        if equipment_id:
            return "EQUIPMENT_ID"
        if (part_number or "").strip():
            return "PART_NUMBER"
        return "UNMATCHED"

    # 1) Спецификация (approved версия) = AGREED/PLANNED.
    # P1-3: текущая версия — current_version_id; если он не задан — новейшая
    # APPROVED (явная суперсессия через current_version_id НЕ конфликт).
    spec_rows = await session.execute(
        select(Specification, SpecificationVersion)
        .join(SpecificationVersion, SpecificationVersion.specification_id == Specification.id)
        .where(Specification.project_id == project_id, SpecificationVersion.status == "APPROVED")
        .order_by(SpecificationVersion.version_number.desc())
    )
    spec_pairs = spec_rows.all()
    chosen_spec_pair: tuple[Specification, SpecificationVersion] | None = None
    for spec, version in spec_pairs:
        if spec.current_version_id and spec.current_version_id != version.id:
            continue  # утверждённая версия явно заменена новой (CR-поток) — не конфликт
        chosen_spec_pair = (spec, version)
        break
    initial_items_by_key: dict[str, dict] = {}
    if chosen_spec_pair:
        spec, version = chosen_spec_pair
        # FINALIZATION §5: исходная утверждённая версия (первая APPROVED, минимальный
        # номер) — «исходные quantity/цена» для baseline-трассировки. Связь только
        # по устойчивому ключу позиции (equipment_id/артикул), не по названию/цене.
        first_version = (await session.execute(
            select(SpecificationVersion)
            .where(SpecificationVersion.specification_id == spec.id,
                   SpecificationVersion.status == "APPROVED")
            .order_by(SpecificationVersion.version_number.asc()).limit(1)
        )).scalars().first()
        if first_version is not None and first_version.id != version.id:
            first_items = await session.execute(
                select(SpecificationItem).where(SpecificationItem.specification_version_id == first_version.id))
            for it in first_items.scalars():
                k = merge_key(it.equipment_id, it.part_number, it.id)
                initial_items_by_key[k] = {
                    "quantity": float(it.quantity or 0),
                    "unit_price": float(it.unit_price) if it.unit_price is not None else None,
                    "ref": f"{spec.name} v{first_version.version_number}",
                    "version_id": first_version.id,
                }
        items = await session.execute(
            select(SpecificationItem).where(SpecificationItem.specification_version_id == version.id)
        )
        spec_total = 0.0
        spec_has_prices = False
        for it in items.scalars():
            key = merge_key(it.equipment_id, it.part_number, it.id)
            ln = line_for(key, it.name, it.equipment_id, it.manufacturer)
            ln.match_basis = merge_basis(it.equipment_id, it.part_number)
            if key in initial_items_by_key:
                ln.initial_quantity = initial_items_by_key[key]["quantity"]
                ln.initial_unit_price = initial_items_by_key[key]["unit_price"]
            if it.unit_price is not None:
                ln.current_unit_price = float(it.unit_price)
            # MASTER SPEC S1 (группа A, ТЗ 71 ч.2 «WHAT IS CHANGED»): изменённость
            # позиции — из фактов initial vs current (количество/цена); раньше
            # поле changed было мёртвым. Только доказанные исходные значения.
            if ln.initial_quantity is not None and abs(ln.initial_quantity - float(it.quantity or 0)) > 1e-9:
                ln.changed += 1
            if (ln.initial_unit_price is not None and ln.current_unit_price is not None
                    and abs(ln.initial_unit_price - ln.current_unit_price) > 0.005):
                ln.changed += 1
            qty = float(it.quantity or 0)
            ln.agreed += qty
            ln.lineage.append({"stage": "SPECIFICATION", "ref": f"{spec.name} v{version.version_number}", "qty": qty})
            if it.unit_price is not None:
                spec_has_prices = True
                spec_total += qty * float(it.unit_price or 0)
        if spec_has_prices:
            truth_facts.append(TruthFact(
                source_type="APPROVED_SPECIFICATION",
                source_ref=f"{spec.name} v{version.version_number}",
                value=spec_total, recorded_at=version.approved_at or version.created_at,
                status=version.status,
                evidence={"specification_id": spec.id, "version_id": version.id},
            ))

    # 2) Baseline = PLANNED (FINALIZATION §5: planned заполняется ТОЛЬКО по
    #    устойчивой связи equipment_id (baseline item → SPECIFICATION_ITEM);
    #    позиции без equipment_id остаются без baseline — UNMATCHED, без эвристик).
    baseline = (await session.execute(
        select(ProjectBaseline).where(ProjectBaseline.project_id == project_id, ProjectBaseline.status == "APPROVED")
        .order_by(ProjectBaseline.version_number.desc()).limit(1)
    )).scalars().first()
    if baseline is not None:
        bl_items = (await session.execute(select(ProjectBaselineItem).where(
            ProjectBaselineItem.baseline_id == baseline.id,
            ProjectBaselineItem.entity_type == "SPECIFICATION_ITEM",
            ProjectBaselineItem.entity_id.is_not(None),
        ))).scalars().all()
        planned_by_equipment = {
            bi.entity_id: float((bi.snapshot or {}).get("planned")
                                or (bi.snapshot or {}).get("agreed") or 0)
            for bi in bl_items
        }
        truth.baseline_meta = {
            "id": baseline.id, "version_number": baseline.version_number,
            "status": baseline.status, "approved_at": baseline.approved_at,
        }
    else:
        planned_by_equipment = {}

    # 3) Заказы = ORDERED (+ P0-5: CONFIRMED / EXPECTED — цепочка покрытия)
    po_items = await session.execute(
        select(PurchaseOrderItem, PurchaseOrder)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
        .where(PurchaseOrder.project_id == project_id, PurchaseOrder.status.notin_(["DRAFT", "CANCELLED"]))
    )
    for item, po in po_items.all():
        eq = (await session.execute(select(_Eq.name, _Eq.part_number, _Eq.id).where(_Eq.id == item.equipment_id))).first() if item.equipment_id else None
        key = merge_key(item.equipment_id, eq.part_number if eq else None, item.id)
        ln = line_for(key, eq.name if eq else item.description, item.equipment_id)
        ln.match_basis = merge_basis(item.equipment_id, eq.part_number if eq else None)
        qty = float(item.quantity or 0)
        ln.ordered += qty
        if po.status in ("CONFIRMED", "PARTIALLY_RECEIVED", "RECEIVED", "CLOSED"):
            ln.confirmed += qty
        if po.status in ("SENT", "CONFIRMED", "PARTIALLY_RECEIVED"):
            ln.expected += max(qty - float(item.received_quantity or 0), 0.0)
        ln.lineage.append({"stage": "PURCHASE_ORDER", "ref": po.number, "qty": qty})

    # 4) Поставки = DELIVERED
    dl_items = await session.execute(
        select(DeliveryItem, Delivery)
        .join(Delivery, Delivery.id == DeliveryItem.delivery_id)
        .where(Delivery.project_id == project_id, Delivery.status.in_(["ACCEPTED", "PARTIALLY_ACCEPTED"]))
    )
    for item, dl in dl_items.all():
        eq = (await session.execute(select(_Eq.name, _Eq.part_number).where(_Eq.id == item.equipment_id))).first() if item.equipment_id else None
        key = merge_key(item.equipment_id, eq.part_number if eq else None, item.id)
        ln = line_for(key, eq.name if eq else item.description, item.equipment_id)
        ln.match_basis = merge_basis(item.equipment_id, eq.part_number if eq else None)
        delivered_qty = float(item.accepted_quantity or item.delivered_quantity or 0)
        ln.delivered += delivered_qty
        ln.lineage.append({"stage": "DELIVERY", "ref": dl.number, "qty": delivered_qty,
                           "source_document_ref": item.source_document_ref})

    # 5) Установлено = INSTALLED
    installed = await session.execute(select(InstalledEquipment).where(InstalledEquipment.project_id == project_id))
    for inst in installed.scalars():
        eq = (await session.execute(select(_Eq.name, _Eq.part_number).where(_Eq.id == inst.equipment_id))).first() if inst.equipment_id else None
        key = merge_key(inst.equipment_id, eq.part_number if eq else None, inst.id)
        ln = line_for(key, eq.name if eq else (inst.model or "Установленное оборудование"), inst.equipment_id)
        ln.match_basis = merge_basis(inst.equipment_id, eq.part_number if eq else None)
        ln.installed += float(inst.quantity or 0)
        if inst.verification_status == "VERIFIED" or inst.status in ("VERIFIED", "APPROVED"):
            ln.approved += float(inst.quantity or 0)
        ln.lineage.append({"stage": "INSTALLED", "ref": inst.serial_number or inst.location or "-", "qty": float(inst.quantity or 0)})

    # 6) as-built — сводка исполнительной документации (MASTER SPEC S1, ТЗ 40 ч.2):
    #    количество документов по статусам + позиции с расхождениями; ранее секция
    #    была пустым проходом. Подтверждённые объёмы (approved) по-прежнему считаются
    #    по верифицированному монтажу — as-built не смешивается с installed.
    asbuilt_docs = (await session.execute(
        select(AsBuiltDocument).where(AsBuiltDocument.project_id == project_id))).scalars().all()
    if asbuilt_docs:
        ab_summary: dict = {"documents": len(asbuilt_docs), "checked": 0, "approved": 0,
                            "conflict": 0, "items": 0, "items_deviation": 0}
        for ab in asbuilt_docs:
            if ab.status in ("CHECKED", "APPROVED"):
                ab_summary["checked"] += 1
            if ab.status == "APPROVED":
                ab_summary["approved"] += 1
            if ab.status == "CONFLICT":
                ab_summary["conflict"] += 1
        ab_items = (await session.execute(
            select(AsBuiltItem).where(AsBuiltItem.as_built_document_id.in_(
                [d.id for d in asbuilt_docs])))).scalars().all()
        for ab_item in ab_items:
            ab_summary["items"] += 1
            if ab_item.status != "MATCHED":
                ab_summary["items_deviation"] += 1
        truth.as_built = ab_summary

    # 6.1) FINALIZATION §5: planned (baseline vs current) — после ВСЕХ секций создания
    # строк: заполняется только по устойчивой связи equipment_id, без эвристик.
    for ln in lines.values():
        if ln.equipment_id and ln.equipment_id in planned_by_equipment:
            ln.planned += planned_by_equipment[ln.equipment_id]

    # 7) Риски по позициям
    open_issues = (await session.execute(
        select(func.count(Issue.id)).where(Issue.project_id == project_id, Issue.status.notin_(["CLOSED", "REJECTED", "RESOLVED"]))
    )).scalar() or 0
    open_risks = (await session.execute(
        select(func.count(Risk.id)).where(Risk.project_id == project_id, Risk.status != "CLOSED")
    )).scalar() or 0
    for ln in lines.values():
        if ln.shortage > 0:
            ln.at_risk += ln.shortage

    # 8) Финансы — из ЕДИНОГО канона (finance_canon, FINANCIAL CANON IMPLEMENTATION):
    #    признанная выручка (акты APPROVED) отделена от авансов; незакрытая часть
    #    заказов — НЕТТО по связи поставка→позиция заказа; ручные ACTUAL не теряются.
    from app.services.finance_canon import compute_project_financials

    canon = await compute_project_financials(session, project_id)
    canon_cost = canon.cost if canon else {}
    canon_rev = canon.revenue if canon else {}
    truth.financial = {
        "revenue": canon_rev.get("recognized", 0.0),
        "cost": canon_cost.get("current_cost", 0.0),
        "margin": canon.margins["current"]["amount"] if canon else 0.0,
        "committed": canon_cost.get("committed_total", 0.0),
        "actual_cost": canon_cost.get("actual_total", 0.0),
        # аддитивно (канон): бакеты и kind — без скрытых разных алгоритмов
        "kind": "PROJECT_CURRENT_MARGIN",
        "revenue_recognized": canon_rev.get("recognized", 0.0),
        "revenue_prepayments": canon_rev.get("prepayments", 0.0),
        "revenue_recorded": canon_rev.get("recorded_total", 0.0),
        "committed_open": canon_cost.get("committed_open", 0.0),
        "actual_margin": canon.margins["actual"]["amount"] if canon else 0.0,
        "forecast_margin": canon.margins["forecast"]["amount"] if canon else 0.0,
        "warnings": canon.warnings if canon else [],
    }

    # 9) P1-3: сверка источников по Source Priority — минимум CONTRACT vs APPROVED_SPECIFICATION.
    project_row = (await session.execute(select(Project).where(Project.id == project_id))).scalars().first()
    if project_row and project_row.contract_id:
        from app.models.projects import Contract

        contract = (await session.execute(select(Contract).where(
            Contract.id == project_row.contract_id,
            Contract.status.in_(["SIGNED", "ACTIVE", "COMPLETED"]),  # только подписанный договор
            Contract.contract_value.is_not(None),
        ))).scalars().first()
        if contract:
            truth_facts.append(TruthFact(
                source_type="CONTRACT", source_ref=contract.number or contract.name,
                value=float(contract.contract_value or 0),
                recorded_at=contract.contract_date, status=contract.status,
                evidence={"contract_id": contract.id},
            ))
    # W14 Block F (R-09-106): org-переопределения рангов источников применяются
    # к разрешению фактов (organization.settings[source_priority][overrides]).
    # Сбой чтения настроек не ломает truth — константные ранги реестра.
    org_settings: dict | None = None
    try:
        from app.models.tenancy import Organization as _Organization

        org_row = (await session.execute(
            select(_Organization.settings).join(
                Project, Project.organization_id == _Organization.id).where(
                Project.id == project_id))).first()
        org_settings = dict(org_row[0] or {}) if org_row else None
    except Exception:  # noqa: BLE001 — конфигурируемость не должна ломать truth
        org_settings = None
    resolution = resolve_facts(truth_facts, org_settings=org_settings)
    if resolution["status"] == "CONFLICT" and resolution["conflict"]:
        c = resolution["conflict"]
        # FINALIZATION §4: стабильный идентификатор конфликта (детерминированный хеш
        # сторон) — основа явного разрешения RESOLVED_BY_USER и ссылочной целостности
        # снимков; не меняется при пересчётах, меняется при изменении данных.
        c["conflict_id"] = _conflict_id("PROJECT_SCOPE_VALUE", "total_value",
                                        c["source_a"], c["source_b"])
        truth.conflicts.append({
            "entity": "PROJECT_SCOPE_VALUE",
            "field": "total_value",
            **c,
            "authoritative_value": resolution["value"],
        })

    # 9.1) MASTER SPEC S1 (группа A): конфликт «заголовок заказа ≠ Σ позиций»
    # (новый промпт §6.5 — PO-2025-0192: 753 340 vs 763 340). Канон уже честно
    # считает обязательство по позициям (D-10) и фиксирует warning; здесь
    # расхождение ПОДНИМАЕТСЯ до механизма конфликтов Truth — с обеими
    # сторонами, влиянием и требуемым действием. Значения НЕ исправляются.
    for _w in (canon.warnings if canon else []):
        if _w.get("type") != "PO_TOTAL_MISMATCH":
            continue
        po_number = _w.get("po_number") or (_w.get("po_id") or "заказ")
        fact_header = TruthFact(
            source_type="PURCHASE_ORDER", source_ref=f"Заказ {po_number} (заголовок)",
            value=float(_w.get("po_total") or 0), status="ACTIVE",
            evidence={"po_id": _w.get("po_id"), "basis": "header.total"},
        )
        fact_items = TruthFact(
            source_type="PURCHASE_ORDER_ITEMS", source_ref=f"Σ позиций заказа {po_number}",
            value=float(_w.get("items_total") or 0), status="ACTIVE",
            evidence={"po_id": _w.get("po_id"), "basis": "sum(unit_price × quantity)"},
        )
        truth.conflicts.append({
            "entity": "PURCHASE_ORDER_TOTAL",
            "field": f"po:{_w.get('po_id')}",
            "conflict_id": _conflict_id("PURCHASE_ORDER_TOTAL", f"po:{_w.get('po_id')}",
                                        fact_header.to_dict(), fact_items.to_dict()),
            "source_a": fact_header.to_dict(),
            "source_b": fact_items.to_dict(),
            "priority": "Первичные данные позиций (D-10) важнее заголовка для расчёта; "
                        "документное значение заголовка сохраняется",
            "resolution_status": "UNRESOLVED",
            "impact": f"Расхождение {_w.get('difference'):g} ₽: заголовок заказа "
                      f"{float(_w.get('po_total') or 0):g} ₽ vs Σ позиций "
                      f"{float(_w.get('items_total') or 0):g} ₽. Обязательство считается "
                      f"по позициям (D-10); производная Cost-запись не исправляется.",
            "action_required": "Требуется контролируемое исправление данных заказа "
                               "(владельцем, через корректировку первичного документа). "
                               "Система не выравнивает значения автоматически.",
            "authoritative_value": float(_w.get("items_total") or 0),
        })

    # 9.2) MASTER SPEC S1: конфликт сделки — утверждённая версия КП vs договор.
    # Согласованное КП и подписанный договор должны совпадать по сумме; расхождение
    # показывается обеими сторонами (ТЗ 5.3: не выбирать значение молча).
    if project_row and project_row.contract_id:
        from app.models.quotes import Quote, QuoteVersion

        contract_row = (await session.execute(select(Contract).where(
            Contract.id == project_row.contract_id,
            Contract.status.in_(["SIGNED", "ACTIVE", "COMPLETED"]),
            Contract.contract_value.is_not(None),
        ))).scalars().first()
        if contract_row and contract_row.quote_id:
            approved_version = (await session.execute(
                select(QuoteVersion)
                .join(Quote, Quote.id == QuoteVersion.quote_id)
                .where(QuoteVersion.quote_id == contract_row.quote_id,
                       QuoteVersion.status == "APPROVED")
                .order_by(QuoteVersion.version_number.desc()).limit(1)
            )).scalars().first()
            if approved_version and float(approved_version.total or 0) > 0 \
                    and abs(float(approved_version.total or 0) - float(contract_row.contract_value or 0)) > 0.01:
                fact_quote = TruthFact(
                    source_type="APPROVED_QUOTE_VERSION",
                    source_ref=f"КП v{approved_version.version_number} (утверждена)",
                    value=float(approved_version.total or 0),
                    recorded_at=approved_version.approved_at or approved_version.created_at,
                    status="APPROVED",
                    evidence={"quote_id": contract_row.quote_id,
                              "quote_version_id": approved_version.id},
                )
                fact_contract = TruthFact(
                    source_type="CONTRACT", source_ref=contract_row.number or contract_row.name,
                    value=float(contract_row.contract_value or 0),
                    recorded_at=contract_row.contract_date, status=contract_row.status,
                    evidence={"contract_id": contract_row.id},
                )
                truth.conflicts.append({
                    "entity": "PROJECT_DEAL_VALUE",
                    "field": "total_value",
                    "conflict_id": _conflict_id("PROJECT_DEAL_VALUE", "total_value",
                                                fact_quote.to_dict(), fact_contract.to_dict()),
                    "source_a": fact_quote.to_dict(),
                    "source_b": fact_contract.to_dict(),
                    "priority": "Подписанный договор (ранг 30) — документ-основание "
                                "обязательств; утверждённая версия КП (ранг 10) — "
                                "плановая экономика сделки",
                    "resolution_status": "UNRESOLVED",
                    "impact": f"Сумма утверждённого КП ({fact_quote.value:g} ₽) расходится "
                              f"с договором ({fact_contract.value:g} ₽) — влияет на плановую "
                              f"экономику, Margin Guard и базовый план.",
                    "action_required": "Сверьте версию КП и договор: при расхождении — "
                                       "доп. соглашение или новая версия КП через CR.",
                    "authoritative_value": fact_contract.value,
                })

    # 9.3) MASTER SPEC S1: измерение unknown — позиции без доказанной связи
    # (UNMATCHED) считаются неизвестными, а не нулём (ТЗ 71 ч.2 «WHAT IS UNKNOWN»).
    for ln in lines.values():
        if ln.match_basis == "UNMATCHED":
            ln.unknown = 1

    truth.lines = list(lines.values())
    truth.open_issues = int(open_issues)
    truth.open_risks = int(open_risks)
    truth.documents_missing = await _missing_documents(session, project_id)
    return truth


async def _missing_documents(session: AsyncSession, project_id: str) -> list[str]:
    """Обязательные документы проекта (ТЗ 41 ч.2): ищем по связям с проектом и договором."""
    required = ["CONTRACT", "SPECIFICATION", "ACT", "AS_BUILT"]
    present: set[str] = set()
    rows = await session.execute(select(Document.document_type).where(
        (Document.entity_id == project_id) & (Document.entity_type == "PROJECT")))
    present.update(dt for dt in rows.scalars() if dt)
    contract_row = (await session.execute(select(Project.contract_id).where(Project.id == project_id))).first()
    contract_id = contract_row[0] if contract_row else None
    if contract_id:
        rows2 = await session.execute(select(Document.document_type).where(
            (Document.entity_id == contract_id) & (Document.entity_type == "CONTRACT")))
        present.update(dt for dt in rows2.scalars() if dt)
    return [r for r in required if r not in present]


async def compute_project_health(session: AsyncSession, project_id: str) -> dict:
    """Project Health по 8 измерениям, каждое с объяснением (ТЗ 4 ч.2, 10.69)."""
    truth = await build_project_truth(session, project_id)
    project = (await session.execute(select(Project).where(Project.id == project_id))).scalar_one_or_none()
    t = truth.totals

    components: dict[str, dict] = {}

    # FINANCIAL
    fin = truth.financial
    margin_pct = (fin["margin"] / fin["revenue"] * 100) if fin["revenue"] else None
    if project and project.planned_margin is not None and fin["revenue"] and margin_pct is not None:
        planned_pct = (float(project.planned_margin) / float(project.planned_revenue) * 100
                       if project.planned_revenue else 18.0)
        status = "HEALTHY" if margin_pct >= planned_pct - 2 else ("WARNING" if margin_pct >= planned_pct - 6 else "CRITICAL")
        components["FINANCIAL"] = {"status": status, "explanation": f"Плановая маржа ≈{planned_pct:.1f}%, текущая расчётная {margin_pct:.1f}%.", "reasons": []}
    else:
        components["FINANCIAL"] = {"status": "UNKNOWN", "explanation": "Недостаточно финансовых данных.", "reasons": []}

    # PROCUREMENT
    proc_gap = t["agreed"] - t["ordered"]
    if t["agreed"] == 0:
        status, expl = "UNKNOWN", "Спецификация не утверждена."
    elif proc_gap <= 0:
        status, expl = "HEALTHY", "Все позиции заказаны."
    else:
        status, expl = ("CRITICAL" if proc_gap > t["agreed"] * 0.3 else "WARNING"), f"Не заказано: {proc_gap:g} из {t['agreed']:g}."
    components["PROCUREMENT"] = {"status": status, "explanation": expl, "reasons": []}

    # SUPPLY
    if t["ordered"] == 0:
        status, expl = "UNKNOWN", "Заказы отсутствуют."
    elif t["shortage"] == 0:
        status, expl = "HEALTHY", "Все заказанные позиции поставлены."
    else:
        status = "CRITICAL" if t["shortage"] > t["ordered"] * 0.2 else "WARNING"
        expl = f"Заказано {t['ordered']:g}, получено {t['delivered']:g}, отсутствует {t['shortage']:g}."
    components["SUPPLY"] = {"status": status, "explanation": expl, "reasons": []}

    # EXECUTION
    if t["delivered"] == 0:
        status, expl = "UNKNOWN", "Поставок нет."
    elif t["installed"] >= t["delivered"]:
        status, expl = "HEALTHY", "Всё поставленное установлено."
    else:
        status = "WARNING" if t["delivered"] - t["installed"] <= t["delivered"] * 0.2 else "CRITICAL"
        expl = f"Поставлено {t['delivered']:g}, установлено {t['installed']:g}."
    components["EXECUTION"] = {"status": status, "explanation": expl, "reasons": []}

    # DOCUMENTATION
    missing = truth.documents_missing
    components["DOCUMENTATION"] = {
        "status": ("HEALTHY" if not missing else ("WARNING" if len(missing) == 1 else "CRITICAL")),
        "explanation": "Все обязательные документы на месте." if not missing else f"Отсутствуют документы: {', '.join(missing)}.",
        "reasons": [],
    }

    # SCHEDULE
    if project and project.planned_end_date:
        days_left = (project.planned_end_date - date.today()).days
        completion = (t["approved"] / t["agreed"] * 100) if t["agreed"] else 0
        if days_left < 0:
            status, expl = "CRITICAL", f"Срок проекта просрочен на {-days_left} дн."
        elif days_left < 14 and completion < 80:
            status, expl = "WARNING", f"До срока {days_left} дн., готовность {completion:.0f}%."
        else:
            status, expl = "HEALTHY", f"До срока {days_left} дн., готовность {completion:.0f}%."
    else:
        status, expl = "UNKNOWN", "Срок проекта не задан."
    components["SCHEDULE"] = {"status": status, "explanation": expl, "reasons": []}

    # RISK (RESOLVED не считается открытой — решение зафиксировано через /resolve, ТЗ 10.47;
    # раньше решённая критическая проблема вечно блокировала health/handover)
    crit = (await session.execute(select(func.count(Issue.id)).where(
        Issue.project_id == project_id, Issue.status.notin_(["CLOSED", "REJECTED", "RESOLVED"]),
        Issue.severity.in_(["CRITICAL", "HIGH"])))).scalar() or 0
    components["RISK"] = {
        "status": ("CRITICAL" if crit >= 3 else ("WARNING" if crit else "HEALTHY")),
        "explanation": f"Открытых критических проблем: {crit}, рисков: {truth.open_risks}.",
        "reasons": [],
    }

    # HANDOVER
    last_ho = (await session.execute(select(HandoverCheck).where(HandoverCheck.project_id == project_id).order_by(HandoverCheck.created_at.desc()).limit(1))).scalars().first()
    # P1-9: явный словарь маппинга (chained str.replace давал «NOT_HEALTHY»:
    # "NOT_READY".replace("READY", "HEALTHY") ломал подстроку ДО замены NOT_READY,
    # и статус выпадал из словаря HEALTHY/WARNING/CRITICAL/UNKNOWN)
    handover_status_map = {"READY": "HEALTHY", "READY_WITH_WARNINGS": "WARNING", "NOT_READY": "CRITICAL"}
    components["HANDOVER"] = {
        "status": (handover_status_map.get(last_ho.readiness_status, "UNKNOWN") if last_ho else "UNKNOWN"),
        "explanation": (f"Последняя проверка: {last_ho.readiness_status}" if last_ho else "Проверка сдачи не выполнялась."),
        "reasons": (last_ho.reasons or []) if last_ho else [],
    }

    statuses = [c["status"] for c in components.values()]
    overall = "CRITICAL" if "CRITICAL" in statuses else ("WARNING" if "WARNING" in statuses else ("UNKNOWN" if all(s == "UNKNOWN" for s in statuses) else "HEALTHY"))
    return {"project_id": project_id, "overall": overall, "components": components}


async def compute_handover_result(session: AsyncSession, project_id: str) -> dict:
    """Расчёт готовности к сдаче БЕЗ записи в БД (ТЗ 41-42 ч.2).

    P0-4: вынесено из run_handover_check, чтобы ворота закрытия/override могли
    оценивать блокеры без побочных эффектов (GET-эндпоинт, оценка override).
    run_handover_check использует эту же функцию — результат идентичен.
    """
    truth = await build_project_truth(session, project_id)
    wps = (await session.execute(select(WorkPackage).where(WorkPackage.project_id == project_id))).scalars().all()
    crit_issues = (await session.execute(select(func.count(Issue.id)).where(
        Issue.project_id == project_id, Issue.status.notin_(["CLOSED", "REJECTED", "ACCEPTED_RISK", "RESOLVED"]),
        Issue.severity == "CRITICAL"))).scalar() or 0
    open_changes = 0
    from app.models.projects import ChangeRequest
    open_changes = (await session.execute(select(func.count(ChangeRequest.id)).where(
        ChangeRequest.project_id == project_id, ChangeRequest.status.notin_(["APPROVED", "REJECTED", "CANCELLED", "IMPLEMENTED"])))).scalar() or 0

    docs_total = 4
    docs_present = docs_total - len(truth.documents_missing)
    return handover_scores(truth, docs_total=docs_total, docs_present=docs_present,
                           open_critical_issues=crit_issues, open_changes=open_changes,
                           works_total=len(wps), works_done=sum(1 for w in wps if w.status in ("COMPLETED", "ACCEPTED")),
                           finance_ok=truth.financial["margin"] >= 0)


async def run_handover_check(session: AsyncSession, project_id: str, started_by: str | None = None) -> HandoverCheck:
    """Комплексная проверка готовности к сдаче (ТЗ 41-42 ч.2)."""
    result = await compute_handover_result(session, project_id)
    truth = await build_project_truth(session, project_id)

    check = HandoverCheck(
        project_id=project_id, status="COMPLETED", readiness_status=result["status"],
        scores=result["scores"], overall_score=result["overall"], reasons=result["reasons"],
        blockers=result["reasons"], started_by=started_by,
    )
    session.add(check)
    await session.flush()
    category_map = {"DOCUMENTATION": "DOCUMENTS", "EQUIPMENT": "EQUIPMENT", "EXECUTION": "WORKS",
                    "ISSUES": "ISSUES", "FINANCE": "FINANCE"}
    for dim, score in result["scores"].items():
        status = "UNKNOWN" if score is None else ("PASS" if (score or 0) >= 80 else ("WARNING" if (score or 0) >= 60 else "FAIL"))
        session.add(HandoverCheckItem(
            handover_check_id=check.id, category=category_map.get(dim, dim),
            description=f"{dim}: {score}% " if score is not None else f"{dim}: нет данных",
            status=status,
        ))
    event_type = "HANDOVER_READY" if result["status"] == "READY" else ("HANDOVER_FAILED" if result["status"] == "NOT_READY" else "HANDOVER_CHECK_STARTED")
    await events.emit_event(session, event_type=event_type, entity_type="project", entity_id=project_id,
                            payload={"readiness": result["status"], "scores": result["scores"]})
    await audit.audit(session, entity_type="handover_check", entity_id=check.id, action="CREATE",
                      new_value={"readiness": result["status"], "overall": result["overall"]}, source="WORKER")
    await session.commit()
    return check
