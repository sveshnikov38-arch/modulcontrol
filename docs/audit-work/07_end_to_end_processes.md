# MODULCONTROL — СКВОЗНЫЕ БИЗНЕС-ПРОЦЕССЫ (энд-ту-энд аудит 5 цепочек)

**Task ID:** 2-b · **Дата:** 17.10.2026 · **trace:** 1a149bb5e527a2b1 · **Режим:** READ-ONLY (код не менялся, БД только `mode=ro`, тесты не запускались, бизнес-записей нет)
**Корни:** backend `/home/z/my-project/mini-services/modulcontrol-backend/`, frontend `/home/z/my-project/src/`
**Метод:** статическая трассировка 5 цепочек через все уровни (UI → API → домен → БД → статусы → связи → автоматизация) + выборочные ro-запросы к живой БД. База — карта сквозных процессов секции C `MASTER_SYSTEM_AUDIT_2026-10-15.md`, сверена с текущим кодом (реализации 12–14.10: PO lifecycle UI, delivery acceptance, shortage resolution, act lifecycle — подтверждены в коде по файлам/строкам; после 15.10 бизнес-код процессов не менялся — коммиты 0997091/8b814f1/c7b5abe содержат только отчёты/БД/`maintenance_service.py` +20 строк storage-guard).
**Термин:** статус шага: `OK` (есть связка UI→API→логика→БД и переходы валидны), `BROKEN` (звено есть, но связь/поведение рвётся), `MISSING` (звена нет), `NOT VERIFIED` (статически недостаточно доказательств, код есть).

---

## 0. СВОДКА

| # | Цепочка | Вердикт | Главная точка разрыва |
|---|---|---|---|
| 1 | Коммерческая: обращение/лид → квалификация → RFQ → требования → КП → согласование → договор | **PARTIAL** | Согласующие не уведомляются в момент подачи (событие `APPROVAL_REQUESTED` не эмитится — подписчик спит, `subscribers.py:250-256`); уведомление приходит только как SLA-эскалация через 48 ч (`scheduler.py:175-199`). Плюс: договоры застревают в DRAFT (72 из 80), внешняя доставка КП клиенту отсутствует. |
| 2 | Снабженческая: проект → спецификация → потребность → PR → PO → поставка → приёмка | **PARTIAL** | Связность SPEC→PO→DELIVERY в живых данных **0/1109** позиций заказов и **1/1019** позиций поставок (механизм link-spec/lineage реализован и тестирован — процессно не используется); пересчёт Demand/shortage не событийный (только кнопка/UI-открытие). |
| 3 | Финансовая: затраты/выручка (committed/actual) → margin guard → финансовый итог/канон | **COMPLETE** (в заявленном объёме) | Разрывов связки нет: авто-проводки PO→COMMITTED, приёмка→ACTUAL, акт→Revenue ACTUAL, единый канон на 9+ поверхностях, Margin Guard закрыт на всех путях, closure-блокеры работают. Известные ограничения (счета/платежи отсутствуют — выручка вручную; D-10 не разрешается процессом) — вне объёма цепочки, задокументированы. |
| 4 | Сдача: исполнительная документация → акт (lifecycle) → закрытие проекта | **PARTIAL** | Утверждение as-built (CHECKED→APPROVED) недоступно из UI (кнопка есть только у сверки `/as-built/{id}/check`); MISSING/CHANGED при сверке не генерируются; акт не связан с WP ACCEPTED и не имеет ворот «поставки приняты/работы закрыты» (решение владельца — REQ-A-record §15(3)); одно право `execution.update` на подачу и утверждение. |
| 5 | Конфликтная: расхождение источников (spec/PO/delivery) → обнаружение → решение → история | **PARTIAL** | Решение пользователя (`RESOLVED_BY_USER`) не влияет на финансовый канон/расчёты (нет financial override); сверяются 2/8 групп источников (CONTRACT vs APPROVED_SPECIFICATION); в живых данных **0** снимков и **0** резолюций (механизм подтверждён тестами 22/22, процесс не применялся). |

**Что изменилось после аудита 15.10 (подтверждено в коде, влияет на карту C):**
- Дефект **A1** (нестроковый PATCH статуса минует машины/Margin Guard) — **исправлен**: `crud.py:148-168` (`_validate_status_value` — контракт статуса до всех веток), вызов на create/PATCH `crud.py:344-348`.
- Дефект **#3** (receive пишет PO-статус мимо машины) — **исправлен**: `supply.py:180-221` — приёмка требует PO в CONFIRMED/PARTIALLY_RECEIVED/RECEIVED, авто-переход только через `assert_transition` + аудит TRANSITION + пересинк COMMITTED.
- Дефект **#11** (неатомарный инкремент received_quantity) — **исправлен**: `supply.py:169-178` — инкремент одним UPDATE на стороне БД.
- Дефект **#5** (as-built APPROVED свободным PATCH) — **исправлен**: машина `AS_BUILT` (`workflows.py:175-188`), ENDPOINT_ONLY (`lifecycle_service.py:106-113`), единственный путь к APPROVED — `POST /as-built/{id}/transition` CHECKED→APPROVED (`execution.py:203-240`).
- ENDPOINT_ONLY-список расширен: DELIVERY, WORK_PACKAGE, ACT, AS_BUILT (`lifecycle_service.py:84-114`).

**Общее наблюдение по автоматизации:** 16 статус-машин — детерминированные константы кода (`app/domain/workflows.py:11-256`); состояния инстансов не персистятся (`workflow_instances` — 0 строк), история переходов живёт в `audit_logs` (32 585 записей) и `outbox_events` (19 621 PROCESSED, 0 pending/dead — конвейер чистый). Реактивная автоматизация — 8 подписчиков событий (`app/events/subscribers.py`) + 7 задач планировщика (`app/workers/scheduler.py`), но планировщик не запускает пересчёт Demand и не эмитит APPROVAL-события.

---

## 1. ЦЕПОЧКА 1 — КОММЕРЧЕСКАЯ: обращение/лид → квалификация → RFQ → требования → КП → согласование → договор

### 1.1. Диаграмма шагов

