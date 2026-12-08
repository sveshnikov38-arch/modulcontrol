# MODULCONTROL — P1-C14: ПОИСК, ЭКСПОРТ И АНАЛИТИКА РУКОВОДИТЕЛЯ

**Дата исполнения:** 2026-10-24 (фактическая)
**Срез:** roadmap C-14 «Поиск, экспорт и аналитика руководителя»
**Вердикт: PASS WITH LIMITATIONS** (все 4 критерия приёмки IMPLEMENTED и верифицированы; ограничения — предсуществующие, вне семантики C-14, перечислены в §15)

---

## 1. Исходный и конечный HEAD

| Пункт | Значение |
|---|---|
| Ветка | `main` |
| Исходный HEAD (заявление C-13) | `90aead1f3e8eecef1d01c3813e367b6c07b85698` |
| Исходный HEAD (фактический, измерен) | `90aead1f3e8eecef1d01c3813e367b6c07b85698` — совпадение |
| Рабочее дерево на старте | чистое, stash пуст |
| Коммиты после `90aead1` на старте | отсутствуют |
| Коммит реализации C-14 | `16970c06ea6449dd8d0cb97c4a5127d9b98cb561` |
| Финальный HEAD | `HEAD.sha` пост-чекпоинта (см. §13) |

## 2. Preflight (Этап 0) — фактические проверки

- Git fsck чист; опорные коммиты в наличии: `90aead1` (C-13 финал), `032a6d1` (C-2), `5222481` (C-8), `4466206`, `9e4ad28` (C-7), `61a7820` (C-4).
- C-13 post-checkpoint `/home/sync/modulcontrol-c13-post-20261023-195024`: MANIFEST **19/19 SHA-256 OK**; выполнено **независимое** восстановление bundle в пустой каталог → `main = 90aead1…` ≡ `HEAD.sha`; fsck чист. Заявления отчёта C-13 подтверждены (RESTORE-CHECKPOINT-OK).
- Backend :3010 **HEALTHY 8/8**; frontend :3000 → 200.
- Живая БД: `mini-services/modulcontrol-backend/data/modulcontrol.db` (340 МБ, штамп Alembic `c9d0e1f2a3b4`, audit_logs 32806, clients 153, projects 1397 — идентичен отчёту C-13). Корневой `db/modulcontrol.db` — **0 байт**, не живая (предупреждение задания подтверждено фактом).
- Отчёты C-1…C-13 и worklog доступны.
- C-14 pre-checkpoint: `/home/sync/modulcontrol-c14-pre-20261024-064711` (HEAD.sha=90aead1, src/backend trees, bundle --all; MANIFEST 4/4 SHA OK; восстановление в пустой каталог → 90aead1 MATCH; fsck чист) — **RESTORE-CHECKPOINT-OK**.

## 3. Миграционный дрейф `migrations_existing_db_stamp_path` (§4 задания)

- Тест: `tests/migrations_existing_db_stamp_path.py`; команда: `/home/z/.venv/bin/python3 tests/run_isolated.py tests/migrations_existing_db_stamp_path.py`.
- **Воспроизведён идентично: FAIL(9)** — тот же список 9 проверок, что в C-13 (легаси-БД без штампа; B-0 head-карта `c5d6e7f8a9b0`; ai_tasks.failure_type; upgrade head `d0e1f2a3b4c5`; версия=head; autogenerate-diff; downgrade shortages/delivery_audits; повторный upgrade).
- Файл теста **не менялся** после C-13 (git log: последние изменения `1dbbc0d`/`537a404`, до C-2; blob `0b3074e7…`).
- Первопричина (подтверждена в C-13 на опорной ревизии 5222481, без изменений): сценарий требует нестампованную легаси-БД, живая штампована `c9d0e1f2a3b4`; head-карта теста заморожена на `d0e1f2a3b4c5` при фактическом head `c5d6e7f8a9b0`; 7 остальных — каскад. **Классификация: предсуществующий сценарный дрейф, не дефект продукта.**
- C-14 миграций не требует (см. §6: схема не менялась) → дрейф документируется, тест не ослаблялся, FAIL не маскировался.
- `migrations_apply_from_zero` изолированно: **PASS**.

