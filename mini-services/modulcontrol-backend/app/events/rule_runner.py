"""Автозапуск Rules Engine по доменным событиям (ТЗ 10.57-10.58, 10.85).

Подписчики @events.on(...) регистрируются на этапе импорта модуля (side-effect).
Импорт выполняется в app/workers/scheduler.py (импортируется runner'ом и
in-process воркером) — другого разрешённого хука нет.

Реальные типы событий кодовой базы (grep по emit_event, все существующие):
PROJECT_CREATED, BASELINE_APPROVED, HANDOVER_CHECK_STARTED, HANDOVER_READY,
HANDOVER_FAILED (truth_service), CONTRACT_CREATED, DELIVERY_RECEIVED,
DELIVERY_AUDITED, SHORTAGE_DETECTED, SUBSTITUTION_DETECTED, REQUIREMENT_EXTRACTED,
SPECIFICATION_CHANGED, CHANGE_APPROVED, DOCUMENT_*, ISSUE_*, CLIENT_CREATED,
JOB_FAILED.

Решения:
- к прогону правил подключены события по QUOTE/RFQ/PROJECT/CONTRACT/DELIVERY
  и производные (specification/change_request → их проект, Change Impact 10.16);
- ISSUE_*/DOCUMENT_*/CLIENT_CREATED/JOB_FAILED не подключены: для этих
  entity_type нет фактов/правил, а ISSUE_* ещё и создаётся действиями правил
  (риск циклов);
- QUOTE_*/RFQ_CREATED-подписчики зарегистрированы и АКТИВНЫ: с Task 32 события
  QUOTE_CREATED/QUOTE_UPDATED эмитит generic-CRUD (ResourceSpec),
  QUOTE_SUBMITTED/QUOTE_APPROVED/QUOTE_SENT/QUOTE_WON/QUOTE_LOST — переходы КП
  (/transition и /send), RFQ_CREATED — создание RFQ. Раньше QUOTE-правила
  (Margin Guard) исполнялись только ежедневным control-run планировщика
  (ТЗ 10.67-10.68) и через POST /rules/{id}/test;
- DELIVERY_ITEM-правила к автозапуску НЕ подключены сознательно: недопоставки
  уже детерминированно создают issues в app/services/delivery_audit_service.py
  (audit_delivery) с дедупом по fingerprint — автопрогон дал бы дубли
  (occurrence_count/second issue), ТЗ 10.48;
- каждый хендлер изолирован try/except и не роняет разгребание outbox;
- контекст организации выставляется на время прогона (tenant guard) и
  восстанавливается — поведение остальных подписчиков не меняется.
"""
from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import db, events
from app.services import rule_engine

logger = logging.getLogger("modulcontrol.events.rule_runner")

# События, по которым прогоняются правила.
# С Task 32 события КП/статусов CONTRACT/PROJECT реальные (emit в transition-
# эндпоинтах и через ResourceSpec create/update_event) — подписчики ниже активны.
RULED_EVENTS = (
    # PROJECT (реальные)
    "PROJECT_CREATED", "BASELINE_APPROVED", "HANDOVER_CHECK_STARTED",
    "HANDOVER_READY", "HANDOVER_FAILED", "PROJECT_STATUS_CHANGED",
    # CONTRACT (реальные)
    "CONTRACT_CREATED", "CONTRACT_STATUS_CHANGED",
    # DELIVERY (реальные)
    "DELIVERY_RECEIVED", "DELIVERY_AUDITED", "SHORTAGE_DETECTED", "SUBSTITUTION_DETECTED",
    # RFQ (реальные)
    "REQUIREMENT_EXTRACTED", "RFQ_CREATED",
    # GAP-001 (ТЗ 10.22): правила Qualification RFQ перепрогоняются при смене
    # статуса RFQ (переходы /transition и generic PATCH эмитят событие) —
    # находки (warning/INCOMPLETE/blacklist) актуальны на каждом шаге воронки
    "RFQ_STATUS_CHANGED",
    # W2-3 (roadmap C-5): правила закупок КП поставщика (истёкшее КП, ценовая
    # аномалия) — реальные события Resource-CRUD (create/PATCH supplier-quotes)
    "SUPPLIER_QUOTE_CREATED", "SUPPLIER_QUOTE_UPDATED",
    # Производные сущностей проекта (реальные) → правила PROJECT
    "SPECIFICATION_CHANGED", "CHANGE_APPROVED",
    # QUOTE (реальные: create/PATCH через ResourceSpec, переходы через /transition и /send)
    "QUOTE_CREATED", "QUOTE_UPDATED", "QUOTE_SUBMITTED", "QUOTE_APPROVED",
    "QUOTE_SENT", "QUOTE_WON", "QUOTE_LOST",
)


@events.on(*RULED_EVENTS)
async def run_rules_on_event(session: AsyncSession, organization_id, event_type,
                             entity_type, entity_id, payload) -> None:
    """Прогнать org-правила + builtin по сущности события; записать RuleExecution."""
    if not organization_id or not entity_id:
        return
    try:
        resolved = await rule_engine.resolve_event_entity(session, organization_id,
                                                          entity_type, entity_id)
        if not resolved:
            return
        rule_entity_type, rule_entity_id = resolved
        token = db.current_organization_id.set(organization_id)  # tenant guard
        try:
            await rule_engine.run_rules_for_entity(
                session, organization_id, rule_entity_type, rule_entity_id,
                trigger="EVENT", event_type=event_type)
        finally:
            db.current_organization_id.reset(token)
    except Exception:
        logger.exception("rule_runner_failed",
                         extra={"props": {"event": event_type, "entity_type": entity_type,
                                          "entity_id": entity_id}})