1. **Стартовое событие: обращение клиента** → Lead создаётся вручную (UI «Коммерция») → `POST /leads` (generic CRUD) → статус NEW → **OK** (авто-импорт из почты/CRM — MISSING, см. разрывы).
2. **Квалификация лида** → переходы по машине LEAD (NEW→QUALIFICATION→IN_PROGRESS→QUOTATION→NEGOTIATION→WON/LOST, `workflows.py:12-24`) → UI `/leads/{id}/transition` (`commercial.tsx:677`) → **OK**.
3. **Конверсия WON → Client** → единый сервис `lead_conversion_service.convert_lead_to_client` (`lead_conversion_service.py:19-57`) — вызывается И из POST /transition, И из generic PATCH (после A1-фикса оба пути легальны) → авто-создание Client + перепривязка RFQ лида + `CLIENT_CREATED` + аудит `CONVERT_FROM_LEAD` → **OK** (в БД: 49 клиентов «Создан автоматически из лида»).
4. **RFQ** → `POST /rfqs` / `import-excel` (`rfqs.py:65`) / `from-email` (`rfqs.py:117`, по существующему EmailMessage) → машина RFQ (`workflows.py:25-38`) → UI: реестр, Excel-импорт (`commercial.tsx:833`) → **OK** (авто-RFQ из входящего письма — MISSING: IMAP-коннектор реален, но поллинг по кнопке, обработчика InboxEvent нет).
5. **Документы и извлечение требований** → `POST /documents/upload` (202+job) → воркер-pipeline (магические байты → классификация по словам+confidence → таблицы → evidence) → `POST /rfqs/{id}/requirements/extract` (`rfqs.py:427`) с безопасным re-extraction (журнал `requirement_extract_links`, `rfqs.py:451/505`) → **OK** (OCR — MISSING; классификация требований — только вручную, `rfqs.py:274`).
6. **Уточнения** → `POST /rfqs/{id}/clarifications` (`rfqs.py:648`) → append-only ответы (`clarification_answers`) → действие ANSWER/CANCEL/SEND (`rfqs.py:711`) → требование CLARIFICATION→EXTRACTED → **OK** (SEND — фиксация факта без SMTP; повторный анализ после ответа не запускается автоматически — BROKEN по автоматизации, по дизайну P2-кандидат REQ-A020).
7. **Анализ/пробелы** → `POST /rfqs/{id}/analyze` (RFQ_ANALYZER, `rfqs.py:186`) → **OK** (по кнопке).
8. **КП** → версии с FK позиций на требования (валидация org+RFQ, `quotes.py:111-193`), расчёт REAL COST/GP (`quotes.py:226-236`), покрытие требований (`quotes.py:270-286`) → **OK**.
9. **Margin Guard + согласование** → единая точка `margin_guard_service.enforce_quote_margin_guard` (`margin_guard_service.py:92-111`), пороги org.settings (18/10); все 4 пути к APPROVED закрыты: `/transition` (`quotes.py:65-92`), generic PATCH (через `apply_quote_status_change`, `quote_transition_service.py:46-115` + `lifecycle_service.py:159-167`), approve согласования (`approvals.py:88-142`, P1-5 пиннинг версии 105-115), BLOCKED запрещает и submit-approval (`quotes.py:319-370`) → **OK**; pre-send чеклист как ворота SENT (`quote_transition_service.py:58-61`, `quote_send_checklist_service.py:211-223`, readiness-политика WARN/BLOCK/CONTROLLED_OVERRIDE `quotes.py:643-664`) → **OK**.
10. **Договор → проект** → `POST /contracts/from-quote` (`contracts.py:153-226`): клиент/сумма/валюта из КП, `create_project=true` — сразу Project с привязкой quote+contract → **OK** (но договор рождается в DRAFT; проверяется только «КП не LOST/REJECTED/CANCELLED» — `contracts.py:34,167`; согласование самого договора — отдельная машина CONTRACT DRAFT→…→SIGNED→ACTIVE, `workflows.py:52-63`, UI-переходы есть (`/${endpoint}/${id}/transition`),completion-gate для COMPLETED — `contracts.py:120-123`).

### 1.2. Таблица

| Шаг | UI | API | Логика | БД | Статус | Доказательство |
|---|---|---|---|---|---|---|
| Лид создан (NEW) | «Коммерция» → CreateMenu | POST /leads (CRUD) | initial NEW | `leads` | OK | workflows.py:12-15; БД: leads 97 (NEW 7, WON 87) |
| Квалификация → переходы | `commercial.tsx:677` /leads/{id}/transition | POST /leads/{id}/transition | машина LEAD + право | `leads.status`, audit TRANSITION 124 | OK | workflows.py:12-24; audit_logs: lead/TRANSITION=124 |
| WON → клиент | диалог конверсии (`commercial.tsx:187-196`) | PATCH/transition → WON | convert_lead_to_client (единственная реализация) | `clients` (+49), `rfqs.client_id`, audit CONVERT_FROM_LEAD 49, CLIENT_CREATED | OK | lead_conversion_service.py:19-57; lifecycle_service.py:148-151 |
| RFQ + каналы входа | реестр/Excel (`commercial.tsx:814-833`) | POST /rfqs, /rfqs/import-excel, /rfqs/from-email | дедуп sha256 писем | `rfqs` 133 | OK / авто-почта MISSING | rfqs.py:65,117; scheduler.py:349-357 (нет расписания) |
| Извлечение требований | кнопка «Извлечь» (`commercial.tsx:1011`) | POST /rfqs/{id}/requirements/extract | безопасный re-extraction, journaling | `requirements` 13, `requirement_extract_links` 0 | OK (живых прогонов 0) | rfqs.py:427,451,505; hardening2 64/64 |
| Классификация/статус требования | ручной выбор класса, переход статуса | PATCH …/requirements/{rid}, POST …/transition | append-only классификация, машина REQUIREMENT | `requirement_classifications` 0 | OK | rfqs.py:274,363; workflows.py:240-255 |
| Уточнения | Clarification Center (`commercial.tsx:970,1034`) | POST /rfqs/{id}/clarifications, POST /rfqs/clarifications/{id}/action | append-only ответы; открытие → CLARIFICATION | `clarification_requests` 1, `clarification_answers` 0 | OK (повторный анализ — не авто) | rfqs.py:648-774 |
| КП: версии/расчёт/покрытие | карточка КП, колонка «Требование», панель покрытия | POST /quotes/{id}/versions, /quote-versions/{id}/calculate, GET /coverage | валидация requirement_id (org+RFQ), REAL COST | `quotes` 658, `quote_versions`, `quote_items` (25 c requirement_id) | OK | quotes.py:111-193,226-286 |
| Margin Guard | диалог override, бейдж BLOCKED | все пути к APPROVED | единая enforce-точка + 7-шаговый override | `margin_checks` 271, `override_records` 65 (EXECUTED) | OK | margin_guard_service.py:92-111; quote_transition_service.py:46-115 |
| Согласование КП | кнопка «На согласование» (`commercial.tsx:184`) | POST /quotes/{id}/submit-approval; POST /approval-requests/{id}/approve | транзакционное создание, P1-5 пиннинг версии | `approval_requests` (PENDING 404/накоп.), шаги SEQUENTIAL | OK, уведомление BROKEN | quotes.py:319-383; approvals.py:60-142; subscribers.py:250-256 |
| Отправка КП | SendChecklistCard + send | GET/POST /quotes/{id}/send-checklist, /send, /send-readiness | enforce_send_checklist 409; снимок `quote_send_checks` | `quotes.status=SENT` 122, SEND_TO_CLIENT 124 | OK (внешняя доставка email MISSING) | quote_send_checklist_service.py:211-223; quotes.py:508-642 |
| Договор по КП (+проект) | CreateMenu «Договор по КП» (`create-menu.tsx:575`) | POST /contracts/from-quote | клиент/сумма из КП; опциональный проект | `contracts` 80 (DRAFT 72, ACTIVE 5), `projects` | OK / статусная дисциплина слабая | contracts.py:153-226 |
| Переходы договора | раздел «Проекты» (`/${endpoint}/${id}/transition`) | POST /contracts/{id}/transition | машина CONTRACT + completion gate | audit contract/TRANSITION 28 | OK | workflows.py:52-63; contracts.py:96-137 |

### 1.3. Вердикт: **PARTIAL**

Ядро цепочки статически полное и связано (в живой БД есть полный пример: лид `e769b1f9…` → RFQ-2025-0141 (WON) → КП KP-2025-0087 (WON, v1–v3) → договор 47-ПО/2025 (ACTIVE, 1 667 500 ₽) → проект PRJ-2025-0031 (ACTIVE) с утверждённой спецификацией SPEC-0031 v5). Рвётся на: (а) уведомлении согласующих в момент подачи, (б) внешней доставке КП, (в) статусной дисциплине договора (проект создаётся из DRAFT-договора — бизнес-семантика «заключён» не enforced), (г) авто-входе (почта/CRM) и авто-повторном анализе после уточнения.

