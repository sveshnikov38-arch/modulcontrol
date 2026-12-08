# MODULCONTROL — P1-C13: Finance UI (ввод и визуализация)

**Дата выполнения:** 2026-10-23
**Срез:** roadmap «C-13. Finance UI: ввод и визуализация» (REQ-152, REQ-068; GAP-037)
**Вердикт:** **PASS WITH LIMITATIONS** (все 4 критерия приёмки IMPLEMENTED и верифицированы; ограничения — только предсуществующие наблюдения вне семантики C-13)

---

## 1. Исходный и финальный HEAD

| | |
|---|---|
| Исходный HEAD (Часть 1) | `032a6d1` (main, ≡ C-2 финал, дерево чистое) |
| Коммит реализации | `819095e` (frontend FinanceTab + regression_finance_ui_c13) |
| Финальный HEAD | см. §15/post-checkpoint (коммит отчёта; финальный HEAD = HEAD.sha пост-чекпоинта — прецедент самоссылки C-4/C-7/C-8/C-2) |

Preflight (Этап 0): ветка main, коммитов поверх `032a6d1` нет, fsck чист; checkpoint C-2 post `/home/sync/modulcontrol-c2-post-20261023-182042` — MANIFEST 14/14 SHA-256 OK, HEAD.sha ≡ фактическому HEAD; якоря C-3/C-4/C-7/C-8 (5222481, 4466206, 9e4ad28, 61a7820, cfce99d, 63ca857) в наличии; backup-ветка `pre-c8-env-reset-backup-1a007b7` сохранена; живая БД `mini-services/modulcontrol-backend/data/modulcontrol.db` (355 МБ, штамп alembic `c9d0e1f2a3b4`, артефакты миграций C-1/C-3/C-2 на месте: колонка `converted_from_lead_id`+UNIQUE+49 бэкфиллов, org-индексы C-3); `db/modulcontrol.db` — legacy 0-байтовая заглушка (не используется). Backend :3010 HEALTHY 8/8, frontend :3000 200.

## 2. REQ/GAP и критерии C-13 (канонический scope)

Канон: roadmap `MODULCONTROL_IMPLEMENTATION_ROADMAP_2026-10-17.md` §C-13 + backlog GAP-037. Название «Finance UI» — метка; содержание взято из критериев, не из названия.

| REQ/GAP | Формулировка | Статус до | Статус после |
|---|---|---|---|
| REQ-152 (ТЗ 150–174 диапазон;Finance UI) | Ввод бюджетов/затрат/поступлений из UI | PARTIAL (06: «только чтение») | **IMPLEMENTED** |
| GAP-037 (REQ-152, REQ-124 [UI], REQ-136 [API готов]) | Финансовый раздел read-only; Alert ошибок мёртвый; операции только через generic API; диалоги с обязательным основанием; производные 409; аудит D-3/D-7 не нарушен | MISSING (ядро) | **IMPLEMENTED** |
| REQ-068 (ТЗ 45 ч.2, 10.84) | Waterfall-вид по факторам на странице проекта | IMPLEMENTED (C-8) | **VERIFIED** (E2E live) |
| Кр.3 err-контракт (03 §12.5/06 §8.10) | Alert на ошибках загрузки, ошибки не глотаются | PARTIAL (только 403-заглушка; остальные catch → пустота) | **IMPLEMENTED** |
| Кр.4 тесты прав и негативных путей | finance.read/create/update/delete; 403/422/409/tenant | PARTIAL (backend e2e_financial_write_guards был; UI-контур не покрыт) | **IMPLEMENTED** |

**Расхождение master-spec (зафиксировано, как в C-2):** master-spec 22.10 (строка 114) ссылает C-13 на REQ-009/013/232 + GAP-012 (счета поставщиков/платежи — НОВЫЕ таблицы supplier_invoices/payments). ID не совпадают с roadmap/GAP-037. Решение-гейт 037: «GAP-012 (не блокирует)». По прецеденту C-2 канон = roadmap+backlog; счета/платежи — отдельный будущий срез, в C-13 не входили, дублирующих финансовых моделей не создавалось.

**Граница изменений:** расчёт `/margin-waterfall` и канон (C-8) не тронуты; финансовая семантика/приоритет источников/правила признания затрат не изменялись; миграций нет; backend-код не менялся; UI построен ТОЛЬКО поверх существующих generic CRUD endpoints.