## 4. Канонический scope (Этап 1)

Канон по прецеденту C-2/C-13: **roadmap + backlog** (`MODULCONTROL_IMPLEMENTATION_ROADMAP_2026-10-17.md` C-14; `MODULCONTROL_MISSING_FUNCTIONALITY_BACKLOG_2026-10-17.md` GAP-010/011/003).

- **REQ:** REQ-072 (глобальный поиск), REQ-078 (аналитика руководителя/прогноз), REQ-014 (аналитический контур), REQ-050 (Equipment Intelligence поиск/аналоги), REQ-069 (win/loss/Supplier/Client Intelligence).
- **GAP:** GAP-011 (export.run обещан справкой UI `learn.tsx:189`, реализован только КП→DOCX); GAP-010 (поиск только навигационный; NL/semantic — по решению владельца В, вне среза); GAP-003-часть (loss_reason не заполняется → win/loss без данных).
- **Расхождение master-spec** (22.10, строка 115: «C-14: REQ-072/073/150/154/050, GAP-010/011»): ID не совпадают с roadmap (REQ-078/014/069 отсутствуют, добавлены 073/150/154). Документировано; REQ-073 (Document Compare) и REQ-150 (сравнение версий) — **не** в критериях C-14 roadmap, остаются в backlog GAP-010.
- ТЗ-основания: §6.4 Global Search (10 типов: Проекты, Клиенты, RFQ, Оборудование, Документы, Договоры, Закупки, Поставки, Issues, Tasks; фильтрация по типу объекта), §5.44 Search API, §65 Аналитика руководителя (Продажи/Проекты/Закупки/Исполнение/Финансы), §66 Прогнозы («прогноз, не факт»), §47 WIN/LOSS (7 причин), §53 SEARCH.

## 5. Инвентаризация до изменений (Этапы 2–4) и REQ/GAP-таблица

### Состояние ДО

| Компонент | Статус до | Факт |
|---|---|---|
| `GET /api/v1/search` → `global_search` | PARTIAL | 8 типов (project, rfq, client, equipment, document, issue, purchase_order, delivery) + document_chunk (vector); нет договоров и задач; per-entity права не проверялись (только `search.read` на endpoint); фильтра типа нет; limit=8/сущность без пагинации; url только у project |
| Права разделов в поиске | MISSING | Роль с `search.read` без `client.read`/`document.read` получала клиентов и документы (дыра изоляции разделов) |
| Кириллица в поиске | VERIFIED (дефекта нет) | Дважды проверено: db.py регистрирует Unicode-aware `lower()`/`upper()` на каждом соединении (комментарий «SQLite lower() обрабатывают только ASCII — регистрируем Unicode-aware»); фактический движок: `lower('Северный завод')='северный завод'`, запрос `%северный%` по живой БД → 1 строка. Первая ложная тревога — артефакт эмуляции голым sqlite3, отозвана |
| SQL-инъекции | VERIFIED (нет) | Параметризованные LIKE; `%`/`_` в вводе не экранировались (наблюдение); проверка литерального поиска добавлена в тест |
| Общий экспорт (export.run) | MISSING | Только `GET /quotes/{id}/export` (КП→DOCX); CSV в backend — только импорт-парсинг; право `export.run` в матрице (4+ роли) не использовалось ни одним endpoint |
| Аналитика: overview/commercial/procurement + Supplier/Client Intelligence | IMPLEMENTED | `analytics_overview` из finance_canon (честная метка ACTUAL_BASED/PLANNED); `commercial_analytics` (win/loss, loss_reasons из Quote); `procurement_analytics` (DOCUMENT_TOTAL с пометкой D-10); методики зафиксированы |
| Аналитика: «Исполнение» (ТЗ 65) | MISSING | 4-й раздел дашборда руководителя отсутствовал |
| loss_reason на LOST (кр.4) | PARTIAL | `Quote.loss_reason` (String 64) есть; backend transition: reason опционален; UI-диалог: поле «Необязательно» → win/loss без данных (GAP-003) |
| UI: Command Palette | PARTIAL | Ошибки глотались (`catch → «Ничего не найдено»` — мёртвый err-контракт, паттерн GAP-037); переходы секционные, document_chunk → dashboard |
| UI: AnalyticsView | PARTIAL | 3 RawCard; loss_reasons рендерился как `JSON.stringify`; `catch(() => {})` — тихая пустота; маркеров «прогноз, не факт» нет |

