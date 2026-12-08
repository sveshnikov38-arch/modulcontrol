# MODULCONTROL — W15 TEST REPORT

Дата: 2026-11-09 (UTC, прогоны полной батареи 22:38–22:47Z; фикс w13_7 и стабилизационные прогоны 22:48–22:54Z).
Харнес: `tests/run_isolated.py` (изолированные контуры; живой :3010 и рабочая БД не использовались; storage-изоляция SIH-1/SIH-2). Прогоны строго последовательные. Код во время батареи НЕ изменялся, коммитов не было.
Итог: **17/17 PASSED** (16/17 изначально; единственный FAIL — `w13_7_automated_e2e` — устранён честной адаптацией теста к новому гейту R-10-041, без правок продуктового кода).

---

## 1. Полная батарея — 17 прогонов

| # | Suite | Проверок | Результат | Артефакт (tests/artifacts/*-isolated) |
|---|---|---|---|---|
| 1 | tests/w15_block_rules.py | 97 | PASSED (1 прогон) | 20261109-223819Z |
| 2 | tests/w15_block_ai_eval.py | 70 | PASSED (1 прогон) | 20261109-223842Z |
| 3 | tests/w15_block_data.py | 84 | PASSED (1 прогон) | 20261109-223857Z |
| 4 | tests/w15_block_integrations.py | 55 | PASSED (1 прогон) | 20261109-223907Z |
| 5 | tests/w15_block_security.py | 79 | PASSED (1 прогон) | 20261109-223927Z |
| 6 | tests/w15_block_process.py | 50 | PASSED (1 прогон) | 20261109-223939Z |
| 7 | tests/w14_block_a_rules.py | 49 | PASSED (1 прогон) | 20261109-223955Z |
| 8 | tests/w14_block_b_api.py | 46 | PASSED (1 прогон) | 20261109-224007Z |
| 9 | tests/w14_block_d_ai.py | 71 | PASSED (1 прогон) | 20261109-224021Z |
| 10 | tests/w14_block_e_integrations.py | 113 | PASSED (1 прогон) | 20261109-224030Z |
| 11 | tests/w14_block_f_data.py | 90 | PASSED (1 прогон) | 20261109-224145Z |
| 12 | tests/w14_block_g_security.py | 83 | PASSED (1 прогон) | 20261109-224153Z |
| 13 | tests/w14_block_h_ops.py | 85 | PASSED (1 прогон) | 20261109-224201Z |
| 14 | tests/w13_7_automated_e2e.py | 15 переходов / 54 проверки | Изначально FAILED (2/2, детерминированно) → **после адаптации PASS 15/15 ×2** | 20261109-224215Z, 20261109-224232Z (фейл); 20261109-225333Z, 20261109-225426Z (пасс-пара) |
| 15 | tests/migrations_apply_from_zero.py | suite-level PASS | PASSED (1 прогон; след миграций воспроизводим) | 20261109-224520Z |
| 16 | tests/regression_ai_agents_c10.py | 62 | PASSED 62/62 (1 прогон) | 20261109-224537Z |
| 17 | scripts/w15_contract_check.py | 50 (33 контракта путей/методов + 17 401-проб) | CONTRACT CHECK: PASS | запуск напрямую (сам поднимает изолированный контур; отчёт /home/z/diag/w15_contract_check_report.json) |

**Суммарно: 1084 зелёных изолированных проверки** (W15 435: 97+70+84+55+79+50; W14 537: 49+46+71+113+90+83+85; C10 62; contract 50) **+ w13_7 54×2 + suite-level PASS миграций from-zero.** Изначальная батарея: 16/17 PASSED; после адаптации w13_7 — **17/17**.

## 2. Инцидент w13_7: легаси-E2E vs новый гейт 10.41 → честная адаптация

**Симптом.** Оба прогона батареи упали в одном и том же месте (детерминированно, не флак): шаг 14 — `POST /work-packages/{id}/transition → READY` → **422** `VALIDATION_ERROR «READY = false: Documents available: к проекту не привязан ни один документ…; Required permits: разрешительный документ проекта не найден…»` (33 [PASS] до падения; артефакты 20261109-224215Z, 20261109-224232Z; в логах нет «database is locked»).

