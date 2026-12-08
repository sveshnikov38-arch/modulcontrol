"""Quotes API: версии, позиции, расчёт маржи backend'ом, Margin Guard, approval, diff (ТЗ 5.17-5.20)."""
from __future__ import annotations

import io
from datetime import date as _dt_date, timedelta

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service, events
from app.core.context import AuthContext, get_auth
from app.core.db import get_session, utcnow
from app.core.envelope import ok
from app.core.errors import BusinessRuleBlocked, ConflictError, NotFound, ValidationFailed
from app.domain import workflows
from app.domain.finance import QuoteItemCalc, calculate_quote, margin_guard_status
from app.services.margin_guard_service import (
    VIOLATION_MARGIN_BELOW_CRITICAL,
    active_override,
    evaluate_quote_guard,
)
from app.services.quote_transition_service import apply_quote_status_change
from app.services import requirement_coverage_service as rcs
from app.models.commercial import Client
from app.models.integrations import EmailMessage
from app.models.quotes import (
    MarginCheck,
    OverrideRecord,
    Quote,
    QuoteItem,
    QuoteSendCheck,
    QuoteVersion,
)
from app.models.projects import ChangeRequest
from app.models.finance import ApprovalRequest, ApprovalStep
from app.models.tenancy import Organization

router = APIRouter()


async def _quote_or_404(session: AsyncSession, auth: AuthContext, quote_id: str) -> Quote:
    quote = (await session.execute(select(Quote).where(
        Quote.id == quote_id, Quote.organization_id == auth.organization_id,
        Quote.deleted_at.is_(None)))).scalars().first()  # soft delete (Task 26-e)
    if not quote:
        raise NotFound("КП не найдено")
    return quote


async def _version_or_404(session: AsyncSession, auth: AuthContext, version_id: str) -> QuoteVersion:
    version = (await session.execute(select(QuoteVersion).join(Quote, Quote.id == QuoteVersion.quote_id).where(
        QuoteVersion.id == version_id, Quote.organization_id == auth.organization_id))).scalars().first()
    if not version:
        raise NotFound("Версия КП не найдена")
    return version


class QuoteTransitionIn(BaseModel):
    to_status: str
    reason: str | None = None


@router.post("/quotes/{quote_id}/transition")
async def transition_quote(quote_id: str, body: QuoteTransitionIn,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Переход по workflow QUOTE; охраняемые переходы требуют quote.approve (ТЗ 16 ч.1).

    P0-2: бизнес-логика (workflow, права, Margin Guard, создание согласования,
    гашение pendings) вынесена в ЕДИНУЮ точку apply_quote_status_change() —
    generic PATCH статуса проходит те же ворота, параллельной логики нет.
    """
    auth.require("quote.update")
    quote = await _quote_or_404(session, auth, quote_id)
    notes = await apply_quote_status_change(session, auth, quote, body.to_status,
                                            reason=body.reason, via="transition")
    # Доменные события КП (гэп Task 31: правила по КП жили только на control-run —
    # теперь QUOTE_SUBMITTED/QUOTE_APPROVED запускают правила немедленно;
    # QUOTE_SENT/WON/LOST транслируются в SSE/webhooks)
    await events.emit_event(session, event_type=notes["event_type"], entity_type="quote",
                            entity_id=quote.id, payload=notes["payload"],
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="quote", entity_id=quote.id, action="TRANSITION",
                              old_value={"status": notes["from"]},
                              new_value={"status": body.to_status, "reason": body.reason},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": quote.id, "status": quote.status})


@router.get("/quotes/{quote_id}/versions")
async def list_versions(quote_id: str, session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    auth.require("quote.read")
    await _quote_or_404(session, auth, quote_id)
    rows = (await session.execute(select(QuoteVersion).where(QuoteVersion.quote_id == quote_id)
                                  .order_by(QuoteVersion.version_number))).scalars().all()
    return ok([{"id": v.id, "version_number": v.version_number, "status": v.status,
                "total": v.total, "cost": v.cost, "margin": v.margin,
                "margin_percent": v.margin_percent,
                "created_at": v.created_at, "change_note": v.change_note} for v in rows])


class NewVersionIn(BaseModel):
    items: list[dict]
    change_note: str | None = None


@router.post("/quotes/{quote_id}/versions")
async def create_version(quote_id: str, body: NewVersionIn,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Любое изменение предложения создаёт версию (ТЗ 19 ч.2).

    P1-5 (approval ↔ version): новое содержимое НЕ наследует утверждение прежней
    версии молча:
      - прежние APPROVED-версии → SUPERSEDED (история сохраняется);
      - КП в APPROVED/APPROVAL_REQUIRED → DRAFT (легальные переходы workflow QUOTE);
      - PENDING-согласования отменяются — контент изменился, согласование подлежит
        пересмотру (повторный submit-approval по новой версии).

    Трассируемость требований: позиция может ссылаться только на требование
    СВОЕЙ организации и, если КП создан из RFQ, — на требование ЭТОГО RFQ
    (доказанная связь, без эвристик; ТЗ §3).
    """
    auth.require("quote.update")
    quote = await _quote_or_404(session, auth, quote_id)
    # --- валидация requirement_id позиций (доказанная связь, без эвристик) ---
    req_ids = [i.get("requirement_id") for i in body.items if i.get("requirement_id")]
    if req_ids:
        from app.models.commercial import Requirement as _Requirement

        found = {r.id: r for r in (await session.execute(select(_Requirement).where(
            _Requirement.id.in_(req_ids),
            _Requirement.organization_id == auth.organization_id))).scalars().all()}
        bad: list[str] = []
        for rid in req_ids:
            r = found.get(rid)
            if r is None:
                bad.append(rid)
            elif quote.rfq_id and r.rfq_id != quote.rfq_id:
                bad.append(rid)
        if bad:
            raise ValidationFailed(
                "requirement_id не относится к RFQ этого КП или чужой организации: "
                + ", ".join(bad))
    # W14-4 (R-09-086, ТЗ 9.94): сервисная валидация зеркалит CHECK-констрейнты
    # ck_quote_items_* (quantity > 0, цены/скидка >= 0) — честный 422 вместо 500 БД.
    for _item in body.items:
        if float(_item.get("quantity", 1) or 0) <= 0:
            raise ValidationFailed("Количество позиции должно быть больше нуля")
        for _price_field in ("cost_price", "logistics_cost", "other_cost",
                             "unit_price", "discount", "total"):
            if float(_item.get(_price_field, 0) or 0) < 0:
                raise ValidationFailed(
                    f"Поле позиции {_price_field} не может быть отрицательным")
    # P1-5: инвалидация утверждения при изменении содержимого
    prev_approved = (await session.execute(select(QuoteVersion).where(
        QuoteVersion.quote_id == quote_id, QuoteVersion.status == "APPROVED"))).scalars().all()
    for v in prev_approved:
        v.status = "SUPERSEDED"
    approval_invalidated = bool(prev_approved) or quote.status in ("APPROVED", "APPROVAL_REQUIRED")
    if quote.status in ("APPROVED", "APPROVAL_REQUIRED"):
        quote.status = "DRAFT"
    pendings = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.organization_id == auth.organization_id,
        ApprovalRequest.entity_type == "quote", ApprovalRequest.entity_id == quote.id,
        ApprovalRequest.status == "PENDING"))).scalars().all()
    for p in pendings:
        p.status = "CANCELLED"
        p.completed_at = utcnow()
    last = (await session.execute(select(QuoteVersion).where(QuoteVersion.quote_id == quote_id)
                                  .order_by(QuoteVersion.version_number.desc()).limit(1))).scalars().first()
    version = QuoteVersion(organization_id=auth.organization_id, quote_id=quote_id,
                           version_number=(last.version_number + 1) if last else 1,
                           created_by=auth.user_id, change_note=body.change_note)
    session.add(version)
    await session.flush()
    for item in body.items:
        session.add(QuoteItem(
            quote_version_id=version.id, requirement_id=item.get("requirement_id"),
            equipment_id=item.get("equipment_id"), description=item.get("description", ""),
            quantity=item.get("quantity", 1), unit=item.get("unit", "шт"),
            cost_price=item.get("cost_price", 0), logistics_cost=item.get("logistics_cost", 0),
            other_cost=item.get("other_cost", 0), markup_percent=item.get("markup_percent", 0),
            unit_price=item.get("unit_price", 0), discount=item.get("discount", 0),
            total=item.get("total", 0), supplier_id=item.get("supplier_id"),
            is_alternative=item.get("is_alternative", False),
        ))
    await session.flush()
    await _recalculate(session, auth.organization_id, quote, version)
    await audit_service.audit(session, entity_type="quote", entity_id=quote.id, action="CREATE_VERSION",
                              new_value={"version": version.version_number,
                                         "approval_invalidated": approval_invalidated,
                                         "cancelled_approvals": len(pendings),
                                         "superseded_versions": [v.version_number for v in prev_approved]},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"version_id": version.id, "version_number": version.version_number,
               "approval_invalidated": approval_invalidated,
               **version_totals(version)})


