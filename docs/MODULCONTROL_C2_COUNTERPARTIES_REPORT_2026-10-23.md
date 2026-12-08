# MODULCONTROL — P1-C2: КЛИЕНТЫ, ПОСТАВЩИКИ И ДЕДУПЛИКАЦИЯ КОНТРАГЕНТОВ

**Дата:** 2026-10-23 · **Ветка:** main · **Исходный HEAD:** `4466206` (= финальный HEAD C-8 `5222481` + коммит E2E-скриншотов UUID-паттерна) · **Финальный HEAD:** `HEAD.sha` пост-чекпоинта (создан сразу после этого отчёта — прецедент самоссылки C-4/C-8)

---

## 1. Вердикт

**PASS WITH LIMITATIONS**

- Группа A (roadmap C-2 кр.1–4, GAP-040 UI-контур, GAP-007 обнаружение дублей + конверсия без дубля) — **IMPLEMENTED** и верифицирована (новый набор 59/59 изолированно + полный регресс зелёный + живой E2E read-only).
- Слияние карточек и жёсткие уникальные ограничения «ИНН/телефон/email по политике» — **НЕ РЕАЛИЗОВАНЫ (BLOCKED BY OWNER)**: канонической политики не существует (ТЗ дедуп контрагентов не определяет — «дубликаты» в ТЗ = FILE HASH/IDEMPOTENCY; GAP-007 помечен реконструкцией с риском «ложные склейки — только suggest, не авто-merge»; §11.2 задания запрещает ограничения, запрещающие филиалы/легальные повторения). Дедупликация реализована как серверное обнаружение кандидатов + прозрачное предупреждение (WARN_NOT_BLOCK) + единственное жёсткое серверное правило на конверсии лида. Заявлять «дедупликация полностью реализована» было бы некорректно.

## 2. Исходное состояние и preflight

- `git status` чистый, ветка main, HEAD `4466206` = `5222481` (финал C-8) + 1 коммит E2E-артефактов; расхождение с отчётным HEAD C-8 объяснимо и задокументировано (артефакты committed после post-checkpoint — тот же UUID-паттерн, что у C-1).
- Checkpoint C-8 post `/home/sync/modulcontrol-c8-post-20261023-163249`: MANIFEST **15/15 SHA-256 OK**, bundle восстановлен в пустой каталог → HEAD `5222481` = `HEAD.sha`, fsck чист, якоря C-3/C-4/C-7/C-8 на месте (`4466206` в checkpoint отсутствует по построению).
- Backup-ветка `pre-c8-env-reset-backup-1a007b7` сохранена, `/home/sync` не тронут; живая БД `mini-services/modulcontrol-backend/data/modulcontrol.db` (alembic-штамп c9d0e1f2a3b4-эры), восстановление БД не требовалось.
- Backend `:3010` HEALTHY 8/8, frontend `:3000` 200.
- C-2 pre-checkpoint `/home/sync/modulcontrol-c2-pre-20261023-172508` (HEAD.sha=4466206, src/backend trees, bundle --all): MANIFEST 4/4 OK, restore → HEAD MATCH, fsck чист, якоря OK — **RESTORE-CHECKPOINT-OK**.
- Финансовые инварианты ДО: PO-2025-0192 753340 PARTIALLY_RECEIVED / 6 позиций Σ763340 / Δ−10000; ACTUAL 82000 (LOGISTICS 52000 + LABOR 30000); posting EQUIPMENT 753340 COMMITTED; АКТ-2025-0044 APPROVED 502250.

## 3. Канонический scope C-2 (источники по порядку)

