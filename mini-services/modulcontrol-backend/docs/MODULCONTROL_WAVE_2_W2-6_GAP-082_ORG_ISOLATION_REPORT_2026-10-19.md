# MODULCONTROL — WAVE 2 — ОТЧЁТ W2-6: GAP-082 МЕЖОРГАНИЗАЦИОННАЯ ЦЕЛОСТНОСТЬ СВЯЗАННЫХ ОБЪЕКТОВ

**Дата:** 2026-10-19 (UTC)
**Срез:** W2-6 (backlog R8 → GAP-082 «FK без org-валидации при create», класс «изоляция целостности»)
**Коммит реализации:** `c082af0` (4 файла, +420/−5)
**Документационный коммит:** см. §Ж
**Верхнее правило среза:** проверить конкретный риск, исправить подтверждённый дефект, доказать поведение изолированными тестами, зафиксировать результат. Полный аудит системы не проводился.

## А. Исходное состояние

| Артефакт | Фактическая проверка |
|---|---|
| Рабочее дерево | `/home/z/wave2-wc/` существует; Git-репозиторий — `/home/z/wave2-wc/mini-services/modulcontrol-backend` (`.git` в корне backend, ветка `main`); HEAD = `21753e9` (W2-5 docs), родитель `d22b5e6` (W2-5 impl); незакоммиченных изменений на старте НЕТ |
| Контрольная точка W2-5 | `/home/sync/modulcontrol-master-recovery-20261016/wave2-checkpoints/wave2-wc-W2-5-complete-20261019-044151.tar.gz` — SHA-256 пересчитан: `28d96fd69307449e6d134e62696eb5e4a39010678b7450bbc7c7e4d9388f84bc` — совпадает с MANIFEST и с отчётом W2-5 |
| Backlog R8 | `docs/MODULCONTROL_MISSING_FUNCTIONALITY_BACKLOG_2026-10-19_R8-w2-5-commercial-chain.md` — на месте, не изменялся |
| Отчёт W2-5 | `docs/MODULCONTROL_WAVE_2_W2-5_D1_COMMERCIAL_CHAIN_REPORT_2026-10-19.md` — на месте, не изменялся |
| Формулировка GAP-082 | Цитата из R8 §3 (дословно): «Generic POST /quotes, /rfqs (и аналогичные write_fields с FK: client_id, rfq_id, lead_id, contract_id, quote_id, project_id) принимает значения FK без проверки принадлежности организации: „висячая" межорганизационная бизнес-ссылка технически возможна. Чтение чужих объектов по id невозможно (404, проверено), синхронизация D-1 org-безопасна (проверено сценой 15 теста W2-5) — утечки данных нет, риск — целостность связей/отчётности» |

Проверены существующие соглашения проекта: org записи берётся ТОЛЬКО из контекста авторизации (`data["organization_id"] = auth.organization_id`, crud.py), tenant_guard (`app/core/tenant_guard.py`) контролирует org самой записи на flush (cross-tenant write blocked), но НЕ проверяет ссылки; FK-движок включён на каждом соединении (`PRAGMA foreign_keys=ON`, P1-8) и отклоняет только НЕСУЩЕСТВУЮЩИЕ ссылки; стандарт ошибок — `ValidationFailed` → 422 `VALIDATION_ERROR` (прецеденты `_validate_delivery_create`, `_validate_act_create`).

## Б. Доказательство дефекта

**Затронутый механизм:** generic CRUD (`app/api/v1/crud.py`, `build_crud_router`) — единая точка создания/изменения бизнес-сущностей (POST/PATCH `/{resource}`). В `create_item` payload фильтруется по `write_fields` без какой-либо проверки FK-значений; в `patch_item` — то же для перевязки ссылок.

