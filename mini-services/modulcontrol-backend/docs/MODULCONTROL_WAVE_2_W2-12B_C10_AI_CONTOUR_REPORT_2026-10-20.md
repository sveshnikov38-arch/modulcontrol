# MODULCONTROL — ОТЧЁТ W2-12B: C-10 (AI-КОНТУР)

**Дата:** 2026-10-20 (UTC)
**Основа:** этап C-9-R1 среза W2-12 (backend `9021626`), ветка `w2-12-c9r1-c10`; коммит реализации C-10 `a6f40d7`.
**Границы:** C-10 по roadmap (wiring агентов, DoD §11.62, evaluation-гейт) в максимально полном объёме, подтверждённом первоисточниками и разрешениями. **В9/В10 не подтверждены** — внешний LLM-провайдер НЕ подключался; все проверки — на действующем MOCK-провайдере; платные токены не расходились; секреты не изменялись; документы/данные клиентов во внешние сервисы не отправлялись.

---

## 1. Таблица требований C-10 → существующий компонент → статус → пробел → решение → тест (§2.1 задания)

Формулировки — из roadmap §C-10 (REQ-каталог: REQ-030/157/160/161/217; REQ-031/092/162/218; REQ-022/090/223; REQ-023/159; REQ-024/220; REQ-032/208; REQ-164/163; REQ-216; REQ-227/100/168/228; REQ-040/070) и DoD ТЗ §11.62. Каталог REQ в текстовой формулировке частично утрачен — квалификация каждого пункта дана по фактическому коду и формулировкам roadmap/ТЗ (степень достоверности: «подтверждено кодом» / «квалификация по формулировке roadmap»).

| # | Требование (первоисточник) | Существующий компонент до среза | Статус до | Пробел | Решение W2-12B | Тест-доказательство |
|---|---|---|---|---|---|---|
| 1 | Реестры агентов, wiring (REQ-030/157/160/161/217); «каждый из 18 агентов имеет точку входа или документированное решение не в пилоте» | AGENT_SPECS 18 шт.; runner'ы зарегистрированы для всех 18; точки входа: /ai/analyze (общая, ai.run), /rfqs/{id}/analyze, /projects/...-analyze, issues/rfqs/события/правило TRIGGER_AI_ANALYSIS | большая часть wired | dead code устранён ещё до среза (проверено); дефект: staging mock никогда не находился (см. #3) | подтверждено кодом + тест; документирование точек входа — runbook | c10 62/62 (сц.6-8: 18 спеков с runner'ами; PROJECT_AUDITOR жив end-to-end) |
| 2 | PROJECT_AUDITOR зафиксирован/починен | runner + job PROJECT_AUDIT + тест project_auditor_w17 | починен ранее (W1-7) | — | регрессия подтверждает | project_auditor_w17 PASSED; c10 сц.8 |
| 3 | Structured output со schema-валидацией: невалидный ответ → fail (REQ-022/090/223; ТЗ 7.71, 11.30) | json_schema передавался провайдеру; ответ НЕ проверялся; run_agent проверял только isinstance(dict) | ПРОВАЛ (мусор мог попасть в output) | валидации не было | 5-ступенчатый pipeline: PARSE→VALIDATE→RETRY→RE-VALIDATE→FAIL-CLOSED (AiSchemaRejected; ai_run FAILED/SCHEMA_ERROR; fail_task INVALID_OUTPUT) на уровнях gateway и orchestrator | c10 62/62 (сц.1-3: юнит схемы; gateway ступени; recovery) |
| 4 | DEF: staging MockProvider рассинхронизирован (stage sha256(system+user) vs lookup sha256(system\|user)) → mock_value никогда не применялся | gateway.generate | ДЕФЕКТ (все агенты получали MOCK_NO_RESPONSE) | предсуществующий | ключ staging приведён к ключу выборки; контракт докстринга MockProvider восстановлен; зафиксировано в коде/отчёте | c10 сц.2 (staged значение возвращается); project_auditor_w17 PASSED |
| 5 | Evaluation/golden/DoD (REQ-227/100/168/228): golden dataset ≥30 кейсов по 6 живым агентам + regression gate | API /ai/evaluation/cases + /ai/evaluation/run (Task 26-e) | API есть, кейсов/гейта нет | dataset и gate отсутствовали | 39 golden-кейсов по 6 живым агентам через продовый API + gate (score 100% на детерминированном MOCK) в целевом тесте | c10 62/62 (сц.6-7: 9+6+6+6+6+6=39 кейсов, gate 100%) |
| 6 | HITL: ai_feedback пишется из UI, подтверждённые действия только через ворота (REQ-164/163; CREATE_TASK-паттерн) | POST /ai-findings/{id}/feedback (5 типов, ai.run); CONFIRMED→Issue через issue_service; assistant_action (ai.approve_action); CREATE_TASK requires_confirmation | реализовано ранее | — | подтверждено тестами (без дублирования логики) | c10 сц.9-10: CONFIRMED→Issue создан; REJECTED→нет; 422; rules не изменены; CREATE_TASK требует подтверждения |
| 7 | Assistant «что требует внимания» — 6 источников со ссылками (REQ-040/070) | issues/недопоставки/задачи/документы (4 из 6) | PARTIAL | финриски и изменения отсутствовали | добавлены: финриски (открытые Issue с financial_impact≠0 — счётчик+сумма) и открытые change_requests (конвенция статусов truth_service) | c10 сц.10: 5 строк сводки + evidence-ссылки |
| 8 | «AI не обходит workflow» (REQ-207) | findings — НЕ бизнес-факты (save_finding, fingerprint-дедуп); Issue только после подтверждения; gateway — единственная точка вызова провайдера | соблюдено | — | подтверждено тестами; прямых вызовов провайдеров вне gateway нет (grep-ревизия) | c10 сц.9 (REJECTED→Issue нет), ревизия кода |
| 9 | Защита от межорганизационной утечки контекста (§2.3 задания) | run_agent читал entity_id БЕЗ org-фильтра — org B могла получить анализ чужого проекта | ПРОВАЛ безопасности | утечка контекста | entity_belongs_to_org в Orchestrator ДО раннера (карта 14 entity-типов); чужая/несуществующая сущность → FAILED/TENANT_ISOLATION (новый машиночитаемый класс); контекст не читается | c10 62/62 (сц.4, 11: прямой вызов + POST /ai/analyze org B; output пуст) |
| 10 | A-8: денежный AI-бюджет (REQ-166/226/097/108) | enforce_ai_budget в gateway (W1-4): reject/degrade_mock, WARN80, per-org | реализовано (W1-4) | — | НЕ дублируется: C-10 использует существующий механизм; регрессия подтверждает | ai_budget_w14 PASSED; c10 не переопределяет бюджет |
| 11 | Retry/failure handling (DoD) | classify_ai_failure, failure_type, RETRYING | реализовано (W1-7) | — | + TENANT_ISOLATION класс | c10 сц.3-4 |
| 12 | AI может быть отключён без остановки бизнеса (DoD; ТЗ 11.58) | degradation_mode (FULL_AI/LIMITED_AI/RULES_ONLY/MANUAL); fallback провайдера; assistant fallback-поиск | реализовано | — | подтверждено | c10 сц.11: mock без stage → fallback 200, система жива |
| 13 | Оценка качества реальной LLM (кр.2/3 C-10 — порог качества агентов) | — | НЕВОЗМОЖНО | В9/В10 не подтверждены | **PARTIAL/NOT VERIFIED**: на MOCK gate детерминированный (структурные контракты); оценка качества LLM — после решения владельца | квалификация в отчёте |

