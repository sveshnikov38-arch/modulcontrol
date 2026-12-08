"""Договоры: заключение по выигранному КП, номер по шаблону организации (ТЗ 20 ч.2).

Шаблон номера: org.settings["contract_number_template"], по умолчанию «{SEQ}-ПО/{YYYY}»
(как в демо-цепочке: 47-ПО/2025). Токены: {SEQ} — порядковый номер договора,
{YYYY}/{MM}/{DD} — дата заключения. Фронтенд получает превью номера
(GET /contracts/next-number) и может подставить свой.

Опционально вместе с договором создаётся проект, привязанный к связке КП → договор
(квитанция сквозного цикла: КП WON → договор → проект).

C-3 (договорной контур):
- карточка договора GET /contracts/{id} — статусы, разрешённые переходы (из
  статус-машины backend — без дублирования правил на frontend), версии, сверка;
- версии договоров GET /contracts/{id}/versions (append-only, REQ-120);
- Contract Intelligence POST /contracts/{id}/intelligence/compare (REQ-055):
  детерминированная сверка с УТВЕРЖДЁННОЙ версией КП через существующий контур
  Document Intelligence + фиксация Contract Deviations (REQ-056);
- разрешение отклонений POST /contracts/{id}/deviations/{dev}/resolve — решение
  человека, без автопринятия и без переписывания базлайна КП;
- флаги организации (default-off, решение В7/Q11):
  contract_from_quote_require_won — договор только по WON-КП;
  project_require_signed_contract — проект только от договора ≥SIGNED (409 иначе);
  contract_signing_sla_days — SLA задачи подписания (по умолчанию 5).
"""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends
from pydantic import BaseModel, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service, events
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import accepted, ok, paginated
from app.core.errors import BusinessRuleBlocked, NotFound, ValidationFailed
from app.domain import workflows
from app.models.execution import Task
from app.models.projects import (
    Contract, ContractDeviation, ContractIntelligenceRun, ContractVersion, Project,
)
from app.models.quotes import Quote, QuoteVersion
from app.models.tenancy import Organization
from app.services.contract_version_service import sync_versions

router = APIRouter()

DEFAULT_NUMBER_TEMPLATE = "{SEQ}-ПО/{YYYY}"
# Договор нельзя заключить по «офлайн» КП (проиграно/отменено)
BLOCKED_QUOTE_STATUSES = {"LOST", "REJECTED", "CANCELLED"}
# Решение В7 (Q11): статусы договора, от которых допускается проект при включённом флаге
SIGNED_PLUS_STATUSES = ("SIGNED", "ACTIVE", "COMPLETED")
DEFAULT_SIGNING_SLA_DAYS = 5


def _render(template: str, seq: int) -> str:
    now = dt.datetime.now()
    return (template
            .replace("{SEQ}", f"{seq:02d}")
            .replace("{YYYY}", str(now.year))
            .replace("{MM}", f"{now.month:02d}")
            .replace("{DD}", f"{now.day:02d}"))


async def _number_taken(session: AsyncSession, org_id: str, number: str) -> bool:
    return ((await session.execute(select(func.count()).select_from(Contract).where(
        Contract.organization_id == org_id, Contract.number == number))).scalar() or 0) > 0


async def _next_contract_number(session: AsyncSession, org: Organization,
                                template: str | None = None) -> str:
    tpl = (template or (org.settings or {}).get("contract_number_template")
           or DEFAULT_NUMBER_TEMPLATE).strip()
    seq = (await session.execute(select(func.count()).select_from(Contract).where(
        Contract.organization_id == org.id))).scalar() or 0
    for attempt in range(1, 60):  # защита от повторного номера после удалений
        candidate = _render(tpl, seq + attempt)
        if not await _number_taken(session, org.id, candidate):
            return candidate
    raise ValidationFailed("Не удалось сгенерировать уникальный номер договора — укажите номер вручную")


async def _next_project_number(session: AsyncSession, org_id: str) -> str:
    year = dt.datetime.now().year
    total = (await session.execute(select(func.count()).select_from(Project).where(
        Project.organization_id == org_id))).scalar() or 0
    for attempt in range(1, 60):
        candidate = f"PRJ-{year}-{total + attempt:04d}"
        taken = ((await session.execute(select(func.count()).select_from(Project).where(
            Project.organization_id == org_id, Project.number == candidate))).scalar() or 0) > 0
        if not taken:
            return candidate
    raise ValidationFailed("Не удалось сгенерировать номер проекта")


