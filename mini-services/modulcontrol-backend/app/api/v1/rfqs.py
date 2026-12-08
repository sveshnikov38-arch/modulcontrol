"""RFQ API: анализ AI, требования, уточнения, переходы, импорт из Excel/email (ТЗ 5.13-5.14, 8.6, 8 ч.2 модуль 8, 9 ч.2)."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service, events
from app.core.context import AuthContext, get_auth
from app.core.db import get_session, utcnow
from app.core.envelope import accepted, ok
from app.core.errors import BusinessRuleBlocked, ConflictError, NotFound, ValidationFailed
from app.core.jobs import enqueue
from app.domain import workflows
from app.models.commercial import (
    ClarificationAnswer,
    ClarificationRequest,
    Client,
    Requirement,
    RequirementClassification,
    RequirementExtractLink,
    RequirementParameter,
    Rfq,
)
from app.models.equipment import Equipment
from app.models.integrations import EmailMessage
from app.services import clarification_apply_service as cas
from app.services import requirement_coverage_service as rcs
from app.services import rfq_qualification_service as rfq_qual
from app.services.rfq_import import (
    create_rfq_from_rows,
    parse_rfq_email_text,
    parse_rfq_excel,
)

router = APIRouter()


def _rfq_active_filter():
    """Фильтр soft delete для Rfq (ТЗ 9.57). Колонка deleted_at добавляется параллельной
    задачей — фильтр включается автоматически, как только колонка появится в модели."""
    col = getattr(Rfq, "deleted_at", None)
    return col.is_(None) if col is not None else None


async def _rfq_or_404(session: AsyncSession, auth: AuthContext, rfq_id: str) -> Rfq:
    query = select(Rfq).where(Rfq.id == rfq_id, Rfq.organization_id == auth.organization_id)
    active = _rfq_active_filter()
    if active is not None:
        query = query.where(active)  # удалённые RFQ недоступны (как в crud.get_item)
    rfq = (await session.execute(query)).scalars().first()
    if not rfq:
        raise NotFound("RFQ не найден")
    return rfq


class TransitionIn(BaseModel):
    to_status: str
    reason: str | None = None


# --- Импорт RFQ из Excel и email (ТЗ 8 ч.2 модуль 8: «создать из email», «импортировать из Excel») ---

@router.post("/import-excel")
async def import_rfq_excel(
    file: UploadFile = File(...),
    client_id: str | None = Form(None),
    title: str | None = Form(None),
    session: AsyncSession = Depends(get_session),
    auth: AuthContext = Depends(get_auth),
):
    """RFQ из Excel: заголовок распознаётся гибко (наименование/кол-во/ед./артикул/модель/цена/примечание),
    на каждую строку создаётся Requirement. Права — как у POST /rfqs (rfq.create)."""
    auth.require("rfq.create")
    content = await file.read()
    if not content:
        raise ValidationFailed("Файл пуст")
    try:
        rows = parse_rfq_excel(content)
    except Exception as exc:  # некорректный/не-Excel файл
        raise ValidationFailed(f"Не удалось прочитать Excel-файл: {type(exc).__name__}") from exc
    if not rows:
        raise ValidationFailed(
            "Позиции не распознаны: нужна строка заголовка с колонкой «Наименование»/«Название»/«name»/«Позиция»")
    valid = [r for r in rows if r["name"]]
    skipped = [{"row": r["row"], "reason": "не распознано наименование"} for r in rows if not r["name"]]
    if not valid:
        raise ValidationFailed("В файле нет ни одной строки с наименованием позиции")

    if client_id:
        client = (await session.execute(select(Client).where(
            Client.id == client_id, Client.organization_id == auth.organization_id))).scalars().first()
        if not client:
            raise ValidationFailed("Клиент не найден в организации")

    file_name = file.filename or "upload.xlsx"
    source_fragment_rows = [{**r, "source_fragment": f"Excel: строка {r['row']}"} for r in valid]
    rfq, requirements = await create_rfq_from_rows(
        session, auth, source_fragment_rows,
        title=title or f"Импорт из Excel: {file_name}",
        source_channel="IMPORT",
        description=f"Импорт из Excel ({file_name}): {len(valid)} позиций",
        client_id=client_id,
    )
    await session.commit()
    return ok({"rfq_id": rfq.id, "rfq_number": rfq.number,
               "imported_count": len(requirements), "skipped": skipped})


class RfqFromEmailIn(BaseModel):
    email_id: str
    client_id: str | None = None
    title: str | None = None


@router.post("/from-email")
async def rfq_from_email(
    body: RfqFromEmailIn,
    session: AsyncSession = Depends(get_session),
    auth: AuthContext = Depends(get_auth),
):
    """RFQ из письма: строки с количеством («5 шт», «100 м», «3 компл.») → Requirements;
    источник фиксируется: source_channel=EMAIL, description=«Из письма: <subject>» (ТЗ 12.10-12.13)."""
    auth.require("rfq.create")
    email = (await session.execute(select(EmailMessage).where(
        EmailMessage.id == body.email_id,
        EmailMessage.organization_id == auth.organization_id))).scalars().first()
    if not email:
        raise NotFound("Письмо не найдено")
    rows = parse_rfq_email_text(email.body_text or "")
    if not rows:
        raise ValidationFailed("В тексте письма не найдено позиций с количеством (шт/pcs/ед/м/м²/компл)")
    if body.client_id:
        client = (await session.execute(select(Client).where(
            Client.id == body.client_id, Client.organization_id == auth.organization_id))).scalars().first()
        if not client:
            raise ValidationFailed("Клиент не найден в организации")

    subject = email.subject or "без темы"
    source_fragment_rows = [{**r, "source_fragment": f"Письмо «{subject}»: строка {r['row']}"} for r in rows]
    rfq, requirements = await create_rfq_from_rows(
        session, auth, source_fragment_rows,
        title=body.title or subject[:255],
        source_channel="EMAIL",
        description=f"Из письма: {subject}",
        client_id=body.client_id,
    )
    # письмо связываем с созданным RFQ и помечаем обработанным (ТЗ 8.24, 8.27)
    email.entity_type, email.entity_id = "rfq", rfq.id
    email.status = "PROCESSED"
    await session.commit()
    return ok({"rfq_id": rfq.id, "rfq_number": rfq.number, "imported_count": len(requirements)})


@router.post("/{rfq_id}/transition")
async def transition_rfq(rfq_id: str, body: TransitionIn,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Легальный переход статуса RFQ по статус-машине (ТЗ 10.63).

    P0-8: требования перехода (permission) проверяются ЕДИНОобразно с generic
    PATCH (workflow_entity=RFQ): NEGOTIATION→WON требует quote.approve. Событие
    RFQ_STATUS_CHANGED — то же, что эмитит PATCH-путь (паритет следа).
    """
    auth.require("rfq.update")
    rfq = await _rfq_or_404(session, auth, rfq_id)
    if not workflows.can_transition("RFQ", rfq.status, body.to_status):
        raise ValidationFailed(workflows.transition_denied_message("RFQ", rfq.status, body.to_status))
    requirements = workflows.transition_requirements("RFQ", rfq.status, body.to_status)
    if requirements.get("permission"):
        auth.require(requirements["permission"])
    # GAP-001 (ТЗ 10.22): ворота квалификации RFQ. При неактивной квалификации
    # переход разрешён без изменений поведения; блокировки — только в режиме
    # BLOCK по подтверждённым правилам (client_blacklist / INCOMPLETE_RFQ →
    # QUOTATION). Тот же гейт — в generic PATCH (lifecycle_service).
    gate = await rfq_qual.gate_transition(session, auth.organization_id, rfq, body.to_status)
    if gate.get("blocked"):
        raise BusinessRuleBlocked(
            "Переход RFQ заблокирован квалификацией (ТЗ 10.22): "
            + ", ".join(gate.get("codes") or []),
            details={"entity": "rfq", "rfq_id": rfq.id, "number": rfq.number,
                     "current_state": rfq.status, "requested_state": body.to_status,
                     "codes": gate.get("codes") or [],
                     "findings": gate.get("findings") or [],
                     "mode": gate.get("mode"),
                     "required_action": "устраните причину квалификации или настройте режим WARN"})
    old = rfq.status
    rfq.status = body.to_status
    await events.emit_event(session, event_type="RFQ_STATUS_CHANGED", entity_type="rfq",
                            entity_id=rfq.id,
                            payload={"from": old, "to": body.to_status, "number": rfq.number},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="rfq", entity_id=rfq.id, action="TRANSITION",
                              old_value={"status": old}, new_value={"status": body.to_status, "reason": body.reason},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": rfq.id, "status": rfq.status})


@router.post("/{rfq_id}/analyze",
             responses={202: {"description": "Принято в обработку (ТЗ 5.5): {job_id, status}"}})
async def analyze_rfq(rfq_id: str, session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """AI RFQ Processing: 202 + job (ТЗ 9 ч.2, 5.13)."""
    auth.require("rfq.analyze")
    await _rfq_or_404(session, auth, rfq_id)
    from app.core.billing import enforce_limit_by_org_id

    await enforce_limit_by_org_id(session, auth.organization_id, "ai_runs_month")
    job = await enqueue(session, job_type="AI_ANALYSIS", queue="ai",
                        payload={"agent_code": "RFQ_ANALYZER", "task_type": "RFQ_ANALYSIS",
                                 "entity_type": "rfq", "entity_id": rfq_id, "requested_by": auth.user_id},
                        organization_id=auth.organization_id)
    await session.commit()
    return accepted(job.id)


@router.get("/{rfq_id}/qualification")
async def rfq_qualification_status(rfq_id: str, session: AsyncSession = Depends(get_session),
                                   auth: AuthContext = Depends(get_auth)):
    """Состояние Qualification RFQ для конкретной заявки (GAP-001, ТЗ 10.22).

    Честное отображение: когда квалификация организации не настроена, ответ
    содержит config.state=NOT_CONFIGURED и active=false — интерфейс НЕ показывает
    активную квалификацию, которой нет. Оценка детерминированная (правила Rules
    Engine над фактами); исполнения действий/записей здесь нет (read-only).
    Данные только своей организации (rfq.organization_id = auth.organization_id).
    """
    auth.require("rfq.read")
    rfq = await _rfq_or_404(session, auth, rfq_id)
    return ok(await rfq_qual.evaluate_rfq(session, auth.organization_id, rfq))


@router.get("/{rfq_id}/requirements")
async def list_requirements(rfq_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    auth.require("rfq.read")
    await _rfq_or_404(session, auth, rfq_id)
    rows = (await session.execute(select(Requirement).where(Requirement.rfq_id == rfq_id).order_by(Requirement.line_number))).scalars().all()
    req_ids = [r.id for r in rows]
    # классификация + открытые уточнения + неподтверждённые связи — батчево, без N+1 (read-only)
    classifications = await rcs.load_classifications(session, auth.organization_id, req_ids)
    open_clars = await rcs.load_open_clarifications(session, auth.organization_id, req_ids)
    unresolved_links = await rcs.load_unresolved_extract_links(session, auth.organization_id, req_ids)
    result = []
    for r in rows:
        params = (await session.execute(select(RequirementParameter).where(RequirementParameter.requirement_id == r.id))).scalars().all()
        matched = None
        if r.matched_equipment_id:
            eq = (await session.execute(select(Equipment).where(Equipment.id == r.matched_equipment_id))).scalars().first()
            if eq:
                matched = {"id": eq.id, "name": eq.name, "part_number": eq.part_number,
                           "default_price": float(eq.default_price or 0), "currency": eq.default_currency}
        cls = classifications.get(r.id)
        clars = open_clars.get(r.id, [])
        links = unresolved_links.get(r.id, [])
        result.append({
            "id": r.id, "line_number": r.line_number, "name": r.name, "manufacturer": r.manufacturer,
            "model": r.model, "article": r.article, "quantity": r.quantity, "unit": r.unit,
            "status": r.status, "confidence": r.confidence, "matched_equipment_id": r.matched_equipment_id,
            "matched_equipment": matched,
            "source_document_id": r.source_document_id,
            "source_document_version_id": r.source_document_version_id,
            "source_page": r.source_page,
            "source_fragment": r.source_fragment,
            "requirement_class": cls.requirement_class if cls else None,
            "class_note": cls.note if cls else None,
            # MASTER SPEC S7: матрица требований — приоритет и комментарий ответственного
            "priority": r.priority,
            "owner_comment": r.owner_comment,
            "open_clarifications": len(clars),
            "unresolved_extract_links": [
                {"id": lk.id, "basis": lk.basis, "decision": lk.decision, "status": lk.status,
                 "other_requirement_id": (lk.new_requirement_id if lk.old_requirement_id == r.id
                                          else lk.old_requirement_id)}
                for lk in links],
            "parameters": [{"name": p.parameter_name, "value": p.value_text or p.value_numeric,
                            "unit": p.value_unit, "status": p.status} for p in params],
        })
    return ok(result)


class RequirementPatchIn(BaseModel):
    """Ручная правка требования. requirement_class присваивается ТОЛЬКО человеком
    (право requirement.update + аудит old→new); автоматическая классификация
    по тексту/AI запрещена. note — подтверждённое основание (допущение/исключение).
    MASTER SPEC S7 (ТЗ 12 ч.2): priority (1..5) и owner_comment — матрица
    требований, заполняются ТОЛЬКО человеком (AI не пишет)."""
    name: str | None = None
    description: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    article: str | None = None
    quantity: float | None = None
    unit: str | None = None
    deadline: str | None = None  # ISO дата
    requirement_class: str | None = None  # MANDATORY|DESIRABLE|ASSUMPTION|EXCLUSION|CONFLICT
    class_note: str | None = None
    priority: int | None = None  # 1..5; вне диапазона — 422
    owner_comment: str | None = None


async def _requirement_or_404(session: AsyncSession, auth: AuthContext, rfq_id: str, requirement_id: str) -> Requirement:
    req = (await session.execute(select(Requirement).where(
        Requirement.id == requirement_id, Requirement.rfq_id == rfq_id,
        Requirement.organization_id == auth.organization_id))).scalars().first()
    if not req:
        raise NotFound("Требование не найдено")
    return req


@router.patch("/{rfq_id}/requirements/{requirement_id}")
async def patch_requirement(rfq_id: str, requirement_id: str, body: RequirementPatchIn,
                            session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Правка требования и его классификации человеком (ТЗ §3-§4).

    Все изменения — с аудит old→new; история сохраняется (audit_logs +
    updated_at). Удаление требования не предусмотрено: требование — часть
    истории RFQ/КП/проекта (ТЗ §9.20).
    """
    auth.require("requirement.update")
    await _rfq_or_404(session, auth, rfq_id)
    req = await _requirement_or_404(session, auth, rfq_id, requirement_id)
    old: dict = {"name": req.name, "description": req.description, "quantity": req.quantity,
                 "unit": req.unit, "status": req.status}
    changes: dict = {}
    if body.name is not None:
        if not body.name.strip():
            raise ValidationFailed("Наименование требования не может быть пустым")
        req.name = body.name.strip()
        changes["name"] = req.name
    if body.description is not None:
        req.description = body.description
        changes["description"] = req.description
    if body.manufacturer is not None:
        req.manufacturer = body.manufacturer
    if body.model is not None:
        req.model = body.model
    if body.article is not None:
        req.article = body.article
    if body.quantity is not None:
        if body.quantity < 0:
            raise ValidationFailed("Количество не может быть отрицательным")
        req.quantity = body.quantity
        changes["quantity"] = body.quantity
    if body.unit is not None:
        req.unit = body.unit
    if body.deadline is not None:
        from datetime import date as _date

        try:
            req.deadline = _date.fromisoformat(body.deadline)
        except ValueError as exc:
            raise ValidationFailed("deadline: ожидается ISO-дата (ГГГГ-ММ-ДД)") from exc
    if body.deadline is not None:
        changes["deadline"] = body.deadline
    # MASTER SPEC S7: приоритет/комментарий ответственного — только человек, с аудитом
    if body.priority is not None:
        if not 1 <= body.priority <= 5:
            raise ValidationFailed("priority: допустимо 1..5", details={"priority": body.priority})
        req.priority = body.priority
        changes["priority"] = body.priority
    if body.owner_comment is not None:
        req.owner_comment = body.owner_comment.strip() or None
        changes["owner_comment"] = req.owner_comment

    cls_row = (await session.execute(select(RequirementClassification).where(
        RequirementClassification.organization_id == auth.organization_id,
        RequirementClassification.requirement_id == req.id))).scalars().first()
    old_class = cls_row.requirement_class if cls_row else None
    if body.requirement_class is not None:
        if body.requirement_class not in rcs.CLASSIFICATION_VALUES:
            raise ValidationFailed(
                f"requirement_class: допустимо {' / '.join(rcs.CLASSIFICATION_VALUES)}")
        if cls_row is None:
            cls_row = RequirementClassification(
                organization_id=auth.organization_id, requirement_id=req.id,
                requirement_class=body.requirement_class, note=body.class_note,
                updated_by=auth.user_id)
            session.add(cls_row)
        else:
            cls_row.requirement_class = body.requirement_class
            if body.class_note is not None:
                cls_row.note = body.class_note
            cls_row.updated_by = auth.user_id
        changes["requirement_class"] = {"from": old_class, "to": body.requirement_class}
    elif body.class_note is not None and cls_row is not None:
        cls_row.note = body.class_note
        changes["class_note"] = body.class_note

    await audit_service.audit(
        session, entity_type="requirement", entity_id=req.id, action="UPDATE",
        old_value=old, new_value=changes or {"note": "без изменений полей"},
        organization_id=auth.organization_id)
    await session.commit()
    return ok({
        "id": req.id, "name": req.name, "quantity": req.quantity, "unit": req.unit,
        "status": req.status,
        "requirement_class": cls_row.requirement_class if cls_row else None,
        "class_note": cls_row.note if cls_row else None,
    })


class RequirementTransitionIn(BaseModel):
    to_status: str
    reason: str | None = None


@router.post("/{rfq_id}/requirements/{requirement_id}/transition")
async def transition_requirement(rfq_id: str, requirement_id: str, body: RequirementTransitionIn,
                                 session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    """Ручной переход статуса требования по статус-машине REQUIREMENT (ТЗ §5.9:
    безопасный ручной переход через существующие permissions и state machine)."""
    auth.require("requirement.update")
    await _rfq_or_404(session, auth, rfq_id)
    req = await _requirement_or_404(session, auth, rfq_id, requirement_id)
    if not workflows.can_transition("REQUIREMENT", req.status, body.to_status):
        raise ValidationFailed(
            f"Недопустимый переход требования: {req.status} → {body.to_status}")
    old = req.status
    req.status = body.to_status
    await audit_service.audit(
        session, entity_type="requirement", entity_id=req.id, action="TRANSITION",
        old_value={"status": old}, new_value={"status": body.to_status, "reason": body.reason},
        organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": req.id, "status": req.status})


@router.get("/{rfq_id}/requirements/traceability")
async def requirement_traceability(rfq_id: str, session: AsyncSession = Depends(get_session),
                                   auth: AuthContext = Depends(get_auth)):
    """Сквозная трассировка требований RFQ (read-only, только доказанные связи;
    отсутствующие звенья — честное «не подтверждено», ТЗ §7)."""
    auth.require("rfq.read")
    await _rfq_or_404(session, auth, rfq_id)
    rows = await rcs.traceability_for_rfq(session, auth.organization_id, rfq_id)
    return ok({"rfq_id": rfq_id, "requirements": rows or []})


class ManualMatchIn(BaseModel):
    equipment_id: str


@router.post("/{rfq_id}/requirements/{requirement_id}/match")
async def manual_match(rfq_id: str, requirement_id: str, body: ManualMatchIn,
                       session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    """Ручное подтверждение подбора менеджером (ТЗ 5.15): финальное решение — за человеком."""
    auth.require("requirement.update")
    await _rfq_or_404(session, auth, rfq_id)
    req = (await session.execute(select(Requirement).where(
        Requirement.id == requirement_id, Requirement.rfq_id == rfq_id,
        Requirement.organization_id == auth.organization_id))).scalars().first()
    if not req:
        raise NotFound("Требование не найдено")
    eq = (await session.execute(select(Equipment).where(
        Equipment.id == body.equipment_id, Equipment.organization_id == auth.organization_id,
        Equipment.deleted_at.is_(None)))).scalars().first()
    if not eq:
        raise NotFound("Оборудование не найдено в каталоге")
    req.matched_equipment_id = eq.id
    req.status = "MATCHED"
    req.confidence = 1.0  # подтверждено человеком — выше любой AI-оценки (ТЗ 11.26)
    await audit_service.audit(session, entity_type="requirement", entity_id=req.id, action="MANUAL_MATCH",
                              new_value={"equipment_id": eq.id, "equipment_name": eq.name},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": req.id, "status": req.status, "matched_equipment_id": req.matched_equipment_id})


@router.post("/{rfq_id}/requirements/extract")
async def extract_requirements(rfq_id: str, session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    """AI extraction: 202 + job (ТЗ 5.14). Запускает DOCUMENT_ANALYZER по последнему
    документу, привязанному к RFQ (сам RFQ документом не является)."""
    auth.require("rfq.analyze")
    await _rfq_or_404(session, auth, rfq_id)
    from app.models.documents import Document

    doc = (await session.execute(select(Document).where(
        Document.organization_id == auth.organization_id,
        Document.entity_type.in_(["RFQ", "rfq"]),
        Document.entity_id == rfq_id,
    ).order_by(Document.created_at.desc()).limit(1))).scalars().first()
    if not doc:
        raise ValidationFailed("Сначала загрузите документ в карточку RFQ")
    job = await enqueue(session, job_type="AI_ANALYSIS", queue="ai",
                        payload={"agent_code": "DOCUMENT_ANALYZER", "task_type": "REQUIREMENT_EXTRACTION",
                                 "entity_type": "document", "entity_id": doc.id, "requested_by": auth.user_id},
                        organization_id=auth.organization_id)
    await session.commit()
    return accepted(job.id)


@router.get("/{rfq_id}/extract-links")
async def list_extract_links(rfq_id: str, status: str | None = None,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """История извлечений: журнал сопоставления прежних и новых требований
    (HARDENING II §3, requirement_extract_links — append-only).

    Каждая попытка сопоставления: основание (basis), результат (decision),
    статус (AUTO_CONFIRMED / NEEDS_REVIEW / CONFIRMED / REJECTED), старое и
    новое требование, что сравнивалось (detail). Неоднозначные связи
    (NEEDS_REVIEW) ожидают ручной проверки человеком.
    """
    auth.require("rfq.read")
    await _rfq_or_404(session, auth, rfq_id)
    q = select(RequirementExtractLink).where(
        RequirementExtractLink.rfq_id == rfq_id,
        RequirementExtractLink.organization_id == auth.organization_id)
    if status:
        q = q.where(RequirementExtractLink.status == status.upper())
    rows = (await session.execute(q.order_by(RequirementExtractLink.created_at))).scalars().all()
    link_req_ids = sorted({r for lk in rows
                           for r in (lk.old_requirement_id, lk.new_requirement_id) if r})
    names: dict[str, dict] = {}
    if link_req_ids:
        for r in (await session.execute(select(Requirement).where(
                Requirement.id.in_(link_req_ids),
                Requirement.organization_id == auth.organization_id))).scalars().all():
            names[r.id] = {"name": r.name, "line_number": r.line_number, "status": r.status}
    out = []
    for lk in rows:
        try:
            detail = json.loads(lk.detail) if lk.detail else None
        except (ValueError, TypeError):
            detail = lk.detail
        out.append({
            "id": lk.id, "rfq_id": lk.rfq_id,
            "source_document_id": lk.source_document_id,
            "source_document_version_id": lk.source_document_version_id,
            "old_requirement_id": lk.old_requirement_id,
            "new_requirement_id": lk.new_requirement_id,
            "old_requirement": names.get(lk.old_requirement_id),
            "new_requirement": names.get(lk.new_requirement_id),
            "basis": lk.basis, "decision": lk.decision, "status": lk.status,
            "detail": detail, "reviewed_by": lk.reviewed_by, "reviewed_at": lk.reviewed_at,
            "created_at": lk.created_at,
        })
    return ok(out)


class ExtractLinkReviewIn(BaseModel):
    action: str  # CONFIRM | REJECT
    note: str | None = None


@router.post("/extract-links/{link_id}/review")
async def review_extract_link(link_id: str, body: ExtractLinkReviewIn,
                              session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Ручная проверка неоднозначной связи после повторного извлечения (ТЗ §3).

    CONFIRM — человек подтверждает связь прежнее↔новое требование:
      открытые уточнения и классификация переносятся на новое требование
      (до подтверждения НЕ переносятся — ТЗ §3), прежнее требование остаётся
      доступным (SUPERSEDED) с подтверждённым преемником. Позиции существующих
      версий КП и спецификаций НЕ перепривязываются автоматически (старые
      версии КП не изменяются) — связь позиций при необходимости обновляется
      штатным PATCH позиции текущей версии.

    REJECT — связь отклоняется. Для SUPERSEDED_NO_COUNTERPART требование
    возвращается в работу (SUPERSEDED → EXTRACTED, штатный переход).

    Право requirement.update, аудит old→new.
    """
    auth.require("requirement.update")
    lk = (await session.execute(select(RequirementExtractLink).where(
        RequirementExtractLink.id == link_id,
        RequirementExtractLink.organization_id == auth.organization_id))).scalars().first()
    if not lk:
        raise NotFound("Связь извлечения не найдена")
    if lk.status != "NEEDS_REVIEW":
        raise ConflictError(
            f"Связь уже обработана (статус {lk.status}) — повторная проверка не требуется")
    if body.action not in ("CONFIRM", "REJECT"):
        raise ValidationFailed("action: допустимо CONFIRM | REJECT")

    moved: list[str] = []
    old_status, new_status = lk.status, ("CONFIRMED" if body.action == "CONFIRM" else "REJECTED")
    lk.status = new_status
    lk.reviewed_by = auth.user_id
    lk.reviewed_at = utcnow()

    if body.action == "CONFIRM":
        # подтверждение связи прежнее↔новое: переносим только то, что меняет
        # смысл текущего требования (уточнения, классификация) — с аудитом
        if lk.old_requirement_id and lk.new_requirement_id and lk.old_requirement_id != lk.new_requirement_id:
            old_req = (await session.execute(select(Requirement).where(
                Requirement.id == lk.old_requirement_id,
                Requirement.organization_id == auth.organization_id))).scalars().first()
            new_req = (await session.execute(select(Requirement).where(
                Requirement.id == lk.new_requirement_id,
                Requirement.organization_id == auth.organization_id))).scalars().first()
            if old_req and new_req:
                # 1) открытые уточнения следуют за подтверждённой связью
                open_clars = (await session.execute(select(ClarificationRequest).where(
                    ClarificationRequest.organization_id == auth.organization_id,
                    ClarificationRequest.requirement_id == old_req.id,
                    ClarificationRequest.status.in_(rcs.OPEN_CLARIFICATION_STATUSES)))).scalars().all()
                for cr in open_clars:
                    cr.requirement_id = new_req.id
                    moved.append(f"clarification:{cr.id}")
                # 2) классификация человека переносится, если у нового нет своей
                cls_old = (await session.execute(select(RequirementClassification).where(
                    RequirementClassification.organization_id == auth.organization_id,
                    RequirementClassification.requirement_id == old_req.id))).scalars().first()
                cls_new = (await session.execute(select(RequirementClassification).where(
                    RequirementClassification.organization_id == auth.organization_id,
                    RequirementClassification.requirement_id == new_req.id))).scalars().first()
                if cls_old and not cls_new:
                    cls_old.requirement_id = new_req.id
                    cls_old.updated_by = auth.user_id
                    moved.append(f"classification:{cls_old.id}")
                # 3) MASTER SPEC S7 (группа C, ТЗ 11 ч.2 «обновляются связанные КП»):
                #    позиции ТЕКУЩИХ (последних) версий КП этого RFQ следуют за
                #    подтверждённой связью прежнее→новое требование. Исторические
                #    версии не изменяются (D-решение). Аудит перечисляет позиции.
                from app.models.quotes import Quote, QuoteItem, QuoteVersion

                latest_vn = (
                    select(QuoteVersion.quote_id,
                           func.max(QuoteVersion.version_number).label("vn"))
                    .join(Quote, Quote.id == QuoteVersion.quote_id)
                    .where(Quote.rfq_id == old_req.rfq_id)
                    .group_by(QuoteVersion.quote_id)
                ).subquery()
                current_version_ids = select(QuoteVersion.id).join(
                    latest_vn,
                    (QuoteVersion.quote_id == latest_vn.c.quote_id)
                    & (QuoteVersion.version_number == latest_vn.c.vn))
                qi_rows = (await session.execute(select(QuoteItem).where(
                    QuoteItem.requirement_id == old_req.id,
                    QuoteItem.quote_version_id.in_(current_version_ids)))).scalars().all()
                for qi in qi_rows:
                    qi.requirement_id = new_req.id
                    moved.append(f"quote_item:{qi.id}")
    elif body.action == "REJECT":
        # отклонение списания: требование без преемника возвращается в работу
        if lk.old_requirement_id and not lk.new_requirement_id \
                and lk.decision == "SUPERSEDED_NO_COUNTERPART":
            old_req = (await session.execute(select(Requirement).where(
                Requirement.id == lk.old_requirement_id,
                Requirement.organization_id == auth.organization_id))).scalars().first()
            if old_req and old_req.status == "SUPERSEDED" and \
                    workflows.can_transition("REQUIREMENT", "SUPERSEDED", "EXTRACTED"):
                old_req.status = "EXTRACTED"
                await audit_service.audit(
                    session, entity_type="requirement", entity_id=old_req.id, action="TRANSITION",
                    old_value={"status": "SUPERSEDED"},
                    new_value={"status": "EXTRACTED", "reason": "связь SUPERSEDED_NO_COUNTERPART "
                               "отклонена проверкой"},
                    organization_id=auth.organization_id)
                moved.append(f"requirement:{old_req.id}:EXTRACTED")

    await audit_service.audit(
        session, entity_type="requirement_extract_link", entity_id=lk.id, action=body.action,
        old_value={"status": old_status},
        new_value={"status": new_status, "basis": lk.basis, "decision": lk.decision,
                   "old_requirement_id": lk.old_requirement_id,
                   "new_requirement_id": lk.new_requirement_id,
                   "moved": moved, "note": body.note},
        organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": lk.id, "status": lk.status, "moved": moved})


@router.get("/{rfq_id}/clarifications")
async def list_clarifications(rfq_id: str, session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Уточнения RFQ с полной историей ответов (append-only clarification_answers,
    ТЗ §5.3-§5.4: вопрос, ответ, автор, время, источник) и результатами
    обработки каждого ответа (requirement_answer_applications, C1-b/C1-c):
    статус применения, снимки до/после (требование/подбор/покрытие), причина,
    связанные сущности и ФАКТИЧЕСКИЙ статус повторного анализа (по Job —
    успешное применение не выдаётся за выполненный анализ)."""
    auth.require("rfq.read")
    await _rfq_or_404(session, auth, rfq_id)
    rows = (await session.execute(select(ClarificationRequest).where(
        ClarificationRequest.rfq_id == rfq_id)
        .order_by(ClarificationRequest.created_at))).scalars().all()
    cl_ids = [c.id for c in rows]
    answers: dict[str, list[ClarificationAnswer]] = {}
    answer_ids: list[str] = []
    if cl_ids:
        for a in (await session.execute(select(ClarificationAnswer).where(
                ClarificationAnswer.organization_id == auth.organization_id,
                ClarificationAnswer.clarification_id.in_(cl_ids))
                .order_by(ClarificationAnswer.created_at))).scalars().all():
            answers.setdefault(a.clarification_id, []).append(a)
            answer_ids.append(a.id)
    applications = await cas.applications_for_answers(session, auth.organization_id, answer_ids)
    job_statuses = await cas.reanalysis_statuses(session, auth.organization_id,
                                                 [a.reanalysis_job_id for a in applications.values()
                                                  if a.reanalysis_job_id])
    req_names: dict[str, str] = {}
    linked_req_ids = [c.requirement_id for c in rows if c.requirement_id]
    if linked_req_ids:
        for r in (await session.execute(select(Requirement).where(
                Requirement.id.in_(linked_req_ids),
                Requirement.organization_id == auth.organization_id))).scalars().all():
            req_names[r.id] = r.name
    return ok([{
        "id": c.id, "question": c.question, "reason": c.reason, "status": c.status,
        "draft_text": c.draft_text, "priority": c.priority,
        "requirement_id": c.requirement_id,
        "requirement_name": req_names.get(c.requirement_id) if c.requirement_id else None,
        "answer_text": c.answer_text,
        "created_by": c.created_by, "sent_at": c.sent_at,
        "answers_history": [
            {"id": a.id, "answer_text": a.answer_text, "answered_by": a.answered_by,
             "source": a.source, "created_at": a.created_at,
             "source_document_id": a.source_document_id,
             "source_document_version_id": a.source_document_version_id,
             "source_ref": a.source_ref,
             "outcome": (cas.application_to_dict(applications[a.id])
                         | {"reanalysis_status": job_statuses.get(applications[a.id].reanalysis_job_id, "NOT_SCHEDULED")}
                         if a.id in applications else None)}
            for a in answers.get(c.id, [])],
    } for c in rows])


class ClarificationIn(BaseModel):
    question: str
    reason: str | None = None
    requirement_id: str | None = None
    draft_text: str | None = None


@router.post("/{rfq_id}/clarifications")
async def create_clarification(rfq_id: str, body: ClarificationIn,
                               session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    """Создание вопроса по конкретному требованию (ТЗ §5.1-§5.2).

    Дедупликация — как в AI-пути (runners.py): по (requirement_id, question)
    среди не терминальных уточнений; повторная обработка того же события не
    создаёт дубль (ТЗ §5).
    """
    auth.require("rfq.update")
    await _rfq_or_404(session, auth, rfq_id)
    if body.requirement_id:
        req = (await session.execute(select(Requirement).where(
            Requirement.id == body.requirement_id, Requirement.rfq_id == rfq_id,
            Requirement.organization_id == auth.organization_id))).scalars().first()
        if not req:
            raise ValidationFailed("Требование не найдено в этом RFQ")
    question = body.question.strip()
    if not question:
        raise ValidationFailed("Вопрос не может быть пустым")
    duplicate = (await session.execute(select(ClarificationRequest).where(
        ClarificationRequest.rfq_id == rfq_id,
        ClarificationRequest.question == question,
        ClarificationRequest.status.in_(rcs.OPEN_CLARIFICATION_STATUSES)
        if body.requirement_id is None
        else (ClarificationRequest.requirement_id == body.requirement_id)
        & ClarificationRequest.status.in_(rcs.OPEN_CLARIFICATION_STATUSES)))).scalars().first()
    if duplicate:
        raise ConflictError(
            "Такой вопрос по этому требованию уже открыт "
            f"(id={duplicate.id}, статус {duplicate.status}) — дубль не создаётся")
    cr = ClarificationRequest(organization_id=auth.organization_id, rfq_id=rfq_id,
                              requirement_id=body.requirement_id, question=question,
                              reason=body.reason, draft_text=body.draft_text or question,
                              created_by=auth.user_id)
    session.add(cr)
    # flush до аудита: id генерируется на flush; для уточнения без requirement_id
    # дальше SELECT нет, autoflush не сработает, и audit получил бы entity_id=None
    # (пре-существующий 500 на RFQ-уровневых вопросах — исправлено в C-1)
    await session.flush()
    # требование явно помечается как ожидающее уточнения (человек решает; статус
    # известен статус-машине REQUIREMENT)
    if body.requirement_id:
        req = (await session.execute(select(Requirement).where(
            Requirement.id == body.requirement_id))).scalars().first()
        if req and workflows.can_transition("REQUIREMENT", req.status, "CLARIFICATION"):
            old = req.status
            req.status = "CLARIFICATION"
            await audit_service.audit(
                session, entity_type="requirement", entity_id=req.id, action="TRANSITION",
                old_value={"status": old}, new_value={"status": "CLARIFICATION",
                                                      "reason": "открыто уточнение"},
                organization_id=auth.organization_id)
    await audit_service.audit(
        session, entity_type="clarification", entity_id=cr.id, action="CREATE",
        new_value={"question": question[:500], "requirement_id": body.requirement_id},
        organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": cr.id, "status": cr.status})


class ClarificationAnswerFieldsIn(BaseModel):
    """Структурированные значения из ответа клиента — применяются к требованию
    детерминированной политикой (clarification_apply_service): APPLIED/PARTIAL/
    CONFLICT/SUPERSEDED. Допустимые поля — CONTENT_FIELDS (ТЗ 9.17)."""
    fields: dict | None = None  # {имя поля: новое значение} для cr.requirement_id


class ClarificationActionIn(BaseModel):
    action: str  # APPROVE | SEND | ANSWER | CANCEL
    text: str | None = None
    # --- C1-a: доказательный источник ответа (ТЗ §7) -----------------------
    source_document_id: str | None = None          # документ в организации
    source_document_version_id: str | None = None  # конкретная версия документа
    source_ref: str | None = None                  # внешняя ссылка/идентификатор (письмо, сообщение)
    # --- C1-b/C1-d: применение к требованию + идемпотентность ---------------
    fields: dict | None = None                     # значения для cr.requirement_id
    extra_updates: list[dict] | None = None        # [{requirement_id, fields}] — другие требования этого RFQ
    dedup_key: str | None = None                   # повторная обработка того же ответа — без двойных эффектов


@router.post("/clarifications/{clarification_id}/action")
async def clarification_action(clarification_id: str, body: ClarificationActionIn,
                               session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    """Жизненный цикл уточнения (ТЗ §5): одобрить → отправить → ответ; отмена.

    ANSWER сохраняет историю: каждый ответ — append-only строка в
    clarification_answers (автор, время, источник), answer_text хранит
    последний. После подтверждённого ответа требование, ожидавшее уточнения,
    возвращается в EXTRACTED — ЕСЛИ по нему не осталось других открытых
    уточнений (частичный ответ не закрывает вопрос целиком, C1-d).

    C1-a: ответ сохраняется с доказательным источником, фактически доступным
    системе (документ/версия, внешняя ссылка); без источника — честный MANUAL
    (выдумывать источник запрещено, ТЗ §7).
    C1-b: структурированные значения (fields/extra_updates) применяются к
    каноническому требованию детерминированной политикой
    (clarification_apply_service): APPLIED / PARTIAL / CONFLICT / SUPERSEDED —
    с аудитом old→new и снимками до/после (requirement_answer_applications).
    C1-d: dedup_key делает повторную обработку того же ответа идемпотентной
    (без двойных эффектов; на уровне БД — UNIQUE (organization_id, dedup_key)).

    Событие RFQ_CLARIFICATION_ANSWERED триггерит повторный AI-анализ RFQ
    (подписчик app/events/rfq_qualification.py). Применение не заявляет
    успешность повторного анализа — фактический статус читается по Job.

    Реальная отправка письма клиенту контрактом не автоматизирована
    (PILOT LIMITATIONS): SEND — фиксация факта, без SMTP.
    """
    auth.require("rfq.update")
    cr = (await session.execute(select(ClarificationRequest).where(
        ClarificationRequest.id == clarification_id,
        ClarificationRequest.organization_id == auth.organization_id))).scalars().first()
    if not cr:
        raise NotFound("Уточнение не найдено")
    old_status = cr.status
    if body.action == "APPROVE":
        cr.status = "APPROVED"
    elif body.action == "SEND":
        if cr.status != "APPROVED":
            raise ValidationFailed("Сначала одобрите черновик (Human-in-the-loop, ТЗ 8.27)")
        cr.status = "SENT"
        cr.sent_at = utcnow()
    elif body.action == "ANSWER":
        text = (body.text or "").strip()
        if not text:
            raise ValidationFailed("Ответ не может быть пустым")
        # --- C1-d: идемпотентность повторной обработки (быстрый путь до записи) ---
        if body.dedup_key:
            existing = (await session.execute(select(ClarificationAnswer).where(
                ClarificationAnswer.organization_id == auth.organization_id,
                ClarificationAnswer.clarification_id == cr.id,
                ClarificationAnswer.dedup_key == body.dedup_key))).scalars().first()
            if existing:
                return ok({"id": cr.id, "status": cr.status, "answer_id": existing.id,
                           "duplicate": True,
                           "note": "ответ с этим dedup_key уже обработан — двойные эффекты исключены"})
        # --- C1-a: источник проверяется на принадлежность организации -----------
        source_document = None
        if body.source_document_id:
            from app.models.documents import Document

            source_document = (await session.execute(select(Document).where(
                Document.id == body.source_document_id,
                Document.organization_id == auth.organization_id))).scalars().first()
            if not source_document:
                raise ValidationFailed("Документ-источник не найден в организации")
        if body.source_document_version_id:
            from app.models.documents import DocumentVersion

            ver = (await session.execute(select(DocumentVersion).where(
                DocumentVersion.id == body.source_document_version_id,
                DocumentVersion.organization_id == auth.organization_id))).scalars().first()
            if not ver:
                raise ValidationFailed("Версия документа-источника не найдена в организации")
        # --- C1-b: fields применимы только к уточнению, связанному с требованием ---
        if body.fields and not cr.requirement_id:
            raise ValidationFailed(
                "fields: уточнение не связано с требованием — применять значения некуда "
                "(создайте уточнение с requirement_id)")
        extra: list[tuple[Requirement, dict]] = []
        if body.extra_updates:
            for upd in body.extra_updates:
                rid = (upd or {}).get("requirement_id")
                f = (upd or {}).get("fields") or {}
                if not rid or not isinstance(f, dict) or not f:
                    raise ValidationFailed(
                        "extra_updates: ожидается список {requirement_id, fields}")
                req = (await session.execute(select(Requirement).where(
                    Requirement.id == rid, Requirement.rfq_id == cr.rfq_id,
                    Requirement.organization_id == auth.organization_id))).scalars().first()
                if not req:
                    raise ValidationFailed(
                        "extra_updates: требование не найдено в этом RFQ")
                extra.append((req, f))
        main_req: Requirement | None = None
        if cr.requirement_id:
            main_req = (await session.execute(select(Requirement).where(
                Requirement.id == cr.requirement_id,
                Requirement.organization_id == auth.organization_id))).scalars().first()
        # Вся обработка ответа — в одной транзакции; IntegrityError (гонка
        # одинаковых dedup_key, UNIQUE (organization_id, dedup_key)) на ЛЮБОМ
        # flush/commit означает: победил параллельный запрос — возвращаем
        # идемпотентный дубликат-ответ без двойных эффектов.
        try:
            # история: предыдущий ответ НЕ теряется (append-only); провенанс —
            # только фактически доступный системе (выдумывать источник запрещено)
            answer = ClarificationAnswer(
                organization_id=auth.organization_id, clarification_id=cr.id,
                answer_text=text, answered_by=auth.user_id,
                source="DOCUMENT" if source_document else "MANUAL",
                source_document_id=source_document.id if source_document else None,
                source_document_version_id=body.source_document_version_id,
                source_ref=(body.source_ref or "").strip() or None,
                dedup_key=body.dedup_key,
            )
            session.add(answer)
            await session.flush()  # id ответа — для журнала применений и события
            cr.status = "ANSWERED"
            cr.answer_text = text  # последний ответ (совместимость UI)
            # --- C1-b: детерминированное применение к требованиям -------------------
            applications: list = []
            if main_req:
                if body.fields:
                    applications.append(await cas.apply_answer_to_requirement(
                        session, organization_id=auth.organization_id, rfq_id=cr.rfq_id,
                        clarification=cr, answer_id=answer.id, requirement=main_req,
                        fields=body.fields, applied_by=auth.user_id))
                else:
                    # текстовый ответ без структурированных значений — честный
                    # RECORDED (нечего применять); повторный анализ всё равно запускается
                    applications.append(await cas.apply_answer_to_requirement(
                        session, organization_id=auth.organization_id, rfq_id=cr.rfq_id,
                        clarification=cr, answer_id=answer.id, requirement=main_req,
                        fields={}, applied_by=auth.user_id))
            for req, f in extra:
                applications.append(await cas.apply_answer_to_requirement(
                    session, organization_id=auth.organization_id, rfq_id=cr.rfq_id,
                    clarification=cr, answer_id=answer.id, requirement=req,
                    fields=f, applied_by=auth.user_id))
            # C-1 (GAP-001/дорожная карта): ответ на уточнение триггерит повторный
            # RFQ_ANALYZER — событие обрабатывает подписчик (app/events/rfq_qualification.py),
            # который ставит AI-задачу повторного анализа RFQ (бюджет AI проверяет gateway).
            await events.emit_event(session, event_type="RFQ_CLARIFICATION_ANSWERED",
                                    entity_type="rfq", entity_id=cr.rfq_id,
                                    payload={"clarification_id": cr.id,
                                             "requirement_id": cr.requirement_id,
                                             "answer_id": answer.id},
                                    organization_id=auth.organization_id)
            # требование больше не ждёт уточнения — детерминированный возврат;
            # частичный ответ (C1-d): остаются другие открытые уточнения → требование
            # ОСТАЁТСЯ в CLARIFICATION (вопрос не закрыт целиком)
            requirement_status_after: str | None = None
            if main_req:
                requirement_status_after = main_req.status
                if main_req.status == "CLARIFICATION":
                    other_open = await cas._other_open_clarifications(
                        session, auth.organization_id, main_req.id, cr.id)
                    if not other_open and workflows.can_transition("REQUIREMENT", "CLARIFICATION", "EXTRACTED"):
                        main_req.status = "EXTRACTED"
                        requirement_status_after = main_req.status
                        await audit_service.audit(
                            session, entity_type="requirement", entity_id=main_req.id, action="TRANSITION",
                            old_value={"status": "CLARIFICATION"},
                            new_value={"status": "EXTRACTED", "reason": "получен ответ на уточнение"},
                            organization_id=auth.organization_id)
            await audit_service.audit(
                session, entity_type="clarification", entity_id=cr.id, action="ANSWER",
                old_value={"status": old_status},
                new_value={"status": cr.status, "answer_id": answer.id, "source": answer.source,
                           "source_document_id": answer.source_document_id,
                           "applications": [{"id": a.id, "requirement_id": a.requirement_id,
                                             "status": a.status} for a in applications],
                           "requirement_status": requirement_status_after},
                organization_id=auth.organization_id)
            await session.commit()
        except IntegrityError:
            await session.rollback()
            cr_fresh = (await session.execute(select(ClarificationRequest).where(
                ClarificationRequest.id == clarification_id,
                ClarificationRequest.organization_id == auth.organization_id))).scalars().first()
            existing = (await session.execute(select(ClarificationAnswer).where(
                ClarificationAnswer.organization_id == auth.organization_id,
                ClarificationAnswer.clarification_id == clarification_id,
                ClarificationAnswer.dedup_key == body.dedup_key))).scalars().first()
            if existing and cr_fresh:
                return ok({"id": cr_fresh.id, "status": cr_fresh.status, "answer_id": existing.id,
                           "duplicate": True,
                           "note": "ответ с этим dedup_key уже обработан (параллельный запрос) — "
                                   "двойные эффекты исключены"})
            raise
        return ok({"id": cr.id, "status": cr.status, "answer_id": answer.id,
                   "applications": [{"id": a.id, "requirement_id": a.requirement_id,
                                     "status": a.status, "reason": a.reason}
                                    for a in applications]})
    elif body.action == "CANCEL":
        cr.status = "CANCELLED"
        if cr.requirement_id:
            req = (await session.execute(select(Requirement).where(
                Requirement.id == cr.requirement_id,
                Requirement.organization_id == auth.organization_id))).scalars().first()
            if req and req.status == "CLARIFICATION" and workflows.can_transition("REQUIREMENT", "CLARIFICATION", "EXTRACTED"):
                req.status = "EXTRACTED"
    else:
        raise ValidationFailed(f"Неизвестное действие: {body.action}")
    await audit_service.audit(session, entity_type="clarification", entity_id=cr.id, action=body.action,
                              old_value={"status": old_status}, new_value={"status": cr.status},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": cr.id, "status": cr.status})
