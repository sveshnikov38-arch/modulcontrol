"""AI Agents: специализированные агенты под контролем Orchestrator (ТЗ Part 7 §7.7-7.8, Part 11).

Каждый агент: задача, входные данные (Context Builder), инструменты, structured output с валидацией,
evidence. Агенты НЕ меняют критические данные — только findings/черновики/рекомендации.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import events
from app.core.db import utcnow
from app.core.task_types import priority_value
from app.domain.matching import confidence_level
from app.models.ai import AiFinding, AiFindingEvidence, AiTask
from app.models.documents import Evidence
from app.services.issue_service import make_fingerprint

# --- Реестр агентов (ТЗ 7.7: identity/purpose/tools/permissions/status) ---

@dataclass
class AgentSpec:
    code: str
    name: str
    purpose: str
    task_types: list[str]
    tools: list[str]
    permissions: list[str] = field(default_factory=list)
    model_policy: str = "BALANCED"
    output_schema: dict = field(default_factory=dict)
    autonomy_level: int = 1
    # W14 Block D (R-07-007, ТЗ 7.7): полный контракт реестра —
    # purpose/input/output/tools/permissions/status.
    input_type: str = "CONTEXT"      # что читает агент (Document/RFQ/Project/…)
    status: str = "ACTIVE"           # ACTIVE | DISABLED
    # W14 Block D (R-07-072): критические выводы проходят self-check.
    self_check: bool = False


AGENT_SPECS: list[AgentSpec] = [
    AgentSpec("DOCUMENT_CLASSIFIER", "Document Classifier", "Определяет тип документа",
              ["DOCUMENT_CLASSIFICATION"], ["get_document_text"], [], "FAST",
              {"type": "object", "properties": {"type": {"type": "string"}, "confidence": {"type": "number"}}}),
    AgentSpec("DOCUMENT_ANALYZER", "Document Extractor", "Извлекает структурированные данные из документа",
              ["DOCUMENT_EXTRACTION", "REQUIREMENT_EXTRACTION"], ["get_document_text", "get_document_tables"], ["requirement.create"], "BALANCED",
              {"type": "object", "properties": {"items": {"type": "array"}}}),
    AgentSpec("RFQ_ANALYZER", "RFQ Analyst", "Анализирует RFQ: полнота, пробелы, вопросы клиенту",
              ["RFQ_ANALYSIS", "CLARIFICATION_GENERATION"], ["get_rfq", "get_requirements"], [], "BALANCED",
              {"type": "object", "properties": {"gaps": {"type": "array"}, "questions": {"type": "array"}}}),
    AgentSpec("EQUIPMENT_MATCHER", "Technical Matching Agent", "Сопоставляет требования с каталогом",
              ["EQUIPMENT_MATCHING"], ["search_equipment", "match_requirement"], [], "REASONING",
              {"type": "object", "properties": {"matches": {"type": "array"}}}),
    AgentSpec("SUBSTITUTION_ANALYST", "Substitution Analyst", "Анализирует замену оборудования",
              ["EQUIPMENT_COMPATIBILITY", "SUBSTITUTION_REVIEW"], ["get_equipment", "get_alternatives"], [], "REASONING",
              {"type": "object", "properties": {"compatibility": {"type": "string"}, "risks": {"type": "array"}}}),
    AgentSpec("CONTRACT_AUDITOR", "Contract Analyst", "Сверяет договор с утверждённым КП",
              ["CONTRACT_ANALYSIS"], ["get_contract", "get_quote", "get_document_text", "get_document_tables"], [], "REASONING",
              {"type": "object", "properties": {"deviations": {"type": "array"}}},
              1, "CONTRACT", "ACTIVE", True),
    AgentSpec("SPECIFICATION_ANALYST", "Specification Analyst", "Сравнивает версии спецификаций",
              ["SPECIFICATION_COMPARISON"], ["compare_specifications", "get_specification"], [], "BALANCED",
              {"type": "object", "properties": {"diff": {"type": "array"}}},
              1, "SPECIFICATION"),
    AgentSpec("DELIVERY_AUDITOR", "Delivery Analyst", "Аудит поставки vs заказ",
              ["DELIVERY_ANALYSIS"], ["get_delivery"], [], "BALANCED",
              {"type": "object", "properties": {"deviations": {"type": "array"}}}),
    AgentSpec("PROJECT_AUDITOR", "Project Audit Agent", "Комплексный аудит проекта",
              ["PROJECT_ANALYSIS"], ["get_project_truth", "get_issues"], ["issue.create_draft"], "REASONING",
              {"type": "object", "properties": {"findings": {"type": "array"}, "summary": {"type": "string"}}}),
    AgentSpec("FINANCIAL_ANALYST", "Financial Analyst", "Анализ экономики и маржи",
              ["MARGIN_ANALYSIS"], ["get_financials"], [], "BALANCED",
              {"type": "object", "properties": {"analysis": {"type": "string"}, "factors": {"type": "array"}}},
              1, "PROJECT"),
    AgentSpec("RISK_ANALYST", "Risk Analyst", "Выявляет риски по фактам и правилам",
              ["RISK_ANALYSIS"], ["get_project_truth", "get_issues", "get_risks"], [], "REASONING",
              {"type": "object", "properties": {"risks": {"type": "array"}}}),
    AgentSpec("HANDOVER_AUDITOR", "Handover Analyst", "Проверяет готовность к сдаче",
              ["HANDOVER_ANALYSIS"], ["get_project_truth", "get_handover_scores"], [], "BALANCED",
              {"type": "object", "properties": {"readiness": {"type": "string"}, "reasons": {"type": "array"}}}),
    AgentSpec("AS_BUILT_AUDITOR", "As-built Auditor", "Сверяет исполнительную документацию со спецификацией",
              ["AS_BUILT_ANALYSIS"], ["get_specification", "get_installed_equipment"], [], "BALANCED",
              {"type": "object", "properties": {"missing": {"type": "array"}, "extra": {"type": "array"},
                                                 "mismatched": {"type": "array"},
                                                 "coverage_percent": {"type": "number"}}}),
    AgentSpec("CLARIFICATION_AGENT", "Clarification Agent", "Формирует вопросы клиенту",
              ["CLARIFICATION_GENERATION"], ["get_requirements"], [], "FAST",
              {"type": "object", "properties": {"questions": {"type": "array"}}}),
    AgentSpec("KNOWLEDGE_AGENT", "Knowledge Agent", "Накапливает подтверждённые знания",
              ["KNOWLEDGE_UPDATE"], ["search_knowledge"], ["knowledge.create"], "FAST",
              {"type": "object", "properties": {"entries": {"type": "array"}}}),
    AgentSpec("FORECAST_AGENT", "Forecast Agent", "Прогноз сроков/бюджета/маржи (всегда FORECAST)",
              ["FORECAST"], ["get_project_truth", "get_financials"], [], "BALANCED",
              {"type": "object", "properties": {"forecast": {"type": "object"}}},
              1, "PROJECT", "ACTIVE", True),
    AgentSpec("ASSISTANT", "Assistant Agent", "Единая точка общения с системой",
              ["ASSISTANT_CHAT"], ["get_project_truth", "get_issues", "global_search", "get_financials"], [], "BALANCED",
              {"type": "object", "properties": {"answer": {"type": "string"}}}),
    AgentSpec("ROOT_CAUSE_AGENT", "Issue Root Cause Agent", "Определяет причину проблемы",
              ["ROOT_CAUSE"], ["get_issue", "get_delivery", "get_timeline"], [], "REASONING",
              {"type": "object", "properties": {"immediate": {"type": "string"}, "underlying": {"type": "string"}, "systemic_hypothesis": {"type": "string"}}}),
    # --- W14 Block D (R-07-008, ТЗ 7.8 №8/9/12/13/14/17/26): недостающие
    # Analyst-агенты — ДЕТЕРМИНИРОВАННЫЕ аналитические сервисы (правила над
    # структурированными данными + evidence), не свободный LLM-текст
    # (app/ai/analysts.py); вывод — findings с evidence + confidence.
    AgentSpec("QUOTE_ANALYST", "Quote Analyst", "Проверка КП: количества/цены/поставщики/затраты/маржа/скидки + аномалии",
              ["QUOTE_ANALYSIS"], ["get_quote", "get_financials"], [], "BALANCED",
              {"type": "object", "properties": {"anomalies": {"type": "array"}, "summary": {"type": "string"}}},
              1, "QUOTE", "ACTIVE", True),
    AgentSpec("MARGIN_ANALYST", "Margin Analyst", "Анализ Revenue/Cost/Margin%/рисков маржи; цену не устанавливает",
              ["MARGIN_ANALYSIS"], ["get_financials"], [], "BALANCED",
              {"type": "object", "properties": {"margin": {"type": "number"}, "margin_percent": {"type": ["number", "null"]}, "factors": {"type": "array"}}},
              1, "PROJECT", "ACTIVE", True),
    AgentSpec("CHANGE_ANALYST", "Change Analyst", "Анализ изменения: что/почему/кто + финансовый и сроковый impact",
              ["CHANGE_ANALYSIS"], ["get_project_truth", "get_timeline"], [], "BALANCED",
              {"type": "object", "properties": {"impact": {"type": "object"}, "summary": {"type": "string"}}},
              1, "CHANGE_REQUEST"),
    AgentSpec("PROCUREMENT_ANALYST", "Procurement Analyst", "Закупки: missing/duplicate/late purchases, аномалии цен, риск поставщика",
              ["PROCUREMENT_ANALYSIS"], ["get_project_truth", "get_timeline"], [], "BALANCED",
              {"type": "object", "properties": {"anomalies": {"type": "array"}, "summary": {"type": "string"}}},
              1, "PURCHASE_ORDER"),
    AgentSpec("SUPPLIER_ANALYST", "Supplier Analyst", "Supplier Intelligence: цены/сроки/качество/надёжность поверх детерминированной статистики",
              ["SUPPLIER_ANALYSIS"], ["global_search", "get_timeline"], [], "BALANCED",
              {"type": "object", "properties": {"profile": {"type": "object"}, "signals": {"type": "array"}}},
              1, "SUPPLIER"),
    AgentSpec("EXECUTION_ANALYST", "Execution Analyst", "Planned vs installed: работы/акты/задачи поверх Project Truth",
              ["EXECUTION_ANALYSIS"], ["get_specification", "get_installed_equipment", "get_project_truth"], [], "BALANCED",
              {"type": "object", "properties": {"gaps": {"type": "array"}, "summary": {"type": "string"}}},
              1, "PROJECT"),
    AgentSpec("REPORTING_AGENT", "Reporting Agent", "Отчёты из structured data + evidence (не свободный AI-текст)",
              ["REPORT_GENERATION"], ["get_project_truth", "get_financials", "get_issues"], [], "BALANCED",
              {"type": "object", "properties": {"report": {"type": "object"}, "summary": {"type": "string"}}},
              1, "PROJECT", "ACTIVE", True),
    # --- W15 Block C (R-11-004, ТЗ §11.4): недостающие task types из канонического
    # списка 19 — детерминированные раннеры над фактами (app/ai/summary_agents.py) ---
    AgentSpec("PROJECT_SUMMARIZER", "Project Summary Agent", "Сводка состояния проекта из Project Truth (факты)",
              ["PROJECT_SUMMARY"], ["get_project_truth"], [], "FAST",
              {"type": "object", "properties": {"summary": {"type": "string"}, "totals": {"type": "object"}}},
              1, "PROJECT"),
    AgentSpec("REQUIREMENT_ANALYST", "Requirement Analyst", "Анализ полноты требований RFQ (обязательные параметры)",
              ["REQUIREMENT_ANALYSIS"], ["get_requirements"], [], "FAST",
              {"type": "object", "properties": {"requirements_total": {"type": "number"},
                                                 "gaps": {"type": "array"},
                                                 "completeness_percent": {"type": ["number", "null"]}}}),
    AgentSpec("QUOTE_ASSISTANT", "Quote Assistance Agent", "Подготовка КП к отправке: пробелы поставщиков/цен (draft-only)",
              ["QUOTE_ASSISTANCE"], ["get_quote"], [], "FAST",
              {"type": "object", "properties": {"items_total": {"type": "number"},
                                                 "questions": {"type": "array"},
                                                 "ready_for_review": {"type": "boolean"}}},
              1, "QUOTE"),
    AgentSpec("LOSS_ANALYST", "Loss Analysis Agent", "Разбор проигранной сделки по фактам КП",
              ["LOSS_ANALYSIS"], ["get_quote"], [], "FAST",
              {"type": "object", "properties": {"outcome": {"type": "string"}, "reasons": {"type": "array"}}},
              1, "QUOTE"),
    AgentSpec("WIN_ANALYST", "Win Analysis Agent", "Разбор выигранной сделки по фактам КП",
              ["WIN_ANALYSIS"], ["get_quote"], [], "FAST",
              {"type": "object", "properties": {"outcome": {"type": "string"}, "reasons": {"type": "array"}}},
              1, "QUOTE"),
]

AGENTS = {spec.code: spec for spec in AGENT_SPECS}


# --- AI Task lifecycle (ТЗ 11.3, 14.53) ---

async def start_task(session: AsyncSession, *, organization_id: str, agent_code: str, task_type: str,
                     entity_type: str | None, entity_id: str | None, requested_by: str | None,
                     project_id: str | None = None, input_context: dict | None = None,
                     priority: int | str = 50) -> AiTask:
    task = AiTask(
        organization_id=organization_id, agent_code=agent_code, task_type=task_type,
        entity_type=entity_type, entity_id=entity_id, project_id=project_id,
        status="QUEUED", priority=priority_value(priority, default=50), requested_by=requested_by,
        input_context=input_context or {},
    )
    session.add(task)
    await session.flush()
    return task


async def finish_task(session: AsyncSession, task: AiTask, output: dict, degradation_mode: str = "FULL_AI") -> None:
    task.status = "COMPLETED"
    task.output = output
    task.completed_at = utcnow()
    task.degradation_mode = degradation_mode


AI_FAILURE_CLASSES = (
    "MISSING_HANDLER", "MISSING_RUNNER", "UNKNOWN_AGENT",
    "INVALID_OUTPUT", "PROVIDER_ERROR", "TIMEOUT", "INTERNAL_ERROR",
    "TENANT_ISOLATION",  # W2-12/C-10: entity-контекст чужой организации не читается
    "AI_DISABLED",       # W14 Block D (R-11-055): режим MANUAL — AI отключён честно
    "USAGE_LIMIT",       # W14 Block D (R-11-039): дневной/per-user/per-agent лимит
)


def classify_ai_failure(error: str | None) -> str:
    """W1-7/GAP-057: машиночитаемый класс отказа по тексту ошибки.

    Введено по разбору исторического провала job 9ea18f67 (03.10,
    PROJECT_AUDITOR): «Нет обработчика для job_type=AI_ANALYSIS» — job был
    создан до деплоя обработчика; класс фиксировался только свободным текстом.
    W2-12/C-10: добавлен TENANT_ISOLATION (run_agent отклоняет entity-контекст
    чужой организации до вызова раннера).
    """
    text = (error or "").lower()
    if "manual mode" in text or "ai отключён" in text:
        return "AI_DISABLED"
    if "usage limit" in text or "дневной лимит" in text or "дневной ai-бюджет" in text:
        return "USAGE_LIMIT"
    if "tenant isolation" in text or "не найдена в вашей организации" in text:
        return "TENANT_ISOLATION"
    if "нет обработчика для job_type" in text or "no handler for job_type" in text:
        return "MISSING_HANDLER"
    if "не зарегистрирован обработчик" in text or "неизвестный агент" in text:
        return "MISSING_RUNNER" if "обработчик" in text else "UNKNOWN_AGENT"
    if "некорректную структуру" in text or "не объект" in text or "schema" in text:
        return "INVALID_OUTPUT"
    if "timeout" in text or "таймаут" in text or "timed out" in text:
        return "TIMEOUT"
    if "provider" in text or "провайдер" in text or "api key" in text or "http" in text:
        return "PROVIDER_ERROR"
    return "INTERNAL_ERROR"


async def fail_task(session: AsyncSession, task: AiTask, error: str) -> None:
    task.status = "FAILED"
    task.error = error[:4000]
    task.failure_type = classify_ai_failure(error)
    task.completed_at = utcnow()


# --- Findings с evidence (ТЗ 7.48-7.50, 9.75-9.76) ---

async def save_finding(
    session: AsyncSession, *, organization_id: str, agent_code: str, finding_type: str,
    entity_type: str, entity_id: str, title: str, description: str | None = None,
    severity: str = "MEDIUM", confidence: float | None = None, evidence_level: str = "INFERRED",
    payload: dict | None = None, ai_task_id: str | None = None, ai_run_id: str | None = None,
    project_id: str | None = None, evidence_rows: list[dict] | None = None,
) -> AiFinding:
    """AI finding — НЕ бизнес-факт; становится Issue/Change только через правила/approval (ТЗ 4.60, 7.2)."""
    fingerprint = make_fingerprint(project_id, finding_type, entity_type, entity_id)
    existing = (await session.execute(
        select(AiFinding).where(AiFinding.organization_id == organization_id,
                                AiFinding.fingerprint == fingerprint,
                                AiFinding.status.in_(["DETECTED", "VALIDATED", "REVIEW_REQUIRED", "CONFIRMED"]))
    )).scalars().first()
    if existing:
        return existing

    finding = AiFinding(
        organization_id=organization_id, agent_code=agent_code, finding_type=finding_type,
        entity_type=entity_type, entity_id=entity_id, project_id=project_id,
        ai_task_id=ai_task_id, ai_run_id=ai_run_id,
        title=title, description=description, severity=severity,
        status="REVIEW_REQUIRED" if confidence is not None and confidence < 0.6 else "DETECTED",
        confidence=confidence, confidence_level=confidence_level(confidence),
        evidence_level=evidence_level, payload=payload or {},
        fingerprint=fingerprint,
    )
    session.add(finding)
    await session.flush()
    for ev in evidence_rows or []:
        evidence = Evidence(
            organization_id=organization_id,
            document_id=ev.get("document_id"), document_version_id=ev.get("document_version_id"),
            page_number=ev.get("page_number"), quoted_text=ev.get("quoted_text"),
            entity_type=entity_type, entity_id=entity_id,
            # W14 Block D (R-07-048): полный контракт Evidence Architecture —
            # координаты фрагмента (bounding_box / text_start..text_end) проходят
            # из evidence_rows (OCR-источники), source_reference — не-документные источники.
            bounding_box=ev.get("bounding_box"),
            text_start=ev.get("text_start"), text_end=ev.get("text_end"),
            source_type=ev.get("source_type", "DIRECT"),
            source_reference=ev.get("source_reference"),
        )
        session.add(evidence)
        await session.flush()
        session.add(AiFindingEvidence(finding_id=finding.id, evidence_id=evidence.id))
        finding.evidence_count += 1
    return finding


# --- Orchestrator (ТЗ 7.38-7.39, 11.8-11.9) ---

AGENT_RUNNERS: dict[str, Callable[..., Awaitable[dict]]] = {}


def entity_belongs_to_org_map() -> dict:
    """Карта entity_type → модель с organization_id для проверки контекста агента (W2-12/C-10).

    Известные типы валидируются по org (чужая/несуществующая сущность → отказ).
    Неизвестные/пустые entity_type — проверка не применяется (агент без
    entity-контекста, например ASSISTANT-сводка); такие вызовы фиксируются
    в отчёте среза с осторожной квалификацией.
    """
    from app.models.commercial import Client, Rfq, Supplier
    from app.models.documents import Document
    from app.models.equipment import Equipment
    from app.models.execution import Act
    from app.models.finance import Issue
    from app.models.procurement import PurchaseOrder
    from app.models.projects import ChangeRequest, Contract, Project, Specification
    from app.models.quotes import Quote
    from app.models.supply import Delivery

    return {
        "project": Project, "contract": Contract, "quote": Quote, "rfq": Rfq,
        "client": Client, "supplier": Supplier, "purchase_order": PurchaseOrder,
        "delivery": Delivery, "act": Act, "specification": Specification,
        "document": Document, "issue": Issue, "equipment": Equipment,
        "change_request": ChangeRequest,
    }


async def entity_belongs_to_org(session: AsyncSession, organization_id: str,
                                entity_type: str | None, entity_id: str | None) -> bool | None:
    """True/False — сущность принадлежит/не принадлежит организации; None — проверка неприменима."""
    if not entity_type or not entity_id:
        return None
    model = entity_belongs_to_org_map().get((entity_type or "").strip().lower())
    if model is None:
        return None
    row = (await session.execute(select(model.id).where(
        model.id == entity_id, model.organization_id == organization_id))).first()
    return bool(row)


def runner(agent_code: str):
    def decorator(fn):
        AGENT_RUNNERS[agent_code] = fn
        return fn

    return decorator


async def run_agent(session: AsyncSession, *, organization_id: str, agent_code: str, task_type: str,
                    entity_type: str | None, entity_id: str | None, requested_by: str | None,
                    context: dict | None = None, priority: int | str = 50) -> AiTask:
    """Orchestrator: создаёт задачу, собирает контекст, вызывает агента, валидирует результат.

    W2-12/C-10 (ТЗ 13.50, roadmap §C-10 «защита от межорганизационной утечки
    контекста»): перед вызовом раннера entity-контекст проверяется на
    принадлежность организации задачи (агент не получает больше прав, чем
    организация и разрешённый сценарий). Чужая/несуществующая сущность —
    задача FAILED с машиночитаемым классом TENANT_ISOLATION; контекст чужой
    организации не читается и не попадает в task.output.

    W14 Block D:
    - R-11-039: дневные/per-user/per-agent лимиты — ДО создания AiTask
      (BLOCK не оставляет мусорных задач; BUSINESS-отказ пробрасывается);
    - R-11-055: режим деградации организации (FULL_AI/LIMITED_AI/RULES_ONLY/
      MANUAL) читается один раз на задачу и управляет gateway + маркировкой
      task.degradation_mode (фактический fallback → LIMITED_AI);
    - R-11-040: приоритет может быть именованным (CRITICAL..BATCH);
    - R-07-072: критические агенты проходят self-check (rules-верификация
      второго прохода) после schema-валидации.
    """
    spec = AGENTS.get(agent_code)
    if not spec:
        raise ValueError(f"Неизвестный агент: {agent_code}")
    if spec.status != "ACTIVE":
        raise ValueError(f"Агент {agent_code} отключён в реестре (status={spec.status})")

    from app.ai.gateway import current_ai_mode, fallback_used_flag, get_org_ai_mode
    from app.core.billing import enforce_ai_usage_limits

    # W14 Block D (R-11-039): лимиты ДО создания задачи (BusinessRuleBlocked —
    # честный отказ вызывающему; WARN80-уведомления — внутри проверки).
    await enforce_ai_usage_limits(session, organization_id, agent_code=agent_code,
                                  user_id=requested_by)
    # W14 Block D (R-11-055): режим организации на время задачи (contextvar —
    # gateway учитывает его в generate; вложенные вызовы в этой корутине видят).
    mode = await get_org_ai_mode(session, organization_id)
    mode_token = current_ai_mode.set(mode)
    # сброс флага деградации — флаг относится только к этой задаче (contextvar
    # воркера иначе «помнил бы» fallback прошлой задачи)
    fb_token = fallback_used_flag.set(False)
    try:
        task = await start_task(session, organization_id=organization_id, agent_code=agent_code,
                                task_type=task_type, entity_type=entity_type, entity_id=entity_id,
                                requested_by=requested_by, input_context=context,
                                priority=priority_value(priority, default=50))
    finally:
        current_ai_mode.reset(mode_token)
        fallback_used_flag.reset(fb_token)
    # W14 Block D (R-07-063, R-11-012): контекст задачи собирается СЛОЯМИ
    # (SYSTEM/ORGANIZATION/PROJECT/ENTITY/TASK/EVIDENCE) в пределах контекст-бюджета
    # организации (org.settings.ai_context_budget). Собранный текст доступен раннеру
    # (context["layered_context"] — подсказка, не подмена данных), сводка слоёв/обрезок
    # фиксируется на задаче (ai_tasks.input_context) — аудит того, что агент видел
    # (ТЗ 11.62). Сбой сборки контекста не ломает задачу (детерминированные раннеры
    # читают факты через tools независимо).
    runner_context: dict = dict(context or {})
    try:
        from app.ai.context import build_context

        built = await build_context(
            session, organization_id=organization_id, agent_code=agent_code,
            task_description=str(runner_context.get("task_description") or task_type),
            entity_type=entity_type, entity_id=entity_id,
            project_id=runner_context.get("project_id")
            or (entity_id if (entity_type or "").lower() == "project" else None),
            task_context=runner_context,
            evidence_rows=runner_context.get("evidence_rows"))
        runner_context["layered_context"] = built.text()
        runner_context["context_summary"] = built.summary()
        task.input_context = runner_context
    except Exception:  # noqa: BLE001 — контекст-бюджет не должен останавливать задачу
        pass
    task.status = "RUNNING"
    task.started_at = utcnow()
    await session.commit()
    try:
        owner_check = await entity_belongs_to_org(session, organization_id, entity_type, entity_id)
        if owner_check is False:
            raise ValueError(
                f"Сущность {entity_type}/{entity_id} не найдена в вашей организации "
                "(tenant isolation — контекст чужой организации не читается)")
        fn = AGENT_RUNNERS.get(agent_code)
        if fn is None:
            raise ValueError(f"Для агента {agent_code} не зарегистрирован обработчик")
        mode_token = current_ai_mode.set(mode)
        fb_token = fallback_used_flag.set(False)
        degraded = False
        try:
            output = await fn(session, task=task, context=runner_context)
            degraded = fallback_used_flag.get()  # читаем ДО reset (см. ниже)
        finally:
            current_ai_mode.reset(mode_token)
            fallback_used_flag.reset(fb_token)
        # C-10 кр.2 (ТЗ 7.71, 11.30): 5-ступенчатая валидация structured output.
        # Ступень 1 (PARSE): output — разобранная структура ожидаемого корневого
        # типа (dict по контракту раннеров). Ступень 2 (VALIDATE): проверка
        # присутствующих заявленных полей по spec.output_schema (консервативно:
        # незаявленные/отсутствующие без required — не ошибка). Ступени 3-4
        # (REPAIR/RETRY + RE-VALIDATE): один повторный вызов раннера. Ступень 5
        # (FAIL-CLOSED): fail_task(INVALID_OUTPUT) — мусор не попадает в task.output.
        from app.ai.schema_validation import validate_against_schema

        schema_errors = (validate_against_schema(output, spec.output_schema)
                         if isinstance(output, dict) else ["root: результат раннера не является объектом"])
        if schema_errors:
            retry_output = await fn(session, task=task, context=runner_context)
            retry_errors = (validate_against_schema(retry_output, spec.output_schema)
                            if isinstance(retry_output, dict)
                            else ["root: результат раннера не является объектом"])
            if retry_output is not None and not retry_errors:
                output = retry_output
            else:
                raise ValueError("AI result rejected: structured output не прошёл schema-валидацию "
                                 f"(spec {agent_code}) после retry: {'; '.join(schema_errors[:3])}")
        # W14 Block D (R-07-072): self-check — второй проход правилами для
        # критических агентов; FAIL → repair-проход → fail-closed.
        if spec.self_check:
            from app.ai.self_check import run_self_check

            sc = run_self_check(agent_code, output)
            if sc["verdict"] == "FAIL":
                retry_output = await fn(session, task=task, context=context or {})
                sc2 = run_self_check(agent_code, retry_output)
                retry_ok = (isinstance(retry_output, dict)
                            and not validate_against_schema(retry_output, spec.output_schema))
                if retry_ok and sc2["verdict"] == "PASS":
                    output = {**retry_output, "self_check": sc2}
                else:
                    raise ValueError("AI result rejected: self-check не пройден после repair: "
                                     f"{'; '.join((sc['issues'] + sc2['issues'])[:3])}")
            else:
                output = {**output, "self_check": sc}
        # W14 Block D (R-11-055): честная маркировка деградации задачи —
        # фактический fallback провайдера → LIMITED_AI; режим организации
        # RULES_ONLY → RULES_ONLY; иначе FULL_AI.
        degradation = mode
        if degradation == "FULL_AI" and degraded:
            degradation = "LIMITED_AI"
        await finish_task(session, task, output, degradation_mode=degradation)
    except Exception as exc:
        await fail_task(session, task, str(exc))
    await session.commit()
    return task


# --- Multi-agent chains (ТЗ 7.38-7.39: оркестратор последовательностей агентов) ---
#
# Цепочка — ДЕКЛАРАТИВНАЯ последовательность агентов над одной сущностью
# (единый entity_type/entity_id, tenant-изоляция проверяется run_agent на
# каждом шаге). Вывод предыдущего шага передаётся следующему через контекст
# (chain:previous_*), но НЕ подменяет его собственные данные — Evidence
# Engine ТЗ («не генерировать — доказывать») сохраняется: каждый агент читает
# факты через свои tools, а не верит соседу.

AGENT_CHAINS: dict[str, dict] = {
    "RFQ_DOCUMENT_INTAKE": {
        "name": "Приём и разбор RFQ-документа",
        "description": "Классификация документа → извлечение структурированных данных. "
                       "Исполнитель: человек — анализ полноты после разбора (draft-only).",
        "entity_type": "document",
        "steps": [
            {"agent": "DOCUMENT_CLASSIFIER"},
            {"agent": "DOCUMENT_ANALYZER"},
        ],
    },
    "PROJECT_HEALTH_REVIEW": {
        "name": "Обзор здоровья проекта",
        "description": "Комплексный аудит → риски по фактам → прогноз (всегда помечен FORECAST).",
        "entity_type": "project",
        "steps": [
            {"agent": "PROJECT_AUDITOR"},
            {"agent": "RISK_ANALYST"},
            {"agent": "FORECAST_AGENT"},
        ],
    },
}


async def run_chain(session: AsyncSession, *, organization_id: str, chain_code: str,
                    entity_id: str | None, requested_by: str | None,
                    context: dict | None = None) -> dict:
    """Последовательный прогон цепочки агентов (ТЗ 7.38-7.39).

    Каждый шаг — полноценная AiTask через run_agent (lifecycle, tenant check,
    schema-валидация — тот же контракт, что у одиночных прогонов). Шаг с
    FAILED останавливает цепочку — честная деградация вместо тихого
    продолжения на испорченном контексте.
    """
    chain = AGENT_CHAINS.get(chain_code)
    if not chain:
        raise ValueError(f"Неизвестная цепочка: {chain_code}")
    steps_out: list[dict] = []
    chain_context: dict = dict(context or {})
    completed = 0
    failed_step: str | None = None
    for i, step in enumerate(chain["steps"], start=1):
        agent_code = step["agent"]
        spec = AGENTS[agent_code]
        task = await run_agent(
            session, organization_id=organization_id, agent_code=agent_code,
            task_type=(spec.task_types or ["CHAIN"])[0],
            entity_type=chain.get("entity_type"), entity_id=entity_id,
            requested_by=requested_by, context=chain_context)
        entry = {"step": i, "agent": agent_code, "task_id": task.id, "status": task.status}
        if task.status == "COMPLETED":
            completed += 1
            # Передача вывода шага дальше — контекстуальная подсказка, не подмена данных
            chain_context[f"chain:previous_agent"] = agent_code
            chain_context[f"chain:previous_output"] = task.output or {}
            entry["output_preview"] = {
                k: (v if isinstance(v, (str, int, float, bool)) else
                    (f"<{len(v)} items>" if isinstance(v, list) else "<object>"))
                for k, v in list((task.output or {}).items())[:4]}
        else:
            entry["error"] = task.error
            failed_step = agent_code
            steps_out.append(entry)
            break
        steps_out.append(entry)
    return {
        "chain": chain_code, "name": chain["name"],
        "entity_id": entity_id, "steps": steps_out,
        "steps_total": len(chain["steps"]), "steps_completed": completed,
        "failed_step": failed_step,
        "completed": failed_step is None and completed == len(chain["steps"]),
    }