### 1.4. Разрывы цепочки

1. **Уведомление согласующим в момент подачи — нет.** `APPROVAL_REQUESTED`/`APPROVAL_DECIDED` нигде не эмитятся (`subscribers.py:250-256` — подписчик «спит» по собственному docstring; grep по `app/api/v1/` — 0 эмитов). Создание согласования пишет только аудит SUBMIT_APPROVAL (`quotes.py:367-369`). Пользователь узнаёт о задаче по SLA-эскалации 48 ч (`scheduler.py:175-199`, тип APPROVAL — в БД 456 таких, все «SLA согласования истёк»). Следствие: 404 PENDING-согласования-хвост.
2. **Внешняя доставка КП клиенту — нет.** `POST /quotes/{id}/send` фиксирует статус SENT + аудит + (опционально) письмо в `email_messages` без SMTP-отправки; DOCX-экспорт выгружается файлом (`quotes.py:471-506`).
3. **Договор рождается в DRAFT и застревает: 72/80 DRAFT, 5 ACTIVE, 3 COMPLETED**; `from-quote` не требует WON/SIGNED (`contracts.py:167-168` проверяет только запрет LOST/REJECTED/CANCELLED). Проект создаётся от DRAFT-договора — «обещание клиенту» юридически не фиксируется статусом. Truth-сверка CONTRACT vs APPROVED_SPECIFICATION учитывает только SIGNED/ACTIVE/COMPLETED (`truth_service.py:260`) — DRAFT-договоры из сверки выпадают.
4. **Авто-вход отсутствует:** нет расписания IMAP-поллинга и обработчика InboxEvent (входящие webhooks зависают PENDING) — RFQ/лиды из почты заводятся вручную.
5. **Повторный анализ после ответа на уточнение не запускается автоматически** (действие ANSWER возвращает требование в EXTRACTED, но RFQ_ANALYZER нужно перезапустить кнопкой).
6. *(Профиль)* Воронка лидов в данных вырождена: 87 из 97 лидов сразу WON — квалификационные стадии в живых данных почти не проходились (историческое качество данных, не дефект кода).

### 1.5. Что требуется для полного прохождения

- REQ-053/REQ-191 (Margin Guard — реализовано), REQ-A029 (quote.approve, пиннинг версии — реализовано), REQ-A042/A043 (покрытие и readiness — реализовано, режим WARN активен; включение BLOCK — решение владельца), REQ-A045 (трассировка — реализовано).
- Закрыть разрывы: эмит `APPROVAL_REQUESTED` при `_create_quote_approval` (подписчик готов); SMTP/канал доставки (REQ-071, REQ-172); расписание почты + обработчик InboxEvent (REQ-230, REQ-259); бизнес-правило «договор до проекта должен быть ≥SIGNED» (новое правило — решение владельца; сейчас контракт this не требует).

---

## 2. ЦЕПОЧКА 2 — СНАБЖЕНЧЕСКАЯ: проект → спецификация → потребность → PR → PO → поставка → приёмка

### 2.1. Диаграмма шагов

1. **Проект + спецификация** → версии спецификаций с approve-воротами и LOCKED (`projects.py:1604`, статус-immutable PATCH), позиции с `source_requirement_id` → **OK** (SPECIFICATION_APPROVED в outbox — 1294 события).
2. **Потребность (Demand)** → `GET /projects/{id}/demand` + `POST /projects/{id}/demand/recalculate` (`procurement.py:325-367`) → бакеты REQUIRED/STOCK/RESERVED/AVAILABLE/ORDERED/CONFIRMED/EXPECTED/RECEIVED/RECEIVED_PENDING/INSTALLED, инварианты `domain/demand.py:42-62` → **OK** (пересчёт — только вручную/UI, см. разрывы).
3. **PR (заявка)** → машина PROCUREMENT_REQUEST DRAFT→IN_REVIEW→APPROVED(→ORDERED)→CLOSED (`workflows.py:84-104`); UI-переходы IN_REVIEW/APPROVED (`operations.tsx:206`); позиции добавляются в т.ч. из «Потребности проекта» → **OK** (UI не даёт IN_REVIEW→DRAFT, APPROVED→CANCELLED, ORDERED→CLOSED — только API).
4. **Согласование заявки** → IN_REVIEW→APPROVED требует `procurement.approve` (машина + `procurement.py` PATCH/transition) → **OK**.
5. **place-order** → единственный путь APPROVED→ORDERED (`procurement.py:104-199`): создаёт PO сразу SENT (задокументированное производное следствие, P1.5-1), копирует позиции с наследованием `specification_item_id`, `assert_transition`, ensure_po_total_consistent + COMMITTED Cost, события PURCHASE_ORDER_CREATED, двойной аудит (PO+PR) → **OK**.
6. **PO lifecycle UI** → карточка заказа: переходы по карте машины, D-10 предупреждение (`total-check`, `procurement.py:227-255`), счётчик позиций без spec-связи (`operations.tsx:654-900`); APPROVAL→SENT требует procurement.approve → **OK**.
7. **Поставка** → создание Delivery (валидация org заказа, `_validate_delivery_create`), receive (`supply.py:98-238`): lineage spec-item от позиции заказа (148-159), атомарный инкремент received_quantity (169-178), авто-статус PO строго через машину (180-221), авто-аудит поставки (234-236), один commit → **OK**.
8. **Приёмка (осмотр/решение)** → `POST /deliveries/{id}/transition` (`supply.py:311-439`): результаты осмотра по позициям только из INSPECTION, ACCEPTED требует полной приёмки, REJECTED — всё отклонено + reason обязателен, ACTUAL Cost по принятому (412-420), resolve LATE_DELIVERY issues → **OK** (generic PATCH статуса — 409 ENDPOINT_ONLY, `lifecycle_service.py:84-91`).
9. **Аудит поставки** → `delivery_audit_service.audit_delivery` (`delivery_audit_service.py:308+`): 8 подстатусов (SHORTAGE/OVERDELIVERY/LATE/PRICE/…), авто-создание Shortage с дедупом по PO-item (`:236-305`), Issue-генерация → **OK** (1 157 аудитов, SHORTAGE_DETECTED 908 в outbox).
10. **Shortage lifecycle** → авто: CLOSED/PARTIALLY_CLOSED только через `sync_shortage_lifecycle` при recalc (`demand_service.py:452+`, физическое покрытие); ручные решения `POST /shortages/{id}/resolve` (`supply.py:703+`): CANCEL_NEED→CANCELLED / ADMIN_RESOLVE→RESOLVED_ADMIN, reason≥10, машина SHORTAGE (`workflows.py:128-155`), защита ручных статусов селектами по (OPEN, PARTIALLY_CLOSED) → **OK** (в данных: OPEN 439, CLOSED 180, PARTIALLY_CLOSED 4; ручные решения не применялись ни разу).

### 2.2. Таблица

