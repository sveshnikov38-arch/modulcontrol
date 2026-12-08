"""Единая бизнес-логика смены статуса КП (P0-2).

Требование протокола: «Margin Guard должен быть единой бизнес-защитой» —
никакой параллельной логики для /transition и generic PATCH. Оба пути
вызывают apply_quote_status_change():

  - POST /quotes/{id}/transition          (quotes.py, via="transition");
  - PATCH  /quotes/{id} {"status": ...}   (lifecycle_service.enforce_patch_status,
                                           via="PATCH").

Проверки в фиксированном порядке (поведение /transition сохранено 1:1):
  1. workflow QUOTE: допустимость перехода (422 WORKFLOW_ERROR/VALIDATION);
  2. permission перехода (напр. quote.approve для APPROVED) → 403;
  3. Margin Guard для APPROVED — единственная точка защиты
     (margin_guard_service.enforce_quote_margin_guard) → 409 при BLOCKED
     без действующего override;
  4. W2-4: гейт полос согласования для APPROVED (ТЗ 10.26) — полосы
     MANAGER/DIRECTOR требуют решения Approval Engine, привязанного к
     актуальной версии КП (P1-5); прямой переход без него → 409. Гейт НЕ
     ослабляет Guard (выполняется после него; путь с override — мимо гейта);
  5. APPROVAL_REQUIRED — транзакционное создание согласования (BLOCKED
     запрещает и его), идемпотентно по активному PENDING.

Функция НЕ эмитит события и НЕ пишет audit сама — возвращает дескрипторы:
/transition эмитит QUOTE_* событие и пишет audit TRANSITION (как раньше);
PATCH-путь эммитит через crud.py (status_notes["events"]) с audit UPDATE.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import utcnow
from app.core.errors import ValidationFailed
from app.domain import workflows
from app.models.finance import ApprovalRequest
from app.models.quotes import Quote, QuoteVersion
from app.services.margin_guard_service import enforce_quote_margin_guard

# То же отображение событий, что было в /transition (правила, SSE, webhooks)
QUOTE_STATUS_EVENTS = {
    "APPROVAL_REQUIRED": "QUOTE_SUBMITTED",
    "APPROVED": "QUOTE_APPROVED",
    "SENT": "QUOTE_SENT",
    "WON": "QUOTE_WON",
    "LOST": "QUOTE_LOST",
}


async def apply_quote_status_change(session: AsyncSession, auth, quote: Quote, to_status: str,
                                    reason: str | None = None, via: str = "transition") -> dict:
    """Единая смена статуса КП со всеми бизнес-проверками. Возвращает notes."""
    if not workflows.can_transition("QUOTE", quote.status, to_status):
        raise ValidationFailed(workflows.transition_denied_message("QUOTE", quote.status, to_status))
    requirements = workflows.transition_requirements("QUOTE", quote.status, to_status)
    if requirements.get("permission"):
        auth.require(requirements["permission"])

    # P0-3: Pre-send Checklist — единые ворота отправки КП клиенту. Покрывает оба
    # пути смены статуса (POST /transition и generic PATCH через lifecycle_service):
    # до мутаций, поэтому 409 чеклиста не оставляет частичного состояния.
    if to_status == "SENT":
        from app.services.quote_send_checklist_service import enforce_send_checklist

        await enforce_send_checklist(session, auth, quote)

    # Margin Guard — ЕДИНСТВЕННАЯ защита перехода в APPROVED (без обходных путей).
    override_used = None
    lane_gate = None
    if to_status == "APPROVED":
        guard_result = await enforce_quote_margin_guard(session, auth, quote, "APPROVED")
        if guard_result:
            override_used = guard_result.get("override")
        else:
            # W2-4 (roadmap B-4/C-4, ТЗ 10.26): гейт полос — MANAGER/DIRECTOR
            # требуют решения согласования по актуальной версии; путь с
            # действующим override (легализованный P0-2) гейт не проходит.
            from app.services.approval_lane_service import enforce_approval_lane

            lane_gate = await enforce_approval_lane(session, auth, quote)

    approval_id = None
    if to_status == "APPROVAL_REQUIRED":
        # согласование создаётся ДО смены статуса: BusinessRuleBlocked (Margin Guard)
        # откатывает весь переход, а не оставляет КП «требует согласования» без записи
        from app.api.v1.quotes import _create_quote_approval  # ленивый импорт (цикл модулей)

        approval = await _create_quote_approval(session, auth, quote)
        approval_id = approval.id

    old = quote.status
    quote.status = to_status
    if to_status == "WON" and quote.rfq_id:
        # D-1 (ТЗ 10.20/10.92): результат сделки доходит до RFQ — обращение
        # завершается WON по машине RFQ (гейт квалификации W2-2 соблюдается:
        # блокировка BLOCK-режимом → skip синхронизации, КП-переход не страдает).
        from app.services.commercial_chain_service import sync_rfq_on_quote_won

        rfq_sync = await sync_rfq_on_quote_won(session, quote)
    if to_status == "APPROVED":
        # Версия отражает утверждение (та же семантика, что у решения согласования)
        version = (await session.execute(select(QuoteVersion).where(QuoteVersion.quote_id == quote.id)
                                         .order_by(QuoteVersion.version_number.desc()).limit(1))).scalars().first()
        if version:
            version.status = "APPROVED"
            version.approved_by = auth.user_id
            version.approved_at = utcnow()
    if to_status == "LOST" and reason:
        # win/loss анализ (ТЗ 47 ч.2): основание от клиента сохраняем на КП
        quote.loss_reason = reason[:64]
    if old == "APPROVAL_REQUIRED" and to_status != "APPROVAL_REQUIRED":
        # КП покинуло согласование в обход решения — гасим активные согласования,
        # чтобы во вкладке не оставались «вечные» ожидающие записи
        pendings = (await session.execute(select(ApprovalRequest).where(
            ApprovalRequest.organization_id == auth.organization_id,
            ApprovalRequest.entity_type == "quote", ApprovalRequest.entity_id == quote.id,
            ApprovalRequest.status == "PENDING"))).scalars().all()
        for p in pendings:
            p.status = "CANCELLED"
            p.completed_at = utcnow()

    payload = {"from": old, "to": to_status, "number": quote.number, "reason": reason}
    if via != "transition":
        payload["via"] = via
    result = {
        "status_changed": True,
        "from": old,
        "to": to_status,
        "approval_id": approval_id,
        "override_used": bool(override_used),
        "lane_gate": lane_gate,
        "event_type": QUOTE_STATUS_EVENTS.get(to_status, "QUOTE_UPDATED"),
        "payload": payload,
        "skip_update_event": True,  # PATCH: не дублировать QUOTE_UPDATED при смене статуса
    }
    if to_status == "WON" and quote.rfq_id:
        # D-1: след синхронизации RFQ в ответе/notes (идемпотентно, skip-варианты видны)
        result["rfq_sync"] = rfq_sync
    return result
