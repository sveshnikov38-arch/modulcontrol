"""Покрытие требований КП и сквозная трассировка RFQ → исполнение (ТЗ §3-§7).

Принципы (строго):
- ТОЛЬКО доказанные связи: QuoteItem.requirement_id (позиция КП, созданная
  «из требований» или явно связанная) и SpecificationItem.source_requirement_id
  (спецификация, унаследовавшая требование), дальше — существующая
  исполнительная цепочка по specification_item_id (заявка → PO → поставка →
  монтаж). Никаких связей по совпадению названий, цен или сумм.
- Классификация требования — только ручная (requirement_classifications);
  автоматическое присваивание обязательности запрещено.
- Покрытие считается на лету из данных (без хранения) → любая новая версия КП
  или новый ответ на уточнение автоматически переотражается в покрытии.
- Сервис read-only: не пишет в БД (ни аудит, ни события, ни бизнес-записи).
- Все выборки фильтруются по organization_id (tenant isolation).
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.commercial import (
    ClarificationRequest,
    Requirement,
    RequirementClassification,
    RequirementExtractLink,
    Rfq,
)
from app.models.procurement import ProcurementRequest, ProcurementRequestItem, PurchaseOrder, PurchaseOrderItem
from app.models.projects import Contract, Project, Specification, SpecificationItem, SpecificationVersion
from app.models.quotes import Quote, QuoteItem, QuoteVersion
from app.models.supply import Delivery, DeliveryItem
from app.models.execution import Act, InstalledEquipment

# --- классификация требования (только ручная) --------------------------------
CLASSIFICATION_VALUES = ("MANDATORY", "DESIRABLE", "ASSUMPTION", "EXCLUSION", "CONFLICT")

# --- статусы покрытия требования версией КП ----------------------------------
COVERED = "COVERED"                            # покрыто доказанной связью + объём
PARTIAL = "PARTIAL"                            # связано частично (по количеству)
NOT_COVERED = "NOT_COVERED"                    # доказанных связей нет
PENDING_CLARIFICATION = "PENDING_CLARIFICATION"  # открыто уточнение клиенту
ASSUMPTION = "ASSUMPTION"                      # принято как явное допущение
EXCLUSION = "EXCLUSION"                        # исключено (основание — note)
CONFLICT_UNRESOLVED = "CONFLICT_UNRESOLVED"    # конфликт не разрешён
# отдельное состояние для связи, требующей ручного сопоставления (HARDENING II §4):
# после повторного извлечения связь прежнее↔новое требование не подтверждена —
# покрытие НЕ утверждается, пока человек не проверит связь в журнале извлечений
NEEDS_MANUAL_MATCH = "NEEDS_MANUAL_MATCH"

# статусы открытого уточнения (не терминальные)
OPEN_CLARIFICATION_STATUSES = ("DRAFT", "APPROVED", "SENT")


async def load_classifications(
    session: AsyncSession, organization_id: str, requirement_ids: list[str],
) -> dict[str, RequirementClassification]:
    if not requirement_ids:
        return {}
    rows = (await session.execute(select(RequirementClassification).where(
        RequirementClassification.organization_id == organization_id,
        RequirementClassification.requirement_id.in_(requirement_ids)))).scalars().all()
    return {c.requirement_id: c for c in rows}


async def load_unresolved_extract_links(
    session: AsyncSession, organization_id: str, requirement_ids: list[str],
) -> dict[str, list[RequirementExtractLink]]:
    """Неподтверждённые связи после повторного извлечения (HARDENING II §3-§4).

    Возвращает словарь requirement_id → список связей со статусом NEEDS_REVIEW,
    где требование участвует любой стороной (старой или новой). Read-only.
    """
    if not requirement_ids:
        return {}
    rows = (await session.execute(select(RequirementExtractLink).where(
        RequirementExtractLink.organization_id == organization_id,
        RequirementExtractLink.status == "NEEDS_REVIEW",
        RequirementExtractLink.old_requirement_id.in_(requirement_ids)
        | RequirementExtractLink.new_requirement_id.in_(requirement_ids)))).scalars().all()
    ids = set(requirement_ids)
    out: dict[str, list[RequirementExtractLink]] = {}
    for lk in rows:
        for rid in (lk.old_requirement_id, lk.new_requirement_id):
            if rid in ids:
                out.setdefault(rid, []).append(lk)
    return out


async def load_open_clarifications(
    session: AsyncSession, organization_id: str, requirement_ids: list[str],
) -> dict[str, list[ClarificationRequest]]:
    """Открытые (не терминальные) уточнения по требованиям."""
    if not requirement_ids:
        return {}
    rows = (await session.execute(select(ClarificationRequest).where(
        ClarificationRequest.organization_id == organization_id,
        ClarificationRequest.requirement_id.in_(requirement_ids),
        ClarificationRequest.status.in_(OPEN_CLARIFICATION_STATUSES)))).scalars().all()
    out: dict[str, list[ClarificationRequest]] = {}
    for c in rows:
        if c.requirement_id:
            out.setdefault(c.requirement_id, []).append(c)
    return out


def _coverage_status(
    requirement: Requirement,
    classification: RequirementClassification | None,
    open_clars: list[ClarificationRequest],
    linked_items: list[QuoteItem],
    unresolved_links: list[RequirementExtractLink] | None = None,
) -> tuple[str, str]:
    """(статус, объяснение). Порядок: явная классификация человека → неподтверждённая
    связь после re-extraction → открытый вопрос → факт связи. Статус отражает
    реальное состояние, а не наличие любой связанной строки."""
    cls = classification.requirement_class if classification else None
    if cls == "EXCLUSION":
        return EXCLUSION, (
            "Исключено из объёма" + (f"; основание: {classification.note}"
                                     if classification and classification.note else "; основание не указано"))
    if cls == "ASSUMPTION":
        return ASSUMPTION, (
            "Принято как явное допущение" + (f"; {classification.note}" if classification and classification.note else ""))
    if cls == "CONFLICT":
        return CONFLICT_UNRESOLVED, "Конфликтующее требование — решение не зафиксировано"
    if unresolved_links:
        return NEEDS_MANUAL_MATCH, (
            f"Связь после повторного извлечения не подтверждена (требует ручной проверки: "
            f"{len(unresolved_links)}) — покрытие не утверждается, пока связь не проверена человеком")
    if open_clars:
        return PENDING_CLARIFICATION, f"Открытых уточнений: {len(open_clars)} — ожидается ответ клиента"
    if not linked_items:
        return NOT_COVERED, "В версии КП нет позиций, связанных с требованием"
    required = float(requirement.quantity) if requirement.quantity is not None else None
    if required is None:
        return COVERED, f"Позиций КП по требованию: {len(linked_items)} (объём требования не задан)"
    qty = sum(float(i.quantity or 0) for i in linked_items)
    if qty + 1e-9 >= required:
        return COVERED, f"Позиции КП покрывают объём: {qty:g} из {required:g} {requirement.unit or ''}".strip()
    return PARTIAL, f"Связано {qty:g} из {required:g} {requirement.unit or ''} — объём не добран"


async def coverage_for_version(session: AsyncSession, organization_id: str, version_id: str) -> dict | None:
    """Покрытие требований конкретной версией КП (read-only).

    Возвращает None, если версия не найдена в организации.
    """
    version = (await session.execute(select(QuoteVersion).where(
        QuoteVersion.id == version_id, QuoteVersion.organization_id == organization_id))).scalars().first()
    if not version:
        return None
    quote = (await session.execute(select(Quote).where(
        Quote.id == version.quote_id, Quote.organization_id == organization_id))).scalars().first()
    if not quote:
        return None

    items = (await session.execute(select(QuoteItem).where(
        QuoteItem.quote_version_id == version.id).order_by(QuoteItem.created_at))).scalars().all()
    linked: dict[str, list[QuoteItem]] = {}
    for it in items:
        if it.requirement_id:
            linked.setdefault(it.requirement_id, []).append(it)

    requirement_ids = list(linked.keys())
    # требования того же RFQ, не попавшие в КП — тоже часть отчёта о покрытии
    rfq: Rfq | None = None
    if quote.rfq_id:
        rfq = (await session.execute(select(Rfq).where(
            Rfq.id == quote.rfq_id, Rfq.organization_id == organization_id))).scalars().first()
    candidates: dict[str, Requirement] = {}
    if rfq:
        for r in (await session.execute(select(Requirement).where(
                Requirement.rfq_id == rfq.id, Requirement.organization_id == organization_id)
                .order_by(Requirement.line_number))).scalars().all():
            candidates[r.id] = r
    for rid in requirement_ids:  # связанные требования из других RFQ (исторически) — показываем честно
        if rid not in candidates:
            r = (await session.execute(select(Requirement).where(
                Requirement.id == rid, Requirement.organization_id == organization_id))).scalars().first()
            if r:
                candidates[rid] = r

    classifications = await load_classifications(session, organization_id, list(candidates.keys()))
    open_clars = await load_open_clarifications(session, organization_id, list(candidates.keys()))
    unresolved_links = await load_unresolved_extract_links(session, organization_id, list(candidates.keys()))

    rows_out: list[dict] = []
    for rid, req in candidates.items():
        cls = classifications.get(rid)
        items_for_req = linked.get(rid, [])
        links_for_req = unresolved_links.get(rid, [])
        status, explanation = _coverage_status(req, cls, open_clars.get(rid, []), items_for_req, links_for_req)
        rows_out.append({
            "requirement_id": rid,
            "line_number": req.line_number,
            "name": req.name,
            "quantity": float(req.quantity) if req.quantity is not None else None,
            "unit": req.unit,
            "status": req.status,
            "superseded": req.status == "SUPERSEDED",
            "requirement_class": cls.requirement_class if cls else None,
            "class_note": cls.note if cls else None,
            "coverage": status,
            "explanation": explanation,
            "open_clarifications": len(open_clars.get(rid, [])),
            "unresolved_extract_links": [
                {"id": lk.id, "basis": lk.basis, "decision": lk.decision, "status": lk.status,
                 "created_at": lk.created_at}
                for lk in links_for_req],
            "linked_items": [
                {"item_id": i.id, "description": i.description, "quantity": float(i.quantity or 0),
                 "unit_price": float(i.unit_price or 0), "total": float(i.total or 0)}
                for i in items_for_req],
            # источник связи: доказанная FK, не текстовое совпадение
            "link_source": "quote_items.requirement_id" if items_for_req else None,
        })

    mandatory = [r for r in rows_out if r["requirement_class"] == "MANDATORY"]
    # NEEDS_MANUAL_MATCH — тоже не покрыто: неподтверждённая связь не даёт права
    # считать обязательное требование закрытым (HARDENING II §4)
    mandatory_uncovered = [r for r in mandatory if r["coverage"] in (NOT_COVERED, PARTIAL, NEEDS_MANUAL_MATCH)]
    mandatory_pending = [r for r in mandatory if r["coverage"] == PENDING_CLARIFICATION]
    return {
        "version_id": version.id,
        "version_number": version.version_number,
        "quote_id": quote.id,
        "rfq_id": quote.rfq_id,
        "rfq_number": rfq.number if rfq else None,
        "requirements_total": len(rows_out),
        "covered_total": sum(1 for r in rows_out if r["coverage"] == COVERED),
        "summary": {
            "mandatory_total": len(mandatory),
            "mandatory_covered": sum(1 for r in mandatory if r["coverage"] == COVERED),
            "mandatory_uncovered": len(mandatory_uncovered),
            "mandatory_pending_clarification": len(mandatory_pending),
            "uncovered_mandatory": [
                {"requirement_id": r["requirement_id"], "name": r["name"], "coverage": r["coverage"],
                 "explanation": r["explanation"]} for r in mandatory_uncovered],
            "pending_clarifications_total": sum(r["open_clarifications"] for r in rows_out),
        },
        "requirements": rows_out,
    }


def _stage(ref: dict | None, *, link: str) -> dict:
    """Этап трассировки: подтверждён (ref) или честное «не подтверждено»."""
    if ref is None:
        return {"confirmed": False, "link": link, "detail": "Подтверждённая связь отсутствует"}
    return {"confirmed": True, "link": link, **ref}


async def traceability_for_rfq(session: AsyncSession, organization_id: str, rfq_id: str) -> list[dict] | None:
    """Сквозная трассировка требований RFQ по доказанным связям (read-only).

    Цепочка: требование → позиции КП (по версиям) → договор → проект →
    спецификация (source_requirement_id) → заявка/PO → поставка (принято) →
    монтаж → акт (только уровень проекта — честная пометка).

    Отсутствующее звено = «не подтверждено» (никаких эвристик по названию/цене).
    Наличие PO не считается исполнением: поставка/приёмка/монтаж показываются
    отдельными этапами со своими статусами.
    """
    rfq = (await session.execute(select(Rfq).where(
        Rfq.id == rfq_id, Rfq.organization_id == organization_id))).scalars().first()
    if not rfq:
        return None
    requirements = (await session.execute(select(Requirement).where(
        Requirement.rfq_id == rfq.id, Requirement.organization_id == organization_id)
        .order_by(Requirement.line_number))).scalars().all()
    if not requirements:
        return []
    req_ids = [r.id for r in requirements]
    classifications = await load_classifications(session, organization_id, req_ids)
    open_clars = await load_open_clarifications(session, organization_id, req_ids)
    unresolved_links = await load_unresolved_extract_links(session, organization_id, req_ids)

    # 1) КП-позиции по требованиям (через версии → КП)
    qi_rows = (await session.execute(
        select(QuoteItem, QuoteVersion, Quote)
        .join(QuoteVersion, QuoteItem.quote_version_id == QuoteVersion.id)
        .join(Quote, QuoteVersion.quote_id == Quote.id)
        .where(QuoteItem.requirement_id.in_(req_ids),
               Quote.organization_id == organization_id,
               Quote.deleted_at.is_(None))
        .order_by(QuoteVersion.version_number))).all()

    # 2) договоры/проекты по этим КП
    quote_ids = list({q.id for _, _, q in qi_rows})
    contracts = {}
    if quote_ids:
        for c in (await session.execute(select(Contract).where(
                Contract.organization_id == organization_id,
                Contract.quote_id.in_(quote_ids)))).scalars().all():
            contracts.setdefault(c.quote_id, []).append(c)
    contract_ids = list({c.id for lst in contracts.values() for c in lst})
    projects_by_contract: dict[str, list[Project]] = {}
    projects_by_quote: dict[str, list[Project]] = {}
    if contract_ids:
        for p in (await session.execute(select(Project).where(
                Project.organization_id == organization_id,
                Project.contract_id.in_(contract_ids), Project.deleted_at.is_(None)))).scalars().all():
            projects_by_contract.setdefault(p.contract_id, []).append(p)
    if quote_ids:
        for p in (await session.execute(select(Project).where(
                Project.organization_id == organization_id,
                Project.quote_id.in_(quote_ids), Project.deleted_at.is_(None)))).scalars().all():
            projects_by_quote.setdefault(p.quote_id, []).append(p)

    # 3) спецификация: позиции с source_requirement_id (доказанная связь)
    spec_items = (await session.execute(
        select(SpecificationItem, SpecificationVersion, Specification)
        .join(SpecificationVersion, SpecificationItem.specification_version_id == SpecificationVersion.id)
        .join(Specification, SpecificationVersion.specification_id == Specification.id)
        .where(SpecificationItem.source_requirement_id.in_(req_ids),
               Specification.organization_id == organization_id))).all()
    spec_item_ids = [si.id for si, _, _ in spec_items]

    # 4) закупка: заявки и PO по этим позициям спецификации
    pr_items: dict[str, list[ProcurementRequestItem]] = {}
    po_items: dict[str, list[PurchaseOrderItem]] = {}
    pr_map: dict[str, ProcurementRequest] = {}
    po_map: dict[str, PurchaseOrder] = {}
    if spec_item_ids:
        for it in (await session.execute(select(ProcurementRequestItem).where(
                ProcurementRequestItem.specification_item_id.in_(spec_item_ids)))).scalars().all():
            pr_items.setdefault(it.specification_item_id, []).append(it)
        for it in (await session.execute(select(PurchaseOrderItem).where(
                PurchaseOrderItem.specification_item_id.in_(spec_item_ids)))).scalars().all():
            po_items.setdefault(it.specification_item_id, []).append(it)
        pr_ids = {it.procurement_request_id for lst in pr_items.values() for it in lst}
        po_ids = {it.purchase_order_id for lst in po_items.values() for it in lst}
        if pr_ids:
            for pr in (await session.execute(select(ProcurementRequest).where(
                    ProcurementRequest.organization_id == organization_id,
                    ProcurementRequest.id.in_(pr_ids)))).scalars().all():
                pr_map[pr.id] = pr
        if po_ids:
            for po in (await session.execute(select(PurchaseOrder).where(
                    PurchaseOrder.organization_id == organization_id,
                    PurchaseOrder.id.in_(po_ids)))).scalars().all():
                po_map[po.id] = po

    # 5) поставки по позициям PO/спецификации (приёмка — отдельный факт)
    delivery_items: dict[str, list[DeliveryItem]] = {}
    delivery_map: dict[str, Delivery] = {}
    if spec_item_ids:
        di_rows = (await session.execute(
            select(DeliveryItem, Delivery)
            .join(Delivery, DeliveryItem.delivery_id == Delivery.id)
            .where(DeliveryItem.specification_item_id.in_(spec_item_ids),
                   Delivery.organization_id == organization_id))).all()
        for di, d in di_rows:
            delivery_items.setdefault(di.specification_item_id, []).append(di)
            delivery_map[d.id] = d

    # 6) монтаж по позициям спецификации
    installed: dict[str, list[InstalledEquipment]] = {}
    if spec_item_ids:
        for ie in (await session.execute(select(InstalledEquipment).where(
                InstalledEquipment.specification_item_id.in_(spec_item_ids),
                InstalledEquipment.organization_id == organization_id))).scalars().all():
            installed.setdefault(ie.specification_item_id, []).append(ie)

    # 7) акты — уровень проекта (связь с позицией контрактом не фиксируется)
    project_ids = list({p.id for lst in projects_by_contract.values() for p in lst} |
                       {p.id for lst in projects_by_quote.values() for p in lst})
    acts_by_project: dict[str, list[Act]] = {}
    if project_ids:
        acts = (await session.execute(select(Act).where(
            Act.organization_id == organization_id,
            Act.project_id.in_(project_ids)))).scalars().all()
        for a in acts:
            acts_by_project.setdefault(a.project_id, []).append(a)

    def quote_side(rid: str) -> tuple[list[dict], list[dict], list[dict]]:
        """(позиции КП, договоры, проекты) требования по доказанным связям."""
        items_out, contracts_out, projects_out = [], [], []
        seen_contracts, seen_projects = set(), set()
        for item, version, quote in qi_rows:
            if item.requirement_id != rid:
                continue
            items_out.append({
                "quote_id": quote.id, "quote_number": quote.number, "quote_status": quote.status,
                "version_id": version.id, "version_number": version.version_number,
                "version_status": version.status,
                "item_id": item.id, "description": item.description,
                "quantity": float(item.quantity or 0)})
            for c in contracts.get(quote.id, []):
                if c.id not in seen_contracts:
                    seen_contracts.add(c.id)
                    contracts_out.append({"id": c.id, "number": c.number, "status": c.status,
                                          "contract_value": float(c.contract_value or 0)})
                for p in projects_by_contract.get(c.id, []):
                    if p.id not in seen_projects:
                        seen_projects.add(p.id)
                        projects_out.append(_project_ref(p))
            for p in projects_by_quote.get(quote.id, []):
                if p.id not in seen_projects:
                    seen_projects.add(p.id)
                    projects_out.append(_project_ref(p))
        return items_out, contracts_out, projects_out

    def _project_ref(p: Project) -> dict:
        acts = acts_by_project.get(p.id, [])
        return {"id": p.id, "number": p.number, "name": p.name, "status": p.status,
                "acts_count": len(acts),
                "acts_note": "Акт фиксируется на уровне проекта/пакета работ — привязка к позиции требованием не подтверждена" if acts else None}

    out: list[dict] = []
    for req in requirements:
        rid = req.id
        items_out, contracts_out, projects_out = quote_side(rid)
        cls = classifications.get(rid)
        spec_rows = [
            {"specification_id": spec.id, "specification_name": spec.name,
             "version_number": sv.version_number, "version_status": sv.status,
             "item_id": si.id, "line_number": si.line_number, "name": si.name,
             "quantity": float(si.quantity or 0), "status": si.status}
            for si, sv, spec in spec_items if si.source_requirement_id == rid]
        # исполнительные этапы — по позициям спецификации этого требования
        spec_ids_req = [s["item_id"] for s in spec_rows]
        procurement_out, po_out, delivery_out, install_out = [], [], [], []
        for sid in spec_ids_req:
            for it in pr_items.get(sid, []):
                pr = pr_map.get(it.procurement_request_id)
                if pr:
                    procurement_out.append({"id": pr.id, "number": pr.number, "status": pr.status,
                                            "quantity": float(it.quantity or 0), "spec_item_id": sid})
            for it in po_items.get(sid, []):
                po = po_map.get(it.purchase_order_id)
                if po:
                    ordered, received = float(it.quantity or 0), float(it.received_quantity or 0)
                    po_out.append({"id": po.id, "number": po.number, "status": po.status,
                                   "ordered_quantity": ordered, "received_quantity": received,
                                   "spec_item_id": sid})
            for di in delivery_items.get(sid, []):
                d = delivery_map.get(di.delivery_id)
                if d:
                    delivery_out.append({
                        "id": d.id, "number": d.number, "status": d.status,
                        "delivered_quantity": float(di.delivered_quantity or 0),
                        "accepted_quantity": float(di.accepted_quantity or 0),
                        "rejected_quantity": float(di.rejected_quantity or 0),
                        "spec_item_id": sid})
            for ie in installed.get(sid, []):
                install_out.append({"id": ie.id, "status": ie.status,
                                    "verification_status": ie.verification_status,
                                    "quantity": float(ie.quantity or 0), "spec_item_id": sid})

        # статусы исполнения — честные, без подмены «PO = исполнено»
        accepted_qty = sum(d["accepted_quantity"] for d in delivery_out)
        delivered_qty = sum(d["delivered_quantity"] for d in delivery_out)
        ordered_qty = sum(p["ordered_quantity"] for p in po_out)
        execution = {
            "ordered_quantity": ordered_qty,
            "delivered_quantity": delivered_qty,
            "accepted_quantity": accepted_qty,
            "installed_quantity": sum(i["quantity"] for i in install_out),
            "delivery_confirmed": bool(delivery_out) and any(d["status"] in ("ACCEPTED", "PARTIALLY_ACCEPTED") for d in delivery_out),
            "stages": {
                "procurement_request": _stage(procurement_out[0] if procurement_out else None, link="ProcurementRequestItem.specification_item_id"),
                "purchase_order": _stage(po_out[0] if po_out else None, link="PurchaseOrderItem.specification_item_id"),
                "delivery": _stage(delivery_out[0] if delivery_out else None, link="DeliveryItem.specification_item_id"),
                "installation": _stage(install_out[0] if install_out else None, link="InstalledEquipment.specification_item_id"),
            },
        }

        open_c = open_clars.get(rid, [])
        links_c = unresolved_links.get(rid, [])
        out.append({
            "requirement_id": rid,
            "line_number": req.line_number,
            "name": req.name,
            "quantity": float(req.quantity) if req.quantity is not None else None,
            "unit": req.unit,
            "status": req.status,
            "confidence": req.confidence,
            "requirement_class": cls.requirement_class if cls else None,
            "class_note": cls.note if cls else None,
            "superseded": req.status == "SUPERSEDED",
            "unresolved_extract_links": [
                {"id": lk.id, "basis": lk.basis, "decision": lk.decision, "status": lk.status,
                 "other_requirement_id": (lk.new_requirement_id if lk.old_requirement_id == rid
                                          else lk.old_requirement_id),
                 "created_at": lk.created_at}
                for lk in links_c],
            "source": {
                "document_id": req.source_document_id,
                "document_version_id": req.source_document_version_id,
                "page": req.source_page,
                "fragment": req.source_fragment,
            },
            "open_clarifications": [
                {"id": c.id, "question": c.question, "status": c.status, "priority": c.priority}
                for c in open_c],
            "quote_items": items_out,
            "contracts": contracts_out,
            "projects": projects_out,
            "specification_items": spec_rows,
            "procurement_requests": procurement_out,
            "purchase_orders": po_out,
            "deliveries": delivery_out,
            "installed": install_out,
            "execution": execution,
            # резюме: какие звенья не подтверждены (для Project Truth/UI)
            "unconfirmed_stages": [
                stage for stage, ref in execution["stages"].items() if not ref["confirmed"]],
        })
    return out


async def uncovered_mandatory_for_quote(
    session: AsyncSession, organization_id: str, quote: Quote, version_id: str | None,
) -> list[dict]:
    """Краткий список непокрытых обязательных требований для pre-send чеклиста.

    version_id=None → последняя версия. Возвращает [] если RFQ не связан или
    обязательных требований нет.
    """
    vid = version_id
    if vid is None:
        v = (await session.execute(select(QuoteVersion).where(
            QuoteVersion.quote_id == quote.id)
            .order_by(QuoteVersion.version_number.desc()).limit(1))).scalars().first()
        if not v:
            return []
        vid = v.id
    report = await coverage_for_version(session, organization_id, vid)
    if not report:
        return []
    return report["summary"]["uncovered_mandatory"]