| Шаг | UI | API | Логика | БД | Статус | Доказательство |
|---|---|---|---|---|---|---|
| Спецификация v* approved | projects.tsx /specification-versions/{v.id}/approve | POST (CRUD-approve) | LOCKED, status_immutable, события | `specifications`/`specification_versions` (SPEC-0031 v5 APPROVED) | OK | projects.tsx карта; audit SPECIFICATION_APPROVED |
| Demand | DemandView (`operations.tsx:258-263`) | GET/POST /projects/{id}/demand[/recalculate] | бакеты+инварианты, GAP | `shortages`, `issues` | OK / триггер BROKEN | procurement.py:325-367; demand_service.py:59-313 |
| PR + согласование | transitionPr (`operations.tsx:206`) | PATCH/transition PR | машина + procurement.approve | `procurement_requests` (ORDERED 1087) | OK | workflows.py:84-104 |
| place-order | кнопка в карточке PR | POST /procurement-requests/{id}/place-order | APPROVED→ORDERED; PO SENT; COMMITTED | `purchase_orders` 1105, `purchase_order_items` 1109, Cost COMMITTED | OK | procurement.py:104-199 |
| PO карточка/переходы | PoDetailsDialog (`operations.tsx:717`) | POST /purchase-orders/{id}/transition | машина PO, COMMITTED sync, аудит | PO TRANSITION 1045 | OK | procurement.py:370-409 |
| D-10 сверка сумм | предупреждение в карточке | GET /purchase-orders/{id}/total-check | канон PO.total=Σ позиций; не выбирает сторону | предупреждение PO-2025-0192 (753 340 vs 763 340) | OK (решение — вне системы) | procurement.py:227-255; finance_canon.py:336-337 |
| Поставка: receive | «Принять (факт)» | POST /deliveries/{id}/receive | lineage, атомарный инкремент, PO через машину, автоаудит | `deliveries` 852, `delivery_items` 1019, DELIVERY_RECEIVED 1017 | OK | supply.py:98-238 |
| Осмотр/приёмка | «Осмотр и решение» диалог | POST /deliveries/{id}/transition | ACCEPTED/PARTIALLY/REJECTED + items + reason | статусы: ACCEPTED 370, PARTIALLY_ACCEPTED 355, RECEIVED 242, INSPECTION 49, EXPECTED 36 | OK | supply.py:311-439 |
| Аудит поставки | карточка поставки, вкладка аудита | GET /deliveries/{id}/audit; POST (ручной) | 8 подстатусов, findings+evidence | `delivery_audits` 1157 | OK | delivery_audit_service.py:308+ |
| Link-spec (ручное сопоставление) | LinkSpecDialog + «Подтвердить связь» (`operations.tsx`) | POST /deliveries/{id}/items/{item_id}/link-spec | basis PO_LINE/EXPLICIT/MANUAL/UNCONFIRMED; аудит SPEC_LINK_UPDATE | `purchase_order_items.specification_item_id`: 0/1109; `delivery_items.specification_item_id`: 1/1019 | OK код / **BROKEN процесс** | supply.py:500; projects.py:412 (supply-trace) |
| Shortage решения | ShortageResolveDialog | POST /shortages/{id}/resolve; GET /shortages/{id} | машина SHORTAGE; reason≥10; Issue-закрытие | статусы: OPEN 439/CLOSED 180/PARTIALLY_CLOSED 4; RESOLVE-аудитов 0 | OK код / не применялось | supply.py:635-740; workflows.py:128-155 |

### 2.3. Вердикт: **PARTIAL**

Механика полного цикла реализована и защищена (статус-машины, ворота, аудит, lineage), тест-батареи 2024: po_transitions 49/49, dac 71/71, spec_linking 30/30, shortage 47/47. Процесс рвётся на двух местах: (а) **связность со спецификацией в данных пуста** — 0/1109 позиций заказов ссылаются на спецификацию, поэтому трассировка SPEC→PO→DELIVERY и покрытие потребности работают «вхолостую» (UNCONFIRMED); (б) **пересчёт Demand не событийный** — между приёмкой и ручным recalc статусы shortage/Issue/GAP устаревают.

### 2.4. Разрывы цепочки

1. **SPEC→PO связность 0/1109** (живая БД): place-order копирует `specification_item_id` из позиции заявки (`procurement.py:162`), но заявки создаются без spec-привязок; link-spec UI есть (`operations.tsx`, §17 ROADMAP), supply-trace честно отдаёт UNCONFIRMED (`projects.py:412`). Причина процессная: никто не связывает (в живых данных 0 SPEC_LINK_UPDATE).
2. **Recalc не событийный:** приёмка/переходы поставки не запускают `demand/recalculate` (grep по subscribers/scheduler — 0); единственные триггеры — кнопка и открытие вкладки Demand (`operations.tsx:258-263`). Shortage закрывается только при recalc → окно устаревания не ограничено.
3. **Хвост зависших поставок:** 242 поставки в RECEIVED и 49 в INSPECTION (осмотр не завершён) — данные до §16; повторный receive невозможен (422), путь — переход из INSPECTION. Процесс должен доосмотреть/принять.
4. **Ручные решения shortage не применялись** (0 RESOLVE, 0 CANCELLED/RESOLVED_ADMIN) — 439 OPEN при том, что 180 закрылись только физическим покрытием. Closure Gate блокируется только OPEN (`closure_service.py:54-57`).
5. **UI не покрывает все легальные переходы PR** (IN_REVIEW→DRAFT, APPROVED→CANCELLED, ORDERED→CLOSED — только API) и **не показывает APPROVAL-порог для PO DRAFT-пути** (для заказов, не производных от заявки, путь DRAFT→REVIEW→APPROVAL→SENT доступен только через PO-transition API/UI-карточку — OK, но создание PO мимо place-order в UI отсутствует как операция — PO рождаются только из place-order).
6. **Поставщик → сравнение цен**: supplier-quotes/compare-suppliers реализованы (`procurement.py:258+`, UI `operations.tsx`), но отдельного тест-набора нет; в данных процессно не использовался (это слабое звено, не разрыв связки).

### 2.5. Что требуется для полного прохождения

- REQ-060/REQ-199 (потребность→заявка→заказ — реализовано), REQ-062/REQ-200 (PO workflow — реализовано), REQ-063/REQ-A047/A048 (приёмка+lineage — реализовано), REQ-A049/A050 (UI — реализовано), REQ-A051 (shortage-решения — реализовано).
- Осталось процессное/владельческое: наполнить spec-связи (link-spec) или обязать place-order требовать связанную заявку; сделать recalc событийным (подписчик на DELIVERY_STATUS_CHANGED/DELIVERY_RECEIVED); дообработать хвост RECEIVED/INSPECTION; решение владельца по reopen ручных статусов и по PARTIALLY_CLOSED в Closure Gate (F-вопросы §19).

---

## 3. ЦЕПОЧКА 3 — ФИНАНСОВАЯ: затраты/выручка (committed/actual) → проверка маржи (margin guard) → финансовый итог/канон

### 3.1. Диаграмма шагов