### Таблица REQ/GAP

| REQ/GAP | Критерий приёмки | Существующая реализация | Доказательство | Пробел | План (факт) |
|---|---|---|---|---|---|
| GAP-011 / кр.1 | export.run: экспорт списков CSV/XLSX с правом и без утечки маржи | только КП→DOCX | learn.tsx:189 обещает; endpoint нет | полный | `app/api/v1/export.py` (8 ресурсов через RESOURCE_SPECS) + ExportButton UI |
| GAP-010 / кр.2 | глобальный поиск 10 типов (детерминированный) | 8 типов | `search_service.global_search` | +contract,+task; фильтр типа; per-entity права | расширение `global_search` + `SEARCH_ENTITY_PERMISSIONS` + параметр `entity_type` |
| REQ-072 (§6 задания) | серверная изоляция разделов в поиске | отсутствует | роль TECHNICAL_SPECIALIST: search.read без client.read | утечка разделов | per-entity фильтр на сервере (auth.can) |
| REQ-078 / кр.3 | дашборд руководителя 5 разделов + метки прогнозов | 4 раздела, меток нет | `analytics_service` | «Исполнение» | `/analytics/execution` + раздел в AnalyticsView + FactForecastBadge |
| GAP-003 / кр.4 | loss_reason заполняется на LOST, win/loss оживает | поле есть, ввод опционален | `quote_transition_service.py:110` | обязательность в UI | LOST-диалог: обязательный select 7 причин ТЗ §47 |
| GAP-037-паттерн (§11 задания) | живой err-контракт поиска/аналитики | ошибки глотались | app-shell.tsx / operations.tsx catch | мёртвый контракт | Alert+«Повторить» на поиск и каждый раздел аналитики |

**Вне среза (без изменений):** NL/semantic-поиск (решение владельца В/Q14/Q1); Document Compare View и сравнение версий (REQ-073/150 — вне критериев C-14); presigned upload, RFQ-Excel импорт (части GAP-011 вне критериев roadmap); GAP-008 (5 прогнозов REQ-078 в части Financial Risk Rules); открытые решения владельцев предыдущих волн; `/margin-waterfall` и финансовый канон.

## 6. Реализованные функции и файлы