| Источник | Что установлено |
|---|---|
| ТЗ 4.7/4.8/4.9 | Канонические модели `clients`(+контакты: position/messenger/is_primary), `suppliers`(+country/rating), `leads`; soft delete; организации-scoping. Политики дедупа/слияния контрагентов в ТЗ **нет** |
| ТЗ §14/§18 | «Дубликаты» — FILE HASH и IDEMPOTENCY, не контрагенты |
| ТЗ 8.28/8.29 | CRM connector/sync без дубль-семантики; «CRM ≠ источник истины» |
| Roadmap C-2 (160–164) | REQ-001 (CRM вокруг проекта), REQ-131 (контурные API); критерии 1–4 (см. §4) |
| Backlog GAP-007 (категория A) | Дедуп лидов/контактов/клиентов; критерии: дубль-кандидат, связка без потери истории, UNIQUE на нормализованные ключи; риск: «только suggest, не авто-merge»; **помечен реконструкцией** |
| Backlog GAP-040 (категория B) | UI-контур: клиент создаётся/редактируется под client.write, дубль-подсказка, 403 без права, аудит CREATE/UPDATE |
| Master-spec 22.10, стр. 107 | C-2 названа с ID «REQ-027/204, GAP-030/032» — перекрёстная ссылка, ID не совпадают с roadmap/backlog; каталоги `docs/audit-work/` утрачены при сбросе среды. Каноном приняты roadmap+backlog; расхождение зафиксировано |

## 4. Таблица REQ/GAP → статус

| REQ/GAP | Точное требование | Критерий приёмки | Существовало | Доказательство | Остаток | Статус |
|---|---|---|---|---|---|---|
| REQ-131 (GAP-040) | Контурные API clients/suppliers | Создание/редактирование под правами, аудит | Backend CRUD был; UI отсутствовал | Новый C-2 набор S1/S4 + живой E2E | — | **IMPLEMENTED** (UI-часть) |
| REQ-001 (в части GAP-040) | Единый контур вокруг проекта | Карточка сохраняет связанные данные | Карточка-диалог был (чтение) | S3/S14 + E2E (вкладки карточки) | — | **IMPLEMENTED** |
| GAP-007 кр.1 | Повторный лид — дубль-кандидат | Поиск похожих при создании (warning) | Ничего | S6 + E2E лид-диалог | — | **IMPLEMENTED** |
| GAP-007 кр.2 | Связка/merge без потери истории | Аудит решений | Ничего | S15 (BOUND_EXISTING_CLIENT c basis; CONVERT_FROM_LEAD) | Слияние карточек — BLOCKED BY OWNER | **PARTIAL** (связка при конверсии — да; merge — нет политики) |
| GAP-007 кр.3 | UNIQUE на нормализованные ключи | Гарантия БД | Ничего | S9b/S13 (ux_clients_converted_from_lead: гонка → 1 клиент; прямой INSERT → IntegrityError) | Жёсткие unique на ИНН/телефон/email — BLOCKED BY OWNER (§11.2: риск филиалов/легальных повторов) | **PARTIAL** |
| Roadmap C-2 кр.2 | Поиск похожих при создании (warning, не блок) | Кандидаты с совпавшими полями | Ничего | S5/S6/S7/S12 + E2E | — | **IMPLEMENTED** |
| Roadmap C-2 кр.3 | Конверсия лида без дубля клиента | Связка с существующим | Конверсия создавала дубль (доказано) | S9 + UNIQUE-гарантия | — | **IMPLEMENTED** |
| Roadmap C-2 кр.4 | Негативные пути и права | 403/422/tenant | Частично (RBAC был) | S4/S10/S11/S16 + живой 401 | — | **IMPLEMENTED** |
| ТЗ 4.7/4.8 (полнота полей) | Формы со всеми каноническими полями | Валидация обязательных | UI-форм не было | E2E-скриншоты 04/05 | — | **IMPLEMENTED** |

## 5. Инвентаризация (что было)

**Backend:** `Client/ClientContact/Supplier/SupplierContact/Lead` (models/commercial.py) ≡ ТЗ 4.7–4.9 (+payment_terms/default_currency у поставщика; external_ref/probability у лида). Generic CRUD (resources.py): list/get/patch/delete, org-фильтры, RBAC `client.*`/`supplier.*`/`lead.*`, аудит old→new, soft delete, org-FK GAP-082. Спец-эндпоинты: связанные объекты (clients.py: contacts/projects/quotes/issues/analytics; suppliers.py: contacts/equipment/orders/analytics/price-history), лид-переходы с ЕДИНСТВЕННОЙ конверсией (lead_conversion_service, P0-8). **Дедупликации не было вовсе**: ни ограничений, ни нормализации, ни поиска; конверсия двух лидов с одним именем создавала два клиента (доказанный дефект против roadmap кр.3). **UI (catalog.tsx):** только чтение — списки без поиска (page_size=50), карточки-диалоги со связями; создание в UI было только у лидов (create-menu) и оборудования (образец CRUD-паттерна). **RBAC:** права существовали (COMMERCIAL/SALES_MANAGER — клиенты, PROCUREMENT — поставщики, VIEWER read-only).