1. **Стартовое событие: утверждение плана** → Project.planned_* + Budget ACTIVE=BASELINE → **OK**.
2. **PO → COMMITTED** (авто): place-order/PO-transition/receive + after_write-хук generic-ресурса → `finance_service.sync_po_committed_cost` (`finance_service.py:66-77,116-145`; PO_COMMITTED_STATUSES `:63`); отмена/возврат снимает проводку → **OK** (Cost: PURCHASE_ORDER/COMMITTED = 290 записей, 4 127 840 ₽).
3. **Приёмка → ACTUAL** (авто): `upsert_delivery_actual_costs` на ACCEPTED/PARTIALLY_ACCEPTED (`finance_service.py:148-195`; цена: накладная → позиция заказа; нет цены — запись не создаётся) → **OK** (Cost: DELIVERY/ACTUAL = 158, 43 800 ₽).
4. **Акт APPROVED → Revenue ACTUAL** (авто): `sync_act_revenue` на transition/after_write/before_delete (`finance_service.py:226-243`; `resources.py:162-202`) → **OK** (Revenue: ACT/ACTUAL = 1, 502 250 ₽).
5. **Ручные записи** → Cost/Revenue через generic API с протоколом D-3/D-7: основание обязательно, amount>0, CORRECTION — ссылка на исходную строку, производные защищены `guard_derived_write` (409) (`resources.py:236-837`) → **OK** (MANUAL/ACTUAL = 2, 82 000 ₽; CONTRACT/ACTUAL аванс = 1).
6. **Margin Guard** (проверка маржи на КП) — единая точка, пороги org.settings, 4 пути к APPROVED закрыты, override — 7 шагов с `margin.override` → **OK** (margin_checks 271, MARGIN_OVERRIDE 65). Плюс правило уровня Rules Engine (RULE_BLOCK-уведомления — 25 в БД).
7. **Канон** → `compute_project_financials` (`finance_canon.py:183-530`): план/базлайн/committed/actual/current/forecast; признанная выручка (акты) отделена от авансов (prepayments); незакрытая часть заказов НЕТТО по поставкам; предупреждения PO_TOTAL_MISMATCH (`:336-337`), REVENUE_UNPROVEN (`:459-460`) → единственная точка расчёта на всех поверхностях (finance-summary, truth, margin, waterfall, closure, analytics, rules, AI-tools) → **OK**.
8. **Финансовый итог** → `build_financial_summary` (`finance_service.py:266-320`), waterfall (`finance_api.py:197-228`), health (FINANCE-компонент), **closure gate**: отрицательная канон-маржа = структурный блокер (`closure_service.py:138-146`), OPEN-шортежи/критические issues/обязательные документы/handover<60 — блокеры; override закрытия — 7 шагов, `closure.override` (`closure_service.py:219-258`), семантика состояний `closure_state` (`:274-292`) → **OK** (closure_overrides 57).

### 3.2. Таблица

| Шаг | UI | API | Логика | БД | Статус | Доказательство |
|---|---|---|---|---|---|---|
| План/базлайн | FinanceTab, budgets | CRUD + /baselines/{id}/approve | Budget ACTIVE=BASELINE | `budgets`, `project_baselines` 47 | OK | finance_service.py:45-46 |
| PO→COMMITTED (авто) | бейджи COMMITTED в карточке PO | place-order/transition/receive + after_write | sync_po_committed_cost, идемпотентно, reattribute | Cost PO/COMMITTED 290 (4 127 840) | OK | finance_service.py:63-145; procurement.py:173-174,397-399 |
| Приёмка→ACTUAL (авто) | FinanceTab | transition (accept) | upsert по принятому×цена; без цены — нет записи | Cost DELIVERY/ACTUAL 158 (43 800) | OK | finance_service.py:148-195; supply.py:416-420 |
| Акт→Revenue (авто) | бейдж «выручка признана» | /acts/{id}/transition; after_write | APPROVED↔Revenue; REJECTED снимает | Revenue ACT/ACTUAL 1 (502 250) | OK | finance_service.py:198-243; execution.py:292-294 |
| Ручные Cost/Revenue | диалоги costs/revenues (projects.tsx) | generic CRUD + валидаторы | D-3/D-7; производные 409 | MANUAL/ACTUAL 2; CONTRACT/ACTUAL 1 | OK | resources.py:236-837 |
| Margin Guard | диалог override | все пути к APPROVED | enforce+override 7 шагов | margin_checks 271; override_records 65 | OK | margin_guard_service.py:92-111 |
| Канон | truth/finance-summary/waterfall/analytics | GET-поверхности | compute_project_financials — единственная точка | предупреждения PO_TOTAL_MISMATCH (PO-2025-0192), REVENUE_UNPROVEN | OK | finance_canon.py:183-530; truth_service.py:228-251 |
| Closure Gate + override | карточка проекта, closure-override | GET /projects/{id}/closure-override; POST override; transition COMPLETED | структурные блокеры; COMPLETED_WITH_EXCEPTION | closure_override_records 57 | OK | closure_service.py:72-292; projects.py:749-761 |

### 3.3. Вердикт: **COMPLETE** (в заявленном объёме цепочки)

Все звенья присутствуют и связаны: авто-проводки синхронны операциям и идемпотентны, канон един, guard закрыт, итог/блокеры работают и подтверждены данными и тестами (canon 82/82, write_guards ALL). Ограничения, зафиксированные как известные и вне объёма данной цепочки: **счета/платежи отсутствуют** (выручка/поступления вносятся вручную — в БД ровно 2 ручные Revenue), **D-10 расхождение не разрешается процессом** (видимость предупреждением до решения владельца), кэш `projects.actual_*` не читается каноном (deprecated, честные бейджи).

### 3.4. Разрывы цепочки

В границах цепочки разрывов нет. Пограничные пункты (для полноты финансового контура REQ-013):
1. **Нет счетов/платежей** — «финансовый итог» не подтверждается банковским контуром; аванс 500 250 ₽ записан вручную как Revenue CONTRACT/ACTUAL.
2. **D-10/PO-2025-0192** (Δ −10 000): канон несёт COMMITTED 753 340, предупреждение постоянно — процесса исправления данных нет (решение владельца с 12.10).
3. **Прогноз** существует в двух формах (канон PROJECT_FORECAST_MARGIN и факторная FORECAST_AGENT) — назначение разное, конфликта нет, но пользователю надо объяснять разницу.

### 3.5. Что требуется для полного прохождения

Цепочка проходит. Для смежных расширений: REQ-232 (1С/ERP платежи), REQ-264 (data integrity monitoring — самовосстановление D-10), REQ-013 (полный финансовый контур). Проверка маржи в событиях: RULE_BLOCK-уведомления работают (25 в БД).

---

## 4. ЦЕПОЧКА 4 — СДАЧА: исполнительная документация → акт (lifecycle) → закрытие проекта

### 4.1. Диаграмма шагов

1. **Стартовое событие: монтаж выполнен** → InstalledEquipment создаётся с материальными воротами (BLOCKED без приёмки/OVERRIDE_REQUIRED, `execution_gate_service.py:65-101`) → verify (`execution.py:92-123`) — REJECTED → Issue UNAUTHORIZED_SUBSTITUTION → **OK** (в БД: 25 INSTALLED / 15 VERIFIED).
2. **WP → IN_PROGRESS** → ворота: delivered>0 уровня проекта (`execution.py:40-48`) → **OK**.
3. **WP → COMPLETED** → материальные ворота `evaluate_wp_completion_gate` (BLOCKED при непроверенном монтаже; override_reason фиксируется в readiness+audit, `execution.py:49-80`) → **OK** (известное ограничение: WP без связанного монтажа закрывается свободно — решение владельца).
4. **As-built: сверка** → `POST /as-built/{id}/check` (`execution.py:126-200`): SPEC vs INSTALLED vs введённые позиции; единственный путь к CHECKED/CONFLICT; checked_by — сервер; дедуп позиций; APPROVED не пересверкивается → **OK** (в БД 1 документ CHECKED; MISSING/CHANGED не генерируются — только EXTRA/CONFLICT).
5. **As-built: утверждение** → `POST /as-built/{id}/transition` CHECKED→APPROVED (`execution.py:203-240`), generic PATCH — 409 (`lifecycle_service.py:106-113`) → **OK backend / **MISSING UI** (кнопки утверждения в operations.tsx нет — есть только «Сверить»).
6. **Акт: создание** → `POST /acts` (рождение только DRAFT; валидация org-проекта и принадлежности WP) → **OK** (UI CreateActDialog, `operations.tsx:3970-3992`).
7. **Акт: подача/утверждение** → `POST /acts/{id}/transition` (`execution.py:243-307`): машина ACT (`workflows.py:189-209`), сервер пишет approved_by, amount>0 обязателен к APPROVED, sync Revenue (создание/аннулирование), ACT_STATUS_CHANGED + аудит → **OK** (generic PATCH — 409 ENDPOINT_ONLY). В БД: АКТ-2025-0044 APPROVED → Revenue ACTUAL 502 250 → finance-summary PRJ-2025-0031 actual.revenue сходится.
8. **Handover-проверка** → `POST /projects/{id}/handover-check` (`projects.py:1016`): 6 измерений (DOCUMENTATION 4 типа/EQUIPMENT/EXECUTION/APPROVALS/ISSUES/FINANCE), score, NOT_READY<60, события HANDOVER_READY/FAILED → **OK** (370 проверок в БД).
9. **Закрытие проекта** → transition/PATCH к COMPLETED через `enforce_project_closure_gate` (`closure_service.py:219-258`): блокеры (shortage OPEN, критические issues, missing docs CONTRACT/SPECIFICATION/ACT/AS_BUILT `truth_service.py:292-305`, отрицательная маржа, gates<60); override — 7 шагов (`closure.override`) → **OK** (COMPLETED 114 проектов; 57 override-записей).
10. **Договор COMPLETED** → completion gate: договор с проектом не закроется раньше проекта (`contracts.py:120-123`, `lifecycle_service.py:61-64`) → **OK**.

