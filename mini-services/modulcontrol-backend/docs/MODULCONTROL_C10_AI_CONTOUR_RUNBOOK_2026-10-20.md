# MODULCONTROL — ИНСТРУКЦИЯ W2-12B: AI-КОНТУР (C-10)

**Дата:** 2026-10-20 (UTC)
**Область:** единый маршрут вызова модели, schema-валидация, бюджет, провайдеры, HITL, evaluation/golden, tenant-изоляция.
**Дополнение к:** отчёту W2-12B (трассировка DoD §11.62), runbook C-9/C-9-R1.

## 1. Архитектура (как вызывается AI)

```text
Бизнес-событие (кнопка/событие/правило/расписание)
      → POST /ai/analyze (право ai.run) или доменная точка (rfqs/projects/issues)
      → Job AI_ANALYSIS (queue "ai"; дедуп активных задач — rule_engine/_active_ai_job_exists)
      → Воркер → app.ai.agents.run_agent (Orchestrator):
             1) entity_belongs_to_org — контекст чужой организации не читается (TENANT_ISOLATION);
             2) runner агента (18 зарегистрированных, app/ai/runners.py);
             3) schema-валидация output по AGENTS[code].output_schema (retry ×1 → INVALID_OUTPUT);
      → app.ai.gateway.generate (ЕДИНСТВЕННАЯ точка вызова модели):
             enforce_ai_budget (reject | degrade_mock | ok) → провайдер (mock | OpenAI-compatible | Gemini)
             → пост-валидация по json_schema вызова (retry ×1 → ai_run FAILED/SCHEMA_ERROR)
      → ai_runs/ai_tool_calls/ai_findings (журналы, evidence, fingerprint-дедуп)
```

Агенты НЕ вызывают провайдеров напрямую (проверено ревизией); fallback при сбое провайдера — mock с `fallback_reason="provider_error"`; бизнес-система работает без AI (ТЗ 11.58, degradation_mode).

## 2. Schema-валидация (5 ступеней, W2-12B)

1. **PARSE** — output является разобранной структурой ожидаемого корневого типа;
2. **VALIDATE** — присутствующие заявленные поля проверяются по схеме (type/enum; required; вложенные объекты/массивы; bool≠number);
3. **REPAIR/RETRY** — один повторный вызов источника (модели/раннера);
4. **RE-VALIDATE** — повторная проверка результата retry (успех → результат принимается);
5. **FAIL-CLOSED** — отказ: gateway → ai_run `FAILED/SCHEMA_ERROR` + `AiSchemaRejected`; orchestrator → `ai_task FAILED/INVALID_OUTPUT`. Мусор не попадает в task.output/бизнес-слой.

Подмножество JSON Schema — без внешних библиотек (В9/В10 не затрагиваются). Вызов без `json_schema` — свободный вывод, не валидируется.

## 3. Бюджет (A-8, W1-4 — не дублируется)

`enforce_ai_budget(session, org_id)` ДО вызова провайдера: `reject` → `BusinessRuleBlocked` (ai_run не создаётся, событие AI_BUDGET_EXCEEDED + IN_APP-уведомление); `degrade` (В10-дефолт) → платный вызов запрещён, mock с `fallback_reason="budget_exceeded"`; `ok` при <100%. WARN80 — раз в месяц при ≥80%. Счётчикный FREE-лимит `ai_runs_month` — на входе задач. Тест: `tests/ai_budget_w14.py`.

## 4. Провайдеры (В9/В10 — решения владельца)

- Текущий провайдер: **mock** (детерминированный; staging по ключу sha256(system|user)).
- Абстракция: `get_provider()` / `model_for_policy(policy)`; адаптеры OpenAI-compatible/Gemini существуют и проверяются контрактом адаптера на MOCK; реальный транспорт — только после В9/В10 (секреты через .env, не в коде; ключи никогда не логируются).
- Подключение внешнего провайдера НЕ выполнялось в W2-12; документы/данные клиентов во внешние сервисы не отправлялись.

## 5. HITL и ворота

- AI findings — НЕ бизнес-факты: `save_finding` (fingerprint-дедуп, REVIEW_REQUIRED при confidence<0.6).
- Подтверждение: `POST /ai-findings/{id}/feedback` (CONFIRMED|REJECTED|CORRECTED|PARTIALLY_CORRECT|NOT_RELEVANT; право ai.run). CONFIRMED по SHORTAGE/UNAUTHORIZED_SUBSTITUTION/QUANTITY_DEVIATION/CONTRACT_DEVIATION → Issue через `issue_service` (ворота), а не напрямую в БД. Feedback НЕ меняет production rules (защищено тестом).
- Действия Assistant: только через подтверждение (`requires_confirmation`), исполнение — `POST /assistant/action` (право ai.approve_action; CREATE_TASK-паттерн).

## 6. Evaluation / golden dataset

- Кейсы: `POST /ai/evaluation/cases` {agent_code, input_context.entity_id (своя org!), expected: [{path, op, value}], notes}; ops: nonempty/eq/ne/len_gte/len_lte/len_eq/gt/gte/lt/lte/contains/exists.
- Прогон: `POST /ai/evaluation/run` {agent_code} → per-case проверки + score (FAILED агента не маскируется).
- Regression gate: `tests/regression_ai_agents_c10.py` — 39 кейсов по 6 живым агентам (RFQ_ANALYZER, PROJECT_AUDITOR, FINANCIAL_ANALYST, RISK_ANALYST, HANDOVER_AUDITOR, CLARIFICATION_AGENT), gate 100% на детерминированном MOCK (качество реальной LLM — после В9/В10, C-10-R1).

## 7. Tenant isolation (W2-12B)

`run_agent` проверяет `entity_belongs_to_org` (карта: project/contract/quote/rfq/client/supplier/purchase_order/delivery/act/specification/document/issue/equipment/change_request) ДО вызова раннера. Чужая/несуществующая сущность → задача FAILED, `failure_type=TENANT_ISOLATION`, output пуст; контекст чужой организации не читается. Агент без entity-контекста (ASSISTANT) — проверка неприменима.

## 8. Как проверить

```bash
cd /home/z/wave2-wc/mini-services/modulcontrol-backend
/home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_ai_agents_c10.py   # 62/62
/home/z/.venv/bin/python3 tests/run_isolated.py tests/ai_budget_w14.py             # A-8
/home/z/.venv/bin/python3 tests/run_isolated.py tests/project_auditor_w17.py       # PROJECT_AUDITOR
```

## 9. Ограничения

- Качество реальной LLM и порог в CI против реальной модели — PARTIAL (В9/В10; C-10-R1).
- UI-панель AI-операций и просмотр ai_tool_calls — C-10-R2/C-10-R4 (вне среза).
- Консервативный дефолт бюджета для новых организаций — решение владельца (C-10-R3).
- VERIFIED в изолированном контуре; production — V-W3-3/В13.
