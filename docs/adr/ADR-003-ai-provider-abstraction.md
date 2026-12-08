# ADR-003: AI Provider Abstraction — gateway, deterministic-mock, fallback

REQ: R-03-055 (ТЗ §55 «ADR-003 AI Provider Abstraction»), ТЗ ч.7 §7.4, ч.11 §11.26-11.28.

## Context

Живые LLM-провайдеры — внешний блокер по ключам (R-07-083/R-11-025 в W14_PLAN),
но вся система (работы, акты, финансы) должна зависеть от AI только как от
декоративного контура: ни один критический переход не опирается на LLM-текст.
Нужна единая точка вызова модели с честной деградацией, а не «AI сломался → 500».

## Decision

1. Единая точка — `app/ai/gateway.generate()` (ТЗ 7.4): выбор провайдера,
   единый `GenerationResult`, лог `ai_runs` (модель, cost, fallback-цепочка).
2. Провайдеры (`app/ai/gateway.py`): `MockProvider` — детерминированный,
   stage_response-контур для тестов; `OpenAICompatibleProvider` и
   `GeminiProvider` — реальный контур (включается наличием ключей в env).
   Выбор — `get_provider()` / `model_for_policy()` (FAST/BALANCED/REASONING).
3. Детерминированные аналитики: Block D ввёл Analyst-агентов
   (`app/ai/analysts.py`) — функции над БД с evidence/confidence, не свободный
   LLM-текст (QUOTE/MARGIN/CHANGE/PROCUREMENT/SUPPLIER/EXECUTION/REPORTING).
4. Fallback-каскад (ТЗ 11.28): основной провайдер → резерв
   (`settings.ai_fallback_providers`) → mock; `fallback_chain`/`fallback_reason`
   пишутся в мета; задача помечается `LIMITED_AI`.
5. Деградация: режим организации `ai_degradation_mode` (`FULL_AI`/`RULES_ONLY`,
   `get_org_ai_mode`), политика бюджета `ai_budget_policy` (degrade_mock —
   дефолт; BLOCK — жёсткая), дневной лимит — `enforce_ai_budget`
   (`app/core/billing.py:200+`), месячные лимиты — PLAN_LIMITS.ai_runs_month +
   `enforce_ai_usage_limits` (per-agent/per-user).
6. AI никогда не получает право физически удалять критические данные (ТЗ §63);
   реестр агентов/инструментов — ADR см. `docs/ai.md`, governance —
   `docs/dev/AI_AGENT_GOVERNANCE.md`.

## Consequences

- (+) Система полностью работоспособна без LLM-ключей; тесты детерминированы.
- (+) Переключение провайдера — конфигурация, не код; расход ограничен бюджетом.
- (−) Mock ≠ живая модель: качество семантики живых провайдеров не оценено до
  подключения ключей (честный статус AI_EVALUATION: метрики на mock-контуре).
- (−) Fallback на mock может изменить качество ответа незаметно для пользователя
  — компенсация: `fallback_reason` в мете + пометка LIMITED_AI.

## Status

accepted — 2026-11-08 (контур живёт с W2; каскад/бюджет — W14 Block D).

## Evidence

- `app/ai/gateway.py:227-345` — generate, деградация, fallback, бюджет.
- `app/ai/agents.py:45-140` — 25 агентов AGENT_SPECS; `app/ai/tools.py` — 23 инструмента.
- `tests/w14_block_d_ai.py` D8/D9 — каскад fallback и бюджет (BLOCK/degrade).