### 4.2. Таблица

| Шаг | UI | API | Логика | БД | Статус | Доказательство |
|---|---|---|---|---|---|---|
| Монтаж (ворота) | ExecutionView | POST /installed-equipment (CRUD+gates), /verify | BLOCKED/OVERRIDE_REQUIRED; verify→Issue | installed_equipment 40 | OK | execution_gate_service.py:65-101; execution.py:92-123 |
| WP переходы | OperationsView | POST /work-packages/{id}/transition | ворота IN_PROGRESS/COMPLETED (+override_reason) | work_packages 19 (COMPLETED 14) | OK | execution.py:19-89 |
| As-built сверка | диалог «Сверить» (`operations.tsx:3843`) | POST /as-built/{id}/check | truth-сверка; CHECKED/CONFLICT; дедуп | as_built_documents 1 CHECKED; аудит CHECK 3 | OK | execution.py:126-200 |
| As-built утверждение | — (кнопки нет) | POST /as-built/{id}/transition | CHECKED→APPROVED; ENDPOINT_ONLY | as_built APPROVED 0 | **OK backend / MISSING UI** | execution.py:203-240; lifecycle_service.py:106-113 |
| Акт создание | CreateActDialog | POST /acts | DRAFT; org/WP-валидация | acts 1 | OK | operations.tsx:3970-3992; execution.py (validate) |
| Акт подача/утверждение | карточка актов, переходы | POST /acts/{id}/transition | машина ACT; approved_by; amount>0; Revenue sync | АКТ-2025-0044 APPROVED; Revenue ACT 1 | OK | execution.py:243-307; workflows.py:189-209 |
| Handover | вкладка сдачи | POST /projects/{id}/handover-check | 6 измерений, score, пороги | handover_checks 370 | OK | projects.py:1016; truth_service.py:407-460 |
| Closure Gate | карточка проекта (closure-блок) | transition/PATCH COMPLETED; GET closure-override | структурные блокеры + override | COMPLETED 114; closure_override_records 57 | OK | closure_service.py:72-292 |

### 4.3. Вердикт: **PARTIAL**

Машины и ворота полные, финансовое следствие акта работает, closure gate закрыт на обоих путях. Рвётся на: (а) **UI-утверждение as-built** (APPROVED достижим только через API — пользовательский путь обрывается после сверки); (б) **семантических ворот перед актом**: связь WP ACCEPTED↔акт не enforced, проверка «поставки приняты/работы закрыты» перед APPROVED акта не введена (осознанное решение владельца, ROADMAP §15(3)), сумма APPROVED-акта остаётся редактируемой; (в) один `execution.update` на подачу и утверждение — разделения «подал/утвердил» нет; (г) сверка as-built не перечисляет отсутствующие позиции (MISSING/CHANGED не генерируются).

### 4.4. Разрывы цепочки

1. **MISSING UI: as-built approve** — `POST /as-built/{id}/transition` не вызывается из `operations.tsx` (grep: 0 вызовов; есть только `/as-built/${doc.id}/check` на строке 3843). Существующие as-built (1 шт.) не могут быть утверждены сотрудником без доступа к API.
2. **Акт без предварительных ворот**: APPROVED акта не требует CHECKED as-built / ACCEPTED поставок / COMPLETED WP (по коду `execution.py:273-283` проверяется только amount>0 и org). Связь `Act.work_package_id` есть (валидация принадлежности), но ACCEPTED-статус WP не проверяется.
3. **Разделение ролей**: DRAFT→SUBMITTED и SUBMITTED→APPROVED требуют одно право `execution.update` (workflows.py:202-204) — «сам утвердил свою подачу» легально.
4. **Сумма утверждённого акта редактируема** (Revenue синхронна, p15 фиксирует контракт) — коррекция через свободный PATCH, не через CORRECTION-запись.
5. **Closure override массовый**: 57 EXECUTED-записей при 114 COMPLETED — половина закрытий с блокерами; это легальный протокол, но процессно стоит сверить обоснования (записи хранят blockers_snapshot/reason).
6. **Обязательные документы**: closure требует наличия документов типов CONTRACT/SPECIFICATION/ACT/AS_BUILT, но не их статуса APPROVED (наличие файла ≠ утверждённая ИД).

### 4.5. Что требуется для полного прохождения

- Кнопка as-built approve в operations.tsx (backend готов, REQ-065/REQ-202, §15).
- Решения владельца (зафиксированы в §15/PILOT): ворота перед актом, раздельные права, заморозка суммы APPROVED, семантика «закрытие с исключением» (REQ-A026 A1: ни одного байпаса — override допустим, но обоснования стоит ревизовать).
- MISSING/CHANGED в as-built check (расширение сверки — REQ-065).

---

## 5. ЦЕПОЧКА 5 — КОНФЛИКТНАЯ: расхождение источников (spec/PO/delivery) → обнаружение → решение → история

### 5.1. Диаграмма шагов

1. **Источники расхождений** — четыре детектора:
   a. **Project Truth (деньги):** CONTRACT (SIGNED/ACTIVE/COMPLETED, value≠NULL) vs APPROVED_SPECIFICATION (позиции с ценами) → `resolve_facts` по рангам 10-70 (`source_priority.py:26-149`) → CONFLICT со стабильным conflict_id (sha256 сторон, `:52-68`), не схлопывается (`truth_service.py:253-283`) → **OK**.
   b. **Аудит поставки (количество/цена/срок):** ORDERED vs DELIVERED vs SPEC при receive/ручном аудите → 8 подстатусов + findings → Issue/Shortage (`delivery_audit_service.py:308+/236-305`) → **OK** (1 157 аудитов).
   c. **D-10 (заголовок PO vs Σ позиций):** `total-check` + предупреждение канона PO_TOTAL_MISMATCH (`procurement.py:227-255`; `finance_canon.py:336-337`) → **OK** (живой кейс PO-2025-0192, Δ −10 000).
   d. **As-built сверка:** SPEC vs INSTALLED vs as-built → EXTRA/CONFLICT (`execution.py:126-200`) → **OK**.