**Диагноз (подтверждён прогоном baseline 20261109-224830Z).** W15-A1 ввёл WP readiness gate (ТЗ 10.41, R-10-041, коммит `4ae7bbb`) в `app/services/execution_gate_service.py::evaluate_wp_readiness_gate` — 5 чеков: equipment available / documents available (≥1 `entity_type=PROJECT`) / WP READY / prerequisites / required permits (`document_type ∈ PERMIT, PERMISSION, НАРЯД-ДОПУСК, РАЗРЕШЕНИЕ`). Легаси-тест загружал все документы проекта в шаге 14b — ПОСЛЕ перехода WP в шаге 14 → чеки 2 и 5 не выполнены → 422. Это несовместимость теста с новым продуктом, а не дефект продукта.

**Фикс (единственный файл `tests/w13_7_automated_e2e.py`, +26/−4; коммит не выполнялся по условию):**
- Шаг 14, ДО переходов WP: блок `pre_gate_docs` — загрузка `CONTRACT` (перенесён из 14b, без дублирования) и `PERMIT` через существующий multipart-механизм теста; обе загрузки покрывает одна агрегированная проверка «документы гейта 10.41 загружены до запуска WP: CONTRACT + PERMIT (202/200)» — канонический счётчик 54 не изменился.
- Шаг 14b: CONTRACT убран из doc_defs, заголовок обновлён (SPECIFICATION/ACT/AS_BUILT); пер-док проверки сохранены.
- `document_type="PERMIT"` выбран по коду гейта (`WP_READINESS_PERMIT_TYPES`); malware-скан W15-F при ненастроенном сканере даёт SKIPPED в meta — загрузке не мешает; ACL-ворота тестом не задеваются.

**Прогоны после фикса** (`python3 tests/run_isolated.py tests/w13_7_automated_e2e.py`):

| # | Артефакт | Результат |
|---|---|---|
| baseline (до фикса) | 20261109-224830Z | FAIL: 33 PASS → 422 на шаге 14 |
| прогон 1 после фикса | 20261109-225146Z | FAIL: sqlite-flake шага 11 (см. ниже) — перезапуск |
| прогон 2 после фикса | 20261109-225208Z | FAIL: тот же sqlite-flake — перезапуск |
| прогон 3 после фикса | 20261109-225234Z | **PASS: 54 проверки, ALL 15 TRANSITIONS PASS** |
| стабильность 1 | **20261109-225333Z** | **PASS: 54/54, 15/15 переходов** |
| стабильность 2 (попытка) | 20261109-225343Z | FAIL: sqlite-flake шага 11 — перезапуск по протоколу |
| стабильность 2 (перезапуск) | **20261109-225426Z** | **PASS: 54/54, 15/15 переходов** |

Финальная пара: по 54 [PASS], 0 [FAIL], финальная строка `W13-7 AUTOMATED E2E: ALL 15 TRANSITIONS PASS` (runs W13-E2E-AUTO-20261109-225337 / -225429); хвосты шагов 14/14b/15 — все PASS, включая новую проверку pre_gate_docs.

**Попутный известный flake (pre-existing, не связан с фиксом).** В части прогонов шаг 11 `POST /deliveries/{id}/stock-in` давал 500: `sqlite3.OperationalError: database is locked` на INSERT INTO stock_items — гонка записи API-запроса с фоновыми воркерами (outbox/DEMAND_RECALC после ACCEPTED) на SQLite изолированного контура (известный D-SI-500/single-writer). Проявился в 1 из финальных прогонов (20261109-225343Z) и 2 ранних; обработка — по протоколу: перезапуск с фиксацией обоих результатов. Флейк существовал до фикса (шаги 1–13 кодом не менялись; baseline шаг 11 прошёл). **Рекомендация бэкенд-команде: WAL-режим / BEGIN IMMEDIATE / ретрай на SQLITE_BUSY для изолированных контуров** (вне скоупа фикса).