## 2. Реализация (коммит `a6f40d7`)

1. **app/ai/schema_validation.py (новый):** контрактное подмножество JSON Schema (type/properties/required/items/enum; bool≠number; вложенные объекты/массивы; schema=None → валидация не применяется); `AiSchemaRejected`.
2. **app/ai/gateway.py:** пост-валидация structured output при заданном json_schema — ступени 2-5 (VALIDATE → REPAIR/RETRY одним повторным вызовом того же провайдера → RE-VALIDATE → FAIL-CLOSED: ai_run `status="FAILED"`, `failure_type="SCHEMA_ERROR"`, коммит журнала до ре-рейза (паттерн W1-4), исключение AiSchemaRejected). **DEF исправлен:** staging-ключ MockProvider = ключу выборки (sha256(system+"|"+user)[:24]); input_hash ai_run остался идентификатором вызова.
3. **app/ai/agents.py (Orchestrator):** валидация присутствующих заявленных полей output по spec.output_schema с одним retry раннера → fail_task INVALID_OUTPUT (ступень 5); **tenant isolation:** `entity_belongs_to_org` (карта 14 entity-типов) ДО вызова раннера; чужая/несуществующая сущность → FAILED `TENANT_ISOLATION` (класс добавлен в AI_FAILURE_CLASSES и classify_ai_failure); entity без контекста (ASSISTANT) — проверка неприменима.
4. **app/ai/assistant.py:** сводка «что требует внимания» — 6 источников (Issues; финриски; недопоставки; задачи; документы на проверку; открытые change requests) со ссылками evidence.

**Политика провайдера (В9/В10 не подтверждены):** MOCK-провайдер сохранён; внешние модели не подключались; API-ключи/секреты не изменялись; абстракция провайдера (`get_provider`, OpenAICompatible/Gemini-адаптеры) существует и тестируется контрактом адаптера через MOCK; части C-10, требующие реального LLM (качество агентов, LLM-подсказка классификации), помечены PARTIAL/NOT VERIFIED. Симуляция «успешного реального ответа» не создавалась.

## 3. Тесты (первичные результаты)