2. **Видимость** → вкладка Project Truth (конфликты с обеими сторонами, authoritative_value), Attention Center категория «UNRESOLVED-конфликты Truth» + DELIVERY_AUDIT/SHORTAGE/MARGIN/CLOSURE (`attention_service.py:61-390`), D-10 в карточке PO → **OK**.
3. **Решение (Truth)** → `POST /projects/{id}/truth/conflicts/{conflict_id}/resolve` (`projects.py:200-222`): chosen_source_type + reason≥5, `project.update`; `resolve_truth_conflict` → RESOLVED_BY_USER, идемпотентно, решение НЕ переписывает документы и НЕ меняет канон → append-only `project_truth_conflict_resolutions` → **OK код**; в живых данных **0 резолюций, 0 снимков** (см. разрывы).
4. **Решение (Shortage)** → POST /shortages/{id}/resolve (CANCEL_NEED/ADMIN_RESOLVE, reason≥10) → аудит RESOLVE + событие SHORTAGE_STATUS_CHANGED + закрытие системного Issue → **OK код**; 0 применений.
5. **Решение (Margin/Closure)** → override-протоколы (7 шагов) с запись в `override_records`/`closure_override_records` → **OK** (65/57 EXECUTED).
6. **История** → audit_logs (immutable, old→new, actor, request_id), append-only таблицы решений/снимков (`truth_snapshot_service.py:277-363`), история shortage-карточки из аудита (`supply.py:635-674`), timeline проекта (`projects.py:237-255`) → **OK** (32 585 записей аудита).
7. **Возврат решения в расчёты** → **BROKEN**: RESOLVED_BY_USER не влияет на финансовый канон/authoritative-значения в расчётах (нет financial override) — решение видно как атрибут конфликта, расчёты продолжают считать по рангу источников.

### 5.2. Таблица

| Шаг | UI | API | Логика | БД | Статус | Доказательство |
|---|---|---|---|---|---|---|
| Детекция Truth-конфликта | вкладка Truth + Attention Center | GET /projects/{id}/truth (чистое чтение) | resolve_facts, conflict_id, обе стороны | факт-условие: у 1 проекта есть SIGNED-договор с суммой и APPROVED-спецификация с ценами (47-ПО/2025 1 667 500 vs SPEC-0031 v5 973 700) | OK | truth_service.py:95-132,253-283; source_priority.py:107+ |
| Детекция D-10 | карточка PO | GET /purchase-orders/{id}/total-check | канон total=Σ; не выбирает молча | PO-2025-0192 (753 340/763 340/Δ−10 000, PARTIALLY_RECEIVED) | OK | procurement.py:227-255 |
| Детекция аудита поставки | карточка поставки/аудит | GET /deliveries/{id}/audit | 8 подстатусов, findings | delivery_audits 1157; SHORTAGE_DETECTED 908 | OK | delivery_audit_service.py:308+ |
| Детекция as-built | диалог сверки | POST /as-built/{id}/check | EXTRA/CONFLICT; snapshot позиций | as_built_items; CONFLICT-статус | OK | execution.py:126-200 |
| Решение Truth | диалог «Разрешить конфликт» (projects.tsx) | POST /truth/conflicts/{id}/resolve | reason≥5; идемпотентно; append-only | project_truth_conflict_resolutions **0**; snapshots **0** | OK код / **NOT VERIFIED процесс** | projects.py:200-222; truth_conflicts 22/22 (тесты) |
| Решение Shortage | ShortageResolveDialog | POST /shortages/{id}/resolve | машина SHORTAGE, reason≥10 | RESOLVE-аудитов 0; CANCELLED/RESOLVED_ADMIN 0 | OK код / не применялось | supply.py:703+ |
| Override-решения | margin/closure override диалоги | POST /quotes/{id}/margin-override; /projects/{id}/closure-override | 7 шагов, EXECUTED, snapshot блокеров | override_records 65; closure_override_records 57 | OK | quotes.py:833+; projects.py:749+ |
| История | timeline, карточки, admin-аудит | GET /audit-logs; GET /shortages/{id}; GET /truth/snapshots | immutable; append-only | audit_logs 32 585; outbox 19 621 PROCESSED | OK | projects.py:171-179,237-255 |
| Возврат решения в расчёты | — | — | financial override отсутствует | — | **BROKEN** | truth_service.py (канон не читает резолюции) |

### 5.3. Вердикт: **PARTIAL**

Обнаружение работает по всем четырём детекторам (и на живых данных есть конфликт-кандидат: договор 1 667 500 vs спецификация 973 700 на PRJ-2025-0031). Решение реализовано для shortage/маржи/closure (протоколы с историей), для Truth — endpoint готов и тестирован (22/22), но: (а) процесс ни разу не применён (0 резолюций/снимков); (б) решение пользователя **не возвращается** в финансовые расчёты — центральная концепция ТЗ «PROBLEM → RESOLUTION → AUTHORITATIVE VALUE» обрывается на регистрации решения; (в) сверка покрывает 2/8 групп источников (orders/deliveries/manual/AI не участвуют).

### 5.4. Разрывы цепочки

1. **Нет financial override от RESOLVED_BY_USER** — выбор пользователя фиксируется, но `compute_project_financials` и truth-расчёты его не читают (в коде нет ни одного обращения к `project_truth_conflict_resolutions` из канона) → конфликт «разрешён», а числа не изменились.
2. **0 снимков/0 резолюций в живой БД** — история решений формируется, но пуста; проверка «конфликт реально виден на демо-данных» — NOT VERIFIED статически (нужен ro-GET truth, см. §7).
3. **D-10 без процесса разрешения** — расхождение заголовка/позиций PO живёт предупреждением годами (решение владельца от 12.10 не исполнено механизмом).
4. **Сверка 2/8 групп источников** — цены заказов/поставок/ручных записей не сверяются с договором/спецификацией (это осознанное ограничение P1-1, но цепочка «spec/PO/delivery» в денежном выражении не полная).
5. **Attention Center показывает конфликт**, но действие — навигация (по дизайну); автоматического «напоминания о висящем конфликте» старше N дней нет.

### 5.5. Что требуется для полного прохождения

- REQ-A004 (P3 «Единая истина»: RESOLVED/CONFLICT/UNKNOWN с источниками — реализовано частично), REQ-126 (Truth derived — реализовано), REQ-003/REQ-018 (сравнение состояний и обратная трассировка — реализовано).
- Решения владельца: влияние RESOLVED_BY_USER на расчёты (financial override), расширение сверки на 8 групп (P1-1), процесс разрешения D-10, политика reopen.

---

## 6. ТОП-РАЗРЫВОВ (сводно, по влиянию на сквозной процесс)