Других гардов W15 на пути e2e (ACL/malware/WP-COMPLETED/D-1/closure) не встретилось — адаптаций помимо переноса загрузок не потребовалось.

## 3. Каноническая W14-регрессия — 9/9 PASS

| Suite | Проверок | Результат |
|---|---|---|
| w14_block_a_rules | 49 | PASS |
| w14_block_b_api | 46 | PASS (включая обновлённый B3: imports/confirm → 202+поллинг, B3.5/B3.5b/B3.5c) |
| w14_block_d_ai | 71 | PASS |
| w14_block_e_integrations | 113 | PASS |
| w14_block_f_data | 90 | PASS |
| w14_block_g_security | 83 | PASS |
| w14_block_h_ops | 85 | PASS |
| w13_7_automated_e2e | 15/15 переходов, 54 проверки | PASS ×2 (после адаптации к гейту 10.41) |
| migrations_apply_from_zero | suite-level | PASS (diff моделей↔БД пуст) |

Смежные точечные наборы в ходе W15: `regression_ai_agents_c10` 62/62, `regression_gap082_org_fk_isolation` PASS, `e2e_p1_7_security` 25/25, `pkt7_rbac` 25/25, notification_channels 18 PASS.

## 4. W15-наборы

| Suite | Проверок | Покрытие |
|---|---|---|
| tests/w15_block_rules.py | 97 | W1–W11: scope/tier/OVERRIDE, procurement net_need, inspection 8 аспектов, discrepancy-машина, readiness gate, риск-правила, client risk, эскалационная лестница, SLA+violation chain, workflow versioning |
| tests/w15_block_ai_eval.py | 70 | C1–C10: task coverage 19/19, golden datasets (seed/hash/isolation), метрики (accuracy/P/R/FPR/FNR/schema/калибровка/human/hallucination), гейт-пороги и verdict, release-gate скрипт, compare, cost/latency, binding |
| tests/w15_block_data.py | 84 | D1–D7: created_by/updated_by стампинг, health findings, org-изоляция (D3), retention (5 доменов + overrides), Invoice lifecycle, AI provider policy (4 кода отказа + e2e 0 ai_runs), saved_views visibility |
| tests/w15_block_integrations.py | 55 | W1–W9: transports matrix, XML/EDIFACT/X12 (XXE-guard), FTP/adapter-контракты, supplier-импорт с дедупом, messaging senders (3 канала × 3 кейса на stub 127.0.0.1), DLQ/resend, rate limits (429+Retry-After), MIME-конвейер + Message-ID дедуп |
| tests/w15_block_security.py | 79 | S1–S10: 401 на 10 защищённых (вкл. новые контуры), 403 VIEWER, tenant isolation, upload chain, malware hook (stub-сканер), Document ACL, SSRF (5 обходов + легальный путь), XSS, CSRF, rate limit |
| tests/w15_block_process.py | 50 | P0–P4: repository org-scope/rollback, 202+job_id и аудит 202-покрытия, сверка §5.26, contract check (подпроцесс), contract analyst 9 категорий |
| scripts/w15_contract_check.py | 50 | 33 контракта путей/методов по OpenAPI изолированного контура + 17 401-проб + 202-декларации → PASS |
| tests/regression_ai_agents_c10.py | 62 | AI-агенты C10: 62/62 после добавления 5 runner'ов и contract analyst |

## 5. Feature Contract / DoD / запреты

