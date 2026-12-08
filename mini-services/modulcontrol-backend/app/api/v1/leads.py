"""Leads API: workflow-переходы (ТЗ 5.12) + автоконвертация лида в клиента при WON.

Автоконвертация (гэп E2E-прогона Task 31): раньше лид в статусе WON оставался без
клиента — карточку клиента нужно было заводить вручную и связывать с цепочкой.
Теперь переход в WON автоматически создаёт клиента (если лид ещё не привязан),
эмитит CLIENT_CREATED (уведомление COMMERCIAL-контур уже подписано) и
перепривязывает RFQ лида к клиенту — цепочка Лид → RFQ → КП остаётся сквозной.

P0-8: конверсия вынесена в services/lead_conversion_service.py — ЕДИНУЮ точку,
которую вызывает и этот эндпоинт, и generic PATCH статуса (после статус-машины).
Обход конверсии через PATCH невозможен: WON без полноценного flow не существует.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service, events
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok
from app.core.errors import ConflictError, NotFound, ValidationFailed
from app.domain import workflows
from app.models.commercial import Lead, Rfq
from app.services.counterparty_dedup_service import find_lead_duplicates

router = APIRouter()


class TransitionIn(BaseModel):
    to_status: str
    reason: str | None = None


class LeadDupCheckIn(BaseModel):
    """Повторный лид помечается дубль-кандидатом (GAP-007 кр.1)."""
    name: str | None = None


@router.post("/duplicates-check")
async def leads_duplicates_check(body: LeadDupCheckIn,
                                 session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    """Дубли-кандидаты среди лидов организации ПЕРЕД созданием (GAP-007 кр.1).

    Read-only; политика — warning, не блок; email/телефон в модели лида
    отсутствуют (ТЗ 4.9) — сравнение по нормализованному имени.
    """
    auth.require("lead.create")
    candidates = await find_lead_duplicates(session, auth.organization_id, name=body.name)
    return ok({
        "candidates": candidates,
        "policy": "WARN_NOT_BLOCK",
        "policy_note": "Повторный лид с тем же нормализованным именем помечается "
                       "дубль-кандидатом; создание не блокируется. Привяжите существующего "
                       "клиента, если это тот же заказчик.",
        "checked_fields": {"name": bool(body.name)},
    })


@router.post("/{lead_id}/transition")
async def transition_lead(lead_id: str, body: TransitionIn,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Backend проверяет допустимость перехода (ТЗ 5.12, 10.63).

    Переход в WON дополнительно автоконвертирует лид в клиента через единый
    сервис конверсии (lead_conversion_service — тот же, что для PATCH-пути).
    """
    auth.require("lead.update")
    lead = (await session.execute(select(Lead).where(
        Lead.id == lead_id, Lead.organization_id == auth.organization_id))).scalars().first()
    if not lead:
        raise NotFound("Лид не найден")
    if lead.status == body.to_status:
        # E2E-аудит (08.12.2026): повторный переход в тот же статус — идемпотентный
        # no-op (как у PATCH-пути), а не 422. Для WON конверсия идемпотентна:
        # возвращается существующий клиент (created=false), дубль не создаётся.
        client = None
        created = False
        if lead.status == "WON":
            from app.services.lead_conversion_service import convert_lead_to_client

            client, created = await convert_lead_to_client(session, auth, lead)
            await session.commit()
        return ok({"id": lead.id, "status": lead.status,
                   "client": ({"id": client.id, "name": client.name, "created": created}
                              if client else None)})
    if not workflows.can_transition("LEAD", lead.status, body.to_status):
        raise ValidationFailed(workflows.transition_denied_message("LEAD", lead.status, body.to_status))
    requirements = workflows.transition_requirements("LEAD", lead.status, body.to_status)
    if requirements.get("permission"):
        auth.require(requirements["permission"])
    old = lead.status
    client, created = None, False
    if body.to_status == "WON" and old != "WON":
        from app.services.lead_conversion_service import convert_lead_to_client

        client, created = await convert_lead_to_client(session, auth, lead)
    lead.status = body.to_status
    await events.emit_event(session, event_type="LEAD_STATUS_CHANGED", entity_type="lead",
                            entity_id=lead.id,
                            payload={"from": old, "to": body.to_status,
                                     "client_id": lead.client_id,
                                     "client_created": created},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="lead", entity_id=lead.id, action="TRANSITION",
                              old_value={"status": old},
                              new_value={"status": body.to_status, "reason": body.reason,
                                         "client_id": lead.client_id},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": lead.id, "status": lead.status,
               "client": ({"id": client.id, "name": client.name, "created": created}
                          if client else None)})