@router.get("/contracts/next-number")
async def next_contract_number(template: str | None = None,
                               session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    """Превью номера по шаблону организации (для формы заключения договора)."""
    auth.require("contract.read")
    org = (await session.execute(select(Organization).where(
        Organization.id == auth.organization_id))).scalar_one()
    tpl = (template or (org.settings or {}).get("contract_number_template")
           or DEFAULT_NUMBER_TEMPLATE).strip()
    number = await _next_contract_number(session, org, template)
    return ok({"number": number, "template": tpl})


class ContractTransitionIn(BaseModel):
    to_status: str
    reason: str | None = None


@router.post("/contracts/{contract_id}/transition")
async def transition_contract(contract_id: str, body: ContractTransitionIn,
                              session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Переход статуса договора по workflow CONTRACT (ТЗ 10.63).

    Ранее статус менялся только через generic PATCH без проверки переходов.
    Ворота завершения: договор с привязанным проектом нельзя перевести в COMPLETED,
    пока проект не завершён/не отменён (409 BUSINESS_RULE_BLOCKED).
    """
    auth.require("contract.update")
    contract = (await session.execute(select(Contract).where(
        Contract.id == contract_id, Contract.organization_id == auth.organization_id))).scalars().first()
    if not contract:
        raise NotFound("Договор не найден")
    if not workflows.can_transition("CONTRACT", contract.status, body.to_status):
        raise ValidationFailed(workflows.transition_denied_message(
            "CONTRACT", contract.status, body.to_status))
    requirements = workflows.transition_requirements("CONTRACT", contract.status, body.to_status)
    if requirements.get("permission"):
        auth.require(requirements["permission"])
    gate_summary = None
    if body.to_status == "COMPLETED":
        from app.services.lifecycle_service import contract_completion_gate

        gate_summary = await contract_completion_gate(session, contract)
    old = contract.status
    contract.status = body.to_status
    await events.emit_event(session, event_type="CONTRACT_STATUS_CHANGED", entity_type="contract",
                            entity_id=contract.id,
                            payload={"from": old, "to": body.to_status, "reason": body.reason,
                                     "gate": gate_summary},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="contract", entity_id=contract.id,
                              action="TRANSITION", old_value={"status": old},
                              new_value={"status": body.to_status, "reason": body.reason},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": contract.id, "number": contract.number, "status": contract.status,
               "previous_status": old, "gate": gate_summary})


class ContractFromQuoteIn(BaseModel):
    quote_id: str
    number: str | None = None
    name: str | None = None
    contract_type: str | None = None
    contract_date: dt.date | None = None
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    contract_value: float | None = None
    create_project: bool = False
    project_name: str | None = None


@router.post("/contracts/from-quote")
async def contract_from_quote(body: ContractFromQuoteIn,
                              session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Заключение договора по КП: клиент, сумма и валюта подтягиваются автоматически.

    create_project=true — сразу создаётся проект, привязанный к КП и договору
    (сквозная цепочка КП → договор → проект без ручной привязки).

    C-3:
    - org.settings["contract_from_quote_require_won"]=true → договор только по
      WON-КП (409 иначе; флаг default-off — решение В7/Q11, ретро-политика 72
      DRAFT вне волны);
    - по WON-КП создаётся задача подписания с SLA (org.settings
      ["contract_signing_sla_days"], default 5) + уведомление владельцу КП;
    - org.settings["project_require_signed_contract"]=true (решение В7,
      default-off) → create_project=true отклоняется 409: проект создаётся
      только от договора ≥SIGNED существующим механизмом;
    - фиксируется первичная версия договора (append-only, REQ-120).
    """
    auth.require("contract.create")
    org = (await session.execute(select(Organization).where(
        Organization.id == auth.organization_id))).scalar_one()
    org_settings = org.settings or {}
    quote = (await session.execute(select(Quote).where(
        Quote.id == body.quote_id, Quote.organization_id == auth.organization_id))).scalars().first()
    if not quote:
        raise NotFound("КП не найдено")
    if quote.status in BLOCKED_QUOTE_STATUSES:
        raise BusinessRuleBlocked("Договор нельзя заключить по проигранному или отменённому КП")
    if org_settings.get("contract_from_quote_require_won") and quote.status != "WON":
        raise BusinessRuleBlocked(
            "Правило организации: договор заключается только по выигранному (WON) КП. "
            "Текущий статус КП — «" + str(quote.status) + "».")
    if body.create_project and org_settings.get("project_require_signed_contract"):
        raise BusinessRuleBlocked(
            "Правило организации (В7): проект создаётся только от договора в статусе "
            "SIGNED и выше. Доведите договор до SIGNED, затем создайте проект "
            "с привязкой к нему (повторное заключение договора не требуется).")
    # E2E-аудит (08.12.2026, пункт 2): договор по не-WON КП разрешён (политика
    # В7 default-off — черновик договора готовят параллельно с согласованием КП),
    # но ответ явно предупреждaет об этом, чтобы ситуация не была молчаливой.
    warnings: list[str] = []
    if quote.status != "WON":
        warnings.append(
            f"КП {quote.number} ещё не принято клиентом (статус «{quote.status}») — "
            "договор создан черновиком, SLA-задача подписания ставится только для WON-КП. "
            "Если в вашей организации договор заключается строго по выигранным КП, "
            "включите правило contract_from_quote_require_won в настройках организации.")
    versions_n = ((await session.execute(select(func.count()).select_from(QuoteVersion).where(
        QuoteVersion.quote_id == quote.id))).scalar() or 0)
    if not versions_n:
        raise BusinessRuleBlocked("У КП нет версий с позициями — договор без предмета заключить нельзя")

    number = (body.number or "").strip() or await _next_contract_number(session, org)
    if await _number_taken(session, auth.organization_id, number):
        raise ValidationFailed(f"Договор с номером «{number}» уже существует")

    contract = Contract(
        organization_id=auth.organization_id, client_id=quote.client_id, quote_id=quote.id,
        number=number,
        name=(body.name or "").strip() or f"Договор по КП {quote.number}",
        status="DRAFT", contract_type=body.contract_type,
        contract_date=body.contract_date or dt.date.today(),
        start_date=body.start_date, end_date=body.end_date,
        contract_value=float(body.contract_value) if body.contract_value is not None else float(quote.total or 0),
        currency=quote.currency or "RUB",
    )
    session.add(contract)
    await session.flush()
    await sync_versions(session, contract, source="FROM_QUOTE",
                        note="Первичная фиксация условий договора по утверждённому КП "
                             f"{quote.number}")

    signing_task = None
    if quote.status == "WON":
        sla_days = int(org_settings.get("contract_signing_sla_days") or DEFAULT_SIGNING_SLA_DAYS)
        assignee = quote.owner_user_id or auth.user_id
        task = Task(
            organization_id=auth.organization_id,
            title=f"Подписать договор {contract.number}",
            description=f"Договор по выигранному КП {quote.number} ожидает подписания "
                        f"(переход по workflow CONTRACT до статуса SIGNED).",
            assignee_id=assignee, created_by=auth.user_id,
            status="NEW", priority="HIGH",
            source_type="RULE", source_id=contract.id,
            due_date=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=sla_days),
        )
        session.add(task)
        await session.flush()
        signing_task = {"id": task.id, "title": task.title, "due_date": task.due_date.isoformat()}
        await audit_service.notify(
            session, user_id=assignee, type="CONTRACT_SIGNING_DUE",
            title=f"Договор {contract.number} ожидает подписания",
            message=f"Задача подписания с SLA {sla_days} дн. (КП {quote.number}, WON).",
            severity="WARNING", entity_type="contract", entity_id=contract.id,
            organization_id=auth.organization_id)

    project = None
    if body.create_project:
        # E2E-аудит (08.12.2026, пункт 6): плановая экономика проекта берётся из
        # утверждённой версии КП (cost → planned_cost, разница → planned_margin),
        # а не только выручка — иначе аналитика показывает маржу 100% у проекта
        # без плановой стоимости.
        latest_version = (await session.execute(
            select(QuoteVersion).where(QuoteVersion.quote_id == quote.id)
            .order_by(QuoteVersion.version_number.desc()).limit(1))).scalars().first()
        planned_revenue_v = float(contract.contract_value or 0)
        planned_cost_v = float(latest_version.cost or 0) if latest_version else 0.0
        project = Project(
            organization_id=auth.organization_id, client_id=quote.client_id,
            contract_id=contract.id, quote_id=quote.id,
            number=await _next_project_number(session, auth.organization_id),
            name=(body.project_name or "").strip() or f"Проект по договору {contract.number}",
            status="PLANNING",
            planned_revenue=planned_revenue_v,
            planned_cost=(planned_cost_v if planned_cost_v > 0 else None),
            planned_margin=((planned_revenue_v - planned_cost_v)
                            if planned_cost_v > 0 and planned_revenue_v > 0 else None),
            currency=contract.currency,
        )
        session.add(project)
        await session.flush()
        contract.project_id = project.id

    await events.emit_event(session, event_type="CONTRACT_CREATED", entity_type="contract",
                            entity_id=contract.id,
                            payload={"quote_id": quote.id, "quote_number": quote.number,
                                     "quote_status": quote.status,
                                     "signing_task": bool(signing_task),
                                     "project_id": project.id if project else None},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="contract", entity_id=contract.id,
                              action="CREATE_FROM_QUOTE",
                              new_value={"number": contract.number, "quote": quote.number,
                                         "value": float(contract.contract_value or 0),
                                         "project_id": project.id if project else None},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({
        "id": contract.id, "number": contract.number, "name": contract.name,
        "status": contract.status, "contract_value": contract.contract_value,
        "quote_id": quote.id, "quote_number": quote.number, "quote_status": quote.status,
        "signing_task": signing_task,
        "warnings": warnings,
        "project": ({"id": project.id, "number": project.number, "name": project.name}
                    if project else None),
    })


# ==================== C-3: карточка договора, версии, Contract Intelligence ====================

def _contract_ref(c: Contract) -> dict:
    return {"id": c.id, "number": c.number, "name": c.name, "status": c.status}


def _allowed_transitions(status: str) -> list[dict]:
    """Разрешённые переходы из статус-машины backend (единственный источник правил).

    Frontend показывает кнопки по этому списку; правила переходов/права доступа
    НЕ дублируются на клиенте — enforcement остаётся на transition-endpoint.
    """
    targets = workflows.allowed_targets("CONTRACT", status)
    out: list[dict] = []
    for target in targets:
        requirement = workflows.transition_requirements("CONTRACT", status, target)
        out.append({"to": target, "permission": requirement.get("permission")})
    return out


async def _load_contract(session: AsyncSession, contract_id: str, auth: AuthContext) -> Contract:
    contract = (await session.execute(select(Contract).where(
        Contract.id == contract_id,
        Contract.organization_id == auth.organization_id,
        Contract.deleted_at.is_(None)))).scalars().first()
    if not contract:
        raise NotFound("Договор не найден")
    return contract


@router.get("/contracts/{contract_id}")
async def contract_detail(contract_id: str,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Карточка договора: статус, разрешённые переходы, связи, версии, сверка, отклонения.

    Источники правил — backend: allowed_transitions считаются статус-машиной CONTRACT,
    версии/отклонения — фактические записи БД (без фиктивных значений).
    """
    auth.require("contract.read")
    contract = await _load_contract(session, contract_id, auth)

    client_name = None
    if contract.client_id:
        # D-C3-2 (фикс до верификации): Client определён в app.models.commercial,
        # а не в tenancy — ImportError ронял карточку договора с клиентом (500).
        from app.models.commercial import Client

        client_name = (await session.execute(select(Client.name).where(
            Client.id == contract.client_id))).scalar_one_or_none()
    quote_info = None
    approved_version = None
    if contract.quote_id:
        q = (await session.execute(select(Quote).where(
            Quote.id == contract.quote_id))).scalars().first()
        if q:
            quote_info = {"id": q.id, "number": q.number, "title": q.title,
                          "status": q.status, "currency": q.currency, "total": float(q.total or 0)}
            from app.services.contract_intelligence_service import pick_approved_quote_version

            approved = await pick_approved_quote_version(session, contract.quote_id)
            if approved:
                approved_version = {"id": approved.id, "version_number": approved.version_number,
                                    "status": approved.status, "total": float(approved.total or 0)}
    project_info = None
    if contract.project_id:
        p = (await session.execute(select(Project).where(
            Project.id == contract.project_id))).scalars().first()
        if p:
            project_info = {"id": p.id, "number": p.number, "name": p.name, "status": p.status}

    document_info = None
    if contract.document_id:
        from app.models.documents import Document

        d = (await session.execute(select(Document).where(
            Document.id == contract.document_id, Document.deleted_at.is_(None)))).scalars().first()
        if d:
            document_info = {"id": d.id, "name": d.name, "document_type": d.document_type,
                             "current_version_id": d.current_version_id, "status": d.status}

    versions_n = ((await session.execute(select(func.count()).select_from(ContractVersion).where(
        ContractVersion.contract_id == contract.id))).scalar() or 0)
    latest_run = (await session.execute(select(ContractIntelligenceRun).where(
        ContractIntelligenceRun.contract_id == contract.id,
        ContractIntelligenceRun.quote_version_id.is_not(None))
        .order_by(ContractIntelligenceRun.created_at.desc()).limit(1))).scalars().first()
    dev_rows = (await session.execute(select(ContractDeviation).where(
        ContractDeviation.contract_id == contract.id))).scalars().all()
    dev_counts: dict[str, int] = {}
    for d in dev_rows:
        dev_counts[d.status] = dev_counts.get(d.status, 0) + 1
    open_impact = None
    open_devs = [d for d in dev_rows if d.status == "REVIEW_REQUIRED"]
    if open_devs:
        from app.services.contract_intelligence_service import estimate_impact_summary

        open_impact = estimate_impact_summary(open_devs)

    signing_task = None
    t = (await session.execute(select(Task).where(
        Task.source_id == contract.id,
        Task.status.notin_(["DONE", "CANCELLED"]))
        .order_by(Task.created_at.desc()).limit(1))).scalars().first()
    if t:
        signing_task = {"id": t.id, "title": t.title, "status": t.status,
                        "priority": t.priority,
                        "due_date": t.due_date.isoformat() if t.due_date else None}

    return ok({
        "id": contract.id, "number": contract.number, "name": contract.name,
        "status": contract.status, "contract_type": contract.contract_type,
        # совместимость с прежним generic-деталом (smoke/клиенты): плоский client_id
        "client_id": contract.client_id,
        # ACC-FIX4 (финальная приёмка): плоский quote_id — трассировка источника
        # «договор → КП» согласована с плоским client_id (линейдж проверяется
        # demo_reference_d5/UI; вложенный объект quote сохранён для карточки)
        "quote_id": contract.quote_id,
        "contract_date": contract.contract_date.isoformat() if contract.contract_date else None,
        "start_date": contract.start_date.isoformat() if contract.start_date else None,
        "end_date": contract.end_date.isoformat() if contract.end_date else None,
        "contract_value": float(contract.contract_value or 0),
        "currency": contract.currency,
        "client": {"id": contract.client_id, "name": client_name},
        "quote": quote_info,
        "approved_quote_version": approved_version,
        "project": project_info,
        "document": document_info,
        "allowed_transitions": _allowed_transitions(contract.status),
        "versions_count": versions_n,
        "latest_run": ({"id": latest_run.id, "mode": latest_run.mode,
                        "created_at": latest_run.created_at.isoformat(),
                        "quote_version_id": latest_run.quote_version_id,
                        "deviations_found": latest_run.deviations_found} if latest_run else None),
        "deviation_counts": dev_counts,
        "open_impact": open_impact,
        "signing_task": signing_task,
    })


@router.get("/contracts/{contract_id}/versions")
async def contract_versions_list(contract_id: str, page: int = 1, page_size: int = 50,
                                 session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    """Версии договора (append-only история условий, REQ-120). Снимки не редактируются."""
    auth.require("contract.read")
    contract = await _load_contract(session, contract_id, auth)
    total = (await session.execute(select(func.count()).select_from(ContractVersion).where(
        ContractVersion.contract_id == contract.id))).scalar_one()
    page, page_size = max(1, page), min(max(1, page_size), 200)
    rows = (await session.execute(select(ContractVersion).where(
        ContractVersion.contract_id == contract.id)
        .order_by(ContractVersion.version_number.desc())
        .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return paginated([{"id": v.id, "version_number": v.version_number, "is_current": v.is_current,
                       "snapshot": v.snapshot, "change_note": v.change_note, "source": v.source,
                       "document_id": v.document_id, "created_by": v.created_by,
                       "created_at": v.created_at.isoformat()} for v in rows], page, page_size, total)


@router.get("/contracts/{contract_id}/deviations")
async def contract_deviations_list(contract_id: str, status: str | None = None,
                                   page: int = 1, page_size: int = 50,
                                   session: AsyncSession = Depends(get_session),
                                   auth: AuthContext = Depends(get_auth)):
    """Отклонения договора (Contract Deviation, REQ-056) с источниками значений."""
    auth.require("contract.read")
    contract = await _load_contract(session, contract_id, auth)
    q = select(ContractDeviation).where(ContractDeviation.contract_id == contract.id)
    if status:
        q = q.where(ContractDeviation.status == status)
    total = (await session.execute(select(func.count()).select_from(ContractDeviation).where(
        ContractDeviation.contract_id == contract.id,
        *([ContractDeviation.status == status] if status else [])))).scalar_one()
    page, page_size = max(1, page), min(max(1, page_size), 200)
    rows = (await session.execute(q.order_by(ContractDeviation.created_at.desc())
                                  .offset((page - 1) * page_size).limit(page_size))).scalars().all()

    def _ref(value: dict | None) -> dict | None:
        return value if isinstance(value, dict) else None

    return paginated([{
        "id": d.id, "parameter": d.parameter, "deviation_type": d.deviation_type,
        "status": d.status,
        "expected_value": d.expected_value, "actual_value": d.actual_value,
        "expected_ref": _ref(d.expected_ref), "actual_ref": _ref(d.actual_ref),
        "unit": d.unit, "currency": d.currency,
        "estimated_impact": float(d.estimated_impact) if d.estimated_impact is not None else None,
        "impact_currency": d.impact_currency, "impact_note": d.impact_note,
        "confidence": float(d.confidence) if d.confidence is not None else None,
        "resolution_decision": d.resolution_decision, "resolution_note": d.resolution_note,
        "resolved_by": d.resolved_by,
        "resolved_at": d.resolved_at.isoformat() if d.resolved_at else None,
        "run_id": d.run_id,
        "quote_version_id": d.quote_version_id,
        "document_id": d.document_id,
        "created_at": d.created_at.isoformat(),
    } for d in rows], page, page_size, total)


class CompareOut(BaseModel):
    pass


@router.post("/contracts/{contract_id}/analyze")
async def contract_analyze(contract_id: str,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """AI-анализ договора (R-05-021, ТЗ 5.21): тонкая обёртка над общим контуром
    AI — job CONTRACT_AUDITOR по договору (тот же обработчик, что POST /ai/analyze).
    Долгая операция → 202 Accepted {job_id, status: QUEUED} (ТЗ 5.5, R-05-005).
    Результат: GET /jobs/{job_id}; детальная сверка строк —
    POST /contracts/{id}/intelligence/compare (детерминированная).
    """
    from app.core import jobs as _jobs
    from app.core.billing import enforce_limit_by_org_id

    auth.require("contract.read")
    auth.require("ai.run")
    contract = await _load_contract(session, contract_id, auth)
    await enforce_limit_by_org_id(session, auth.organization_id, "ai_runs_month")
    job = await _jobs.enqueue(session, job_type="AI_ANALYSIS", queue="ai",
                              payload={"agent_code": "CONTRACT_AUDITOR",
                                       "task_type": "CONTRACT_AUDITOR",
                                       "entity_type": "contract", "entity_id": contract.id,
                                       "requested_by": auth.user_id, "context": {}},
                              organization_id=auth.organization_id)
    await session.commit()
    return accepted(job.id)


@router.post("/contracts/{contract_id}/intelligence/compare")
async def contract_intelligence_compare(contract_id: str,
                                        session: AsyncSession = Depends(get_session),
                                        auth: AuthContext = Depends(get_auth)):
    """Contract Intelligence (ТЗ 10.28, REQ-055): детерминированная сверка договора
    с УТВЕРЖДЁННОЙ версией КП + фиксация Contract Deviations (REQ-056).

    Повторный прогон идемпотентен по отклонениям (fingerprint-дедуп);
    изменение исходных данных честно отражается (SUPERSEDED, история сохраняется).
    Контурный вызов CONTRACT_AUDITOR (AI, право ai.run) — POST /ai/analyze
    {agent: "CONTRACT_AUDITOR", entity_type: "contract", entity_id}.
    """
    auth.require("contract.update")
    contract = await _load_contract(session, contract_id, auth)
    from app.services.contract_intelligence_service import run_contract_intelligence

    try:
        result = await run_contract_intelligence(session, contract=contract,
                                                 actor_id=auth.user_id)
    except Exception as exc:  # noqa: BLE001 — сбой сверки не маскируется успехом (тест №13)
        await session.rollback()
        await audit_service.audit(session, entity_type="contract", entity_id=contract.id,
                                  action="CONTRACT_INTELLIGENCE_FAILED",
                                  new_value={"error": str(exc)[:500]},
                                  organization_id=auth.organization_id)
        await session.commit()
        raise ValidationFailed(f"Сверка не выполнена: {exc}") from exc
    return ok(result)


class DeviationResolveIn(BaseModel):
    decision: str  # ACCEPT_CONTRACT | KEEP_QUOTE
    note: str

    @field_validator("note")
    @classmethod
    def note_min(cls, v: str) -> str:
        if len((v or "").strip()) < 3:
            raise ValueError("Укажите обоснование решения (минимум 3 символа)")
        return v.strip()


ALLOWED_DECISIONS = {"ACCEPT_CONTRACT", "KEEP_QUOTE"}


@router.post("/contracts/{contract_id}/deviations/{deviation_id}/resolve")
async def resolve_contract_deviation(contract_id: str, deviation_id: str,
                                     body: DeviationResolveIn,
                                     session: AsyncSession = Depends(get_session),
                                     auth: AuthContext = Depends(get_auth)):
    """Решение человека по отклонению (REVIEW_REQUIRED → RESOLVED).

    Решение ФИКСИРУЕТ выбор и историю (кто/когда/почему), но НЕ переписывает
    базлайн КП и НЕ принимает договорное значение автоматически: изменение
    условий договора — через новую версию (PATCH договора) или Change Request
    (существующий механизм MODULCONTROL).
    """
    auth.require("contract.update")
    contract = await _load_contract(session, contract_id, auth)
    if body.decision not in ALLOWED_DECISIONS:
        raise ValidationFailed(
            f"Недопустимое решение: {body.decision}. Доступно: {', '.join(sorted(ALLOWED_DECISIONS))}")
    dev = (await session.execute(select(ContractDeviation).where(
        ContractDeviation.id == deviation_id,
        ContractDeviation.contract_id == contract.id,
        ContractDeviation.organization_id == auth.organization_id))).scalars().first()
    if not dev:
        raise NotFound("Отклонение не найдено")
    if dev.status != "REVIEW_REQUIRED":
        raise BusinessRuleBlocked(
            f"Отклонение уже в статусе «{dev.status}» — повторное решение не требуется "
            "(история решений сохраняется)")
    old = {"status": dev.status}
    dev.status = "RESOLVED"
    dev.resolution_decision = body.decision
    dev.resolution_note = body.note
    dev.resolved_by = auth.user_id
    dev.resolved_at = dt.datetime.now(dt.timezone.utc)
    await events.emit_event(session, event_type="CONTRACT_DEVIATION_RESOLVED",
                            entity_type="contract", entity_id=contract.id,
                            payload={"deviation_id": dev.id, "decision": body.decision,
                                     "parameter": dev.parameter},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="contract_deviation", entity_id=dev.id,
                              action="RESOLVE", old_value=old,
                              new_value={"status": "RESOLVED", "decision": body.decision,
                                         "note": body.note, "contract": contract.number},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": dev.id, "status": dev.status, "decision": dev.resolution_decision,
               "resolved_by": dev.resolved_by,
               "hint": "Изменение условий договора выполняется существующими механизмами: "
                       "новая версия (PATCH договора) или Change Request"})
