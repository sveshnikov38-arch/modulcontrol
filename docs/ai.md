# ai.md — AI-архитектура (ТЗ ч.3 §54, ч.7/ч.11; R-03-054)

Правила governance — `docs/dev/AI_AGENT_GOVERNANCE.md`; DoD агента —
`docs/dev/AI_AGENT_DOD.md`; evaluation — `docs/dev/AI_EVALUATION.md`.

## 1. Принцип

Evidence-first: ни один критический переход (финансы, статусы, удаления) не
опирается на LLM-вывод. AI — аналитика/подсказки с provenance и confidence;
критические выводы проходят self-check (rules-верификация, FAIL → repair-проход).
AI не имеет права физически удалять критические данные (ТЗ §63).

## 2. Provider Gateway (ADR-003)

`app/ai/gateway.generate()` — единая точка вызова: выбор провайдера
(`get_provider`, `model_for_policy` FAST/BALANCED/REASONING), JSON-schema
валидация, лог `ai_runs` (модель/cost/fallback). Провайдеры:
- `MockProvider` — детерминированный (stage_response), тестовый контур;
- `OpenAICompatibleProvider`, `GeminiProvider` — живые (по ключам env);
- fallback-каскад: основной → резерв (`ai_fallback_providers`) → mock;
  `fallback_chain/fallback_reason` в мете, задача → LIMITED_AI (ТЗ 11.28).

## 3. Реестр агентов (25) — `app/ai/agents.py:AGENT_SPECS`

Контракт каждого: purpose, task_types, tools, permissions, policy, output_schema,
self_check, runner_registered (`/admin/ai/agents`, Block D D1). Группы:
- документы/RFQ: DOCUMENT_CLASSIFIER, DOCUMENT_ANALYZER, RFQ_ANALYZER,
  CLARIFICATION_AGENT, REQUIREMENT-контур (EXTRACTED/MATCHED — побочный эффект);
- коммерция/снабжение: CONTRACT_AUDITOR, SPECIFICATION_ANALYST, DELIVERY_AUDITOR,
  QUOTE_ANALYST, PROCUREMENT_ANALYST, SUPPLIER_ANALYST;
- проект/исполнение: PROJECT_AUDITOR, FINANCIAL_ANALYST, MARGIN_ANALYST,
  RISK_ANALYST, EXECUTION_ANALYST, REPORTING_AGENT, FORECAST_AGENT,
  HANDOVER_AUDITOR, AS_BUILT_AUDITOR, ROOT_CAUSE_AGENT;
- прочие: EQUIPMENT_MATCHER (matching pipeline стадий), SUBSTITUTION_ANALYST,
  KNOWLEDGE_AGENT, ASSISTANT.
Block D: 7 Analyst-агентов — ДЕТЕРМИНИРОВАННЫЕ функции над БД
(`app/ai/analysts.py`), вывод — findings с evidence/confidence, не свободный текст.

## 4. Реестр инструментов (23) — `app/ai/tools.py`

`@tool(name, description, permission_level, risk_level, allowed_agents,
input/output_schema)`; контракт каждого — `/admin/ai/tools`. Только READ-уровень
у базовых; side-effects — через отдельные permissions (issue.create_draft,
requirement.create, knowledge.create). Вызовы журналируются `ai_tool_calls`.

## 5. Оркестрация

- `run_agent` (`agents.py`): лимиты использования (per-agent/per-user/месяц,
  PLAN_LIMITS.ai_runs_month) → start_task → runner → findings/self-check →
  finalize (cost, LIMITED_AI-пометка при fallback);
- Agent Graph (`app/ai/graph.py`): уровни, ветвление/схождение, параллелизм
  (PROJECT_HEALTH_GRAPH: 3 параллельные ветки → Final Analysis; ТЗ 7.39/11.10);
- Context Budget (ТЗ 7.63/11.12): 6 слоёв контекста с приоритетами, обрезка
  Orchestrator'ом, scoped memory (Global/Company/Project), conversation memory
  из ai_tasks; сводка слоёв — в input_context задачи.

## 6. Деградация и бюджет

- режим org: `settings.ai_degradation_mode` = FULL_AI | RULES_ONLY
  (`gateway.get_org_ai_mode`);
- бюджет: дневной лимит org + политика `ai_budget_policy` (degrade_mock —
  дефолт, BLOCK — жёсткая) — `enforce_ai_budget` (`app/core/billing.py`);
  превышение → mock с `fallback_reason=budget_exceeded`;
- метрики расхода: ai_runs.cost, per-user/per-agent агрегаты
  (`tests/ai_budget_w14.py`).

## 7. Evaluation и governance

Golden Dataset + прогоны + gate — `/ai/evaluation/*` → `docs/dev/AI_EVALUATION.md`.
Промпты — `ai_prompts/ai_prompt_versions` + `app/ai/prompt_registry.py`
(отсутствие промпта → fallback без падения). HITL/консистентность — Block H
(в плане, честно).

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-03-054 (ai.md) | DONE | этот файл |
| R-07-007/054 (Agent/Tool Registry) | VERIFIED | AGENT_SPECS 25, @tool 23, /admin/ai/agents|tools (D1) |
| R-11-025 (Model Fallback) | VERIFIED | каскад + fallback_chain (D8) |
| R-11-039/040 (Budget/Priority) | VERIFIED | enforce_ai_budget + политики (D9) |
| R-07-063/056 (Context budget/memory) | VERIFIED | 6 слоёв, обрезка, scoped memory (D5) |
| R-07-083/R-11-0xx (живые LLM) | EXTERNAL_BLOCKED | ключи провайдеров — внешний блокер |
