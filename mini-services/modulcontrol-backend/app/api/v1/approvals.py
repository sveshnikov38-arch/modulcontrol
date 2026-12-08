"""Approvals API: согласования (ТЗ 5.20, 10.52-10.56).

W2-4 (roadmap C-4): движок расширен минимально необходимым образом —
- очередь «Мои согласования» (GET /approval-requests/my): шаги, назначенные
  текущему пользователю (по пользователю или по роли), с полосой и дедлайном SLA;
- параллельный режим (ТЗ 10.55, 25 ч.2 «последовательное и параллельное
  согласование»): все шаги CURRENT; решение завершено, когда одобрены все;
  один REJECT отклоняет заявку;
- шаги, назначенные по роли (approver_role): решение доступно любому носителю
  роли организации;
- целостность переходов (ТЗ 13.62/13.63): повторная проверка статуса заявки,
  защита от повторного решения (один шаг — одно решение), блокировка SELECT ...
  FOR UPDATE строки заявки (PG) против конкурентных решений двух согласующих;
- решение по CR (entity_type="change") применяется к ChangeRequest (ТЗ 9.46:
  APPROVAL_REQUIRED → APPROVED/REJECTED);
- верификация C-4 (D-C4-1/D-C4-2): решение строго APPROVE|REJECT (иначе 422 —
  прежний разбор «всё, что не reject, — approve» принимал опечатку как одобрение);
  причина отклонения обязательна на сервере (ТЗ 10.56: Audit Log с причиной;
  контракт UI W3-UI — ≥3 символа).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service, events
from app.core.context import AuthContext, get_auth
from app.core.db import get_session, utcnow
from app.core.envelope import ok
from app.core.errors import (BusinessRuleBlocked, ConflictError, Forbidden, NotFound,
                             ValidationFailed)
from app.models.finance import ApprovalRequest, ApprovalStep
from app.models.quotes import Quote, QuoteVersion

router = APIRouter()


def _step_view(s: ApprovalStep) -> dict:
    return {"order": s.step_order, "status": s.status, "approver": s.approver_user_id,
            "approver_role": s.approver_role, "decision": s.decision,
            "decided_by": s.decided_by, "decided_at": s.decided_at.isoformat() if s.decided_at else None}


def _request_view(a: ApprovalRequest, steps: list[ApprovalStep]) -> dict:
    payload = a.payload or {}
    return {"id": a.id, "entity_type": a.entity_type, "entity_id": a.entity_id,
            "approval_type": a.approval_type, "title": a.title, "status": a.status,
            "mode": a.mode, "due_at": a.due_at.isoformat() if a.due_at else None,
            "band": payload.get("band"),
            "payload": payload,
            "steps": [_step_view(s) for s in steps]}


async def _steps_of(session: AsyncSession, approval_id: str) -> list[ApprovalStep]:
    return (await session.execute(select(ApprovalStep).where(
        ApprovalStep.approval_request_id == approval_id).order_by(ApprovalStep.step_order))).scalars().all()


def _user_may_decide(step: ApprovalStep, auth: AuthContext) -> bool:
    """Назначен ли шаг текущему пользователю (по пользователю ИЛИ по роли).

    Ролевой шаг (approver_role) может решить любой активный носитель роли своей
    организации; пользовательский шаг — только назначенный согласующий.
    """
    if step.approver_user_id:
        return step.approver_user_id == auth.user_id
    if step.approver_role:
        return step.approver_role.upper() in {r.upper() for r in auth.roles}
    return False


@router.get("/approval-requests")
async def list_approvals(session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    auth.require("quote.read")
    rows = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.organization_id == auth.organization_id,
        ApprovalRequest.status == "PENDING").order_by(ApprovalRequest.created_at.desc()).limit(50))).scalars().all()
    result = []
    for a in rows:
        steps = await _steps_of(session, a.id)
        result.append(_request_view(a, steps))
    return ok(result)


@router.get("/approval-requests/my")
async def my_approvals(session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    """Очередь «Мои согласования» (roadmap C-4 кр.1): PENDING-заявки, у которых
    текущий шаг назначен пользователю (approver_user_id) или его роли
    (approver_role). Показываются полоса (band), дедлайн SLA (due_at) и шаги;
    решение — POST /approval-requests/{id}/approve|reject (кнопки UI с reason)."""
    auth.require("quote.read")
    rows = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.organization_id == auth.organization_id,
        ApprovalRequest.status == "PENDING").order_by(ApprovalRequest.created_at.desc())
        .limit(100))).scalars().all()
    result = []
    for a in rows:
        steps = await _steps_of(session, a.id)
        current = next((s for s in steps if s.status == "CURRENT"), None)
        if current and _user_may_decide(current, auth):
            result.append(_request_view(a, steps))
    return ok(result)


class DecisionIn(BaseModel):
    decision: str  # APPROVE | REJECT
    comment: str | None = None


async def _quote_stale_version_error(session: AsyncSession, approval: ApprovalRequest) -> None:
    """P1-5: решение по согласованию, привязанному к устаревшей версии КП, невозможно.

    Проверка выполняется ДО статусного гейта (контракт e2e_p1_5: 422
    «Согласование устарело» — в т.ч. для CANCELLED-заявки после появления новой
    версии); в _apply_decision_to_entity проверка остаётся вторым рубежом.
    """
    from app.core.errors import ValidationFailed

    if approval.entity_type != "quote":
        return
    pinned_version_id = (approval.payload or {}).get("quote_version_id")
    if not pinned_version_id:
        return
    latest = (await session.execute(select(QuoteVersion).where(
        QuoteVersion.quote_id == approval.entity_id)
        .order_by(QuoteVersion.version_number.desc()).limit(1))).scalars().first()
    if latest and pinned_version_id != latest.id:
        raise ValidationFailed(
            "Согласование устарело: после подачи контент КП изменился (появилась новая "
            "версия). Решение по непросмотренной версии невозможно — подайте согласование "
            "заново по актуальной версии (POST /quotes/{id}/submit-approval).")


@router.post("/approval-requests/{approval_id}/approve")
@router.post("/approval-requests/{approval_id}/reject")
async def decide(approval_id: str, body: DecisionIn, session: AsyncSession = Depends(get_session),
                 auth: AuthContext = Depends(get_auth)):
    """Повторная проверка прав/состояния при approve (ТЗ 13.62).

    W2-4 (целостность переходов): заявка блокируется FOR UPDATE (PG) — два
    согласующих, решающих один шаг конкурентно, сериализуются; решение по
    заявке вне PENDING отклоняется (повторное решение невозможно; для
    устаревшей версии КП — прежний контракт 422 «Согласование устарело»);
    в PARALLEL-режиме все шаги CURRENT, заявка утверждается, когда одобрены все.
    """
    # FOR UPDATE: конкурентные решения двух согласующих одного шага сериализуются
    # (PostgreSQL); на SQLite запись и так сериализуется единственным writer'ом.
    approval = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.id == approval_id,
        ApprovalRequest.organization_id == auth.organization_id).with_for_update())).scalars().first()
    if not approval:
        raise NotFound("Согласование не найдено")
    # P1-5: устаревшая версия КП — решение невозможно (422), ДО статусного гейта
    await _quote_stale_version_error(session, approval)
    if approval.status != "PENDING":
        # ТЗ 13.62 (entity/workflow state): решение уже принято (или заявка
        # отменена без смены версии) — повторное выполнение одного решения
        # невозможно; дыра «CANCELLED-заявка дожимается до APPROVED» закрыта.
        raise ConflictError(
            f"Согласование в статусе {approval.status}: решение уже принято или заявка закрыта")
    # W2-4-верификация C-4 (D-C4-1): решение строго двухзначно (ТЗ 10.52–10.56 —
    # approve/reject). Прежний разбор «всё, что не содержит reject, — approve»
    # трактовал произвольное/пустое значение (опечатка, "ok", "") как ОДОБРЕНИЕ —
    # решение принималось unintended'но. Теперь любое значение вне {APPROVE, REJECT}
    # — 422, состояние заявки и сущности не меняется.
    decision = (body.decision or "").strip().upper()
    if decision not in ("APPROVE", "REJECT"):
        raise ValidationFailed(
            f"Недопустимое решение: {body.decision!r}. Доступно: APPROVE, REJECT")
    reject = decision == "REJECT"
    # D-C4-2 (ТЗ 10.56: rejection создаёт Audit Log С ПРИЧИНОЙ): причина отклонения
    # обязательна на сервере — тот же контракт, что UI W3-UI (≥3 символов) и
    # resolve Contract Deviation. Без этого audit-запись отклонения осталась бы
    # без причины при прямом вызове API мимо UI.
    if reject and len((body.comment or "").strip()) < 3:
        raise ValidationFailed(
            "Укажите причину отклонения (минимум 3 символа, ТЗ 10.56)")

    steps = await _steps_of(session, approval.id)
    current = next((s for s in steps if s.status == "CURRENT"), None)
    if not current:
        raise Forbidden("Нет активного шага согласования")
    if not _user_may_decide(current, auth):
        raise Forbidden("Вы не назначенный согласующий на этом шаге")

    current.status = "REJECTED" if reject else "APPROVED"
    current.decision = body.comment
    current.decided_at = utcnow()
    current.decided_by = auth.user_id

    if approval.mode == "PARALLEL":
        # ТЗ 10.55: параллельные согласующие; шаги не двигаются друг другом.
        if reject:
            approval.status = "REJECTED"
            approval.completed_at = utcnow()
            await _apply_decision_to_entity(session, approval, approved=False, approved_by=auth.user_id)
        elif all(s.status == "APPROVED" for s in steps):
            approval.status = "APPROVED"
            approval.completed_at = utcnow()
            await _apply_decision_to_entity(session, approval, approved=True, approved_by=auth.user_id)
    elif reject:
        approval.status = "REJECTED"
        approval.completed_at = utcnow()
        await _apply_decision_to_entity(session, approval, approved=False, approved_by=auth.user_id)
    else:
        next_step = next((s for s in steps if s.status == "WAITING"), None)
        if next_step:
            next_step.status = "CURRENT"
        else:
            approval.status = "APPROVED"
            approval.completed_at = utcnow()
            await _apply_decision_to_entity(session, approval, approved=True, approved_by=auth.user_id)

    await audit_service.audit(session, entity_type="approval_request", entity_id=approval.id,
                              action="REJECT" if reject else "APPROVE",
                              new_value={"comment": body.comment}, organization_id=auth.organization_id)
    # W1-3/GAP-035 (B-1): событие решения — атомарно с решением; подписчик
    # уведомляет подателя (requester_ids в payload; fallback — FINANCE/ADMIN).
    # Решение каждого шага доставляет событие — податель видит движение по шагам.
    await events.emit_event(
        session, event_type="APPROVAL_DECIDED", entity_type=approval.entity_type,
        entity_id=approval.entity_id,
        payload={"approval_id": approval.id, "title": approval.title,
                 "decision": "REJECT" if reject else "APPROVE",
                 "comment": body.comment or "", "decided_by": auth.user_id,
                 "requester_ids": [approval.requested_by] if approval.requested_by else [],
                 "approval_status": approval.status},
        organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": approval.id, "status": approval.status})


async def _apply_decision_to_entity(session: AsyncSession, approval: ApprovalRequest, *, approved: bool,
                                    approved_by: str | None = None) -> None:
    """Решение синхронизируется с сущностью (ТЗ 5.61: транзакционно).

    P0-2 (починка обхода): approve согласования — ТОЖЕ путь установки APPROVED,
    поэтому он проходит тот же Margin Guard, что /transition и generic PATCH:
    если последняя версия КП опустилась ниже критического порога после подачи
    на согласование, утверждение решения блокируется (409) — как и прямой переход.
    Легальный override снимает блокировку. Ошибка откатывает всю транзакцию:
    согласование остаётся PENDING.

    W2-4 (roadmap C-4 кр.3): согласование ChangeRequest (ТЗ 9.46) применяется
    к сущности: APPROVED → cr.status="APPROVED" (+approved_by, событие
    CHANGE_APPROVED — тот же контракт, что у прежнего прямого эндпоинта);
    REJECTED → cr.status="REJECTED".
    """
    if approval.entity_type == "quote":
        from app.core.errors import ValidationFailed
        from app.services.margin_guard_service import evaluate_quote_guard, active_override

        quote = (await session.execute(select(Quote).where(Quote.id == approval.entity_id))).scalars().first()
        if quote:
            # P1-5: согласование привязано к версии; если контент изменился после подачи
            # (новая версия), решение по устаревшему согласованию невозможно —
            # оно подлежит пересмотру (submit-approval по новой версии).
            pinned_version_id = (approval.payload or {}).get("quote_version_id")
            latest = (await session.execute(select(QuoteVersion).where(
                QuoteVersion.quote_id == quote.id).order_by(QuoteVersion.version_number.desc()).limit(1))).scalars().first()
            if pinned_version_id and latest and pinned_version_id != latest.id:
                raise ValidationFailed(
                    "Согласование устарело: после подачи контент КП изменился (появилась новая "
                    "версия). Решение по непросмотренной версии невозможно — подайте согласование "
                    "заново по актуальной версии (POST /quotes/{id}/submit-approval).")
            if approved:
                # Маржа могла уйти ниже порога ПОСЛЕ подачи согласования (новая версия) —
                # проверяем актуальное состояние КП, а не снапшот заявки
                guard = await evaluate_quote_guard(session, approval.organization_id, quote)
                if guard["status"] == "BLOCKED":
                    override = await active_override(session, approval.organization_id, quote.id)
                    if not override:
                        raise BusinessRuleBlocked(
                            f"Согласование не может быть утверждено: {guard['message']} "
                            "Margin Guard блокирует установку APPROVED. Требуется override "
                            "(margin.override) или исправление версии КП.")
            quote.status = "APPROVED" if approved else "REJECTED"
            if approved:
                # P1-5: APPROVED получает привязанная к согласованию версия (не «последняя» вслепую)
                version = None
                if pinned_version_id:
                    version = (await session.execute(select(QuoteVersion).where(
                        QuoteVersion.id == pinned_version_id))).scalars().first()
                if version is None:
                    version = latest
                if version:
                    version.status = "APPROVED"
                    from app.core.db import utcnow as _utcnow

                    version.approved_by = approved_by
                    version.approved_at = _utcnow()
    elif approval.entity_type == "change":
        # W2-4 (roadmap C-4 кр.3): CR-согласование идёт через Approval Engine
        # (ТЗ 9.46: APPROVAL_REQUIRED → APPROVED/REJECTED; ТЗ 10.56: rejection
        # отклоняет сущность + Audit Log с причиной — audit пишется в decide()).
        from app.models.projects import ChangeRequest

        cr = (await session.execute(select(ChangeRequest).where(
            ChangeRequest.id == approval.entity_id))).scalars().first()
        if cr:
            cr.status = "APPROVED" if approved else "REJECTED"
            if approved:
                cr.approved_by = approved_by
                # Событие одобрения — ТОЛЬКО на approve (контракт прежнего прямого
                # эндпоинта сохранён; REJECTED событие CHANGE_APPROVED не эмитит)
                await events.emit_event(
                    session, event_type="CHANGE_APPROVED", entity_type="change_request",
                    entity_id=cr.id,
                    payload={"via": "approval_engine", "approval_id": approval.id,
                             "decided_by": approved_by},
                    organization_id=approval.organization_id)