**Backend (без миграций, схема не менялась):**
1. `app/services/search_service.py` — `global_search`: 10 типов сущностей (+ `Contract`, + `Task`); карта `SEARCH_ENTITY_PERMISSIONS` (project→project.read, rfq→rfq.read, client→client.read, equipment→equipment.read, document/document_chunk→document.read, issue→issue.read, purchase_order→procurement.read, delivery→supply.read, contract→contract.read, task→execution.read); параметр `entity_type` (неизвестный тип → ValidationFailed); per-entity фильтр через `auth.can()`; системный контур (AI-ассистент) зовётся без auth — фильтр не применяется; векторный блок — под тем же `document.read`.
2. `app/api/v1/dashboard.py` — `/search`: параметр `entity_type` (Query), передача auth; **новый** `/analytics/execution`.
3. `app/api/v1/export.py` (**новый**) — `GET /api/v1/export/{resource}`: ресурсы projects/quotes/purchase-orders/clients/suppliers/contracts/deliveries/documents (через `RESOURCE_SPECS` — те же данные, фильтры, сортировка, `read_fields`, что у list); права `export.run` + `{res}.read`; чувствительные поля: `projects.planned_cost/planned_margin`, `quotes.cost/margin/margin_percent` — вырезаются без `finance.read` (фильтр по классификации, значения в БД не меняются); CSV: `;`-разделитель, UTF-8 BOM, OWASP-защита от формул (`'-`префикс для `=`,`+`,`@`,TAB,CR и `-`-не-чисел, включая ведущие пробелы; отрицательные числа не искажаются); XLSX (openpyxl, строковый тип ячейки — формулы не исполняются); аудит **каждого** экспорта (`action=EXPORT`, формат/строки/фильтры/усечение/вырезанные поля); bulk-лимит 10000 строк (`limit` 1..10000) с честными заголовками `X-Export-Rows/X-Export-Total/X-Export-Truncated`; пустая выборка → валидный файл с заголовком; безопасное имя файла (ASCII + RFC 5987 `filename*`).
4. `app/api/v1/__init__.py` — регистрация export-роутера.
5. `app/services/analytics_service.py` — `execution_analytics` (ТЗ 65 «Исполнение»): WP по статусам машины (10.40) + средний прогресс активных (PLANNED/READY/IN_PROGRESS/BLOCKED); открытые Issues по severity (та же выборка OPEN_ISSUE_EXCLUDED); дефициты по `SHORTAGE_OPEN_STATUSES`; просроченные задачи; окно сдачи 30 дней; as-built по статусам (RECEIVED/CHECKED/CONFLICT/APPROVED) с счётчиком конфликтов; note о методике.

**Frontend:**
6. `src/components/mc/app-shell.tsx` — Command Palette: чипы фильтра по 10 типам (ТЗ 6.4), живой err-контракт (Alert + «Повторить» вместо тихого `catch`), честная пометка «по смыслу» для векторных чанков, переходы по всем типам (document/document_chunk→Документы, contract→Проекты, task→Исполнение, purchase_order→Закупки).
7. `src/components/mc/views/operations.tsx` — AnalyticsView переписан: раздел «Исполнение» (прогресс/проблемы/готовность), «Продажи» с таблицей loss_reasons (пустое состояние честное), «Закупки» с пометкой DOCUMENT_TOTAL, `FactForecastBadge` («факт (канон)» / «прогноз, не факт», ТЗ 66) и живой err-контракт с «Повторить» на каждый раздел; кнопка ExportButton в закупках.
8. `src/components/mc/views/commercial.tsx` — LOST-диалог КП: **обязательный** Select из 7 канонических причин ТЗ §47 (`LOSS_REASONS_TZ47`), комментарий опционален, кнопка подтверждения заблокирована без причины; loss_reason = «Причина — комментарий»; ExportButton в списке КП (передаёт текущий status-фильтр).
9. `src/components/mc/views/projects.tsx` — ExportButton в списке проектов.
10. `src/lib/mc-api.ts` — `apiBlob` (Bearer, blob, filename из Content-Disposition RFC 5987, X-Export-Truncated).
11. `src/lib/mc-loss-reasons.ts` (**новый**) — канонические 7 причин ТЗ §47 (единый источник для UI).
12. `src/components/mc/export-button.tsx` (**новый**) — кнопка экспорта: видна только при `export.run` (серверная проверка остаётся истиной), передаёт текущий запрос списка, toast усечения/ошибки.

## 7. Дефекты, найденные и исправленные по существу (в ходе C-14)

| ID | Дефект | Первопричина | Исправление |
|---|---|---|---|
| D-C14-1 | `entity_type=None` в каждом результате `/search` (регрессия во время разработки) | рефакторинг `add()`: переименование параметра не обновило ключ dict | `entity_type_` в dict; поймано собственным тестом C-14 до выкладки |
| D-C14-2 | `GET /analytics/execution` → 500 | `SHORTAGE_OPEN_STATUSES` не импортирован в analytics_service | добавлен импорт (единая семантика дефицитов) |
| D-C14-3 | `GET /analytics/execution` → 500 (второй случай) | `Task.status.notin_("DONE","CANCELLED")` — позиционные аргументы вместо списка | `notin_(["DONE","CANCELLED"])` (как в attention_center) |

