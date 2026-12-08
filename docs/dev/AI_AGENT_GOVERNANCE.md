# AI Agent Governance (ТЗ ч.7 §7.82, R-07-081)

Архитектурное правило: **перед добавлением агента отвечаются 10 вопросов; без
ответов агент не попадает в production**. Ответы фиксируются в PR-описании и
сводятся в `AgentSpec` (реестр `/admin/ai/agents`).

## 10 вопросов перед добавлением агента

1. **Зачем** агент существует? (purpose — одна формулировка, без «универсального интеллекта»)
2. **Что читает** агент? (input: тип сущности/документа; org-изоляция обязательна)
3. **Что возвращает**? (structured output + JSON Schema; свободный текст запрещён)
4. **Какими инструментами**? (только зарегистрированные tools; каждый с permission/risk)
5. **Какие права** нужны? (минимальные; WRITE/APPROVAL — только draft и через workflow)
6. **Как проверяется результат**? (schema-validation + self-check/rules; fail-closed)
7. **Откуда evidence**? (каждый вывод — ссылки на факты; confidence + level; <0.6 → review)
8. **Что при ошибке**? (машиночитаемый failure_type; деградация без маскировки)
9. **Сколько стоит**? (model policy, бюджет org, per-user/per-agent лимиты)
10. **Как ловим регрессии**? (golden-кейсы + Regression Gate + контроль сам-чеком в CI-прогоне)

## Гейты в системе (не на словах)
- Реестр агентов/инструментов: `GET /admin/ai/agents`, `GET /admin/ai/tools` —
  контракт (purpose/input/output/tools/permissions/status) виден и проверяется тестом W14-D1.
- Качество: `POST /ai/evaluation/run` (метрики ТЗ 11.47) + `GET /ai/evaluation/gate-status`
  — score ниже порога организации (`ai_regression_gate_threshold_percent`) → блокер выпуска.
- Режимы деградации: `GET/PATCH /admin/ai/mode` (FULL_AI → LIMITED_AI → RULES_ONLY → MANUAL).
- Бюджеты: месячный (`ai_monthly_budget_limit`), дневной (`ai_daily_budget_limit`),
  per-user (`ai_user_daily_limit`), per-agent (`ai_agent_daily_limit`) — WARNING/BLOCK.
- Наблюдаемость: `GET /admin/ai/governance` (runs, success/failure rate, cost, latency,
  top agents, top errors, human review), `GET /admin/ai/calibration` (confidence × human decision).
- DoD: `docs/dev/AI_AGENT_DOD.md` (17 пунктов ТЗ §7.81).

## Что не разрешено
- Агент не пишет в бизнес-таблицы (только findings/черновики/вопросы).
- Агент не вызывает провайдера в обход Model Gateway.
- Агент не работает вне org-контекста; чужая сущность → TENANT_ISOLATION.
- Правки критических данных без Human-in-the-loop.