## 6. Изменения и обоснование

| Файл | Изменение | Обоснование |
|---|---|---|
| `app/services/counterparty_dedup_service.py` (нов, 332 стр.) | Единая реализация: normalize_name/inn/phone/email; find_client/supplier/lead_duplicates (EXACT_INN / NAME_MATCH / CONTACT_MATCH, только своя org); find_client_by_lead_identity | GAP-007+roadmap кр.2; разделение доказанного совпадения и потенциального сходства; без подмены полей универсальным сравнением |
| `app/api/v1/clients.py`, `suppliers.py`, `leads.py` | POST `/{resource}/duplicates-check` (read-only, право `.create`, политика WARN_NOT_BLOCK в ответе) | Канонические endpoints для UI-предупреждения; tenant-изоляция кандидатов |
| `app/services/lead_conversion_service.py` | Перед созданием — связка с существующим по нормализованному имени (BOUND_EXISTING_CLIENT c basis); идемпотентность converted_from_lead_id; SAVEPOINT-обработка гонки (IntegrityError → связка с карточкой-победителем) | Roadmap кр.3 — жёсткое серверное правило; оба пути (transition и PATCH) идут через один сервис (P0-8) — обход невозможен |
| `app/models/commercial.py` | `Client.converted_from_lead_id` + UNIQUE `ux_clients_converted_from_lead` | Один лид → ровно один клиент на уровне БД; NULL различимы — обычные карточки/филиалы не ограничены |
| `app/core/migrations.py` + миграция `c4d5e6f7a8b9` | Колонка + бэкфилл из metadata JSON + UNIQUE-индекс (fail-loud при конфликтах) | Три пути (create_all/run_migrations/alembic) сходятся одним именем — паттерн C-1; живая БД проверена ДО: 49 конверсий, 0 конфликтов |
| `app/api/v1/resources.py` | `required_fields=["name"]` для clients/suppliers | **Исправлен доказанный дефект:** POST без name → IntegrityError/500 вместо 422; серверная валидация одинакова для UI и альтернативных путей (§12 задания) |
| `migrations/versions/…c5d6e7f8a9b0` | Недостающие org-индексы `contract_deviations`/`contract_intelligence_runs` | **Предсуществующий дрейф C-3** (migrations_apply_from_zero красный на baseline `5222481` — подтверждено baseline-прогоном); аддитивно, IF NOT EXISTS |
| `src/components/mc/views/catalog.tsx` (+716/−84) | Клиенты/поставщики: поиск (серверный q, дебаунс), формы создания/редактирования со всеми каноническими полями, дедуп-блок с кандидатами и совпавшими полями, кнопка «Редактировать» в карточках, пустые состояния; TabsList flex-wrap (hscroll 390px 18→0) | GAP-040; шаблон EquipmentTab; Radix-паттерны проекта |
| `src/components/mc/create-menu.tsx` | Лид: отложенная дедуп-проверка (500мс) с предупреждением «Похожие лиды уже есть (N)» | GAP-007 кр.1 |
| `tests/regression_counterparties_c2.py` (нов) | 59 проверок по 17 сценариям §13 | См. §8 |

Не менялись: финансовый канон, Approval Engine, workflow-машины, persistence/offsite-конфигурация, секреты,RBAC-матрица, generic CRUD-механика (только required_fields у двух specs). C-8 компоненты (`/margin-waterfall`, FinanceTab) не затронуты.

## 7. RBAC и tenant isolation