## 3. Инвентаризация до изменений (Этап 2)

- **Backend (готов до C-13):** POST/PATCH/DELETE `/costs` `/revenues` `/budgets` (generic CRUD, `permission="finance"` → finance.read/create/update/delete); валидации D-3/D-7 (`_validate_cost_create/update`, `_validate_revenue_create/update`: amount>0, ACTUAL требует description, ручной COMMITTED запрещён, CORRECTION — ссылка+отрицательная сумма+защита от избыточного сторнирования+запрет корректировки корректировки, source_type/source_id immutable, ACTUAL не «расконсервируется»); `_guard_financial_derived` → BusinessRuleBlocked 409 (PURCHASE_ORDER/DELIVERY/ACT); allowed_statuses бюджетов DRAFT/ACTIVE/SUPERSEDED; GAP-082 org-валидация project_id; GET `/projects/{id}/budget|costs|revenues|margin|margin-waterfall`.
- **UI (пробелы):** FinanceTab (projects.tsx) — read-only: KPI, предупреждения канона, waterfall (C-8), FORECAST, сделка, таблицы. Диалогов ввода НЕТ; бюджет не отображался (GET /budget не вызывался); err-контракт мёртв: `/margin` catch → setNoAccess (любая ошибка выдавалась за «нет права finance.read»), waterfall/forecast/deal/costs/revenues catch → тихая пустота (ядро GAP-037 «ошибки глотаются»); FinanceTab не получал `me` (прав не знал).
- **Права:** finance.create/update/delete есть у ADMIN и FINANCIAL_MANAGER; VIEWER/ENGINEER/PM — только finance.read (или без него); demo-пользователь — VIEWER.

## 4. Реализовано (обоснование — критерии C-13)

`src/components/mc/views/projects.tsx` (единственный продуктовый файл; +832/−58):

1. **Бюджет (кр.1):** секция «Бюджет (план)» — таблица бюджетов со статусами и ACTIVE-подсветкой, «Добавить бюджет»/«Изменить» (finance.create/update), диалог: название, плановая выручка/затраты, авто-расчёт плановой маржи (rev−cost, редактируемая), валюта, статусы (create: DRAFT/ACTIVE; edit: +SUPERSEDED); честные предупреждения: «ACTIVE-бюджет становится базисом плановой выручки и маржи (waterfall). Держите один ACTIVE-бюджет на проект» и «Изменение ACTIVE-бюджета меняет базис расчёта waterfall».
2. **Ручные затраты (кр.1):** диалог создания (source_type=MANUAL, категории EQUIPMENT|LOGISTICS|LABOR|PENALTY|OTHER, сумма>0, статусы PLANNED/ACTUAL, дата, валюта, основание обязательна для ACTUAL — клиентская валидация зеркалит серверную 422) и редактирования ручных строк; ACTUAL нельзя вернуть в PLANNED (опция скрыта, гард сервера); сторнирование ACTUAL-строк действием «Сторнировать» (ввод положительного N → запись CORRECTION −N со ссылкой на исходную, причина обязательна); удаление ручных строк с AlertDialog-подтверждением (finance.delete).
3. **Ручные поступления (кр.1):** диалог создания (MANUAL/CONTRACT, «Поступление по договору / аванс») и редактирования; та же семантика ACTUAL/основания/сторнирования; пометка «Авансы в признанную выручку не входят».
4. **Производные записи — честный гард (кр.1):** строки с source_type PURCHASE_ORDER/DELIVERY (затраты) и ACT (поступления) — замок с title «Производная запись управляется первичным объектом (заказ/поставка/акт) — гард D-3/D-7», БЕЗ кнопок изменения/удаления/сторнирования; предупреждение канона PO_TOTAL_MISMATCH выводится как и прежде с подписью D-10.
5. **Живой err-контракт (кр.3):** отдельные err-состояния для margin/waterfall/costs/revenues/budget; non-403 ошибки → Alert variant=destructive с сообщением ApiError и кнопкой «Повторить» (reload); 403 /margin → прежний честный алерт о праве; пустые состояния таблиц («Затраты не зарегистрированы» и т.п.).
6. **Права в UI (кр.4):** FinanceTab получает `me`; кнопки создания/изменения/удаления/сторнирования рендерятся строго по finance.create/update/delete; ни одного действия, которого нет на сервере.
7. **Мобильная вёрстка:** секции укладываются в существующие сетки (min-w-0, flex-wrap заголовки карточек); проверено E2E 390px — hscroll 0.