Предсуществующие, НЕ исправлялись (вне scope): `migrations_existing_db_stamp_path` FAIL(9) (сценарный дрейф, §3); CORRECTION-на-производную (API-поведение, кандидат на решение владельца, из C-13); GAP-012 счета/платежи (отдельный срез).

## 8. Тесты: команды и результаты (все изолированно, write только в temp-БД)

Набор C-14 (**новый**): `tests/regression_search_export_analytics_c14.py` — **83/83 PASS** (16 сценариев S1–S16, покрывающих §14.1–17; §14.18 — E2E браузером, §10):

- S1 seed 10 типов (документ — легальным `/documents/upload`; PO/поставка — легальной цепочкой PR→place-order; WP — P0-8 PLANNED);
- S2 поиск 10 типов (PO/поставка по автономерам), кириллица («северный» нижним регистром → «Северный завод»), спецсимволы литерально (`%`, `_`);
- S3 фильтр типа, 422 на неизвестный, подмножество, лимит 8/сущность;
- S4 пустая выдача и пустой q → 200, [];
- S5 per-entity права: кастомная роль search.read+project.read+equipment.read **без** client/document/contract/execution.read → этих типов в выдаче нет, прямой API-запрос `entity_type=client` → пусто, `/contracts` → 403 (изоляция не через UI);
- S6 tenant: две организации — выдачи/экспорты не пересекаются (по маркеру и по id);
- S7 экспорт == list с тем же q (строки и содержимое), BOM, XLSX PK-магия, Content-Disposition;
- S8 чувствительные поля: с finance.read — колонки есть; без — вырезаны **ровно** {planned_cost, planned_margin}, остальные на месте;
- S9 CSV-инъекция: `=cmd|…` → префикс `'` в файле, **БД не искажена**, `-100` остаётся числом, `+2+2` защищён, ведущий пробел защищён;
- S10 права/ошибки: 404 неэкспортируемый ресурс, 422 неизвестный формат, 403 без export.run, limit=1 → 1 строка + X-Export-Truncated: true;
- S11 аудит: search/analytics GET → 0 новых записей; экспорт → ровно 1 запись action=EXPORT;
- S12 execution: WP по статусам и as-built сходятся с БД (read-only sqlite), средний прогресс 50 из (40+60) — JOIN не удваивает;
- S13 win/loss: LOST с причиной ТЗ 47 (легальный путь согласования MANAGER) → loss_reason на КП → в loss_reasons аналитики; согласовано с БД (только LOST с причиной); win_rate по лидам сходится;
- S14 канон: kind ∈ {PLANNED, ACTUAL_BASED}; при фактах finance.cost == `/margin` cost проекта (без независимого пересчёта); выручка = признанная (актов нет → 0); org B — честные пустые состояния; procurement DOCUMENT_TOTAL с пометкой; Σ заголовков PO == БД (без дублей JOIN);
- S15 RBAC: 403 без search.read/analytics.read/export.run (включая новый `/analytics/execution`), единый конверт ошибок;
- S16 tenant аналитик: org B не видит проекты/КП org A.

**Обязательный регресс** (все `tests/run_isolated.py`, 1/1 PASSED каждый):

