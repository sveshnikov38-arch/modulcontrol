"""Жизненный цикл: ворота закрытия проекта/договора + единый enforcement статусов.

Закрывает гэпы E2E-прогона полного цикла (worklog Task 31):
1. Проект можно было закрыть даже при handover NOT_READY / открытых недопоставках —
   теперь переход PROJECT → COMPLETED прогоняет проверку готовности автоматически
   и блокируется (409 BUSINESS_RULE_BLOCKED) при NOT_READY или открытых недопоставках.
2. CONTRACT/PROJECT меняли статус через generic PATCH без проверки workflow —
   enforce_patch_status() применяет ту же статус-машину (422 WORKFLOW_ERROR) и те же
   ворота к PATCH /contracts/{id} и PATCH /projects/{id}; легальные переходы
   дополнительно эмитят CONTRACT_STATUS_CHANGED / PROJECT_STATUS_CHANGED.

Модуль только добавляет проверки: существующие эндпоинты и поведение не урезаются
(статусы, которых нет в workflow-машине, запрещены и /transition, и PATCH одинаково).
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BusinessRuleBlocked
from app.domain import workflows
from app.models.projects import Contract, Project

logger = logging.getLogger("modulcontrol.lifecycle")

# Статусы issues, которые НЕ мешают закрытию проекта (терминальные по workflow ISSUE)
ISSUE_TERMINAL_STATUSES = ("CLOSED", "REJECTED", "ACCEPTED_RISK")


async def project_completion_gate(session: AsyncSession, project: Project) -> dict:
    """Ворота завершения проекта (P0-4): единая точка enforce_project_closure_gate.

    Оценка блокеров (недопоставки, handover NOT_READY и др.) живёт в
    closure_service.evaluate_closure_gate — тот же расчёт, что и прежде
    (аддитивный рефакторинг), плюс структурные блокеры и легальный override:
    при активных блокерах без override — 409 со структурным перечнем;
    с действующим override — закрытие проходит с пометкой об исключении
    (блокеры при этом НЕ удаляются и ворота продолжают показывать BLOCKED).
    """
    from app.services.closure_service import enforce_project_closure_gate  # ленивый импорт (циклы)

    return await enforce_project_closure_gate(session, project, "COMPLETED")


async def contract_completion_gate(session: AsyncSession, contract: Contract) -> dict:
    """Ворота завершения договора: связанный проект должен быть завершён/отменён."""
    if contract.project_id:
        project = (await session.execute(select(Project).where(
            Project.id == contract.project_id))).scalars().first()
        if project and project.status not in ("COMPLETED", "CANCELLED"):
            raise BusinessRuleBlocked(
                f"Договор нельзя завершить: связанный проект {project.number} ещё в статусе "
                f"«{project.status}». Сначала завершите проект.")
        return {"project_id": contract.project_id,
                "project_status": project.status if project else None}
    return {"project_id": None, "project_status": None}


COMPLETION_GATES = {
    "PROJECT": project_completion_gate,
    "CONTRACT": contract_completion_gate,
}

# P0-8 Workflow Integrity: сущности, у которых СМЕНА СТАТУСА через generic PATCH
# запрещена в принципе (409 WORKFLOW_TRANSITION_REQUIRED) — переход несёт
# бизнес-логику (физическая приёмка, ворота готовности, побочные эффекты),
# которая живёт только в спец-эндпоинтах:
#   DELIVERY      → POST /deliveries/{id}/receive (факт получения: позиции,
#                   received_quantity PO, синхронизация статуса заказа, автоаудит)
#                   и POST /deliveries/{id}/transition (приёмка INSPECTION→ACCEPTED...,
#                   закрытие LATE_DELIVERY-issues);
#   WORK_PACKAGE  → POST /work-packages/{id}/transition (ворота готовности
#                   Execution Readiness перед IN_PROGRESS, actual_start/actual_end);
#   ACT           → POST /acts/{id}/transition (утверждение закрывающего
#                   документа: SUBMITTED→APPROVED формирует признанную выручку,
#                   approved_by пишет сервер — сумма/статус мимо этой логики
#                   меняются только свободным PATCH, что и было дырой);
#   AS_BUILT      → POST /as-built/{id}/check (сверка с Project Truth →
#                   CHECKED/CONFLICT, checked_by пишет сервер) и
#                   POST /as-built/{id}/transition (утверждение CHECKED→APPROVED —
#                   ТЗ 10.44 APPROVAL; P0 INTEGRITY HARDENING 15.10.2026).
ENDPOINT_ONLY_TRANSITIONS: dict[str, dict[str, str]] = {
    "DELIVERY": {
        "required_action": "POST /deliveries/{id}/receive (факт получения) или "
                           "POST /deliveries/{id}/transition (приёмка/движение по цепочке)",
        "reason": "Статус поставки — физическая операция приёмки: меняется только "
                  "через supply-эндпоинты, которые регистрируют позиции, обновляют "
                  "полученное по заказу, синхронизируют статус PO и запускают аудит",
    },
    "WORK_PACKAGE": {
        "required_action": "POST /work-packages/{id}/transition",
        "reason": "Переходы пакета работ несут бизнес-логику (ворота готовности "
                  "Execution Readiness перед IN_PROGRESS, фиксация фактических дат) — "
                  "доступны только через transition-эндпоинт",
    },
    "ACT": {
        "required_action": "POST /acts/{id}/transition (подача / утверждение / "
                           "аннулирование закрывающего документа)",
        "reason": "Утверждение акта несёт бизнес-логику финансового канона "
                  "(APPROVED-акт формирует признанную выручку Revenue ACTUAL, "
                  "approved_by пишет сервер) — доступно только через "
                  "transition-эндпоинт",
    },
    "AS_BUILT": {
        "required_action": "POST /as-built/{id}/check (сверка → CHECKED/CONFLICT) "
                           "или POST /as-built/{id}/transition (утверждение "
                           "CHECKED→APPROVED)",
        "reason": "Статус исполнительной документации несут бизнес-операции "
                  "сверки с Project Truth и управляемого утверждения (ТЗ 10.44) — "
                  "доступны только через as-built-эндпоинты",
    },
}


def _transition_denied(entity_type: str, old_status: str, new_status: str,
                       reason: str, required_action: str) -> "WorkflowTransitionRequired":
    """409 WORKFLOW_TRANSITION_REQUIRED с самодокументируемыми деталями (P0-8, п.14)."""
    from app.core.errors import WorkflowTransitionRequired

    wf = workflows.WORKFLOW_DEFINITIONS.get(entity_type)
    allowed = list((wf["transitions"].get(old_status) or {}).keys()) if wf else []
    return WorkflowTransitionRequired(
        f"Прямая смена статуса {entity_type} запрещена: {old_status} → {new_status}. {reason}",
        details={
            "entity": entity_type,
            "current_state": old_status,
            "requested_state": new_status,
            "allowed_transitions": allowed,
            "required_action": required_action,
            "reason": reason,
        })


async def enforce_patch_status(session: AsyncSession, auth, model: type, instance,
                               entity_type: str, new_status: str) -> dict | None:
    """Enforcement смены статуса через generic PATCH ( crud.py patch_item).

    Применяет ту же статус-машину, что и POST /transition:
    - недопустимый переход → WorkflowError (422) с подсказкой использовать /transition;
    - переход с permission-требованием → проверка права у текущего пользователя;
    - переход в терминальный COMPLETED → ворота завершения (409 с причинами).

    P0-8 (Workflow Integrity):
    - ENDPOINT_ONLY-сущности (DELIVERY, WORK_PACKAGE) — любая смена статуса через
      PATCH отклоняется 409 WORKFLOW_TRANSITION_REQUIRED с легальным путём;
    - LEAD → WON через PATCH проходит ЕДИНУЮ конверсию в клиента
      (lead_conversion_service.convert_lead_to_client) — тот же сервис, что и у
      POST /leads/{id}/transition; «лид WON без клиента» невозможен.

    Возвращает None (статус не менялся) или dict с события для эмиссии/заметками:
    {"status_changed": True, "events": [{"event_type": ..., "payload": {...}}]}.
    Вызывается ДО применения setattr в crud.py: данные instance ещё старые.
    """
    old_status = getattr(instance, "status", None)
    if old_status is None or new_status == old_status:
        return None
    if entity_type == "QUOTE":
        # P0-2: КП проходит ЕДИНУЮ бизнес-логику смены статуса (workflow, права,
        # Margin Guard, создание согласования) — ту же, что POST /quotes/{id}/transition.
        from app.services.quote_transition_service import apply_quote_status_change

        notes = await apply_quote_status_change(session, auth, instance, new_status, via="PATCH")
        return {"status_changed": True,
                "events": [{"event_type": notes["event_type"], "payload": notes["payload"]}],
                "skip_update_event": True}
    if entity_type in ENDPOINT_ONLY_TRANSITIONS:
        policy = ENDPOINT_ONLY_TRANSITIONS[entity_type]
        raise _transition_denied(entity_type, old_status, new_status,
                                 policy["reason"], policy["required_action"])
    if not workflows.can_transition(entity_type, old_status, new_status):
        wf = workflows.WORKFLOW_DEFINITIONS.get(entity_type)
        allowed = list((wf["transitions"].get(old_status) or {}).keys()) if wf else []
        raise workflows.WorkflowError(
            f"Недопустимый переход {entity_type}: {old_status} → {new_status}. "
            f"Workflow не разрешает этот переход (доступно: "
            f"{', '.join(allowed) or 'ничего'}).",
            details={
                "entity": entity_type,
                "current_state": old_status,
                "requested_state": new_status,
                "allowed_transitions": allowed,
                "required_action": f"POST /transition или легальный переход из {old_status}",
                "reason": "переход отсутствует в статус-машине",
            })
    requirements = workflows.transition_requirements(entity_type, old_status, new_status)
    if requirements.get("permission"):
        auth.require(requirements["permission"])
    if entity_type == "RFQ":
        # GAP-001 (ТЗ 10.22): ворота квалификации RFQ — ЕДИНАЯ точка с
        # POST /rfqs/{id}/transition (обхода через generic PATCH нет, как
        # для QUOTE выше). Неактивная квалификация не меняет поведение.
        from app.services import rfq_qualification_service

        qual = await rfq_qualification_service.gate_transition(
            session, auth.organization_id, instance, new_status)
        if qual.get("blocked"):
            raise BusinessRuleBlocked(
                "Переход RFQ заблокирован квалификацией (ТЗ 10.22): "
                + ", ".join(qual.get("codes") or []),
                details={"entity": "rfq", "rfq_id": instance.id,
                         "number": getattr(instance, "number", None),
                         "current_state": old_status, "requested_state": new_status,
                         "codes": qual.get("codes") or [],
                         "findings": qual.get("findings") or [],
                         "mode": qual.get("mode"),
                         "required_action": "устраните причину квалификации или настройте режим WARN"})
    conversion: dict | None = None
    if entity_type == "LEAD" and new_status == "WON":
        # P0-8: WON через PATCH — полный conversion flow (единый сервис с /transition)
        from app.services.lead_conversion_service import convert_lead_to_client

        client, created = await convert_lead_to_client(session, auth, instance)
        conversion = {"client_id": client.id, "client_created": created}
    gate = COMPLETION_GATES.get(entity_type)
    gate_summary = None
    if new_status == "COMPLETED" and gate:
        gate_summary = await gate(session, instance)
    payload = {"from": old_status, "to": new_status, "via": "PATCH"}
    if gate_summary:
        payload["gate"] = gate_summary
    if conversion:
        payload["conversion"] = conversion
    return {"status_changed": True,
            "events": [{"event_type": f"{entity_type}_STATUS_CHANGED", "payload": payload}]}