Не создавалось: новых финансовых моделей/сервисов/таблиц (generic CRUD переиспользован), нового «источника истины», правок канона/waterfall, миграций.

## 5. Изменённые файлы / API / миграции

| Файл | Изменение |
|---|---|
| `src/components/mc/views/projects.tsx` | FinanceTab + BudgetSection + BudgetDialog + CostDialog + RevenueDialog + CorrectionDialog + FinRowActions/finIsDerived; импорты ApiError, Lock; `me` в FinanceTab (projects.tsx:951) |
| `mini-services/modulcontrol-backend/tests/regression_finance_ui_c13.py` | НОВЫЙ изолированный набор, 62 проверки |
| `worklog.md` | Части 1 и 2 |

API/сервисы/модели/миграции: **без изменений** (UI поверх существующего generic CRUD; миграций нет — схема не менялась).

## 6. Обнаруженные дефекты и первопричины

Продуктовых дефектов в области C-13 не обнаружено сверх GAP-037 (он и есть срез). Наблюдения (все — предсуществующие, вне семантики C-13, не исправлялись):

- **N1. CORRECTION на производную строку допустим API-валидатором** (`_validate_cost_correction` не проверяет original.source_type ∈ COST_SYSTEM_SOURCES): UI намеренно НЕ предлагает «Сторнировать» для производных строк (замок), но через generic API такая корректировка создаётся (отдельная CORRECTION-строка; производная не меняется; канон остаётся сходящимся — защитная проверка в наборе C-13: 15 000 → 14 999, converges=true). Классификация: предсуществующее поведение, канонически согласованное; изменение валидатора = изменение финансовой семантики без прямого основания (§8 задания) — вынесено как кандидат на решение владельца/отдельный срез.
- **N2. e2e_p1_7_security — 1 транзиентный FAIL в батче** (webhook SSRF-чек: ожидание 422, получен 500). Повторения: соло PASS + батч PASS + двойной прогон PASS (3/3 после инцидента). Код webhook-подсистемы C-13 не затрагивал; быстрый путь валидации для literal-IP (169.254.169.254) детерминирован (ipaddress → 422 без DNS). Классификация: flaky-транзиент изолированного контура, не дефект продукта.

## 7. Тесты: команды и результаты (все изолированно)

Команда: `/home/z/.venv/bin/python3 tests/run_isolated.py tests/<набор>.py` (write-тесты только на изолированной БД; живая БД и :3010 не пишутся).

| Набор | Результат |
|---|---|
| **regression_finance_ui_c13 (НОВЫЙ)** | **62/62 PASS** |
| regression_financial_canon | 82/82 PASS |
| e2e_financial_write_guards (D-3/D-7) | ALL PASS (42 проверки) |
| regression_trace_waterfall_c8 | PASS (29) |
| regression_p1_4_finance | 15/15 PASS |
| regression_approval_lanes_w24 | 73/73 PASS |
| regression_rfq_qualification | 72/72 PASS |
| regression_procurement_rules | 46/46 PASS |
| regression_counterparties_c2 | 59/59 PASS |
| regression_contracts_c3 | 91/91 PASS |
| regression_approvals_sla_c4 | 53/53 PASS |
| regression_asbuilt_ui_c7 | 43/43 PASS |
| regression_po_transitions | 49/49 PASS |
| regression_acts_lifecycle | 34/34 PASS |
| regression_handover_chain_w28 | PASS |
| regression_truth_conflict_chain_w29 | ALL PASS |
| regression_truth_persistence | ALL PASS |
| regression_gap082_org_fk_isolation | ALL PASS |
| regression_truth_matching_strictness | ALL PASS |
| regression_storage_reconciliation_w12d | 29/29 PASS |
| e2e_p1_5_quote_approval_version | ALL CHECKS PASSED |
| approval_events_w13 | PASS |
| regression_commercial_chain_w25 | 15 шагов PASS |
| p15_pilot_trace | 27 шагов PASS |
| e2e_p1_7_security | PASS (соло + 2 повтора; 1 транзиентный 500 в первом батче — см. N2) |
| smoke (run_smoke.py, изолированно) | 235/235 PASS |
| migrations_apply_from_zero | PASS (на финальном дереве) |
| migrations_existing_db_stamp_path | FAIL(9) — предсуществующий сценарный дрейф, см. §12 |