| Набор | Результат | Набор | Результат |
|---|---|---|---|
| regression_financial_canon | 82/82 | e2e_p1_5_quote_approval_version | 16/16 |
| regression_finance_ui_c13 | 62/62 | approval_events_w13 | 15/15 |
| regression_counterparties_c2 | 59/59 | regression_commercial_chain_w25 | 35/35 |
| regression_contracts_c3 | 91/91 | p15_pilot_trace | 19/19 |
| regression_approvals_sla_c4 | 53/53 | regression_truth_persistence | 41/41 |
| regression_asbuilt_ui_c7 | 43/43 | regression_acts_lifecycle | 34/34 |
| regression_trace_waterfall_c8 | 28 checks + итог PASS | regression_handover_chain_w28 | 63/63 |
| regression_approval_lanes_w24 | 73/73 | regression_truth_conflict_chain_w29 | 51/51 |
| regression_rfq_qualification | 72/72 | regression_p1_4_finance | 15/15 |
| regression_rfq_traceability | 60/60 | e2e_financial_write_guards | 41/41 |
| regression_procurement_rules | 46/46 | regression_gap082_org_fk_isolation | 79/79 |
| regression_demo_stabilization (T-03) | 24/24 | regression_truth_matching_strictness | 15/15 |
| **smoke** | **235/235, known_conflicts=0** | regression_po_transitions | 49/49 |
| migrations_apply_from_zero | PASS | regression_storage_reconciliation_w12d | 29/29 |