# ============================================================ MASTER SPEC S7 (группа C)
# ТЗ 7-8 ч.2 + новый промпт §7.4: связанные преобразования Lead → RFQ с
# дедупликацией; «не допускай создания несвязанных дубликатов сущностей
# вследствие повторной обработки одного источника».

class ToRfqIn(BaseModel):
    title: str | None = None
    description: str | None = None


# Активные статусы RFQ (машина RFQ): терминальные WON/LOST и ARCHIVED/CANCELLED
# не блокируют повторное преобразование лида.
_RFQ_ACTIVE_STATUSES = ("NEW", "QUALIFICATION", "IN_PROGRESS", "CLARIFICATION",
                        "QUOTATION", "NEGOTIATION")


@router.post("/{lead_id}/to-rfq")
async def lead_to_rfq(lead_id: str, body: ToRfqIn,
                      session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Преобразование лида в RFQ (ТЗ 7-8 ч.2, MASTER SPEC S7).

    Связанное преобразование: RFQ наследует lead_id/client_id/приоритет и
    source_channel=LEAD; дедупликация — при активном RFQ лида повторный вызов
    возвращает 409 с существующей записью (никаких несвязанных дублей);
    аудит + событие RFQ_CREATED (правила RFQ подписаны на создание).
    """
    auth.require("lead.update")
    lead = (await session.execute(select(Lead).where(
        Lead.id == lead_id, Lead.organization_id == auth.organization_id))).scalars().first()
    if not lead:
        raise NotFound("Лид не найден")
    existing = (await session.execute(select(Rfq).where(
        Rfq.organization_id == auth.organization_id,
        Rfq.lead_id == lead.id,
        Rfq.status.in_(_RFQ_ACTIVE_STATUSES),
    ).order_by(Rfq.created_at.desc()).limit(1))).scalars().first()
    if existing:
        raise ConflictError(
            "У лида уже есть активный RFQ — повторное преобразование не создаёт дубликат",
            details={"rfq_id": existing.id, "rfq_number": existing.number,
                     "hint": "используйте существующий RFQ"})
    from app.api.v1.crud import _next_number
    from app.api.v1.resources import RESOURCE_SPECS

    rfq_spec = RESOURCE_SPECS["rfqs"]
    number = await _next_number(session, rfq_spec, auth.organization_id)
    from app.core.db import utcnow as _utcnow

    rfq = Rfq(
        organization_id=auth.organization_id,
        lead_id=lead.id,
        client_id=lead.client_id,
        number=number,
        title=(body.title or f"RFQ по лиду {lead.name}").strip()[:255],
        description=body.description,
        status="NEW",
        priority=lead.priority or "NORMAL",
        source_channel="LEAD",
        received_at=_utcnow(),
        owner_user_id=lead.owner_user_id,
    )
    session.add(rfq)
    await session.flush()
    # W15-A2 (R-10-088, ТЗ 10.88): пиннинг версии RFQ-workflow на момент создания
    # (идемпотентно; fail-open — версия это метаданные политики, не контур)
    try:
        from app.services import workflow_versioning_service

        await workflow_versioning_service.pin_instance(
            session, auth.organization_id, "RFQ", rfq.id)
    except Exception:  # noqa: BLE001
        import logging

        logging.getLogger("modulcontrol.workflow_versioning").exception(
            "rfq_workflow_pin_failed", extra={"props": {"rfq_id": rfq.id}})
    await audit_service.audit(session, entity_type="rfq", entity_id=rfq.id, action="CREATE_FROM_LEAD",
                              new_value={"lead_id": lead.id, "number": rfq.number,
                                         "client_id": lead.client_id,
                                         "source_channel": "LEAD"},
                              organization_id=auth.organization_id)
    await events.emit_event(session, event_type="RFQ_CREATED", entity_type="rfq",
                            entity_id=rfq.id,
                            payload={"number": rfq.number, "lead_id": lead.id,
                                     "source_channel": "LEAD"},
                            organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": rfq.id, "number": rfq.number, "title": rfq.title,
               "status": rfq.status, "lead_id": rfq.lead_id, "client_id": rfq.client_id})