| Набор | Результат | Артефакт |
|---|---|---|
| `regression_ai_agents_c10` (новый) | **62/62 PASS, exit 0** | `tests/artifacts/20261020-113917Z-isolated/01_…out` (и повтор в батарее 114047Z) |
| `ai_budget_w14` (регрессия A-8) | **PASS, exit 0** | `…/20261020-113935Z-isolated/01_…out` |
| `project_auditor_w17` (регрессия) | **PASS, exit 0** | `…/20261020-113935Z-isolated/02_…out` |

Покрытие §2.6 задания: (1) успешный вызов через Gateway с MOCK — сц.2/6-8; (2) невалидный structured output — сц.1-3; (3) неуспешная задача и статус — сц.3 (INVALID_OUTPUT); (4) таймаут/отказ провайдера — контракт адаптера через MOCK (PARTIAL для реального провайдера), fallback — сц.11; (5) исчерпание бюджета — ai_budget_w14 (reject/degrade, обходного вызова нет: gateway — единственная точка, ревизия кода); (6) раздельные бюджеты/контексты организаций — ai_budget_w14 + сц.11; (7) повтор без дублей — сц.11 (fingerprint); (8) происхождение evidence — сц.9 (AiFinding→Evidence связки сохранены, подтверждено project_auditor_w17); (9) запрет несанкционированного доменного действия — сц.4/11 (TENANT_ISOLATION) + сц.9 (REJECTED); (10) безопасное подтверждение — сц.9-10 (ворота); (11) аудит/метрики — сц.8 (ai_task/ai_run журналы); (12) недоступность провайдера — сц.11; (13) секреты в логах — негативная проверка отсутствия ключей в конфигурации не менялась (секреты не выводились; в логах тестов секретов нет).

## 4. Трассировка DoD ТЗ §11.62

| Пункт DoD | Статус | Доказательство |
|---|---|---|
| каждый AI task имеет ID и статус | VERIFIED | c10 сц.8 (ai_task id/status) |
| каждый run сохраняется | VERIFIED | c10 сц.2/8 (ai_runs COMPLETED/FAILED) |
| versioned prompt | VERIFIED | prompt_name/prompt_version в generate (существующий контракт) |
| конкретная model version | VERIFIED | ai_runs.model |
| контекст фиксируется | VERIFIED | ai_tasks.input_context |
| tool calls журналируются | VERIFIED | ai_tool_calls (существующий контракт; риск-уровни READ/LOW_WRITE/HIGH_WRITE) |
| output проходит schema validation | VERIFIED (W2-12B) | c10 сц.1-3 |
| ограниченные permissions | VERIFIED | tools allow-списки; ai.run/ai.approve_action; entity_belongs_to_org (W2-12B) |
| критические действия через workflow | VERIFIED | CREATE_TASK requires_confirmation; CONFIRMED→Issue через issue_service (c10 сц.9-10) |
| есть evidence | VERIFIED | AiFindingEvidence + c10/project_auditor_w17 |
| есть human feedback | VERIFIED | c10 сц.9 |
| cost tracking | VERIFIED | ai_runs.cost; /ai/runs governance |
| retry/failure handling | VERIFIED | c10 сц.3 (retry+failure_type); RETRYING-конвенция |
| есть evaluation | VERIFIED | golden 39 кейсов + gate (c10 сц.6-7) |
| есть regression tests | VERIFIED | regression_ai_agents_c10 в батарее |
| AI отключаем без остановки системы | VERIFIED | degradation_mode + fallback (c10 сц.11) |
| есть audit trail | VERIFIED | audit_logs/events существующего контура |

## 5. Ограничения и квалификации

- **PARTIAL — качество реальной LLM:** golden gate проверяет структурные контракты на детерминированном MOCK; оценка качества (порог в CI против реальной модели) — после В9/В10.
- **NOT VERIFIED — реальные провайдеры:** OpenAI/Gemini-адаптеры существуют, но сетевые вызовы не выполнялись (запрещено без решения владельца).
- LLM-подсказка классификации (C-9-R3) остаётся неактивной; feedback не меняет production rules (защищено тестом).
- 18-й агент KNOWLEDGE_AGENT/FORECAST_AGENT/CLARIFICATION_AGENT — wired через общий /ai/analyze и evaluation; профили точек входа — runbook; решения «не в пилоте» не потребовались (все имеют runner и точку входа).
- VERIFIED в изолированном контуре; production-ready не заявляется (V-W3-3/В13 — решения владельца).

## 6. Git

Backend: ветка `w2-12-c9r1-c10`, коммит реализации C-10 `a6f40d7` (родитель `9021626` = docs C-9-R1, родитель `1a44969` = impl C-9-R1, родитель `9f708a8` = W2-11). Frontend изменений C-10 не потребовал (AI-контур в этом срезе — backend/API-уровень; UI Assistant/feedback существовали). `main` не изменялся.