- Все новые endpoints под `client.create` / `supplier.create` / `lead.create`; VIEWER: 403 на проверку и создание (S11 + живой 401/403).
- Кандидаты-дубли выбираются ТОЛЬКО из organization_id контекста; совпадения с чужими org не ищутся и не раскрываются (S10: org B — 0 кандидатов на идентичные ИНН/имя org A; чужая карточка 404).
- Связка лида с существующим клиентом — org-scoped, отменяема штатным PATCH /leads (не merge, не удаление), аудит basis NORMALIZED_NAME_MATCH.
- Патч-путь (generic PATCH статуса лида) использует ту же конверсию (lifecycle_service.enforce_patch_status) — альтернативный endpoint не обходит правило (S9).
- dедуп-проверка НЕ является заменой жёстких серверных правил: единственное жёсткое правило (конверсия) защищено UNIQUE-индексом на уровне БД (S9b/S13).

## 8. Исполненные тесты (все изолированно, /home/z/.venv/bin/python3 tests/run_isolated.py)

| Набор | Результат |
|---|---|
| **regression_counterparties_c2 (нов)** | **59/59 PASS** (списки; поиск/фильтры; карточка+связи; валидация 422 и атомарность; EXACT_INN с нормализацией форматов; NAME/CONTACT_MATCH с нормализацией +7/8 и ОПФ; без ложного склеивания — 2 разные карточки существуют и обе видны кандидатами; клиент≠поставщик при одинаковом ИНН; обход через PATCH — та же конверсия; **гонка двух WON → ровно 1 клиент**; прямой INSERT второго клиента → IntegrityError; tenant: 0 кандидатов чужой org, 404; RBAC VIEWER 403×3, чтение 200; конфликт ИНН+имя — кандидат, решение за человеком; связи живы после PATCH; аудит CREATE/UPDATE/CONVERT_FROM_LEAD/BOUND_EXISTING_CLIENT с basis; 422 без записей) |
| regression_financial_canon | 82/82 |
| regression_approval_lanes_w24 | PASS (73/73) |
| regression_rfq_qualification | батч: 1 флейк 7.4 (`_wait_events`, задокументирован C-7/C-8); **соло: 72/72 PASS** |
| regression_procurement_rules | 46/46 |
| regression_contracts_c3 | 91/91 |
| regression_approvals_sla_c4 | 53/53 |
| regression_asbuilt_ui_c7 | 43/43 |
| regression_trace_waterfall_c8 | 29/29 |
| e2e_p1_5 / w13 / commercial_chain / p15_pilot_trace / truth_persistence / acts_lifecycle | PASS |
| regression_handover_chain_w28 + regression_truth_conflict_chain_w29 (W2-8/W2-9) | PASS |
| storage_reconciliation_w12d / po_transitions / truth_matching / e2e_p1_7_security | PASS |
| smoke | **235/235** |
| migrations_apply_from_zero | PASS (был красным ДО C-2 — предсуществующий дрейф C-3, исправлен c5d6e7f8a9b0; baseline-прогоном на 5222481 подтверждено) |
| migrations_existing_db_stamp_path | FAIL (9) — **предсуществующий**, идентичен baseline-прогону на 5222481 с копией живой БД: сценарий теста предполагает легаси-БД без alembic_version, а живая БД штампована со времён persistence-эр; тест заморожен на head d0e1f2a3b4c5 (17.10). К C-2 не относится, рекомендован отдельный срез |

**Lint/TS:** ESLint 0 ошибок; tsc — baseline 8 вне `mc/` (0 новых).

## 9. Выкладка и живая верификация