Покрытие критериев C-13 набором regression_finance_ui_c13 (S0–S11): контракт данных UI (поля FinanceTab), бюджет DRAFT/ACTIVE/SUPERSEDED + 422 на недопустимый статус + базис BASELINE (кр.1), полный негативный контур затрат (422: amount≤0, ACTUAL без основания, ручной COMMITTED, PURCHASE_ORDER руками; PATCH: расконсервация 422, source_type immutable, сумма редактируется; DELETE ручной + аудит), CORRECTION-правила (положительная сумма/без причины/корректировка корректировки/избыточное сторнирование → 422), поступления (ACT руками 422, CONTRACT/MANUAL, ACTUAL→PLANNED 422), согласованность (PLANNED 777 не в факте; факт = DELIVERY 6000 + ручная 5000; committed_open 4000; cost = actual+open; Σ шагов waterfall = cost, converges), PO_TOTAL_MISMATCH −10000 на собственном заказе теста (D-10: данные не исправлены автоматически, total-check match=false), гарды производных 409 (PATCH/DELETE) + предсуществующее поведение CORRECTION с защитной проверкой сходимости, RBAC (VIEWER: чтение 200, POST/PATCH/DELETE/budgets → 403), tenant (чужая org: GET 404, POST 422, 0 записей), идемпотентность чтения (8 GET-ов → 0 записей аудита), аудит CREATE/UPDATE/DELETE с user_id.

Пункты §11, проверенные вне backend-набора: п.11 (мобильная вёрстка/консоль) и живое отображение — браузерный E2E read-only (§13 ниже); п.12 (сохранность гейтов/цепочек) — полный регресс выше.

## 8. Финансовый канон до и после (read-only)

| Инвариант | До C-13 | После E2E |
|---|---|---|
| PO-2025-0192 header | 753 340 ₽, PARTIALLY_RECEIVED | идентично |
| Σ 6 позиций | 763 340 ₽ (Δ = −10 000 ₽) | идентично |
| Cost posting (PURCHASE_ORDER) | EQUIPMENT 753 340 ₽ COMMITTED | идентично |
| ACTUAL проекта | 82 000 ₽ = LOGISTICS 52 000 + LABOR 30 000 | идентично |
| АКТ-2025-0044 | APPROVED, 502 250 ₽ (revenue ACTUAL) | идентично |
| Счётчики живой БД | costs 450, revenues 6, budgets 1, acts 1, as_built 1, projects 1397, clients 153, suppliers 273, leads 97 | идентично |
| audit_logs | 32 806 | 32 806 (+0 за E2E) |

Предупреждение о разнице header/позиций (10 000 ₽) сохранено в семантике D-10: расчёт по позициям, данные не исправляются, требуется контролируемое исправление заказа (E2E S7 набора + живой waterfall «Заказ PO-2025-0192 базис: POSITIONS 763 340 ₽»).

## 9. Состояние /margin-waterfall

Не изменялся (файл не тронут). Live-верификация после C-13 (демо-org, PRJ-2025-0031): шаги с источниками — «Закупка оборудования» COMMITTED «Заказ PO-2025-0192» (базис POSITIONS) 763 340 ₽; «Логистика» FACT 52 000 ₽; «Работы и персонал» FACT 30 000 ₽; **Сходимость: Σ 845 340 ₽ = канонические затраты 845 340 ₽ ✓**; FACT/COMMITTED-бейджи на месте; дефект C-8 (потеря фактических затрат поставок) не воспроизводится; базис прогноза — бюджет (ACTIVE) 1 667 500 ₽ (связка с новой бюджетной секцией честная).

## 10. RBAC и tenant isolation