**Контракт FK-движка (существующий, не менялся):** `PRAGMA foreign_keys=ON` (P1-8) отклоняет ссылку на НЕсуществующий объект (IntegrityError → откат → не-2xx). Ссылка на СУЩЕСТВУЮЩИЙ объект чужой организации для FK-движка ВАЛИДНА — она проходит и создаёт «висячую» межорганизационную бизнес-связь. Tenant Guard это окно не закрывает: он проверяет org создаваемой записи, а не org объектов в её ссылках.

**Фактическое доказательство (до исправления):**
1. Сцена 15 теста W2-5 (`regression_commercial_chain_w25.py`): POST `/quotes` от второй организации со ссылкой `rfq_id` на RFQ org-1 **успешно создавал КП** (проверка фиксировала только то, что синхронизация не продвинула чужой RFQ) — acceptance-поведение задокументировано в R8 как основание GAP-082.
2. Код: единственные org-валидируемые при create FK — частные хуки (`_validate_delivery_create` для `purchase_order_id`, `_validate_act_create` для `project_id`/`work_package_id`, `_validate_cost_correction` для CORRECTION-`source_id`). Все остальные write_fields с FK (`client_id`, `rfq_id`, `lead_id`, `contract_id`, `quote_id`, `project_id`, `supplier_id`, …) принимались без проверки принадлежности.
3. PATCH: перевязка (`PATCH /contracts/{id} {"client_id": <чужой>}`) тоже не проверялась — второй путь к тому же дефекту (обход исправленного create).

**Граница дефекта (честная):** утечки данных НЕ было — GET чужих объектов по id возвращает 404 (ТЗ 13.50, не менялось), синхронизация D-1 org-безопасна (W2-5, не менялось). Дефект — целостность связей/отчётности, как зафиксировано в R8. Дефект ПОДТВЕРЖДЁН — исправлен в рамках W2-6.

## В. Исправление

### В.1. Изменённые файлы (коммит `c082af0`)

| Файл | Изменение |
|---|---|
| `app/api/v1/crud.py` | (1) `ResourceSpec.org_foreign_keys: dict[str, type[Base]]` — декларативное описание org-владельческих FK; (2) центральный механизм `_validate_org_foreign_keys()`; (3) вызов в `create_item` ПОСЛЕ `validate_create`-хука (хук может донаследовать поле, напр. `project_id` поставки из заказа) и ДО создания записи/flush/аудита/событий; (4) вызов в `patch_item` после контракта статуса и ДО `validate_update`/setattr — только ИЗМЕНЯЕМЫЕ значения (повтор текущего — no-op) |
| `app/api/v1/resources.py` | Объявления `org_foreign_keys` в 22 ресурсах, 48 полей (см. В.2) |
| `tests/regression_gap082_org_fk_isolation.py` | Новый целевой тест, 79 проверок |
| `tests/regression_commercial_chain_w25.py` | Сцена 15 адаптирована: КП со ссылкой на чужой RFQ теперь ожидаемо отклоняется 422 (новое корректное поведение), сохранены проверки, что чужая организация не продвигает RFQ и не создаёт sync-событий |

### В.2. Место валидации и охват

Центральная валидация выполняется на **backend, в единой точке generic CRUD** (не на frontend/интерфейсе): для каждого присутствующего в payload объявленного FK-поля целевой объект загружается и его `organization_id` сверяется с организацией контекста (`auth.organization_id` при create) или организации записи (при PATCH; запись выбрана запросом с org-фильтром — клиентский `org_id` полномочием не является). Проверяется именно **принадлежность**, а не только существование.

Объявленные цели (22 ресурса, 48 полей): `stock-items{warehouse_id, equipment_id}`, `contracts{client_id, project_id, quote_id, document_id}`, `specifications{project_id, source_document_id}`, `change-requests{project_id}`, `purchase-orders{project_id, supplier_id, procurement_request_id, document_id}`, `procurement-requests{project_id}`, `supplier-quotes{supplier_id, procurement_request_id, document_id}`, `deliveries{project_id, purchase_order_id, supplier_id, document_id}`, `work-packages{project_id}`, `tasks{project_id, work_package_id, issue_id}`, `installed-equipment{project_id, equipment_id, specification_item_id, work_package_id}`, `acts{document_id}`, `as-built-documents{project_id, document_id}`, `budgets{project_id}`, `costs{project_id}`, `revenues{project_id}`, `risks{project_id}`, `supplier-offers{supplier_id, equipment_id}`, `projects{client_id, contract_id, quote_id, rfq_id}`, `leads{client_id}`, `rfqs{lead_id, client_id, project_id}`, `quotes{rfq_id, client_id}`.