def version_totals(v: QuoteVersion) -> dict:
    return {"subtotal": v.subtotal, "discount": v.discount, "cost": v.cost,
            "margin": v.margin, "margin_percent": v.margin_percent, "total": v.total}


async def _recalculate(session: AsyncSession, org_id: str, quote: Quote, version: QuoteVersion) -> None:
    """Расчёт только backend'ом (ТЗ 5.18).

    Пересчитываются и шапка версии, и ПОЗИЦИИ: unit_price/total сохраняются,
    чтобы API/UI/DOCX показывали фактические цены (а не нули из payload).
    """
    from app.domain.finance import d as dec, q2

    items = (await session.execute(select(QuoteItem).where(QuoteItem.quote_version_id == version.id))).scalars().all()
    calcs = [QuoteItemCalc(description=i.description, quantity=float(i.quantity or 0), unit=i.unit or "шт",
                           buy_price=dec(i.cost_price or 0), logistics=dec(i.logistics_cost or 0),
                           other=dec(i.other_cost or 0), markup_percent=dec(i.markup_percent or 0),
                           discount=dec(i.discount or 0)) for i in items]
    totals = calculate_quote(calcs)
    version.subtotal, version.discount = totals.subtotal, totals.discount
    version.cost, version.margin = totals.cost, totals.margin
    version.margin_percent, version.total = totals.margin_percent, totals.total
    for item, calc in zip(items, calcs):
        unit = calc.base_sale / dec(calc.quantity) if calc.quantity else dec(0)
        item.unit_price = q2(unit)
        item.total = q2(calc.sale)
    for key in ("subtotal", "discount", "cost", "margin", "margin_percent", "total"):
        setattr(quote, key, getattr(version, key))