- **Feature Contract 12 вопросов** (`docs/dev/FEATURE_CONTRACT_12_QUESTIONS.md`, раздел W15): применены к 6 группам новых эндпоинтов — invoices, retention, ACL/documents, integrations-новые, workflows-versioning, ai-evaluation; по каждой — сущность/таблица/endpoint/service/permissions/event/audit/evidence/AI/approval/truth/tests; незакрытые пункты сведены честно (events не везде, SFTP NOT_INSTALLED, live-LLM EXTERNAL, documents gaps §5.26).
- **DoD** (`docs/dev/DOD_CHECKLIST_W15.md`): чеклист §5.80 (17 пунктов + 10 AI-пунктов) + таблица применения по фактам к 11 W15-фичам (✅/➖/⏳ с обоснованиями).
- **Запреты** (`docs/dev/DEV_PROHIBITIONS_W15.md`): 10 запретов §5.79; по каждому честный контроль: тест (№9 форматы ошибок, №10 аудит — w15-наборы), скрипт (№5 OpenAPI — w15_contract_check; №4 миграции — migrations_apply_from_zero), ревью (№1/2/3/6/8 — помечено «автоконтроля нет»).
- **Security DoD** (`docs/dev/SECURITY_DOD_W15.md`): 23 критерия ТЗ 13.93 со статусами/evidence — 17 DONE / 5 PARTIAL / 1 EXTERNAL-составляющая; posture — `docs/dev/SECURITY_POSTURE.md`.

(Пути `mini-services/modulcontrol-backend/docs/dev/`.)

## 6. Изменённые/новые общие механизмы — проверены на success и error

Урок W14 (envelope.py: 200 там, где контракт ждёт 201/204) учтён: новые и изменённые общие механизмы проверены на обоих путях.

- **Контракты**: `w15_contract_check` — 33 пути/методов сверены с OpenAPI + **17 401-проб** на защищённых путях без токена (успех = сходимость схем; ошибка = 401/403 по правам); контракт-чек встроен в `w15_block_process` P1.
- **202+job_id (imports/confirm)**: success — 202+job_id → задача IMPORT_CONFIRM выполнена; error/edge — поллинг статуса, идемпотентный повтор, dry_run=true остаётся синхронным 200; регресс `w14_block_b` B3 обновлён на 202-переход (B3.5/B3.5b/B3.5c PASS).
- **saved_views visibility**: success — создание/чтение MY/TEAM/COMPANY; error — 422 на невалидный scope, 404 на чужой MY, запрет смены visibility не-автором.
- **Document ACL**: success — наследование/чтение по разрешению; error — 422-валидация конфигурации, блок чтения по ужесточению, owner-bypass запрещён, аудит записан (S6).
- **Retention**: success — dry_run показывает кандидатов, apply удаляет по домену; error — whitelist-валидация домена, days>=1, идемпотентный повтор, защищённый класс переживает срок (D4).
- **Invoice**: success — жизненный цикл DRAFT→ISSUED→PAID; error — 409 дубликат номера, 409 нелегальный переход, VOID без reason → 422, VIEWER → 403 (D5).
- **AI provider policy**: error-пути формализованы кодами POLICY_BLOCKED / POLICY_CONTEXT_EXCEEDED / POLICY_BUDGET_EXCEEDED (fail-closed); e2e: заблокированный вызов не создаёт записей ai_runs (D6).
- **Malware hook**: success — stub clean → PASSED; error — infected → 422 до записи файла, сканер недоступен/file:// → SKIPPED честно в meta+audit (S5).
- **DLQ/resend**: success — resend после восстановления → DELIVERED (подписанный webhook); error — повторный resend доставленной → 422 (W7).
- **Rate limits**: success — лимит по приоритету integration_id>org>категория; error — 429 + Retry-After, окно сбрасывается (W8).
- **SLA violation chain**: идемпотентность — повторный скан того же состояния создаёт 0 новых issue/task/notify (W10).

---

**Вывод.** Батарея 17/17 PASSED: новые W15-контуры (435 проверок), каноническая W14-регрессия 9/9 (537 + w13_7 54×2 + from-zero), C10 62, контракт-чек 50. Единственный инцидент батареи (w13_7) — детерминированная несовместимость легаси-e2e с новым гейтом 10.41, устранена адаптацией теста (15/15 ×2, артефакты 20261109-225333Z / 20261109-225426Z); известный pre-existing sqlite-flак шага 11 (D-SI-500) — перезапуски по протоколу, рекомендация WAL/ретрай зафиксирована. Живой :3010 и рабочая БД тестами не использовались; write_lockdown не нарушался.