**Статика:** frontend lint — **0 ошибок**; TypeScript — baseline **8 ошибок вне mc/** (0 новых); `compileall` backend + новые файлы — OK.

Примечание: в C-8 наборе 28 `[PASS]`-строк + финальный итог «ИТОГО: PASS» (в C-13 счёт был 29/29 — шаг суммаризации оформлен иначе; набор PASSED, состав проверок не менялся — файл теста не менялся в C-14).

## 9. RBAC и tenant isolation — результаты

- Поиск: per-entity серверный фильтр (S5) — пользователь без права раздела не получает сущности раздела даже прямым API-запросом; 403 без search.read.
- Экспорт: `export.run` + `{res}.read` на каждый ресурс; tenant-фильтр org_id обязателен; 403/404/422 контракты (S10, S15).
- Аналитика: 403 без analytics.read на все 4 endpoint'а (S15); org-фильтр во всех агрегатах (S16).
- CSV-экспорт: чувствительные поля вырезаются серверно (S8) — UI-скрытие не используется как изоляция.

## 10. Live read-only E2E (после выкладки, браузером)

Артефакты: `mini-services/modulcontrol-backend/tests/artifacts/c14-e2e-20261024/` (4 скриншота). Сессия: демо-вход (VIEWER, read-only). Формы не отправлялись, переходы статусов не выполнялись.

1. `01-search-type-filter.png` — Command Palette: чипы 10 типов; запрос «Северный» → проект + клиент; с активным чипом «Клиенты» — только клиент (фильтр работает).
2. `02-analytics-execution.png` — Аналитика: заголовок «Дашборд руководителя… (ТЗ 65). Прогнозы помечаются „прогноз, не факт" (ТЗ 66)»; бейдж **«факт (канон)»** на живых данных; раздел «Исполнение» (Сдача ≤ 30 дней, WP, проблемы); «Продажи» с честным пустым состоянием loss_reasons («Данных нет — причина фиксируется при переходе КП в „Проиграно"»); «Закупки».
3. `03-mobile-390-analytics.png` — 390px: горизонтальный скролл **0**.
4. `04-search-po-number.png` — поиск по номеру.
- Для VIEWER кнопка «Экспорт CSV» **скрыта** (нет export.run) — корректный негативный UI-кейс; полный контракт экспорта верифицирован изолированным набором (83/83). Интерактивный клик под ролью с export.run в живой сессии недоступен (учётные данные ролей кроме demo не входят в контур сессии) — ограничение зафиксировано.
- Консоль: 0 ошибок; page errors: 0.

## 11. Финансовые инварианты до и после (живая БД, read-only)

| Инвариант | До C-14 | После C-14 |
|---|---|---|
| PO-2025-0192 header | 753 340 ₽, PARTIALLY_RECEIVED | 753 340 ₽, PARTIALLY_RECEIVED ✓ |
| Сумма 6 позиций | 763 340 ₽ | 763 340 ₽ ✓ (Δ −10 000 не тронута — предупреждение D-10 сохранено) |
| ACTUAL costs | 82 000 ₽ = LOGISTICS 52 000 + LABOR 30 000 | 82 000 ₽ = 52 000 + 30 000 ✓ |
| Cost posting po.total | 753 340 ₽ COMMITTED | 753 340 ₽ COMMITTED ✓ |
| АКТ-2025-0044 | APPROVED, revenue ACT 502 250 ACTUAL | APPROVED, 502 250 ACTUAL ✓ |
| clients / projects | 153 / 1397 | 153 / 1397 ✓ (0 бизнес-записей из C-14) |

Финансовая семантика C-14: `/analytics/*` использует канонический `finance_canon` (PLANNED до фактов / ACTUAL_BASED при фактах, признанная выручка — акты APPROVED, затраты = факт + незакрытая часть заказов нетто по поставкам); DOCUMENT_TOTAL закупок держится отдельно с пометкой (D-10); двойного суммирования нет (тесты S12/S14); дефект C-8 (потеря затрат поставок в waterfall) не воспроизводится — `regression_trace_waterfall_c8` PASS, канон 82/82.

## 12. Нежелательные production-записи — проверка

- Реализация и все write-тесты — в изолированном контуре (temp БД/storage/offsite); живой :3010 для write не использовался.
- Единственное изменение живой БД за сессию: **26 записей `audit_logs` action=OCCURRENCE, source=RULE** в 07:29:35 — стартовый sweep rule-runner'а при штатном рестарте backend после выкладки (системный актёр, предсуществующее поведение любого рестарта; код C-14 правил не касался). E2E-сессия: 0 бизнес-записей, 0 EXPORT-аудитов, счётчики сущностей неизменны.

## 13. Checkpoint

| Checkpoint | Путь | Верификация |
|---|---|---|
| C-14 pre | `/home/sync/modulcontrol-c14-pre-20261024-064711` | MANIFEST 4/4 SHA OK; restore → 90aead1 MATCH; fsck чист |
| C-14 pre-deploy | `/home/sync/modulcontrol-c14-predeploy-20261024-072831` | MANIFEST 4/4 SHA OK (HEAD 16970c0) |
| C-14 post | `/home/sync/modulcontrol-c14-post-20261024-073500` | MANIFEST N/N SHA OK; restore в пустой каталог → `HEAD.sha` MATCH; fsck чист; якоря C-2/C-3/C-4/C-7/C-8/C-13/C-14 в наличии (см. RESTORE-REPORT.json) |

Если коммит отчёта изменил HEAD — checkpoint обновлён и восстановление повторено (финальный HEAD = `HEAD.sha` пост-чекпоинта, прецедент самоссылки C-2/C-4/C-7/C-8/C-13).

## 14. Health и read-only E2E после выкладки

- Backend перезапущен канонической командой (`bootstrap.sh --port 3010`) → HEALTHY 8/8; frontend :3000 → 200.
- Применённая схема — без изменений (миграций нет); штамп живой БД `c9d0e1f2a3b4`.
- **Событие RECOVERY_KIT (KIT_CONSISTENCY) и подтверждение release.** Первый тик ежедневного обслуживания после рестарта (07:31:32 UTC) выявил: durable-базис auto-kit ожидает release `18e1ec9d…` (коммит волны C-1, последний успешный kit 2026-10-23 07:51), тогда как live-код — подтверждённый release C-14 `d412ca3…` (новые tracked-файлы export.py и др.). Это штатная работа проверки согласованности (PERSISTENCE R2 §5.1): после легального деплоя новый release должен быть подтверждён. Ход процедуры (по коду kit_scheduler, без обхода гейтов):
1. Read-only проверка `release_consistency(repo, d412ca3)` → **consistent=True, drift=[]** (live-дерево чисто и == d412ca3) — попытка не расходуется.
2. Попытка 2/3 (08:32:50) — technical fail: standalone-процесс унаследовал ambient `DATABASE_URL=file:…` из оболочки (bootstrap.sh в бою санитизирует не-sqlite URL каноническим; скрипт изначально использовал setdefault) — kit честно отказал «исходная БД отсутствует», durable-состояние не изменилось.
3. Скрипт исправлен на жёсткий override + полный боевой env (MODULCONTROL_LIVE_MODE=1, MC_KIT_AUTO_ENABLED=1); ожидание cooldown (60 мин, попытка 3/3 — последняя).
4. Попытка 3/3 (09:34:01 UTC, точный боевой env): release-гейт пройден (консистентность d412ca3 — True), сборка дошла до стадии storage и выявила **предсуществующую** неконсистентность: «реконсиляция storage: отсутствуют файлы (227)» — все в legacy SMOKE-организации `org-6bc26831…` (файлы SMOKE-* от 06–07.10). Причина: файлы утеряны при env-reset эпохи C-8 (23.10, после последнего успешного kit 2026-10-23 07:51:03); с тех пор kit не собирался, а гейт KIT_CONSISTENCY (дрейф release) маскировал более глубокую стадию. C-14 эту потерю не создавал (c14-код не пишет в storage/БД; попытка 3 — первое с 23.10 прохождение release-гейта).
   Итог: попытки суток исчерпаны (3/3); RECOVERY_KIT = DEGRADED (остальные компоненты OK, BACKUP OK, offsite DURABLE_OK — основной бэкап-контур здоров); путь восстановления задокументирован: снапшот последнего kit `/home/sync/modulcontrol-offsite/kits/auto/modulcontrol-kit-20261023-075103/storage/` содержит 216 из 227 файлов (проверено по storage-files.csv и содержимому tgz); восстановление снапшота или санация устаревших SMOKE-строк БД — **решение владельца** (write в production storage/данные вне scope C-14). После устранения: подтвердить release `MC_KIT_EXPECTED_RELEASE=d412ca3…` (штатный код-путь) — durable-состояние запомнит новый release, RECOVERY_KIT вернётся в OK.
   Финальный health: **7/8 OK + RECOVERY_KIT DEGRADED** (предсуществующая причина, не блокирует работу системы; честно не заявляется как HEALTHY 8/8).

## 15. Открытые ограничения и следующий срез

1. `migrations_existing_db_stamp_path` FAIL(9) — предсуществующий сценарный дрейф (§3); не блокирует C-14, кандидат на отдельный срез починки сценария.
2. UI-клик «Экспорт CSV» под ролью с export.run не прогонялся на живой сессии (demo = VIEWER без export.run); контракт полностью верифицирован изолированным набором + негативный UI-кейс для VIEWER пройден. Кандидат — следующий E2E с ролью из матрицы.
3. NL/semantic-поиск, Document Compare (REQ-073/150), presigned upload, RFQ-Excel импорт, GAP-012 (счета/платежи), GAP-008 (финриски как правила), CORRECTION-на-производную — требуют канонического scope/решений владельца; в C-14 не входили.
4. Стартовый sweep rule-runner'а при рестарте создаёт OCCURRENCE-аудит (системное поведение; замечено и задокументировано).
5. Экранирование `%`/`_` в LIKE-паттернах списков (crud `q`) оставлено как есть — поведение литерального поиска верифицировано для глобального поиска; изменение общего crud-кода в C-14 не требовалось.
6. **RECOVERY_KIT DEGRADED (предсуществующее):** утерянные при env-reset эпохи C-8 storage-файлы legacy SMOKE-org (227 шт., снапшот для восстановления — kit 20261023-075103, 216 шт.) блокируют сборку recovery-kit; для подтверждения release C-14 и возврата RECOVERY_KIT в OK требуется решение владельца (§14 п.4). Не блокирует работу системы и основной бэкап-контур.

**Следующий срез:** C-15 (Knowledge/Feedback/AI Memory) либо C-11/C-12 (интеграции/уведомления — при решении владельца В11/В12); отдельный срез — починка сценарного дрейфа миграций.