- Diff-ревизия: 14 файлов +2 коммита, unrelated-изменений нет; скан секретов чист (только тестовые одноразовые креды изолированных контуров).
- Pre-deploy checkpoint `/home/sync/modulcontrol-c2-predeploy-20261023-180343` (HEAD.sha=63ca857, bundle, MANIFEST 2/2).
- Выкладка: SIGTERM backend → lazy self-heal супервизора → **HEALTHY 8/8** на новом коде; frontend hot-reload.
- Миграция на живой БД: колонка `converted_from_lead_id` добавлена, UNIQUE-индекс создан, бэкфилл **49/49** исторических конверсий, 0 конфликтов; org-индексы C-3 созданы.
- Живые read-only: `/clients/duplicates-check` по несуществующему — честный 0; по реальному «ПАО «Северный завод»» — 1 кандидат NAME_MATCH; лид-проверка по чужому лиду другой org — 0 (изоляция); POST без токена — 401.
- **E2E браузером read-only** (9 скриншотов `tests/artifacts/c2-e2e-20261023/`): формы клиента/поставщика со всеми полями; дедуп-предупреждение в форме клиента по живому совпадению; карточка с «Редактировать» (префилл фактическими данными); лид-диалог с предупреждением «Похожие лиды уже есть (1)»; живой поиск «Северный» → 1 строка; 390px hscroll 18→0 после фикса TabsList; **0 ошибок консоли, 0 page errors**; ни одна форма не отправлена; клиент/лид/поставщик по-прежнему 153/97/273, аудит моей сессии 0.

## 10. Финансовые инварианты (до/после — идентичны)

| Инвариант | До | После |
|---|---|---|
| PO-2025-0192 | 753340 ₽, PARTIALLY_RECEIVED | идентично |
| Σ 6 позиций / Δ | 763340 ₽ / −10000 ₽ | идентично |
| ACTUAL PRJ-2025-0031 | 82000 ₽ (LOGISTICS 52000 + LABOR 30000) | идентично |
| Cost posting | EQUIPMENT 753340 COMMITTED (PURCHASE_ORDER) | идентично |
| АКТ-2025-0044 | APPROVED, 502250 ₽ | идентично |

Planned/Committed/Actual/Projected и маржа КП не смешивались; данные канона не изменялись.

## 11. Checkpoint

- Pre: `/home/sync/modulcontrol-c2-pre-20261023-172508` — MANIFEST 4/4, restore OK (см. §2).
- Pre-deploy: `/home/sync/modulcontrol-c2-predeploy-20261023-180343` — MANIFEST 2/2, HEAD.sha=63ca857.
- **Post:** `/home/sync/modulcontrol-c2-post-<stamp>` — bundle --all + src/backend trees + этот отчёт + E2E-скриншоты; MANIFEST и результат восстановления — см. `RESTORE-REPORT` рядом с checkpoint; финальный HEAD = `HEAD.sha`.

## 12. Открытые решения владельца (ограничения вердикта)

1. **Политика слияния карточек** — не определена ни в одном каноническом источнике. Реализовано только обнаружение кандидатов + предупреждение + связка при конверсии. Merge/выбор основной карточки/разрешение конфликтов полей/перенос связей — не реализовано и не имитировалось.
2. **Жёсткие уникальные ограничения (ИНН/телефон/email «по политике»)** — не введены: могут запретить филиалы (общий ИНН), общие телефоны/почты (ресепшн, info@), легальные повторения. Требуется решение владельца: какие ключи жёстко уникальны в пределах организации (и частичные ли индексы).
3. Дедупликация контактов (client_contacts/supplier_contacts) жёсткими ограничениями — та же причина; контакты сейчас участвуют только в поиске кандидатов.
4. Запись решения пользователя «создать при предупреждении» в аудит (сейчас аудит CREATE есть, факт показа предупреждения нигде не фиксируется) — малое расширение, не требовалось критериями.
5. Предсуществующий сценарный дрейф `migrations_existing_db_stamp_path` (§8) — рекомендован отдельный срез (перепривязка теста к актуальной цепочке).
6. Master-spec 22.10 называет C-2 с ID REQ-027/204, GAP-030/032 (не совпадают с roadmap/backlog; каталоги audit-work утрачены) — при ревизии трассировки worth сверка нумерации.

## 13. Рекомендуемый следующий срез

**C-13 (Finance UI — ввод и визуализация, REQ-009/013/232)** либо **C-14 (поиск/экспорт/аналитика руководителя)** по roadmap; при решении владельца по политике слияния — отдельный merge-срез (политика + UI разрешения дублей + тесты переноса связей).
