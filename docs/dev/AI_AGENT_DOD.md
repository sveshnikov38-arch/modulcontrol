# AI Agent — Definition of Done (ТЗ ч.7 §7.81, R-07-080)

Чек-лист из 17 пунктов ТЗ. Агент не добавляется в production, пока по каждому
пункту нет честного ответа (реализация/тест/ссылка). Проверяется ревьюером при
добавлении агента в `app/ai/agents.py` (AGENT_SPECS) и `app/ai/analysts.py`/`runners.py`.

| # | Пункт DoD | Где проверяется для агентов MODULCONTROL |
|---|-----------|------------------------------------------|
| 1 | Purpose (зачем агент существует) | `AgentSpec.purpose` — человекочитаемая формулировка |
| 2 | Input (что читает) | `AgentSpec.input_type` + tools контракта (реестр `/admin/ai/agents`) |
| 3 | Output (structured, не свободный текст) | `AgentSpec.output_schema` — JSON Schema; валидация 5-ступенчатая (`app/ai/schema_validation.py`) |
| 4 | Tools (какие инструменты) | `AgentSpec.tools` ⊆ Tool Registry (`/admin/ai/tools`); чужих имён нет — тест W14 D1 |
| 5 | Permissions | `AgentSpec.permissions`; tools имеют permission_level/risk_level; агент не получает прав больше сценария |
| 6 | Model policy (стоимость вызова) | `AgentSpec.model_policy` (FAST/BALANCED/REASONING) — Model Gateway |
| 7 | Prompt version | Prompt Registry (`ai_prompts`/`ai_prompt_versions`), версии не заменяются, активация — отдельным действием |
| 8 | Retrieval / evidence strategy | Каждый вывод — через tools над фактами; findings имеют `evidence_rows` (source_type/source_reference/quoted_text) |
| 9 | Confidence strategy | `confidence` + `confidence_level` (HIGH/MEDIUM/LOW/UNKNOWN); < 0.6 → REVIEW_REQUIRED |
| 10 | Validation (backend проверяет результат) | schema-validation + Self-Check (`app/ai/self_check.py`) для критических агентов |
| 11 | Error handling (классифицируемые отказы) | `classify_ai_failure` → failure_type (INVALID_OUTPUT/PROVIDER_ERROR/TENANT_ISOLATION/AI_DISABLED/USAGE_LIMIT/…) |
| 12 | Audit (полное восстановление решений) | `ai_tasks` + `ai_runs` + `ai_tool_calls`; org-изоляция контекста |
| 13 | Cost tracking | `ai_runs.cost/latency_ms`; Governance Dashboard `/admin/ai/governance` |
| 14 | Golden tests | кейсы `golden_cases` + прогон `POST /ai/evaluation/run` (метрики accuracy/precision/recall/FP/FN/schema validity) |
| 15 | Regression tests | история `ai_evaluation_runs` + Regression Gate (`GET /ai/evaluation/gate-status`); падение качества блокирует выпуск |
| 16 | Approval policy (human-in-the-loop) | AI не меняет бизнес-данные: только findings/черновики; конвертация — через правила/approval |
| 17 | Degradation path | режимы FULL_AI/LIMITED_AI/RULES_ONLY/MANUAL (`/admin/ai/mode`); маркировка `ai_tasks.degradation_mode` |

## Текущий статус
- 25 агентов зарегистрированы (`/admin/ai/agents`), у всех — раннеры, tools в реестре, output_schema.
- Self-check включён для критических: FORECAST_AGENT, CONTRACT_AUDITOR, QUOTE_ANALYST,
  MARGIN_ANALYST, REPORTING_AGENT, PROJECT_AUDITOR.
- Live-LLM провайдеры не подключены (нет ключей) — все прогоны в mock/детерминированном
  режиме; подписи источника (mock/LLM) отдаются API (`/ai/provider`).