### В.3. Поведение при межорганизационной ссылке

- Отклонение **до фиксации** бизнес-изменений: `ValidationFailed` → 422 `VALIDATION_ERROR`, сообщение «Связанный объект не найден: {field} недействителен», `details={"field": …}` — кросс-tenant ссылка неотличима от несуществующей, существование/содержимое чужого объекта не раскрываются (ТЗ 13.50; прецедент roadmap §16 — `_validate_delivery_create`). Новые коды ошибок и форматы не вводились.
- Отказ происходит **до** `flush`/audit/событий/`after_write` — частичных записей, событий, уведомлений и побочных бизнес-действий нет (доказано сценой 7 теста).
- Для НЕсуществующих ссылок поведение не менялось: значение пропускается центральной проверкой и отклоняется FK-движком (P1-8) — публичный контракт сохранён (§5.2 задания).
- PATCH: `None` (разрыв связи, семантика SET NULL) и повтор текущего значения не перехватываются; легальная перевязка на объект своей организации работает.

### В.4. Намеренные границы охвата (не применять org-ограничение механически)

- **Глобальные справочники:** `manufacturers`, `equipment.manufacturer_id`, `equipment.category_id`, `equipment-categories.parent_id` — модели без `organization_id` (tenant_guard GLOBAL_TABLES, P0-заметка «глобальный справочник не перепривязывается клиентом»); совместное использование организациями намеренно — тест сцена 10 подтверждает отсутствие механического ограничения.
- **Полиморфные ссылки:** `comments.entity_id`, `documents.entity_id`, `knowledge.entity_id/source_id`, `costs/revenues/risks/tasks.source_id` — целевая модель определяется в рантайме; декларативная org-валидация неприменима. CORRECTION-`source_id` уже org-валидируется (`_validate_cost_correction`/`_validate_revenue_correction`); upload-путь документов org-валидируется (regression_p0_integrity K4). Остальное зарегистрировано наблюдением GAP-083 в R9 (вне формулировки GAP-082).
- **Ссылки на пользователей** (`owner_user_id`, `assignee_id`, `project_manager_id`, `requested_by`, `created_by`, `author_id`): users — платформенные сущности без organization_id (членство через organization_members); не входят в формулировку GAP-082, назначение чужого пользователя — вопрос бизнес-правил, не изоляции владения объектом.
- **`delivery_item_id`** (installed-equipment): модель `DeliveryItem` без `organization_id` (владение через поставку); связность с проектом обеспечивают материальные ворота P1-6.
- Существующие частные хуки (`_validate_delivery_create`, `_validate_act_create`, CORRECTION) сохранены; центральная проверка их дополняет, а не заменяет (для acts `project_id`/`work_package_id` дублирования нет — там объявлен только `document_id`).

## Г. Тесты

Все прогоны — `tests/run_isolated.py` (FINAL HARDENING §5/§6): каждый набор — отдельный uvicorn-инстанс (случайный порт), временная SQLite-БД, изолированные storage/offsite; рабочая БД, живой `:3010` и постоянная SMOKE-организация org 6bc26831 не использовались ни для чтения, ни для записи. MC_DB_PATH инъекцируется раннером; прямые чтения журналов — только изолированной БД (read-only).