@router.post("/quote-versions/{version_id}/calculate")
async def calculate_version(version_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    auth.require("quote.read")
    version = await _version_or_404(session, auth, version_id)
    await _recalculate(session, auth.organization_id, version.quote if hasattr(version, "quote") else
                       (await session.execute(select(Quote).where(Quote.id == version.quote_id))).scalar_one(), version)
    await session.commit()
    return ok(version_totals(version))


@router.post("/quote-versions/{version_id}/margin-check")
async def margin_check(version_id: str, session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    """Margin Guard: пороги из настроек организации (ТЗ 5.19, 10.26).

    W2-4: вместе со статусом Guard вычисляется полоса согласования (ТЗ 10.26:
    25/18/10 как настройки организации) — ответ дополняется lane-объектом,
    полоса журналируется в margin_checks.band (roadmap B-4 кр.2). Ошибка
    конфигурации полос → fail-closed 422 (без «тихих» дефолтов).
    """
    auth.require("quote.read")
    version = await _version_or_404(session, auth, version_id)
    org = (await session.execute(select(Organization).where(Organization.id == auth.organization_id))).scalar_one()
    org_settings = org.settings or {}
    minimum = float(org_settings.get("minimum_margin", 18.0))
    critical = float(org_settings.get("critical_margin", 10.0))
    status = margin_guard_status(float(version.margin_percent or 0), minimum, critical)
    # W2-4: полоса согласования — единая точка расчёта (детерминирована, журналится)
    from app.services.approval_lane_service import load_lane_config, resolve_lane

    lane_config = await load_lane_config(session, auth.organization_id)
    lane = resolve_lane(float(version.margin_percent or 0), lane_config)
    session.add(MarginCheck(organization_id=auth.organization_id, quote_version_id=version.id,
                            calculated_margin=float(version.margin_percent or 0), required_margin=minimum,
                            status=status["status"], reason=status["message"],
                            band=lane["band"]))
    await session.commit()
    return ok({**status, "calculated_margin": float(version.margin_percent or 0), "required_margin": minimum,
               "lane": {**lane, "thresholds": lane_config}})


@router.get("/quote-versions/{version_id}/items")
async def version_items(version_id: str, session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    auth.require("quote.read")
    await _version_or_404(session, auth, version_id)
    items = (await session.execute(select(QuoteItem).where(QuoteItem.quote_version_id == version_id))).scalars().all()
    # requirement_id в ответе: UI сохраняет связь требования при создании новой
    # версии и показывает покрытие (ТЗ §3, §6)
    return ok([{"id": i.id, "description": i.description, "quantity": i.quantity, "unit": i.unit,
                "cost_price": i.cost_price, "logistics_cost": i.logistics_cost, "other_cost": i.other_cost,
                "markup_percent": i.markup_percent, "unit_price": i.unit_price, "discount": i.discount,
                "total": i.total, "equipment_id": i.equipment_id, "requirement_id": i.requirement_id,
                "is_alternative": i.is_alternative} for i in items])


@router.get("/quote-versions/{version_id}/coverage")
async def version_coverage(version_id: str, session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Покрытие требований версией КП (read-only; ТЗ §4, §6).

    Только доказанные связи (QuoteItem.requirement_id); статусы отражают
    реальное состояние; GET не создаёт записей. Повторная проверка после
    изменения версии/ответов происходит автоматически: покрытие считается
    на лету из текущих данных.
    """
    auth.require("quote.read")
    report = await rcs.coverage_for_version(session, auth.organization_id, version_id)
    if report is None:
        raise NotFound("Версия КП не найдена")
    return ok(report)


@router.get("/quotes/{quote_id}/diff")
async def quote_diff(quote_id: str, from_version: int, to_version: int,
                     session: AsyncSession = Depends(get_session), auth: AuthContext = Depends(get_auth)):
    """Что изменилось между версиями (ТЗ 19 ч.2)."""
    auth.require("quote.read")
    await _quote_or_404(session, auth, quote_id)
    v_from = (await session.execute(select(QuoteVersion).where(
        QuoteVersion.quote_id == quote_id, QuoteVersion.version_number == from_version))).scalars().first()
    v_to = (await session.execute(select(QuoteVersion).where(
        QuoteVersion.quote_id == quote_id, QuoteVersion.version_number == to_version))).scalars().first()
    if not v_from or not v_to:
        raise NotFound("Версии не найдены")
    from_items = (await session.execute(select(QuoteItem).where(QuoteItem.quote_version_id == v_from.id))).scalars().all()
    to_items = (await session.execute(select(QuoteItem).where(QuoteItem.quote_version_id == v_to.id))).scalars().all()
    added = len(to_items) - len(from_items)
    changes = []
    for ti in to_items:
        fi = next((f for f in from_items if f.equipment_id == ti.equipment_id or f.description == ti.description), None)
        if fi and float(ti.unit_price) != float(fi.unit_price):
            changes.append({"description": ti.description, "field": "unit_price",
                            "old": float(fi.unit_price), "new": float(ti.unit_price)})
    return ok({
        "items_added": max(added, 0), "items_removed": max(-added, 0), "price_changes": changes,
        "margin_delta_percent": float(v_to.margin_percent or 0) - float(v_from.margin_percent or 0),
        "total_delta": float(v_to.total or 0) - float(v_from.total or 0),
    })


class SubmitApprovalIn(BaseModel):
    reason: str | None = None


async def _create_quote_approval(session: AsyncSession, auth: AuthContext, quote: Quote,
                                 reason: str | None = None) -> ApprovalRequest:
    """Единый путь создания согласования КП (submit-approval и переход статуса).

    - Margin Guard: BLOCKED запрещает отправку на согласование (ТЗ 5.19);
    - полоса согласования (ТЗ 10.26, W2-4): вычисляется approval_lane_service;
      BLOCKED-полоса также запрещает submit (совпадает с Guard-зоной при дефолтах);
      полоса журналируется в payload и в due_at-планировании SLA;
    - идемпотентность: повторный вызов при активном PENDING-согласовании не создаёт дубль;
    - тип: LOW_MARGIN для полос MANAGER/DIRECTOR (маржинальные согласования,
      совместимо с дедупом seeded-правила Margin Guard), OTHER — NO_APPROVAL;
      согласующие — роли полосы (org-настройка approval_lane_roles,
      дефолт ADMIN/OWNER — как до W2-4, права ролей не расширены).
    """
    from app.services.approval_lane_service import (BAND_BLOCKED, BAND_MANAGER,
                                                    BAND_DIRECTOR, load_lane_config,
                                                    parse_lane_roles, resolve_lane)

    version = (await session.execute(select(QuoteVersion).where(QuoteVersion.quote_id == quote.id)
                                     .order_by(QuoteVersion.version_number.desc()).limit(1))).scalars().first()
    if not version:
        raise NotFound("У КП нет версий")
    org = (await session.execute(select(Organization).where(Organization.id == auth.organization_id))).scalar_one()
    org_settings = org.settings or {}
    minimum = float(org_settings.get("minimum_margin", 18.0))
    guard = margin_guard_status(float(version.margin_percent or 0), minimum,
                                float(org_settings.get("critical_margin", 10.0)))
    if guard["status"] == "BLOCKED":
        raise BusinessRuleBlocked(guard["message"])
    # W2-4: полоса согласования (ТЗ 10.26); неверная конфигурация → fail-closed (ошибка,
    # не «тихий» дефолт). BLOCKED-полоса запрещает submit независимо от Guard-порогов.
    lane_config = await load_lane_config(session, auth.organization_id)
    lane = resolve_lane(float(version.margin_percent or 0), lane_config)
    if lane["band"] == BAND_BLOCKED:
        raise BusinessRuleBlocked(
            f"Полоса согласования BLOCKED (маржа {float(version.margin_percent or 0):.1f}% "
            f"ниже порога {lane_config['director_threshold']}%): отправка на согласование "
            "запрещена (ТЗ 10.26). Доступен управляемый override: "
            "POST /quotes/{id}/margin-override (margin.override, причина, влияние, подтверждение).")
    pending = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.organization_id == auth.organization_id,
        ApprovalRequest.entity_type == "quote", ApprovalRequest.entity_id == quote.id,
        ApprovalRequest.status == "PENDING"))).scalars().first()
    if pending:
        # P1-5/W17-FINAL: инвариант пиннинга версии (решение применяется к
        # ПРОСМОТРЕННОЙ версии) обязателен на ЛЮБОМ пути создания заявки.
        # Идемпотентная ветка может вернуть заявку, созданную движком правил
        # (sys-margin-guard) ДО появления текущей версии — её payload не содержит
        # quote_version_id. Дозаполняем пиннинг текущей версии, не создавая дубль.
        _pl = dict(pending.payload or {})
        if not _pl.get("quote_version_id"):
            _pl["quote_version_id"] = version.id
            _pl["quote_version_number"] = version.version_number
            pending.payload = _pl
            await session.flush()
        return pending
    approval = ApprovalRequest(organization_id=auth.organization_id, entity_type="quote",
                               entity_id=quote.id,
                               approval_type="LOW_MARGIN" if lane["band"] in (BAND_MANAGER, BAND_DIRECTOR) else "OTHER",
                               title=f"Согласование КП {quote.number}: маржа {float(version.margin_percent):.1f}%",
                               mode="SEQUENTIAL", requested_by=auth.user_id, request_reason=reason,
                               payload={"margin_percent": float(version.margin_percent or 0),
                                        "total": float(version.total or 0),
                                        # P1-5: согласование привязано к конкретной версии КП —
                                        # решение применяется только к просмотренной версии
                                        "quote_version_id": version.id,
                                        "quote_version_number": version.version_number,
                                        # W2-4 (roadmap B-4 кр.2): полоса и пороги журналируются
                                        "band": lane["band"],
                                        "lane_thresholds": dict(lane_config),
                                        "approval_required_by_lane": True})
    # W2-4 (C-4, ТЗ 14.95): дедлайн SLA из org-настройки (дефолт 48 ч — константа
    # планировщика); планировщик эскалирует по фактическому due_at заявки.
    from app.workers.scheduler import APPROVAL_SLA_HOURS

    sla_hours = org_settings.get("approval_sla_hours", APPROVAL_SLA_HOURS)
    try:
        sla_hours_f = float(sla_hours)
        if sla_hours_f < 0:
            raise ValueError
    except (TypeError, ValueError):
        raise ValidationFailed(
            f"Настройка approval_sla_hours должна быть неотрицательным числом "
            f"(получено {sla_hours!r})")
    approval.due_at = utcnow() + timedelta(hours=sla_hours_f)
    session.add(approval)
    await session.flush()
    # W2-4 (roadmap B-4): роли согласующих полосы (ТЗ 10.26: manager/director);
    # дефолт — прежний состав (ADMIN/OWNER); резолв через единую _users_with_role
    # (только ACTIVE-пользователи, как и в остальных контурах движка)
    from app.events.subscribers import _users_with_role

    lane_roles = parse_lane_roles(org_settings)
    approvers = await _users_with_role(session, auth.organization_id,
                                       *lane_roles.get(lane["band"], ["ADMIN", "OWNER"]))
    if not approvers:
        approvers = [auth.user_id]  # прежний fallback: без согласующих заявку не «теряем»
    max_steps = 3 if lane["band"] in (BAND_MANAGER, BAND_DIRECTOR) else 2
    for i, uid in enumerate(approvers[:max_steps], start=1):
        session.add(ApprovalStep(approval_request_id=approval.id, step_order=i,
                                 approver_user_id=uid, status="CURRENT" if i == 1 else "WAITING"))
    await audit_service.audit(session, entity_type="quote", entity_id=quote.id, action="SUBMIT_APPROVAL",
                              new_value={"margin": float(version.margin_percent or 0),
                                         "approval_id": approval.id}, organization_id=auth.organization_id)
    # W1-3/GAP-035 (B-1): эмиты согласования — событие создаётся АТОМАРНО с
    # подачей (EventRecord+Outbox в той же транзакции); воркер доставит
    # IN_APP-уведомление согласующим (subscribers.on_approval). Эмиты ТОЛЬКО
    # на пути создания: повторная подача при активном PENDING выходит выше
    # (идемпотентность) — дубли событий невозможны. approver_ids — фактические
    # согласующие (иначе подписчик адресует всем FINANCE/ADMIN).
    await events.emit_event(
        session, event_type="APPROVAL_REQUESTED", entity_type="quote", entity_id=quote.id,
        payload={"approval_id": approval.id, "title": approval.title,
                 "reason": reason or "", "approver_ids": approvers,
                 "requested_by": auth.user_id,
                 "margin_percent": float(version.margin_percent or 0),
                 "band": lane["band"],
                 "quote_version_id": version.id},
        organization_id=auth.organization_id)
    return approval


@router.post("/quotes/{quote_id}/submit-approval")
async def submit_approval(quote_id: str, body: SubmitApprovalIn,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """AI не может обходить approval workflow (ТЗ 5.20, 10.11)."""
    auth.require("quote.update")
    quote = await _quote_or_404(session, auth, quote_id)
    approval = await _create_quote_approval(session, auth, quote, body.reason)
    quote.status = "APPROVAL_REQUIRED"
    await session.commit()
    return ok({"approval_id": approval.id, "status": approval.status})


# ---------- Выгрузка КП для клиента (DOCX) ----------

def _fmt_money_rus(x) -> str:
    """1234567.5 → «1 234 567,50» (русская типографика)."""
    return f"{float(x or 0):,.2f}".replace(",", " ").replace(".", ",")


def _fmt_qty_rus(x) -> str:
    f = float(x or 0)
    if f.is_integer():
        return str(int(f))
    return f"{f:.3f}".rstrip("0").rstrip(".").replace(".", ",")


def _quote_docx(*, quote: Quote, version: QuoteVersion, items: list[QuoteItem],
                org_name: str, client_name: str | None) -> bytes:
    """Клиентский DOCX: ТОЛЬКО продажные данные — без себестоимости, маржи и поставщиков."""
    import docx as docx_lib
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    currency = "₽" if (quote.currency or "RUB").upper() in ("RUB", "RUR") else quote.currency

    doc = docx_lib.Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)

    head = doc.add_paragraph()
    head_run = head.add_run(org_name or "Поставщик")
    head_run.bold = True
    head_run.font.size = Pt(13)

    doc.add_heading(f"Коммерческое предложение №{quote.number}", level=1)
    line = f"Дата: {_dt_date.today().strftime('%d.%m.%Y')}"
    if quote.valid_until:
        line += f"  ·  Действительно до: {quote.valid_until.strftime('%d.%m.%Y')}"
    doc.add_paragraph(line)
    if client_name:
        doc.add_paragraph(f"Клиент: {client_name}")
    if quote.title:
        doc.add_paragraph(quote.title)

    table = doc.add_table(rows=1, cols=6)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    widths = (Cm(0.9), Cm(8.6), Cm(1.4), Cm(1.6), Cm(2.6), Cm(2.9))
    headers = ("№", "Наименование", "Ед.", "Кол-во", f"Цена, {currency}", f"Сумма, {currency}")
    for i, (cell, text) in enumerate(zip(table.rows[0].cells, headers)):
        cell.text = ""
        run = cell.paragraphs[0].add_run(text)
        run.bold = True
        cell.width = widths[i]
    for idx, item in enumerate(items, start=1):
        cells = table.add_row().cells
        values = (str(idx), item.description or "", item.unit or "шт",
                  _fmt_qty_rus(item.quantity), _fmt_money_rus(item.unit_price), _fmt_money_rus(item.total))
        for i, (cell, text) in enumerate(zip(cells, values)):
            cell.text = ""
            cell.paragraphs[0].add_run(text)
            cell.width = widths[i]

    doc.add_paragraph()
    totals = [("Сумма:", _fmt_money_rus(version.subtotal))]
    if float(version.discount or 0) > 0:
        totals.append(("Скидка:", _fmt_money_rus(version.discount)))
    totals.append(("ИТОГО:", _fmt_money_rus(version.total)))
    for label, value in totals:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        run = p.add_run(f"{label} {value} {currency}")
        run.bold = label.startswith("ИТОГО")

    note = doc.add_paragraph()
    note_run = note.add_run("Будем рады ответить на ваши вопросы и подготовить расчёт под ваш объём. "
                            "Условия оплаты, сроки поставки и состав работ согласовываются в договоре.")
    note_run.italic = True
    note_run.font.size = Pt(9)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@router.get("/quotes/{quote_id}/export")
async def export_quote(quote_id: str, version_number: int | None = None,
                       session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    """Выгрузка КП в DOCX для клиента (кнопка «Скачать КП»).

    В документ попадают только клиентские данные: позиции, цены, скидка, итог.
    Себестоимость, маржа и поставщики — внутренние поля и не выгружаются.
    """
    auth.require("quote.read")
    quote = await _quote_or_404(session, auth, quote_id)
    q = select(QuoteVersion).where(QuoteVersion.quote_id == quote_id)
    if version_number:
        q = q.where(QuoteVersion.version_number == version_number)
    version = (await session.execute(q.order_by(QuoteVersion.version_number.desc()).limit(1))).scalars().first()
    if not version:
        raise NotFound("У КП нет версий — сначала добавьте позиции")
    items = (await session.execute(select(QuoteItem).where(QuoteItem.quote_version_id == version.id)
                                   .order_by(QuoteItem.created_at))).scalars().all()
    org = (await session.execute(select(Organization).where(Organization.id == auth.organization_id))).scalar_one()
    client = (await session.execute(select(Client).where(Client.id == quote.client_id))).scalars().first() \
        if quote.client_id else None
    data = _quote_docx(quote=quote, version=version, items=list(items),
                       org_name=org.name, client_name=client.name if client else None)
    safe = "".join(ch for ch in quote.number if ch.isalnum() or ch in "-_") or "quote"
    filename = f"{safe}-v{version.version_number}.docx"
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


# ---------- Отправка КП клиенту ----------

class SendQuoteIn(BaseModel):
    recipient: str | None = None
    message: str | None = None


@router.post("/quotes/{quote_id}/send")
async def send_quote(quote_id: str, body: SendQuoteIn,
                     session: AsyncSession = Depends(get_session),
                     auth: AuthContext = Depends(get_auth)):
    """Отправка КП клиенту из системы.

    - Подключён почтовый ящик (Настройки → Интеграции → «Почтовый ящик (SMTP)») —
      письмо с DOCX-вложением отправляется реально (delivery="SMTP"), EmailMessage → SENT;
      любой SMTP-сбой — честная ошибка без изменения статуса КП.
    - Ящик не подключён — письмо сохраняется как исходящий черновик (delivery="DRAFT_ONLY"),
      DOCX скачивается кнопкой рядом; КП в статусе «Согласовано» переводится в «Отправлено».
    """
    auth.require("quote.update")
    quote = await _quote_or_404(session, auth, quote_id)
    version = (await session.execute(select(QuoteVersion).where(QuoteVersion.quote_id == quote_id)
                                     .order_by(QuoteVersion.version_number.desc()).limit(1))).scalars().first()
    if not version:
        raise NotFound("У КП нет версий — нечего отправлять")
    # P0-3: Pre-send Checklist — единые ворота отправки (те же, что у /transition → SENT
    # и generic PATCH): блокеры данных/маржи → 409, снимок попытки — в quote_send_checks.
    recipient = (body.recipient or "").strip()
    from app.services.quote_send_checklist_service import enforce_send_checklist

    await enforce_send_checklist(session, auth, quote, recipient=recipient or None)
    org = (await session.execute(select(Organization).where(Organization.id == auth.organization_id))).scalar_one()
    currency = "₽" if (quote.currency or "RUB").upper() in ("RUB", "RUR") else quote.currency
    subject = f"Коммерческое предложение {quote.number}"
    letter = body.message or (
        "Добрый день!\n\n"
        f"Направляем коммерческое предложение {quote.number}"
        + (f" «{quote.title}»" if quote.title else "") + ".\n"
        f"Итоговая стоимость: {_fmt_money_rus(version.total)} {currency}."
        + (f" Предложение действительно до {quote.valid_until.strftime('%d.%m.%Y')}." if quote.valid_until else "")
        + "\n\nБудем рады ответить на ваши вопросы.\n\nС уважением,\n" + (org.name or "")
    )

    from app.services import mailer

    mailbox = await mailer.org_mailbox(session, auth.organization_id)
    delivery = "DRAFT_ONLY"
    sender: str | None = None
    email_status = "DRAFT"
    classification: dict = {"type": "QUOTE_OUT"}
    if mailbox:
        if not recipient:
            raise ValidationFailed(
                "Почтовый ящик подключён: укажите email клиента — письмо будет отправлено реально")
        items = (await session.execute(select(QuoteItem).where(
            QuoteItem.quote_version_id == version.id).order_by(QuoteItem.created_at))).scalars().all()
        client = (await session.execute(select(Client).where(Client.id == quote.client_id))).scalars().first() \
            if quote.client_id else None
        docx = _quote_docx(quote=quote, version=version, items=list(items),
                           org_name=org.name, client_name=client.name if client else None)
        try:
            sent = await mailer.send_with(mailbox, to_addrs=[recipient], subject=subject,
                                          body_text=letter,
                                          attachments=[(f"{quote.number}.docx", docx)])
        except mailer.MailDeliveryError as e:
            raise ValidationFailed(f"Письмо не отправлено: {e}") from e
        delivery = "SMTP"
        email_status = "SENT"
        sender = sent["from"]
        classification["message_id"] = sent["message_id"]
        classification["integration_id"] = sent["integration_id"]
    email_row = EmailMessage(organization_id=auth.organization_id, direction="OUT",
                             status=email_status, sender=sender,
                             recipients=[recipient] if recipient else [],
                             subject=subject, body_text=letter, entity_type="quote", entity_id=quote.id,
                             classification=classification)
    session.add(email_row)
    await session.flush()
    old = quote.status
    transitioned = False
    if old == "APPROVED" and workflows.can_transition("QUOTE", old, "SENT"):
        quote.status = "SENT"
        transitioned = True
        # То же событие, что у /transition (правила + SSE + webhooks)
        await events.emit_event(session, event_type="QUOTE_SENT", entity_type="quote",
                                entity_id=quote.id,
                                payload={"from": old, "to": "SENT", "number": quote.number,
                                         "via": "send"},
                                organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="quote", entity_id=quote.id, action="SEND_TO_CLIENT",
                              old_value={"status": old},
                              new_value={"status": quote.status, "recipient": recipient,
                                         "email_id": email_row.id, "delivery": delivery},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"email_id": email_row.id, "email_status": email_status, "quote_status": quote.status,
               "transitioned": transitioned, "delivery": delivery})

# ---------- Pre-send Quote Checklist (P0-3) ----------

@router.get("/quotes/{quote_id}/send-checklist")
async def get_send_checklist(quote_id: str, recipient: str | None = None,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Живой чеклист отправки КП (P0-3) + история попыток (quote_send_checks).

    GET только читает: снимки пишутся enforcement'ом на реальные попытки отправки
    (send / transition → SENT / PATCH). Блокеры: версия, позиции, заполненность,
    получатель, Margin Guard; предупреждения: срок действия, утверждение.
    recipient — email из формы отправки: диалог перезапрашивает чеклист при вводе,
    чтобы блокер «получатель не определён» снимался живо (backend — единый источник).
    """
    auth.require("quote.read")
    quote = await _quote_or_404(session, auth, quote_id)
    from app.services.quote_send_checklist_service import evaluate_send_checklist

    report = await evaluate_send_checklist(session, auth.organization_id, quote,
                                           recipient=(recipient or "").strip() or None)
    history = (await session.execute(select(QuoteSendCheck).where(
        QuoteSendCheck.organization_id == auth.organization_id,
        QuoteSendCheck.quote_id == quote.id,
    ).order_by(QuoteSendCheck.created_at.desc()).limit(10))).scalars().all()
    return ok({**report,
               "history": [{"id": h.id, "result": h.result, "items": h.items,
                            "actor": h.actor, "created_at": h.created_at} for h in history]})


# ---------- Управляемая политика готовности КП (HARDENING II §5) ----------

class ReadinessOverrideIn(BaseModel):
    """Тело исключения готовности: ПРИЧИНА + ВЛИЯНИЕ + ОБОСНОВАНИЕ + ПОДТВЕРЖДЕНИЕ.

    НАРУШЕНИЕ система вычисляет сама (оценка готовности по данным версии КП) —
    клиент не может «объявить» готовность или её отсутствие.
    """
    reason: str | None = None            # ПРИЧИНА (обязательное)
    financial_impact: str | None = None  # ВЛИЯНИЕ: финансовое (обязательное)
    schedule_impact: str | None = None   # ВЛИЯНИЕ: сроковое (опционально)
    justification: str | None = None     # ОБОСНОВАНИЕ / доказательства (обязательное)
    confirm: bool = False                # ПОДТВЕРЖДЕНИЕ (обязательное true)


@router.get("/quotes/{quote_id}/send-readiness")
async def get_send_readiness(quote_id: str, session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Оценка готовности КП к отправке + режим политики (read-only, HARDENING II §5).

    Замечания (каждое с источником и основанием): непокрытые обязательные
    требования, частично покрытые, открытые уточнения, неподтверждённые связи
    после повторного извлечения, конфликты, допущения, исключения.
    Режим политики: WARN (по умолчанию — прежнее поведение) | BLOCK |
    CONTROLLED_OVERRIDE; would_block вычисляется, но НЕ блокирует здесь —
    блокировка происходит только в существующих воротах отправки.
    """
    auth.require("quote.read")
    quote = await _quote_or_404(session, auth, quote_id)
    from app.services.quote_readiness_service import assess_quote_readiness
    from app.services.quote_send_checklist_service import _latest_version

    version = await _latest_version(session, quote)
    assessment = await assess_quote_readiness(session, auth.organization_id, quote, version)
    return ok(assessment)


@router.post("/quotes/{quote_id}/readiness-override")
async def readiness_override(quote_id: str, body: ReadinessOverrideIn,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Управляемое исключение готовности КП (HARDENING II §5) — полная
    обязательная последовательность:

    НАРУШЕНИЕ → ПРИЧИНА → ВЛИЯНИЕ → ПРОВЕРКА ПРАВА → ПОДТВЕРЖДЕНИЕ → EXECUTION → AUDIT.

    Доступно ТОЛЬКО в режиме политики CONTROLLED_OVERRIDE (настройка организации
    quote_readiness_policy; по умолчанию WARN — исключение не применимо).
    Исключение:
    - относится к конкретному КП и КОНКРЕТНОЙ версии (новая версия пере-проверяется
      полностью — прежний override не наследуется, как и согласования версий P1-5);
    - НЕ меняет глобальные настройки и не «отключает» проверку покрытия;
    - НЕ стирает нарушение: замечания остаются в оценке готовности, запись —
      в override_records и audit навсегда;
    - не меняет статус КП (переходы — только через существующую статус-машину).
    """
    auth.require("quote.update")
    quote = await _quote_or_404(session, auth, quote_id)
    from app.services.quote_readiness_service import (
        POLICY_CONTROLLED_OVERRIDE,
        VIOLATION_REQUIREMENT_COVERAGE,
        active_readiness_override,
        assess_quote_readiness,
    )
    from app.services.quote_send_checklist_service import _latest_version

    version = await _latest_version(session, quote)
    if not version:
        raise ValidationFailed("У КП нет версии предложения — исключение не применимо")

    # Идемпотентность / режим политики
    assessment = await assess_quote_readiness(session, auth.organization_id, quote, version)
    if assessment["policy"]["mode"] != POLICY_CONTROLLED_OVERRIDE:
        raise ValidationFailed(
            f"Режим политики готовности — {assessment['policy']['mode']}: управляемое "
            "исключение доступно только в режиме CONTROLLED_OVERRIDE (настройка организации "
            "quote_readiness_policy)")
    existing = await active_readiness_override(session, auth.organization_id, quote.id, version.id)
    if existing:
        return ok({**_override_to_dict(existing), "idempotent": True})

    # 1. НАРУШЕНИЕ — вычисляется системой по данным версии
    if not assessment["blocking_conditions"]:
        raise ValidationFailed(
            "Блокирующие условия готовности не обнаружены — исключение не применимо")

    # 2. ПРИЧИНА — обязательное содержательное поле
    reason = (body.reason or "").strip()
    if len(reason) < 10:
        raise ValidationFailed("Причина исключения обязательна (минимум 10 символов)")

    # 3. ВЛИЯНИЕ — финансовое влияние обязательно, сроковое опционально
    financial_impact = (body.financial_impact or "").strip()
    if not financial_impact:
        raise ValidationFailed("Финансовое влияние исключения обязательно для заполнения")
    schedule_impact = (body.schedule_impact or "").strip() or None

    # 4. ПРОВЕРКА ПРАВА — на backend (UI может скрывать кнопку, backend проверяет сам)
    auth.require("margin.override")

    # 5. ПОДТВЕРЖДЕНИЕ — явное осознанное согласие уполномоченного пользователя
    justification = (body.justification or "").strip()
    if body.confirm is not True:
        raise ValidationFailed("Требуется явное подтверждение исключения (confirm=true)")
    if len(justification) < 10:
        raise ValidationFailed("Обоснование/доказательства обязательны (минимум 10 символов)")

    # EXECUTION — запись исключения, привязанная к версии; статус КП не меняется
    record = OverrideRecord(
        organization_id=auth.organization_id,
        entity="quote", entity_id=quote.id,
        entity_version_id=version.id, entity_version_number=version.version_number,
        violation_type=VIOLATION_REQUIREMENT_COVERAGE,
        violation_snapshot={
            "blocking_conditions": assessment["blocking_conditions"],
            "summary": assessment["summary"],
            "mode": assessment["mode"],
        },
        before_state=quote.status, after_state=quote.status,
        threshold=0.0, actual_value=float(assessment["summary"]["mandatory_uncovered"]),
        financial_impact=financial_impact, schedule_impact=schedule_impact,
        reason=reason, justification=justification,
        actor=auth.user_id, actor_role=",".join(auth.roles) if auth.roles else None,
        result="EXECUTED",
    )
    session.add(record)
    await session.flush()
    await audit_service.audit(
        session, entity_type="quote", entity_id=quote.id, action="READINESS_OVERRIDE",
        old_value={"would_block": True, "version_id": version.id,
                   "version_number": version.version_number},
        new_value={"override_id": record.id, "violation_type": VIOLATION_REQUIREMENT_COVERAGE,
                   "blocking_conditions": assessment["blocking_conditions"], "reason": reason},
        organization_id=auth.organization_id)
    await session.commit()
    return ok(_override_to_dict(record))


# ---------- Override Margin Guard (P0-2) ----------

class MarginOverrideIn(BaseModel):
    """Тело override: ПРИЧИНА + ВЛИЯНИЕ + ОБОСНОВАНИЕ + ПОДТВЕРЖДЕНИЕ.

    НАРУШЕНИЕ система вычисляет сама (по данным версии КП) — клиент не может
    «объявить» нарушение или его отсутствие.
    """
    reason: str | None = None            # ПРИЧИНА (обязательное)
    financial_impact: str | None = None  # ВЛИЯНИЕ: финансовое (обязательное)
    schedule_impact: str | None = None   # ВЛИЯНИЕ: сроковое (опционально)
    justification: str | None = None     # ОБОСНОВАНИЕ / доказательства (обязательное)
    confirm: bool = False                # ПОДТВЕРЖДЕНИЕ (обязательное true)


def _override_to_dict(r: OverrideRecord) -> dict:
    return {
        "id": r.id, "entity": r.entity, "entity_id": r.entity_id,
        "entity_version_id": r.entity_version_id, "entity_version_number": r.entity_version_number,
        "violation_type": r.violation_type, "violation_snapshot": r.violation_snapshot,
        "before_state": r.before_state, "after_state": r.after_state,
        "threshold": r.threshold, "actual_value": r.actual_value,
        "financial_impact": r.financial_impact, "schedule_impact": r.schedule_impact,
        "reason": r.reason, "justification": r.justification,
        "actor": r.actor, "actor_role": r.actor_role,
        "result": r.result, "created_at": r.created_at,
    }


@router.get("/quotes/{quote_id}/margin-override")
async def get_margin_override(quote_id: str, session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Состояние Margin Guard КП + журнал override.

    Нарушение остаётся видимым ПОСЛЕ override: guard пересчитывается из данных
    версии каждый раз (override не «стирает» ни нарушение, ни маржу, ни порог).

    P0-2 (семантика состояний, однозначность): ответ различает ТРИ независимых
    измерения, чтобы последующий разработчик не принял намеренное состояние
    за ошибку:
      workflow_status     — где КП в статус-машине (напр. APPROVED);
      margin_guard_status — вердикт Guard по последней версии (напр. BLOCKED —
                            нарушение сохраняется и после override);
      override_status     — ACTIVE (действующий EXECUTED-override) | NONE;
      effective_state     — итог: APPROVED_WITH_EXCEPTION, если workflow=APPROVED
                            при действующем override (осознанное продолжение),
                            иначе workflow_status.
    """
    auth.require("quote.read")
    quote = await _quote_or_404(session, auth, quote_id)
    guard = await evaluate_quote_guard(session, auth.organization_id, quote)
    overrides = (await session.execute(select(OverrideRecord).where(
        OverrideRecord.organization_id == auth.organization_id,
        OverrideRecord.entity == "quote", OverrideRecord.entity_id == quote.id,
    ).order_by(OverrideRecord.created_at.desc()))).scalars().all()
    override_active = any(r.result == "EXECUTED" for r in overrides)
    override_status = "ACTIVE" if override_active else "NONE"
    effective_state = "APPROVED_WITH_EXCEPTION" if (quote.status == "APPROVED" and override_active) \
        else quote.status
    return ok({"guard": guard,
               "overrides": [_override_to_dict(r) for r in overrides],
               "workflow_status": quote.status,
               "margin_guard_status": guard["status"],
               "override_status": override_status,
               "effective_state": effective_state})


@router.post("/quotes/{quote_id}/margin-override")
async def margin_override(quote_id: str, body: MarginOverrideIn,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Управляемый override Margin Guard — полная обязательная последовательность:

    НАРУШЕНИЕ → ПРИЧИНА → ВЛИЯНИЕ → ПРОВЕРКА ПРАВА → ПОДТВЕРЖДЕНИЕ → EXECUTION → AUDIT.

    Override:
    - относится к конкретному КП / его версии / конкретному нарушению
      MARGIN_BELOW_CRITICAL / конкретному переходу (→ APPROVED);
    - НЕ меняет глобальные настройки организации и не «отключает» Guard;
    - НЕ отменяет нарушение: нарушение, маржа, порог и влияние остаются
      в override_records, margin_checks и audit навсегда;
    - не расширяет workflow: статус должен уметь легальный переход в APPROVED.
    """
    auth.require("quote.update")
    quote = await _quote_or_404(session, auth, quote_id)

    # Идемпотентность / состояние КП
    if quote.status == "APPROVED":
        existing = await active_override(session, auth.organization_id, quote.id)
        if existing:
            return ok({**_override_to_dict(existing), "idempotent": True,
                       "quote_status": quote.status})
        raise ConflictError("КП уже утверждено — override не требуется")
    if quote.status in ("SENT", "NEGOTIATION", "WON", "LOST", "CANCELLED", "REJECTED"):
        raise ConflictError(f"КП в статусе {quote.status}: этап утверждения пройден — override невозможен")

    # 1. НАРУШЕНИЕ — вычисляется системой по данным версии (не по словам клиента)
    guard = await evaluate_quote_guard(session, auth.organization_id, quote)
    if not guard["violation"]:
        raise ValidationFailed(
            f"Нарушение Margin Guard не обнаружено (маржа {guard['margin_percent']}% — "
            f"статус {guard['status']}): override не применим")

    # 2. ПРИЧИНА — обязательное содержательное поле
    reason = (body.reason or "").strip()
    if len(reason) < 10:
        raise ValidationFailed("Причина override обязательна (минимум 10 символов)")

    # 3. ВЛИЯНИЕ — финансовое влияние обязательно, сроковое опционально
    financial_impact = (body.financial_impact or "").strip()
    if not financial_impact:
        raise ValidationFailed("Финансовое влияние override обязательно для заполнения")
    schedule_impact = (body.schedule_impact or "").strip() or None

    # 4. ПРОВЕРКА ПРАВА — на backend (UI может скрывать кнопку, backend проверяет сам)
    auth.require("margin.override")

    # 5. ПОДТВЕРЖДЕНИЕ — явное осознанное согласие уполномоченного пользователя
    justification = (body.justification or "").strip()
    if body.confirm is not True:
        raise ValidationFailed("Требуется явное подтверждение override (confirm=true)")
    if len(justification) < 10:
        raise ValidationFailed("Обоснование/доказательства обязательны (минимум 10 символов)")

    # EXECUTION ограничен workflow: переход в APPROVED должен существовать в статус-машине
    from app.domain import workflows as _workflows

    if not _workflows.can_transition("QUOTE", quote.status, "APPROVED"):
        raise ValidationFailed(
            f"Override не расширяет workflow: из статуса {quote.status} переход в APPROVED "
            "невозможен — проведите КП через расчёт и проверку маржи")

    # EXECUTION — запись override создаётся в той же транзакции, что и переход:
    # любой сбой (workflow, права, guard) откатывает и запись, и смену статуса
    version = guard.get("quote_version_id")
    version_number = guard.get("quote_version_number")
    record = OverrideRecord(
        organization_id=auth.organization_id,
        entity="quote", entity_id=quote.id,
        entity_version_id=version, entity_version_number=version_number,
        violation_type=VIOLATION_MARGIN_BELOW_CRITICAL,
        violation_snapshot={
            "margin_percent": guard["margin_percent"],
            "minimum_margin": guard["minimum_margin"],
            "critical_margin": guard["critical_margin"],
            "guard_status": guard["status"],
            "guard_message": guard["message"],
        },
        before_state=quote.status, after_state="APPROVED",
        threshold=guard["critical_margin"], actual_value=guard["margin_percent"],
        financial_impact=financial_impact, schedule_impact=schedule_impact,
        reason=reason, justification=justification,
        actor=auth.user_id, actor_role=",".join(auth.roles) if auth.roles else None,
        result="EXECUTED",
    )
    session.add(record)
    await session.flush()  # запись видна enforce'у в этой же транзакции

    notes = await apply_quote_status_change(session, auth, quote, "APPROVED", via="override")

    # AUDIT — evidence нарушения остаётся в margin_checks и audit_log навсегда
    session.add(MarginCheck(
        organization_id=auth.organization_id, quote_version_id=version,
        calculated_margin=guard["margin_percent"], required_margin=guard["minimum_margin"],
        status="BLOCKED", band="BLOCKED",
        reason=f"Override {record.id}: КП утверждено с нарушением порога. Причина: {reason[:200]}"))
    await events.emit_event(session, event_type=notes["event_type"], entity_type="quote",
                            entity_id=quote.id, payload=notes["payload"],
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="quote", entity_id=quote.id, action="TRANSITION",
                              old_value={"status": notes["from"]},
                              new_value={"status": "APPROVED", "via": "override",
                                         "override_id": record.id},
                              organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="quote", entity_id=quote.id, action="MARGIN_OVERRIDE",
                              old_value={"status": notes["from"], "margin_percent": guard["margin_percent"],
                                         "threshold": guard["critical_margin"]},
                              new_value={"override_id": record.id, "status": "APPROVED",
                                         "reason": reason, "financial_impact": financial_impact,
                                         "schedule_impact": schedule_impact,
                                         "justification": justification},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({**_override_to_dict(record), "idempotent": False, "quote_status": quote.status})