- Backend (набор C-13): VIEWER — GET 200, POST/PATCH/DELETE /costs и POST /budgets → 403; чужая org — GET /costs|/budget → 404 (существование не раскрывается), POST /costs c чужим project_id → 422/404 (GAP-082 org-валидация), 0 записей; идемпотентность GET — 0 записей аудита; аудит CREATE/UPDATE/DELETE с user_id.
- Frontend E2E: FINANCIAL_MANAGER — кнопки создания/изменения/сторнирования видны, замок на производных; ADMIN — дополнительно delete-кнопки (3) на ручных строках + «Изменить» в бюджете с корректным префиллом (1 667 500/1 300 000/367 500, авто-маржа сходится); VIEWER (demo) — данные читаются, 0 контуров ввода (0 кнопок добавления/изменения/сторнирования); ENGINEER — честный алерт «недоступна текущей роли (требуется право finance.read)… Сводка на вкладке "Обзор"», 0 данных.

## 11. Lint / TypeScript / backend checks

- `bun run lint`: **0 ошибок** (первый прогон поймал 232 ложных ошибки от временного файла .c13-tmp — удалён, повтор чистый).
- `tsc --noEmit`: 8 ошибок baseline вне mc/ (examples/, skills/, landing) — **0 новых в mc/**; baseline C-2 сохранён.
- Backend: `python -m compileall app tests/regression_finance_ui_c13.py` — OK (syntax/imports).

## 12. migrations_existing_db_stamp_path (задание §4)

- **Что тест проверяет:** сценарий B (гейт релиза Wave 1) — включение СУЩЕСТВУЮЩЕЙ легаси-БД в след Alembic: `stamp 5ee41f8ac436 && alembic upgrade head` на Backup-API-копии живой БД, с проверками сохранности данных (построчная идентичность delivery_audits/shortages, integrity_check), совпадения схемы моделям и обратимости downgrade.
- **Воспроизведение:** FAIL(9) воспроизведён на актуальной базе идентично C-2 (run_isolated, живая БД читается ro-копией, живой backend не используется).
- **Подтверждение причины на неизменённой опорной ревизии:** worktree 5222481 + копия живой БД → **идентичный FAIL(9)** с тем же списком проверок (файл теста не менялся с 5222481 — SHA-256 совпадает).
- **Точные первопричины (2 + каскад 7):** (1) сценарий требует НЕстампованную легаси-БД («alembic_version отсутствует»), живая БД штампована `c9d0e1f2a3b4` с эпохи восстановления среды; (2) head-карта теста заморожена на `d0e1f2a3b4c5`, фактический head цепочки `c5d6e7f8a9b0` (миграции C-1/C-3/C-2). Каскад: `stamp 5ee41f8ac436` на более новой схеме → `upgrade head` падает «duplicate column name: failure_type» → последующие проверки версии/diff/downgrade рушатся.
- **Классификация:** предсуществующий дрейф сценария теста, НЕ дефект продукта и НЕ регресс C-13. Реальная согласованность схемы с моделями верифицируется зелёным `migrations_apply_from_zero` (путь с нуля, PASS на текущем HEAD) и прямым осмотром живой БД (артефакты всех миграций C-1/C-3/C-2 на месте).
- **Влияние на C-13:** срез не требует миграций (схема не менялась) — механизм миграций не изменялся, дрейф документируется; тест не ослаблялся, FAIL не маскировался под PASS.

## 13. Health и read-only E2E (живой контур)

Backend HEALTHY 8/8 (DATABASE/WORKER/SCHEDULER/OUTBOX/STORAGE 41.1%/BACKUP 0.7ч/RECOVERY_KIT/AI_PROVIDER), frontend 200 (перекомпиляция подтверждена). Браузерный E2E read-only (14 скриншотов `tests/artifacts/c13-e2e-20261023/`, демо-org, формы НЕ отправлялись):

1. FINANCIAL_MANAGER (finance@): вкладка «Финансы» — KPI, «Бюджет (план)» с сид-бюджетом «Бюджет проекта v1 / Активен / 1 667 500 ₽», кнопки «Добавить затрату/поступление/бюджет», waterfall с сходимостью 845 340 = 845 340, предупреждения канона, привязка к сделке.
2. Диалоги открыты и закрыты без отправки: затраты (категория/сумма/статус/дата/валюта/основание, пометка MANUAL), поступления (CONTRACT/MANUAL, пометка про авансы и акты), бюджет (авто-маржа; предупреждение «ACTIVE-бюджет становится базисом…» при выборе статуса Активен), сторнирование (исходная строка, «положительное число → −N», причина обязательна, CORRECTION-семантика D-7).
3. Действия строк: ручные ACTUAL — «Изменить»+«Сторнировать»; производная «Закупка по PO-2025-0192» — замок без действий; ADMIN — 3 delete-кнопки; префилл диалога бюджета сходится (1 667 500 − 1 300 000 = 367 500).
4. VIEWER (demo@): данные читаются (KPI/бюджет/waterfall), контуров ввода НЕТ (0 кнопок).
5. ENGINEER: честный алерт без права finance.read, данных нет.
6. Err-контракт: перехват запроса /margin (network abort) → Alert «Финансовая сводка: …» + «Повторить», без крэша; 403-путь → алерт о праве.
7. Мобильная 390px: hscroll 0 (верх и низ вкладки).
8. Консоль: 0 ошибок, 0 page errors.
9. После E2E: счётчики всех таблиц и audit_logs неизменны (§8), инварианты канона целы, health HEALTHY.

## 14. Production-записи

Отсутствуют: браузерный E2E — формы не отправлялись, 0 изменений данных/аудита (32 806 до и после); тесты — исключительно изолированные БД (run_isolated); живая БД — только read-only соединения; живой API — только GET. Миграций на live не выполнялось (их нет). Backup-ветка `pre-c8-env-reset-backup-1a007b7` и offsite-копии не тронуты.

## 15. Checkpoint

- Pre-checkpoint: `/home/sync/modulcontrol-c13-pre-20261023-185412` — MANIFEST 4/4 SHA-256 OK; восстановление bundle в пустой каталог → HEAD `032a6d1` (точное совпадение), fsck чист, якоря в наличии — **RESTORE-CHECKPOINT-OK**.
- Pre-deploy checkpoint: `/home/sync/modulcontrol-c13-predeploy-20261023-193059` — MANIFEST 4/4 OK, восстановление → `819095e` (точное совпадение), fsck чист.
- Post-checkpoint: `/home/sync/modulcontrol-c13-post-20261023-195024` — создан после финальных коммитов среза (реализация → отчёт → E2E-артефакты); содержит git bundle, src/backend trees, отчёт, E2E-артефакты (14 png); MANIFEST 19/19 SHA-256; восстановление в пустой каталог → точный HEAD (совпадает с фактическим финальным HEAD ветки), fsck чист; якоря C-2/C-3/C-4/C-7/C-8/C-13 на месте. Детали — в MANIFEST/RESTORE-REPORT чекпоинта; финальный HEAD = HEAD.sha пост-чекпоинта (прецедент самоссылки C-4/C-7/C-8/C-2).

## 16. Известные ограничения и следующий срез

- **migrations_existing_db_stamp_path FAIL(9)** — предсуществующий сценарный дрейф (§12); требует отдельного решения по тест-сценарию (обновить premise/head-карту либо переориентировать на актуальную процедуру) — вне C-13, не ослаблялся.
- **CORRECTION на производные строки через API** (N1) — предсуществующее поведение; UI ограничивает; кандидат на решение владельца.
- **В12-зависимости GAP-012** (счета поставщиков/платежи, банковский контур) — отдельный срез по backlog (зависимость GAP-037 «не блокирует»).
- **e2e_p1_7 — 1 транзиентный флак** (N2), 3 повтора зелёные.
- Живой E2E write-пути (создание через браузер) не выполнялся по правилам read-only на live — серверный контракт форм полностью покрыт изолированным набором (62/62) и e2e_financial_write_guards.
- Следующий срез по roadmap: **C-14** (поиск/экспорт/аналитика руководителя, GAP-010/011) или **C-11/C-12** (интеграции/уведомления — при решении владельца по В11/В12); рекогносцировка не требуется.

## Вердикт

**PASS WITH LIMITATIONS.** Все 4 критерия приёмки C-13 IMPLEMENTED и верифицированы (62/62 новый набор + полный регресс зелёный + живой read-only E2E). Ограничения — предсуществующие наблюдения, не относящиеся к семантике C-13 (дрейф миграционного теста, CORRECTION-на-производную, В12-GAP-012), честно зафиксированы без ослабления тестов и без изменения финансовой семантики.