| Набор | Результат | Артефакт |
|---|---|---|
| `regression_gap082_org_fk_isolation` (целевой) | **79/79 PASS, 2 прогона** | `tests/artifacts/20261019-105719Z-isolated/`, `20261019-105900Z-isolated/` |
| `regression_commercial_chain_w25` (регрессия затронутого пути, сцена 15 адаптирована) | все проверки PASS; след цепочки 15 шагов | `20261019-105748Z-isolated/01_…out`, `commercial_chain_w25_trace_*.json` |
| `regression_approval_lanes_w24` | PASS | `20261019-105748Z-isolated/02_…out` |
| `regression_procurement_rules` | PASS | `20261019-105748Z-isolated/03_…out` |
| `regression_delivery_acceptance` | PASS (включая E4: поставка по чужому заказу → отказ) | `20261019-105748Z-isolated/04_…out` |
| `regression_financial_canon` | **82/82 PASS** — канон подтверждён | `20261019-105831Z-isolated/01_…out` |
| `regression_acts_lifecycle` | PASS (чужой проект/пакет акта → отказ сохранён) | `20261019-105831Z-isolated/02_…out` |
| `e2e_p1_8_foreign_keys` | PASS (FK-контракт движка не сломан) | `20261019-105831Z-isolated/03_…out` |
| `regression_p0_integrity` | PASS | `20261019-105831Z-isolated/04_…out` |
| `tests/smoke/run_smoke.py` | **235/235 PASS** (штатные операции generic CRUD) | `20261019-105900Z-isolated/02_…out` |

Матрица целевого теста (79 проверок, §6 задания): две РАЗНЫЕ организации (register, org_id различны); штатные мульти-FK создания (RFQ с lead+client, КП с rfq+client, проект с 4 FK, заказ, поставка, предложение); **24 негативных create-сценария** (org B → объекты org A и org A → объекты org B: quotes/rfqs/projects/contracts/purchase-orders/deliveries/specifications/change-requests/work-packages/tasks/budgets/procurement-requests/supplier-quotes/costs/stock-items/supplier-offers) — каждая отклонена 422 VALIDATION_ERROR с `details={"field"}` без раскрытия чужого объекта; **4 PATCH-перевязки** — отклонены; побочные действия — 0 записей/событий/аудита/уведомлений, чужой RFQ не изменён; несуществующий ID (POST и PATCH) — не 2xx, частичной записи нет, значение не применилось; no-op PATCH и легальная перевязка — 200; повторные штатные создания — 200; глобальные справочники — без org-ограничения.

## Д. Статус GAP-082

**ЗАКРЫТ (доказательно, в границах формулировки R8).** Подтверждён фактическим кодом и acceptance-сценой W2-5; устранён во всех затронутых путях generic CRUD (create И PATCH-перевязка) для всех типированных org-владельческих FK; штатные связи внутри одной организации сохранены (тест-матрица §Г); глобальные справочники не ограничены механически.

**Что НЕ заявляется:** полная безопасность межорганизационной модели в целом. Вне границ GAP-082 и W2-6 остались: полиморфные ссылки (`entity_id`/`source_id` в comments/documents/knowledge и user-FK) — зарегистрированы как GAP-083 в R9; поведение 500 (FK-движок) для несуществующих ссылок сохранено как существующий контракт (асимметрия статусов «несуществующий → FK-движок / чужой → 422 не найден» существовала и до исправления; сведение к одному отклику меняло бы публичный контракт шире необходимого — вопрос владельцу, зафиксирован в R9 как примечание к GAP-083).

## Е. Побочные последствия

Подтверждено тестом (сцены 7–8): при отклонённом запросе — 0 частичных записей (count по организации не изменился), 0 новых событий, 0 записей аудита CREATE, 0 уведомлений, чужой объект не изменён (статус RFQ тот же). Транзакция не частична: валидация выполняется до `flush`. Побочных действий на легальных путях нет: повторные создания, no-op PATCH, легальная перевязка, поставка P0-5-пути — 200 (сцены 9–10). Рабочие финансовые данные не изменялись: канон воспроизводится изолированными фикстурами (`PO-FC-DEMO-MM` — конфигурация демо-PO-2025-0192), контрольные расхождения не «исправлялись» автоматически.