| # | Разрыв | Цепочка | Уровень | Доказательство | Приоритет |
|---|---|---|---|---|---|
| 1 | SPEC→PO→DELIVERY связность в данных пуста (0/1109 po_items, 1/1019 delivery_items) — трассировка закупки до спецификации недоказуема на живых данных; link-spec не используется | 2, 5 | данные/процесс | ro-запрос; supply.py:500; projects.py:412 | P1 |
| 2 | Demand recalc не событийный — shortage/Issue/GAP устаревают между приёмкой и ручным пересчётом (единственный sync-пункт) | 2, 5 | backend | procurement.py:325-367; grep subscribers/scheduler — 0 | P1 |
| 3 | APPROVAL_REQUESTED не эмитится — согласующие не уведомляются при подаче (только SLA 48 ч); 404 PENDING-хвост | 1 | backend | subscribers.py:250-256; quotes.py:319-370 | P1 |
| 4 | As-built APPROVED недоступен из UI; акт без предварительных ворот и с одним правом на подачу/утверждение; MISSING/CHANGED не генерируются | 4 | frontend/семантика | operations.tsx (0 вызовов transition); execution.py:243-307 | P1 |
| 5 | RESOLVED_BY_USER не влияет на канон (нет financial override); 0 резолюций/снимков в живых данных; сверка 2/8 групп источников | 5 | backend/решение владельца | truth_service.py vs finance_canon.py (нет связи) | P1 |
| 6 | Договоры застревают в DRAFT (72/80); проект создаётся из не-SIGNED договора; внешняя доставка КП и авто-вход (почта/webhook→RFQ) отсутствуют | 1 | семантика/интеграции | contracts.py:153-226; scheduler.py:349-357 | P1-P2 |
| 7 | Хвост поставок RECEIVED(242)/INSPECTION(49) — осмотр не завершён; ручные shortage-решения не применялись (439 OPEN) | 2, 4 | данные/процесс | ro-запрос | P2 (F) |

---

## 7. NOT VERIFIED + МИНИМАЛЬНЫЕ БЕЗОПАСНЫЕ ТЕСТЫ (для следующего этапа)

| # | Что не подтверждено статически | Почему | Минимальный безопасный тест (read-only) |
|---|---|---|---|
| 1 | Живая детекция Truth-конфликта CONTRACT vs APPROVED_SPECIFICATION (карточка конфликта: стороны, conflict_id, authoritative_value, resolution_status=UNRESOLVED) | расчёт on-the-fly; статически не проверить без прогона; данных резолюций нет | `GET /api/v1/projects/{id}/truth` для PRJ-2025-0031 (ro-GET, ожидание: conflicts c entity=PROJECT_SCOPE_VALUE, source_a=CONTRACT 1 667 500, source_b=APPROVED_SPECIFICATION 973 700); контроль чистоты: счётчики audit/outbox до/после |
| 2 | Сквозная трассировка требования на живой цепочке (требование→КП→договор→проект→спецификация→закупка) | выборки батчевые, связки смешанные (25 quote_items с requirement_id, 12 spec_items с source_requirement_id — против 0/1109 po_items) | `GET /api/v1/rfqs/{rfq_id}/requirements/traceability` для RFQ-2025-0141 (ro-GET; ожидание: полная цепочка до спецификации, исполнение «не подтверждено») |
| 3 | Канон и предупреждения на живом проекте (REVENUE_UNPROVEN/PO_TOTAL_MISMATCH/recognized vs prepayments) | compute_project_financials не запускался в этом аудите | `GET /api/v1/projects/{id}/finance-summary` для PRJ-2025-0031 (ro-GET; ожидание: recognized=502 250, warnings без REVENUE_UNPROVEN; PO-2025-0192 → warning PO_TOTAL_MISMATCH) |
| 4 | Полная цепочка closure-состояния (closure gate поверх живого проекта: блокеры/override/effective_state) | evaluate_closure_gate не запускался | `GET /api/v1/projects/{id}` (dashboard/health) для активного проекта с OPEN-шортежами — ожидание closure.gate_status=BLOCKED + перечень блокеров (persist_check=False, чисто) |
| 5 | Поведение Attention Center на живых данных (8 категорий, дедуп, честные счётчики) | агрегат считался в тестах 31/31 на изолированном контуре | `GET /api/v1/attention/center` (ro-GET; ожидание: категории supply/margin/closure из живых данных, meta.excluded_categories по правам) |
| 6 | UI-путь LinkSpecDialog до конца (кандидаты→выбор→POST) | интерактивный клик на живом стенде запрещён (write) | покрытие уже есть: regression_spec_linking 30/30 на тех же эндпоинтах; при необходимости — прогон изолированной батареи вне живого стенда (ISOLATED_BASE), не на :3010 |

Все тесты — чистые GET (persist_check=False / read-only поверхности), не создают записей; допустимы к исполнению на живом стенде без violating контекста G-1 (проверка чистоты: сравнение счётчиков audit_logs/outbox_events/shortages до и после).

---

## 8. ПРИЛОЖЕНИЕ: ключевые факты живой БД (ro, 17.10.2026)

- **Цепочка 1 (живой пример):** лид `e769b1f9-…` → RFQ-2025-0141 (WON) → KP-2025-0087 (WON, 3 версии) → 47-ПО/2025 (ACTIVE, 1 667 500 ₽) → PRJ-2025-0031 (ACTIVE) → SPEC-0031 v5 (APPROVED, 6 позиций, Σ 973 700 ₽). Требования: 13 (6 APPROVED/7 MATCHED); quote_items с requirement_id — 25; specification_items с source_requirement_id — 12.
- **Статусы:** leads WON 87/97; clients «из лида» 49; rfqs WON 65 / IN_PROGRESS 37 / NEGOTIATION 23 / NEW 8; quotes APPROVED 263 / DRAFT 205 / SENT 122 / MARGIN_CHECK 64 / WON 2; contracts DRAFT 72 / ACTIVE 5 / COMPLETED 3; projects PLANNING 1253 / COMPLETED 114 / ACTIVE 27; approvals PENDING 404 / APPROVED 86.
- **Снабжение:** PR ORDERED 1087 / DRAFT 2 / CLOSED 1; PO SENT 147 / CONFIRMED 149 / PARTIALLY_RECEIVED 213 / RECEIVED 354 / CLOSED 242; deliveries ACCEPTED 370 / PARTIALLY_ACCEPTED 355 / RECEIVED 242 / INSPECTION 49 / EXPECTED 36; shortage OPEN 439 / CLOSED 180 / PARTIALLY_CLOSED 4; delivery_audits 1157; spec-связность 0/1109 и 1/1019.
- **Финансы:** Cost PURCHASE_ORDER/COMMITTED 290 (4 127 840 ₽); Cost DELIVERY/ACTUAL 158 (43 800 ₽); Cost MANUAL/ACTUAL 2 (82 000 ₽); Revenue ACT/ACTUAL 1 (502 250 ₽); Revenue CONTRACT/ACTUAL 1 (500 250 ₽); margin_checks 271; margin-overrides 65; closure-overrides 57.
- **Сдача:** acts 1 (АКТ-2025-0044 APPROVED 502 250 ₽, PRJ-2025-0031 ACTIVE); as_built 1 CHECKED; handover_checks 370; work_packages 19 (COMPLETED 14); installed_equipment 40 (INSTALLED 25 / VERIFIED 15).
- **Конфликты/история:** project_truth_snapshots 0; project_truth_conflict_resolutions 0; audit_logs 32 585; outbox_events 19 621 PROCESSED / 0 open; notifications 898 (APPROVAL 456 — все SLA-эскалации; ESCALATION 229; RULE_BLOCK 25).
- **Аудит ключевых действий:** quote TRANSITION 1245 / CREATE_VERSION 681 / SEND_TO_CLIENT 124 / SUBMIT_APPROVAL 91 / MARGIN_OVERRIDE 65; purchase_order CREATE 1105 / TRANSITION 1045; procurement_request TRANSITION 109; lead TRANSITION 124; client CONVERT_FROM_LEAD 49; contract CREATE_FROM_QUOTE 72 / TRANSITION 28; shortage AUTO_CLOSE 180 / AUTO_PROGRESS 10 / RESOLVE 0; as_built CHECK 3.

*Конец отчёта. Разрешённая запись за эту задачу: данный файл + append в worklog.md.*