## Ж. Сохранность

| Артефакт | Значение |
|---|---|
| Коммит реализации | `c082af0` (main, backend-репозиторий wave2-wc) |
| Документационный коммит | см. MANIFEST checkpoint (отчёт W2-6 + backlog R9) |
| Checkpoint | `wave2-wc-W2-6-complete-<stamp>.tar.gz` в `/home/sync/modulcontrol-master-recovery-20261016/wave2-checkpoints/` + `W2-6-CHECKPOINT.txt` в `/home/z/wave2-wc/` |
| MANIFEST | `<tar>.MANIFEST.json`: SHA-256, размер, состав, сверка извлечения с Git-состоянием |
| Сверка | извлечение архива выполнено, byte-compare ключевых файлов с рабочим деревом и соответствие `git HEAD` — см. MANIFEST.verification |

Включённые в коммит файлы (проверено `git diff --cached --stat`): только `app/api/v1/crud.py`, `app/api/v1/resources.py`, `tests/regression_commercial_chain_w25.py`, `tests/regression_gap082_org_fk_isolation.py`. Секретов, временных БД и посторонних артефактов нет (`tests/artifacts/` в .gitignore).

## З. Production

Production не изменялся: релиз не выполнялся, сервисы не запускались и не перезапускались, запись в рабочую production-БД не выполнялась (все прогоны — изолированные контуры run_isolated). Активный `/home/sync/repo.tar` не изменялся. Доступность production не проверялась и не заявляется.

## И. Инцидент `repo.tar`

Актуальное состояние на W2-6 (пересчитано): `/home/sync/repo.tar` — SHA-256 `0480181338bfc52d4d97f090b4a3dbba25511065ffb3dbdae08343d227ee7f40`, 209 110 710 Б, mtime 2026-10-18 15:21:48 UTC, owner root — идентично состоянию, зафиксированному W2-4/W2-5: против исторического MANIFEST `2a8f50ca…` (361 082 880 Б, git_head `50eee50c`). Архив W2-6 не касался. Происхождение архива остаётся отдельным НЕрешённым вопросом (нужны журналы root за окно 12:21–16:53 UTC 18.10 и решение владельца об авторитетном архиве); изолированную разработку не блокирует.

## К. Следующий этап — переход к D-2

Обоснование перехода (реализация D-2 в W2-6 НЕ начиналась):

1. **Дефект целостности закрыт на пути коммерческой цепочки.** D-2 (сквозная цепочка снабжения) строит ссылки `ProcurementRequest → SupplierQuote → PurchaseOrder → Delivery` — теперь все эти FK org-валидируются в единой точке generic CRUD (объявления В.2), цепочка наследует изоляцию без дополнительных механизмов.
2. **База проверена.** Регрессии снабженческого контура прошли на исправленном коде: `regression_procurement_rules`, `regression_delivery_acceptance`, `regression_p0_integrity`, smoke 235/235, финансовый канон 82/82 — риск широкого регресса, из-за которого GAP-082 выносился из W2-5, снят доказательно.
3. **Механизм расширяем декларативно.** Новые сущности D-2 (если появятся) получают изоляцию одной строкой `org_foreign_keys={…}` в spec — без новых сервисов.
4. **Границы честно зарегистрированы.** Полиморфные ссылки (GAP-083) и решения владельца (V-W3-3 и др.) перенесены в R9 и не блокируют функциональный срез D-2.

Предлагаемый объём D-2 (для следующего задания, не начат): заявка на закупку → КП поставщика → сравнение/принятие → заказ → поставка → приёмка → потребность/остатки, по следу статусов ТЗ; критерии — E2E-тест цепочки с артефактом следа, негативные сцены (BLOCKED/отказ), изоляция организаций (теперь на уровне FK), сохранение финансовых инвариантов D-10.
