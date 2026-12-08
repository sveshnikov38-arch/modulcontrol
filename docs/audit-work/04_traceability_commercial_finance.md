# MODULCONTROL — МАТРИЦА СООТВЕТСТВИЯ ТЗ: КОММЕРЦИЯ И ФИНАНСЫ (Домены 1–3)

**trace:** 1a149bb5e527a2b1 · **субагент:** Task ID 2-a1 · **дата:** 2026-10-17 · **режим:** read-only аудит (код/БД ro, без запуска тестов).

**Домены:** 1. Входящие обращения и CRM (лиды, контакты, квалификация, конверсия). 2. RFQ, расчёты, коммерческие предложения (запрос→расчёт→КП→версии→маржа→согласование→отправка→история). 3. Финансы и защита маржи (плановая/committed/actual себестоимость, выручка, маржа, канон, журнал корректировок, запрет двойного учёта, пересчёты).

**Метод:** REQ взяты из `01_requirements_catalog.md` (§2.1 Часть 1, §2.2 Часть 2, §2.4 Часть 4, §2.5 Часть 5 — срез коммерции/финансов), `01b_requirements_catalog_part2.md` (PART 10 — rules/workflow по коммерции/финансам), `01c_requirements_addendum.md` (REQ-A продукт-контракта по коммерции/финансам, REQ-T финансовой целостности). Состояние «на 15.10» взято из `MASTER_SYSTEM_AUDIT_2026-10-15.md` (B.1, B.5, D.2, D.8) и сверено с текущим кодом 17.10 (файл:строки в каждой записи); живая БД — ro-сверки `sqlite3 file:...modulcontrol.db?mode=ro` (факты в записях «Доказательства»).

**Оговорка по тестам:** прогоны тестов запрещены режимом аудита (00_CONTEXT). «PASS» означает: PASS зафиксирован в источнике (RR/P0/FCI/G1R/артефакты `tests/artifacts/2026101x-*`), самостоятельного прогона в этой сессии не было — технически «PASS (reported) / NOT RUN здесь». Для каждого REQ указан источник результата.

**Смежные REQ, НЕ включённые в мою матрицу (границы):** REQ-003/005/018/026/028/043/067/080 (Issues/Evidence/Truth-трассировка — домен контроля), REQ-023/025 (Matching/Rules Engine — домены matching/rules), REQ-029/032/037/038/039/040 (workflow-движок/AI-режимы/события/UI-панели — соответствующие агенты), REQ-055/056/057 (договоры/проект — договорной агент), REQ-058 (change management), REQ-060…066 (закупки/поставки/исполнение — свои агенты), REQ-071…077 (уведомления/поиск/документы/интеграции), REQ-114…116/121…123/125…127/176…184 (БД-модель/архитектура — data-агент; финансовые/коммерческие таблицы оценены мною в объёме REQ-119/124), REQ-128…130/133…135/137…143 (API-контракты прочих контуров), REQ-184 (data integrity: «Quote below margin threshold без approval — нельзя» — покрыто моей записью REQ-053).

---

# РАЗДЕЛ 1. СВОДНАЯ ТАБЛИЦА

| REQ | Домен | Краткое название | Статус |
|---|---|---|---|
| REQ-001 | 1 | Объединение CRM+КП вокруг проекта | PARTIAL |
| REQ-006 | 1–2 | Коммерческий контур (11 областей) | IMPLEMENTED |
| REQ-014 | 1 | Аналитический контур (конверсия, причины проигрышей) | PARTIAL |
| REQ-016 | 1–3 | Сущности ядра (коммерческо-финансовый срез) | IMPLEMENTED |
| REQ-044 | 1–3 | 12 функциональных зон (COMMERCIAL, FINANCE) | IMPLEMENTED |
| REQ-046 | 1 | Lead: поля и 8 статусов | IMPLEMENTED |
| REQ-069 | 1 | Win/Lost, Client/Supplier Intelligence | PARTIAL |
| REQ-002 | 2 | Цепочка запрос→КП→финансовый результат | IMPLEMENTED |
| REQ-017 | 2 | CLIENT→RFQ→QUOTE→…→связи этапов | IMPLEMENTED |
| REQ-029 | 2 | Workflow Engine, настраиваемость | PARTIAL |
| REQ-047 | 2 | RFQ: 6 каналов создания + AI-обработка | PARTIAL |
| REQ-048 | 2 | Поиск пробелов + уточнения (clarification loop) | PARTIAL |
| REQ-049 | 2 | Матрица требований с источником | PARTIAL |
| REQ-050 | 2 | Equipment Intelligence: каталог/поиск/аналоги | PARTIAL |
| REQ-051 | 2 | Quote Builder | IMPLEMENTED |
| REQ-052 | 2–3 | Margin Control в КП | IMPLEMENTED |
| REQ-117 | 2 | Модель RFQ (rfqs) | IMPLEMENTED |
| REQ-119 | 2 | Модель КП с версиями и маржой | IMPLEMENTED |
| REQ-131 | 1 | Контурные API (leads/clients) | IMPLEMENTED |
| REQ-132 | 2 | Расчёт КП только на backend | IMPLEMENTED |
| REQ-195 | 2 | RFQ Workflow + qualification rules | PARTIAL |
| REQ-196 | 2–3 | Quote Workflow + блокировки + полосы согласования | PARTIAL |
| REQ-A001 | 1 | Позиционирование: не CRM, объём данных | IMPLEMENTED |
| REQ-A040 | 2 | Классификация требований — только вручную | IMPLEMENTED |
| REQ-A041 | 2 | Цикл уточнений append-only | IMPLEMENTED |
| REQ-A042 | 2 | Покрытие КП по доказанным связям | IMPLEMENTED |
| REQ-A043 | 2 | Политика готовности КП (WARN/BLOCK/OVERRIDE) | IMPLEMENTED |
| REQ-A044 | 2 | Re-extraction без разрыва связей | IMPLEMENTED |
| REQ-A045 | 2 | Сквозная трассировка требования | IMPLEMENTED |
| REQ-A003 | 2–3 | Ворота вместо «заборов после» (6 ворот) | IMPLEMENTED |
| REQ-A007 | 2–3 | Каталог W1–W12 (W1/W2/W8) | IMPLEMENTED |
| REQ-A020 | 2–3 | P2-кандидаты не начаты (запрет-требование) | IMPLEMENTED |
| REQ-013 | 3 | Финансовый контур (8 областей) | IMPLEMENTED |
| REQ-068 | 3 | Finance Module: план/факт + Margin Waterfall | PARTIAL |
| REQ-124 | 3 | Финансовые таблицы (budgets/costs/revenues) | IMPLEMENTED |
| REQ-136 | 3 | Finance API (+POST /costs с гардами) | IMPLEMENTED |
| REQ-191 | 3 | Правило Margin Guard (CREATE_APPROVAL/BLOCK) | IMPLEMENTED |
| REQ-053 | 3 | Margin Guard: пороги, блокировка, override | IMPLEMENTED |
| REQ-205 | 3 | Approval Engine (пример Quote) | PARTIAL |
| REQ-210 | 3 | Scheduled rules, Daily Control, финриски | PARTIAL |
| REQ-212 | 3 | Calculation Trace финансовых значений | PARTIAL |
| REQ-A004 | 3 | Project Truth: RESOLVED/CONFLICT/UNKNOWN | PARTIAL |
| REQ-A011 | 3 | Automation Level (пересчёт маржи, акт→REVENUE) | IMPLEMENTED |
| REQ-A046 | 3 | ACT Lifecycle → системный Revenue | PARTIAL |
| REQ-T004 | 3 | Неприкосновенный бизнес-канон | IMPLEMENTED |
| REQ-T019 | 3 | Повторная read-only сверка канона | IMPLEMENTED |
| REQ-A032 | 1–3 | Принципы измерения метрик (базлайн, из данных) | PARTIAL |
| REQ-A033 | 1–3 | 17 метрик пилота (M1–M17) | PARTIAL |

**Итого: 48 REQ — IMPLEMENTED 28, PARTIAL 20, MISSING 0, CONFLICT 0, NOT VERIFIED 0.** (Полный NOT VERIFIED не назначен ни одному REQ; отдельные непроверяемые аспекты помечены внутри записей.)

---

# РАЗДЕЛ 2. ДОМЕН 1 — ВХОДЯЩИЕ ОБРАЩЕНИЯ И CRM

### REQ-001 — Объединение CRM/анализа документов/УП/генерации КП вокруг проекта
- Требование: VERNO объединяет CRM, анализатор документов, управление проектами и генератор КП вокруг единой сущности «Проект».
- Источник: каталог 01_requirements_catalog.md:32-40 (ТЗ §1, ст. 11–17)
- Статус: PARTIAL
- Frontend: единый SPA с хэш-маршрутами commercial/projects/operations; лиды/RFQ/КП в одном разделе `src/components/mc/views/commercial.tsx:654,802,2574`; цепочка «лид→RFQ→КП→договор→проект» проходит через create-menu.tsx:215,311,557,575
- API: `POST /leads/{id}/transition` (app/api/v1/leads.py:36), `POST /contracts/from-quote` (app/api/v1/contracts.py), generic CRUD /leads|/rfqs|/quotes|/projects
- Backend: конверсия лида связывает цепочку — `app/services/lead_conversion_service.py:19-57` (клиент + перепривязка RFQ); трассировка требования до монтажа — `app/api/v1/rfqs.py:385`
- БД: leads 97 (87 WON), rfqs 133 (65 WON), quotes 658, projects 1397 — цепочка наполнена (ro, 17.10)
- Права: lead.update / quote.* / project.* (core/permissions.py)
- Автоматизация: WON лида → CLIENT_CREATED + перепривязка RFQ (lead_conversion_service.py:49-52)
- Тесты: tests/p15_pilot_trace.py — FULL CHAIN PASSED (reported; PC:37-40)
- Доказательства: (1) связка lead→rfq→quote→contract→project существует на FK-уровне (rfqs.lead_id, contracts.quote_id — models/commercial.py:81-97, projects.py:13-28); (2) acceptance-trace p15 подтверждает сквозной прогон; (3) объём CRM сужен против ТЗ по решению владельца
- Недостаток: ТЗ-объём «CRM» (полноценный CRM-контур) противоречит PC:25 «новой CRM нет — данные о клиентах/лидах ровно в объёме контура исполнения»; см. противоречие №6 в 01c (01c_requirements_addendum.md:881)
- Зависимости: REQ-046, REQ-017, REQ-A001
- Критерии готовности: решение владельца по объёму CRM; если объём PC утверждён — считать REQ удовлетворённым в границах PC

### REQ-006 — Коммерческий контур: 11 областей
- Требование: контур охватывает входящие запросы; ТЗ; спецификации; анализ потребностей; подбор оборудования; аналоги; расчёт стоимости; КП; контроль маржи; историю переговоров; контроль изменений предложения.
- Источник: каталог:82-90 (ТЗ §3, ст. 67–80)
- Статус: IMPLEMENTED
- Frontend: раздел «Коммерческий» — самый насыщенный, ~60 эндпоинтов (03_frontend_architecture.md:257,337); каталог+матчинг — catalog.tsx; КП-версии/diff — commercial.tsx:2472,3246
- API: /rfqs* (15 эндпоинтов, rfqs.py:65-774), /quotes* (16, quotes.py:65-949), /equipment/search|match|alternatives (equipment.py), generic clients/suppliers
- Backend: rfq_import.py:1-230 (Excel/email), runners.py:66-94 (gaps), domain/matching.py:54-150, domain/finance.py:64-87, margin_guard_service.py:54-111, quote_transition_service.py:46-115
- БД: requirements 13, equipment 1296, quotes 658, quote_versions 669, margin_checks 271 (ro)
- Права: rfq.read/update, quote.read/update/approve, requirement.update, equipment.* (permissions.py)
- Автоматизация: приёмка поставки/переходы — вне контура; внутри: пересчёт покрытия на лету, Margin Guard на каждом пути к APPROVED
- Тесты: regression_rfq_traceability 60/60, regression_rfq_hardening2 64/64 (RR:275,307 — reported)
- Доказательства: все 11 областей имеют рабочие связки UI→API→логика→БД; «история переговоров» реализована как версии КП+diff (quotes.py:287-318; QuoteDiffDialog commercial.tsx:2472); контроль изменений — SUPERSEDED прежних версий (quote_versions 28 SUPERSEDED в ro)
- Недостаток: —
- Зависимости: REQ-047…REQ-054, REQ-050
- Критерии готовности: полное покрытие подтверждено; остаются частные пробелы (см. REQ-047/048/049/050)

### REQ-014 — Аналитический контур: конверсия, причины проигрышей и др.
- Требование: аналитика: состояние проектов; эффективность продаж; скорость обработки запросов; конверсия; причины проигрышей; отклонения бюджета; эффективность поставщиков; типовые ошибки; повторяющиеся расхождения.
- Источник: каталог:162-170 (ТЗ §3, ст. 159–170)
- Статус: PARTIAL
- Frontend: AnalyticsView (operations.tsx:4176-4257) — read-only KPI; дашборд (dashboard.tsx:81-90)
- API: GET /analytics/dashboard|commercial|procurement (app/api/v1/dashboard.py; 03_frontend:168), GET /clients/{id}/analytics (clients.py:82)
- Backend: `analytics_service.commercial_analytics` — win_rate по лидам, loss_reasons из quotes.loss_reason (app/services/analytics_service.py:78-104); supplier_intelligence (138+), client_intelligence (276-350); budget_overrun в фактах правил — rule_engine.py:200-202
- БД: loss_reason пуст у всех LOST-КП (ro: 0 записей с loss_reason); quotes LOST в выборке есть (QUOTE_STATUSES содержит LOST, models/__init__.py:17)
- Права: соответствующие .read
- Автоматизация: «скорость обработки запросов» вычислима из статусов/аудита, отдельного расчёта нет
- Тесты: нет профильного набора
- Доказательства: (1) win_rate/loss_reasons считаются сервисом (analytics_service.py:93-104); (2) захват причины проигрыша при переходе LOST — quote_transition_service.py:89-91 (`quote.loss_reason = reason[:64]`); (3) intelligence-эндпоинты клиента/поставщика существуют
- Недостаток: «причины проигрышей» и «типовые ошибки» как закономерности (AI-анализ, ТЗ) не реализованы — только агрегация полей; loss_reason в живых данных не заполняется ни разу; скорость обработки запросов не считается
- Зависимости: REQ-069, REQ-078
- Критерии готовности: заполнение loss_reason при LOST в реальных данных + агрегатор причин/закономерностей; расчёт времени обработки RFQ

### REQ-016 — Сущности ядра (срез: Client, Contact, Lead, RFQ, Quote, QuoteItem, FinancialRecord, Budget, MarginSnapshot)
- Требование: ~45 связанных сущностей ядра; для моих доменов: клиенты/контакты/лиды/RFQ/КП/позиции КП/финансовые записи/бюджеты/снимки маржи.
- Источник: каталог:182-190 (ТЗ §5, ст. 225–289); полный срез — домен data-агента
- Статус: IMPLEMENTED
- Frontend: карточки клиентов/поставщиков catalog.tsx:930-1304; списки лидов/КП commercial.tsx:654,2574
- API: generic CRUD clients/leads/rfqs/quotes/budgets/costs/revenues (resources.py:618-950); /clients/{id}/contacts (clients.py:29)
- Backend: models/commercial.py (clients 13-25, client_contacts 28-37, leads 64-78, rfqs 81-97); models/quotes.py (quotes 13-31, quote_versions 34-51, quote_items 54-72, margin_checks 75-83); models/finance.py (budgets 13-30, costs 33-44, revenues 47-56)
- БД: 128 таблиц = 128 моделей (02_backend_architecture.md:55); ro-счётчики: clients 153, leads 97, quotes 658, quote_items 699, costs 450
- Права: каталог 108 прав (смежн. противоречие №4 01c)
- Автоматизация: MarginSnapshot ТЗ ≈ margin_checks + override_records (журналы оценки/исключений)
- Тесты: p1_8_foreign_keys (FK-целостность, reported)
- Доказательства: (1) каждая коммерческая/финансовая сущность ТЗ имеет модель+таблицу+API; (2) FinancialRecord разделён на costs/revenues со статусами PLANNED/COMMITTED/ACTUAL (models/finance.py:33-56); (3) contact-сущности есть (client_contacts/supplier_contacts)
- Недостаток: — (в моём срезе; полный список 45 сущностей — зона data-агента)
- Зависимости: REQ-119, REQ-124, REQ-115 (tenancy)
- Критерии готовности: сверка полного списка 45 сущностей — агент данных

### REQ-044 — 12 функциональных зон (COMMERCIAL, FINANCE, …)
- Требование: зоны DASHBOARD; COMMERCIAL (Leads, RFQ, Requirements, Quotes, Clients, Sales Analytics); …; FINANCE (Budgets, Costs, Revenue, Margin, Financial Risks); …
- Источник: каталог:464-472 (ТЗ Ч.2 §1, ст. 1251–1320)
- Статус: IMPLEMENTED
- Frontend: все зоны присутствуют: commercial.tsx (Leads/RFQ/Quotes/Approvals), operations.tsx:4075 (FinanceView), catalog.tsx (Clients), control.tsx (Issues/Risks), dashboard.tsx (03_frontend §4)
- API: состав эндпоинтов по зонам — 02_backend_architecture.md:86-117
- Backend: домены моделей 1:1 (commercial/quotes/finance/procurement/supply/execution…)
- БД: таблицы всех зон существуют и наполнены
- Права: зоны закрыты правами (rfq./quote./finance./…)
- Автоматизация: —
- Тесты: smoke 235/235 (PC/PPC — reported)
- Доказательства: (1) зона COMMERCIAL полностью живая (~60 вызовов API); (2) зона FINANCE существует — но только чтение в UI (operations.tsx:4075-4175; 03_frontend §6: «частичная»)
- Недостаток: FINANCE-зона read-only в UI: нет форм создания бюджетов/затрат/выручки (grep POST /budgets|/costs|/revenues в UI = 0; 03_frontend_architecture.md:262) — ввод только через API/generic
- Зависимости: REQ-068, REQ-136
- Критерии готовности: UI-формы ручного ввода финансовых фактов (или осознанное решение владельца «только API»)

### REQ-046 — Lead: 10 полей, 8 статусов
- Требование: Lead — первичное обращение: ID, дата, источник, клиент, контакт, тема, описание, ответственный, статус, связанные документы; статусы NEW, QUALIFICATION, IN_PROGRESS, QUOTATION, NEGOTIATION, WON, LOST, ARCHIVED.
- Источник: каталог:484-492 (ТЗ Ч.2 §6–7, ст. 1427–1463)
- Статус: IMPLEMENTED
- Frontend: LeadsTab (commercial.tsx:654): CRUD+переходы/удаление/архив (03_frontend:178); создание лида create-menu.tsx:215
- API: POST /leads/{id}/transition (leads.py:36-76); generic GET/POST/PATCH/DELETE /leads (resources.py)
- Backend: `Lead` — models/commercial.py:64-78: client_id, name (тема), description, external_ref (id внешней CRM), source, owner_user_id, status, priority, estimated_value, currency, probability, expected_close_date; LEAD_STATUSES = ровно 8 статусов ТЗ (models/__init__.py:15); машина LEAD — domain/workflows.py:11-24
- БД: leads 97: NEW 7, IN_PROGRESS 1, QUALIFICATION 1, WON 87, ARCHIVED 1 (ro) — воронка реально используется
- Права: lead.update на переход (leads.py:45); UI скрывает кнопки по can(lead.update) (commercial.tsx:659-660)
- Автоматизация: WON → автосоздание клиента + CLIENT_CREATED + перепривязка RFQ (lead_conversion_service.py:19-57); единая точка для /transition и PATCH (P0-8)
- Тесты: smoke (сценарии лида); ручной сценарий A–D DEMO_MODULE_AUDIT (B.1, MASTER_SYSTEM_AUDIT:55)
- Доказательства: (1) набор статусов 1:1 с ТЗ; (2) все 10 полей ТЗ покрываются полями модели (контакт — через client_id→client_contacts, документы — через documents entity_type/entity_id); (3) в живой БД воронка пройдена до WON 87 раз
- Недостаток: — (дедупликация дублей лидов/контактов ТЗ не требовала и отсутствует — см. дефициты)
- Зависимости: REQ-131, REQ-A001
- Критерии готовности: подтверждено

### REQ-069 — AI Analytics: win/loss, Client/Supplier Intelligence
- Требование: AI отвечает на 7 вопросов аналитики; Win/Loss по 7 причинам; Supplier Intelligence (7 метрик); Client Intelligence (9 метрик, вкл. конверсию и средний цикл сделки).
- Источник: каталог:714-722 (ТЗ Ч.2 §46–49, ст. 2250–2313)
- Статус: PARTIAL
- Frontend: карточки клиента/поставщика с вкладками аналитики (catalog.tsx:1002-1010,1298-1304); AnalyticsView (operations.tsx:4183-4184)
- API: GET /clients/{id}/intelligence|analytics (clients.py:71,82); GET /suppliers/{id}/… (suppliers.py); GET /analytics/commercial
- Backend: client_intelligence — win_rate по договорам (Contract.quote_id→Quote), средний чек, конверсия (analytics_service.py:276-350); supplier_intelligence (138+); «AI ищет закономерности» — не реализовано
- БД: ro: loss_reason пусто → Win/Loss-анализ без данных; contracts/quotes выборки есть
- Права: client.read / supplier.read
- Автоматизация: —
- Тесты: нет профильного набора
- Доказательства: (1) win_rate_percent/конверсия/средний чек считаются детерминированно (analytics_service.py:343-350); (2) словарь причин win_rate честно описан в ответе API (analytics_service.py:350); (3) AI-закономерности (7 вопросов ТЗ) отсутствуют — анализ детерминированный
- Недостаток: AI-часть (поиск закономерностей по причинам проигрышей/заменам/перерасходам) не реализована; средний цикл сделки из ТЗ — нет; данные причин проигрышей пусты
- Зависимости: REQ-014, REQ-078
- Критерии готовности: накопление loss_reason + механизм закономерностей (правила или AI-агент, встроенный в контур)

### REQ-131 — Контурные API: clients (+contacts/projects/quotes/issues/analytics), leads (+transition)
- Требование: контурные API клиентов и лидов согласно контракту ТЗ.
- Источник: каталог:1310-1319 (ТЗ Ч.5 §5.13)
- Статус: IMPLEMENTED
- Frontend: catalog.tsx:1002-1010 (вкладки контактов/проектов/КП/проблем/аналитики карточки клиента); commercial.tsx:663-677 (лиды)
- API: GET /clients/{id}/contacts|projects|quotes|issues|intelligence|analytics (app/api/v1/clients.py:29-94); POST /leads/{id}/transition (leads.py:36); generic CRUD обоих ресурсов
- Backend: эндпоинты на живых выборках, org-фильтрация
- БД: ro: clients 153, client_contacts >0, leads 97
- Права: client.read/lead.read… (permissions.py)
- Автоматизация: transition-эндпоинт лида с машиной LEAD (leads.py:50-54)
- Тесты: smoke
- Доказательства: (1) все перечисленные в REQ подресурсы клиента реализованы; (2) leads transition с проверкой машины + конверсией WON
- Недостаток: создание/редактирование клиента через UI отсутствует (grep POST /clients в src = 0; 03_frontend §12 п.7) — API есть, замкнутость коммерческого цикла в UI нарушена (клиент появляется только через конверсию лида/seed)
- Зависимости: REQ-046, REQ-016
- Критерии готовности: UI-создание клиента (или утверждение владельцем пути «только через лид»)

### REQ-A001 — Позиционирование PC: «не CRM», данные о клиентах/лидах в объёме контура
- Требование: MODULCONTROL — операционный слой для технических продаж и поставок; НЕ новая CRM: данные о клиентах/лидах — ровно в объёме, нужном контуру исполнения; automated_actions:false.
- Источник: 01c_requirements_addendum.md:36-44 (PC, ст. 11–29)
- Статус: IMPLEMENTED
- Frontend: минимальный CRM-объём: лиды/клиенты/контакты без маркетинговых функций; лендинг честно описывает продукт (landing/*)
- API: только сущностные CRUD + переходы; внешней CRM-синхронизации нет (см. D.5: коннекторы Bitrix24/amoCRM кодом есть, не подключены — MASTER_SYSTEM_AUDIT:196)
- Backend: объём данных лида ограничен коммерчески значимыми полями (models/commercial.py:64-78); external_ref под будущую CRM-интеграцию
- БД: —
- Права: —
- Автоматизация: automated_actions:false подтверждается AI-границами (12 read/calculate tools; D.4 — MASTER_SYSTEM_AUDIT:193)
- Тесты: e2e_p1_7_security (права/изоляция, reported)
- Доказательства: (1) CRM-функциональность ограничена ровно контуром (лид→RFQ→КП→договор); (2) внешние интеграции CRM не активированы (integrations DISCONNECTED); (3) принцип закреплён контрактом PRODUCT FREEZE
- Недостаток: —
- Зависимости: REQ-001, REQ-046
- Критерии готовности: подтверждено (объём — контрактный)

### REQ-A032 — Принципы измерения метрик (базлайн до системы; данные из системы, не из памяти; без выдуманных KPI)
- Требование: базлайн для каждой метрики; метрики из audit_logs/статусов/финансовых записей; цели с клиентом; отчёт без ретуши.
- Источник: 01c_requirements_addendum.md:354-362 (PVM, ст. 10–16, 77–97)
- Статус: PARTIAL
- Frontend: — (метрики не визуализированы отдельным экраном)
- API: исходные данные доступны: /audit-logs, /analytics/*, финансовые эндпоинты
- Backend: все 17 метрик вычислимы из системных источников (статусы+временные метки, margin_checks/quote_send_checks, canon)
- БД: ro: audit_logs 32 585, margin_checks 271, quote_send_checks 367 — «данные из системы» есть
- Права: —
- Автоматизация: агрегатора M1–M17 нет — расчёт ручной по сырым данным
- Тесты: —
- Доказательства: (1) техническая база для «данных из системы» полная; (2) таблица базлайна с клиентом не заполнена (условие C4 — PGG, вне системы); (3) M3/M5 без агрегатора
- Недостаток: ни одна метрика M1–M17 не собирается готовым агрегатором; базлайн клиента отсутствует (не начат реальный пилот)
- Зависимости: REQ-A033
- Критерии готовности: заполнение §6 PVM с клиентом на старте пилота; при необходимости — сервис агрегации метрик

### REQ-A033 — 17 метрик пилота M1–M17
- Требование: M1 время обработки запроса; M2 время подготовки КП; M3 ручные операции; M4 несоответствия (срабатывания ворот); M5 уточнения; … M13 влияние изменений на маржу; M14–M17 плановая/текущая маржа, variance, стоимость отклонений.
- Источник: 01c_requirements_addendum.md:364-372 (PVM, ст. 20–73; PS:133)
- Статус: PARTIAL
- Frontend: —
- API: M4: margin_checks/quote_send_checks/CONFLICT-truth/shortages — все журналы существуют; M14–M16: GET /projects/{id}/margin (canon; planned/current/variance), M17: override_records + closure_override_records
- Backend: канон отдаёт planned/current/actual/forecast + variance-компоненты (finance_canon.py:66-115; finance_api.py:158-199); M1/M2 вычислимы из истории статусов + audit_logs
- БД: ro: margin_checks 271 (BLOCKED 197) — M4 наполняется; override_records 65 EXECUTED — M17 частично; costs/revenues статусы корректны
- Права: —
- Автоматизация: пересчёт CURRENT-маржи — на лету (canon); остальное — ручной расчёт
- Тесты: regression_financial_canon (M14–M16-базис; reported 82/82 — MASTER_SYSTEM_AUDIT B.5:111)
- Доказательства: (1) источники всех 17 метрик существуют в системе; (2) M14–M16 считаются каноном в одной формуле во всех точках UI (проект FinanceTab — projects.tsx:1909-2035); (3) M13 (дельта маржи CR до/после APPLY) — change_impact_service считает финансовое влияние (B.2:77)
- Недостаток: агрегатора/отчёта по M1–M17 нет; M1–M3/M5 требуют ручных выборок; M17 «стоимость несоответствий/переделок» — не считается
- Зависимости: REQ-A032, REQ-A011
- Критерии готовности: шаблон §6 заполнен по реальному прогону; для автоматизации — сервис value-metrics

---

# РАЗДЕЛ 3. ДОМЕН 2 — RFQ, РАСЧЁТЫ, КОММЕРЧЕСКИЕ ПРЕДЛОЖЕНИЯ

### REQ-002 — Цепочка «Запрос клиента → … → финансовый результат»
- Требование: система понимает взаимосвязь всех звеньев: запрос → требования → КП → договор → проект → … → финансовый результат.
- Источник: каталог:42-50 (ТЗ §1, ст. 19–21)
- Статус: IMPLEMENTED
- Frontend: traceability-диалог требования (RequirementTraceDialog, commercial.tsx:1744); карточка проекта с 14 табами (projects.tsx)
- API: GET /rfqs/{id}/requirements/traceability (rfqs.py:385-399) — требование→КП→договор→проект→спецификация→заявка/PO→поставка→монтаж
- Backend: FK-цепочка lead→rfq→quote→contract→project→specification→procurement (models/*); requirement_coverage_service.py:143+ (связи только доказанные)
- БД: p15_pilot_trace FULL CHAIN (reported); в живой БД цепочки наполнены (rfqs 133, contracts, projects 1397)
- Права: rfq.read и далее по цепочке
- Автоматизация: build_truth_traceability дополняет строки requirements (REQ-A045)
- Тесты: regression_rfq_traceability 60/60 (RR:275 — reported)
- Доказательства: (1) каждый переход — реальный FK с валидацией org; (2) трассировка возвращает цепочку с честными «не подтверждено» на разрывах (REQ-A045); (3) acceptance-trace контракта
- Недостаток: —
- Зависимости: REQ-017, REQ-A045
- Критерии готовности: подтверждено

### REQ-017 — Центральная цепочка CLIENT→RFQ→REQUIREMENT→QUOTE→CONTRACT→PROJECT→…, связи сохраняются
- Требование: каждый этап сохраняет связь с предыдущими.
- Источник: каталог:192-200 (ТЗ §6, ст. 293–334)
- Статус: IMPLEMENTED
- Frontend: карточка проекта → DealLinkCard, договор из КП (create-menu.tsx:557-575)
- API: POST /contracts/from-quote (contracts.py), POST /quotes c requirement-связями (quotes.py:111-225)
- Backend: quotes.requirement_id валидируется (org+RFQ — B.1:64); contracts.quote_id; projects FK-набор
- БД: ro: contract-связи и quote_items.requirement_id присутствуют (quote_items 699)
- Права: contract.create и т.п.
- Автоматизация: approve КП пиннит версию (approvals.py:108-141)
- Тесты: p15_pilot_trace; smoke
- Доказательства: (1) связность «не теряется»: покрыто traceability-эндпоинтом всей цепочки; (2) P1-5 пиннинг версии при approve защищает связь КП↔согласование
- Недостаток: —
- Зависимости: REQ-002, REQ-054
- Критерии готовности: подтверждено

### REQ-029 — Workflow Engine: настраиваемые переходы (пример RFQ-цепочки)
- Требование: переходы между этапами (пример NEW RFQ → … → COMPLETED); workflow настраиваемый, процессы компаний различаются.
- Источник: каталог:312-320 (ТЗ §16, ст. 707–748)
- Статус: PARTIAL
- Frontend: StatusMenu — зеркало машин (commercial.tsx:47-48 и др.; «сервер всё равно проверяет»)
- API: /{entity}/{id}/transition для 16 машин; GET /workflows (read-only в UI)
- Backend: WORKFLOW_DEFINITIONS — 16 статус-машин в коде (app/domain/workflows.py:11-240); can_transition/assert_transition (259-294)
- БД: таблицы workflows/workflow_instances/workflow_transitions существуют, но 0 строк (ro; 02_backend_architecture.md:30) — декларативный движок не используется
- Права: per-transition permissions (напр. quote.approve на WON)
- Автоматизация: transition-requirements (permission) проверяются в каждом сервисе
- Тесты: po_transitions 49/49, acts_lifecycle 34/34, p0_integrity 226/226 (reported)
- Доказательства: (1) все машины детерминированы и защищены (байпасы закрыты P0-8/A1-фикс); (2) RFQ-цепочка ТЗ воспроизведена в машине RFQ (workflows.py:25-38)
- Недостаток: «настраиваемый workflow» (без кода, per-company) не реализован: определения захардкожены в Python; таблицы workflows пустые; смена процессов = изменение кода
- Зависимости: REQ-196, REQ-213 (organization customization)
- Критерии готовности: движок определений в БД + миграция машин; либо осознанное решение владельца «машины в коде до P2»

### REQ-047 — RFQ: 6 способов создания + AI RFQ Processing (7 шагов)
- Требование: создать RFQ: вручную; из email; из документов; из Lead; импорт Excel; API. AI-обработка: CLASSIFY→EXTRACT→STRUCTURE→MATCH→VALIDATE→GAPS→QUESTIONS; определение 10 атрибутов запроса.
- Источник: каталог:494-502 (ТЗ Ч.2 §8–9, ст. 1467–1513)
- Статус: PARTIAL
- Frontend: RfqsTab + импорт Excel + paste-text + AI-анализ + извлечение требований (commercial.tsx:802-1563; 03_frontend:179-183)
- API: POST /rfqs/import-excel (rfqs.py:65), /from-email (117), /{id}/analyze (186), /requirements/extract (427), /requirements/{rid}/match (400); generic POST /rfqs (manual/API)
- Backend: rfq_import.py (Excel/email-парсер); document_extractor (извлечение из загруженных документов, PDF/DOCX/XLSX текстовые); runners.py:66-94 RFQ_ANALYZER (gaps+questions+рекомендация QUOTATION/CLARIFICATION); matching_service
- БД: rfqs.source_channel EMAIL/UPLOAD/LEAD/IMPORT/API/MANUAL (models/commercial.py:93); ro: rfqs 133
- Права: rfq.create/update, requirement.update
- Автоматизация: авто-приём email ВЫКЛЮЧЕН (email_connector:false — PPC:41, PILOT RESTRICTED); анализ — по кнопке; дедуп писем sha256 (integrations.py:429-451)
- Тесты: regression_rfq_traceability 60/60; hardening2 64/64 (reported)
- Доказательства: (1) все 6 каналов существуют механически; (2) из email — по кнопке (POST /rfqs/from-email) без расписания поллинга (scheduler.py — нет задачи почты; B.1:57); (3) AI-контур — детерминированные правила (mock-провайдер; D.4), «10 атрибутов» покрываются частично (позиции/количество/параметры — да; место поставки/условия — не извлекаются)
- Недостаток: авто-ingestion→RFQ отсутствует (объявленное ограничение пилота); AI-обработка = правила, не LLM-контур 7 шагов; полнота извлечения атрибутов ограничена
- Зависимости: REQ-048, REQ-135, REQ-A018 (ограничения пилота)
- Критерии готовности: расписание почтового поллинга + обработчик InboxEvent; включение реального провайдера (решение владельца, PGG S12)

### REQ-048 — Поиск пробелов + Generate Clarification + ответ обратно в RFQ
- Требование: находить недостающие параметры, предлагать готовые вопросы; AI создаёт черновик письма, пользователь проверяет и отправляет; ответ клиента загружается обратно и связывается с запросом.
- Источник: каталог:504-512 (ТЗ Ч.2 §10–11, ст. 1517–1549)
- Статус: PARTIAL
- Frontend: ClarificationForm/AnswerDialog (commercial.tsx:2244+); CANCEL-действие (RR §13)
- API: GET/POST /rfqs/{id}/clarifications (rfqs.py:602,648); POST /rfqs/clarifications/{id}/action (711) — APPROVE/SEND/CANCEL
- Backend: RFQ_ANALYZER формирует gaps+questions (runners.py:66-94); clarification_requests DRAFT→APPROVED→SENT→ANSWERED/CANCELLED + clarification_answers append-only (models/commercial.py:137-167); ответ возвращает требование CLARIFICATION→EXTRACTED
- БД: ro: clarification_requests 1 (ANSWERED), clarification_answers 0 — контур живой, но почти не использовался
- Права: requirement.update
- Автоматизация: дедуп ручных вопросов 409 по (requirement_id, question) среди открытых; CANCEL/ANSWER детерминированно меняют статусы (REQ-A041)
- Тесты: hardening2 64/64 (сценарии 5–7: цикл с историей и дедупом — RR:307, reported)
- Доказательства: (1) append-only ответы + дедуп + статусы ТЗ (вкл. CANCEL) реализованы; (2) SEND — фиксация без SMTP (PILOT LIMITATIONS, честно); (3) черновик письма от AI (Clarification Agent) не встроен — только generic /ai/analyze (B.1:59, D.4:193)
- Недостаток: переанализ после ответа не автоматизирован (менеджер перезапускает анализ вручную); AI-черновик письма отсутствует; SEND без SMTP
- Зависимости: REQ-047, REQ-A041
- Критерии готовности: встроить CLARIFICATION_AGENT в контур RFQ + авто-переанализ по ответу; SMTP — после пилота

### REQ-049 — Матрица требований: значение / источник / статус
- Требование: для каждого RFQ матрица требований; каждое значение имеет источник.
- Источник: каталог:514-522 (ТЗ Ч.2 §12, ст. 1552–1564)
- Статус: PARTIAL
- Frontend: RequirementCard с source/confidence; вкладка требований RFQ (commercial.tsx:966-1563)
- API: GET /rfqs/{id}/requirements (rfqs.py:203-273) — требования с source_document_id/version_id, confidence
- Backend: `requirements` (models/commercial.py:100-120: confidence, source_document_id/version_id, matched_equipment_id); `requirement_parameters` — отдельная таблица параметров (123-134); классификация — только человеком (REQ-A040)
- БД: ro: requirements 13, requirement_parameters 0 — параметрическая матрица не наполнялась
- Права: rfq.read
- Автоматизация: lineage документа при извлечении (document_extractor)
- Тесты: hardening2 (lineage-сценарии 1–5, reported)
- Доказательства: (1) источник (документ/версия) и confidence у каждого требования; (2) статусы требований UNKNOWN→APPROVED с машиной (rfqs.py:363)
- Недостаток: «матрица параметров» (значение/источник по каждому параметру, как в примере ТЗ) фактически не используется: requirement_parameters пуста; источник на уровне документа есть, на уровне параметра — механика есть, данных нет
- Зависимости: REQ-047, REQ-117
- Критерии готовности: наполнение параметров при реальном пилоте (процессная активность, не код)

### REQ-050 — Equipment Intelligence: каталог, поиск, аналоги
- Требование: центральный каталог (15 полей), поиск 6 типов (вкл. естественный язык), альтернативы 5 классификаций; запрет «допустимой замены по похожести».
- Источник: каталог:524-532 (ТЗ Ч.2 §13–15, ст. 1567–1625)
- Статус: PARTIAL
- Frontend: EquipmentTab CRUD + импорт Excel/CSV (staging→confirm) + EquipmentAlternativesDialog (catalog.tsx)
- API: GET /equipment/search (equipment.py), POST /equipment/match, GET/POST /equipment/{id}/alternatives, POST /equipment-alternatives/{id}/approve (approve — только человек)
- Backend: equipment + equipment_parameters + equipment_alternatives (ORIGINAL..UNKNOWN, approved_by — models/equipment.py:30-69) + supplier_offers + supplier_price_history; matching: normalize_article (омоглифы), score артикул 0.99/серия 0.82/производитель 0.55 (domain/matching.py:54-150)
- БД: ro: equipment 1296, alternatives >0, price_history — append-only
- Права: equipment.approve_alternative — OWNER/ADMIN (PRM:31-42)
- Автоматизация: матчинг вызывается из pipeline/extract; confidence-уровни ТЗ §11 (95-100 HIGH…)
- Тесты: regression_truth_matching_strictness 15/15 (reported; запрет связывания по описанию — domain/truth.py:11-75)
- Доказательства: (1) каталог со всеми полями ТЗ (цены/поставщики/сроки/аналоги/история); (2) аналоги требуют явного approve человеком; (3) поиск по артикулу/названию/производителю/параметрам/тексту
- Недостаток: поиск «естественным языком» (NL-запрос из ТЗ) отсутствует — только полевой/подстрочный; UOM не сравнивается при матчинге (риск мисматча единиц — B.1:61)
- Зависимости: REQ-023, REQ-062
- Критерии готовности: NL-поиск (AI-слой) — P2; UOM-сравнение в score

### REQ-051 — Quote Builder: КП из RFQ, 9 компонентов позиции
- Требование: КП создаётся на основе RFQ; позиции: оборудование, количество, закупочная цена, доп. расходы, наценка, продажная цена, скидка, итог, маржа.
- Источник: каталог:534-542 (ТЗ Ч.2 §16, ст. 1628–1642)
- Статус: IMPLEMENTED
- Frontend: CreateQuoteDialog + QuoteFromRequirementsDialog + NewVersionDialog (commercial.tsx:3157,3246)
- API: POST /quotes/{id}/versions (quotes.py:111-225) — создание версии с позициями (валидация requirement_id: org+RFQ)
- Backend: QuoteItemCalc: real_cost=(BUY+LOGISTICS+OTHER)×qty, base_sale=buy×(1+markup), sale=base−discount (domain/finance.py:16-44); quote_items хранит все 9 компонентов (models/quotes.py:54-72)
- БД: quote_items 699 (ro)
- Права: quote.create/update
- Автоматизация: расчёт агрегатов при создании версии (calculate)
- Тесты: smoke
- Доказательства: (1) 9 компонентов позиции 1:1; (2) КП создаётся из требований (QuoteFromRequirementsDialog → позиции с requirement_id)
- Недостаток: —
- Зависимости: REQ-052, REQ-132
- Критерии готовности: подтверждено

### REQ-052 — Margin Control: REAL COST и 5 показателей маржи
- Требование: BUY+LOGISTICS+OTHER=REAL COST; SALE−REAL COST=GROSS PROFIT; показать абсолютную прибыль, % маржи, изменение к предыдущей версии, влияние скидки, влияние закупочной цены.
- Источник: каталог:544-552 (ТЗ Ч.2 §17, ст. 1646–1669)
- Статус: IMPLEMENTED
- Frontend: маржа/пороги/статус в карточке КП; QuoteDiffDialog (commercial.tsx:2472)
- API: POST /quote-versions/{id}/calculate (quotes.py:226), /margin-check (237), GET /quotes/{id}/diff (287)
- Backend: calculate_quote → subtotal/discount/cost/margin/margin_percent/total (domain/finance.py:64-75); MarginCheck-журнал (models/quotes.py:75-83); канон kind QUOTE_VERSION_MARGIN (finance_canon.py:66+)
- БД: ro: margin_checks 271: OK 73 / WARNING 1 / BLOCKED 197 — контроль активно работал
- Права: quote.read/update
- Автоматизация: margin-check при создании версии и на каждом пути к APPROVED (quote_transition_service.py:63-68)
- Тесты: regression_financial_canon 82/82 (canon; reported — MASTER_SYSTEM_AUDIT B.5:111)
- Доказательства: (1) все 5 показателей рассчитываются backend'ом; (2) diff версий показывает изменения позиций/цен/скидок (quotes.py:287-318); (3) журнал проверок маржи доказуем
- Недостаток: — (агрегированная дельта маржи между версиями выводится через diff; отдельного KPI «изменение маржи v1→v2» нет — покрытие через diff считаю достаточным)
- Зависимости: REQ-053, REQ-054
- Критерии готовности: подтверждено

### REQ-117 — Модель RFQ (rfqs: lead_id, client_id, number, status, priority, deadline, owner, source_channel)
- Требование: схема БД RFQ по контракту ТЗ Ч.4.
- Источник: каталог:1168-1177 (ТЗ Ч.4 §4.4)
- Статус: IMPLEMENTED
- Frontend: RfqsTab (commercial.tsx:802)
- API: generic /rfqs + 15 специализированных (rfqs.py)
- Backend: `Rfq` (models/commercial.py:81-97): lead_id, client_id, number, title, status, priority, deadline, owner_user_id, source_channel + SoftDelete; документы — через documents entity-связь
- БД: ro: rfqs 133; source_channel заполнен при импортах
- Права: rfq.*
- Автоматизация: машина RFQ (workflows.py:25-38)
- Тесты: p0_integrity (generic-гарды)
- Доказательства: (1) все поля ТЗ присутствуют; (2) RFQ Documents поддерживаются через entity_type/entity_id + document_versions
- Недостаток: —
- Зависимости: REQ-046, REQ-049
- Критерии готовности: подтверждено

### REQ-119 — Модель КП: версионируемость, маржа, позиции
- Требование: quotes/quote_versions (number, status, currency, valid_until, subtotal, discount, cost, margin, margin_percent…), позиционная модель.
- Источник: каталог:1188-1197 (ТЗ Ч.4 §4.6)
- Статус: IMPLEMENTED
- Frontend: QuotesTab + версии + diff (commercial.tsx:2574-3344)
- API: GET/POST /quotes/{id}/versions; GET /quote-versions/{id}/items
- Backend: `Quote` (статусы DRAFT..WON/LOST, агрегаты, loss_reason — models/quotes.py:13-31); `QuoteVersion` (UNIQUE quote+version; статусы DRAFT/CALCULATED/APPROVAL_REQUIRED/APPROVED/SENT/SUPERSEDED — 34-51); `QuoteItem` (54-72)
- БД: ro: quotes 658, quote_versions 669 (APPROVED 371 / SUPERSEDED 28), quote_items 699
- Права: quote.*
- Автоматизация: прежние APPROVED→SUPERSEDED при новой версии; PENDING-согласования→CANCELLED (B.1:64)
- Тесты: e2e_p1_5_quote_approval_version (пиннинг версии, reported)
- Доказательства: (1) версионируемость полная с историей; (2) агрегаты маржи на версии — база Margin Guard
- Недостаток: —
- Зависимости: REQ-054, REQ-052
- Критерии готовности: подтверждено

### REQ-132 — Quote Calculation: расчёт только на backend
- Требование: POST /quote-versions/{id}/calculate; расчёт выполняется backend'ом, расчёту frontend не доверять.
- Источник: каталог:1320-1329 (ТЗ Ч.5 §5.18)
- Статус: IMPLEMENTED
- Frontend: UI отображает агрегаты с сервера (commercial.tsx:2621-2629)
- API: POST /quote-versions/{version_id}/calculate (quotes.py:226-236); /margin-check (237)
- Backend: calculate_quote — «Расчёт выполняется ТОЛЬКО backend'ом (ТЗ 5.18)» (app/domain/finance.py:64-65); Decimal ROUND_HALF_UP (5-13)
- БД: агрегаты версий хранятся на QuoteVersion (quote_versions 669)
- Права: quote.update
- Автоматизация: пересчёт при мутациях версий
- Тесты: regression_financial_canon (QUOTE_VERSION_MARGIN-сценарии; reported)
- Доказательства: (1) эндпоинт и формулы — backend-only; (2) UI не содержит копии формул (проверка: формулы маржи в src не дублируются; зеркала — только статусы машин)
- Недостаток: —
- Зависимости: REQ-051, REQ-052
- Критерии готовности: подтверждено

### REQ-195 — RFQ Workflow: машина + qualification rules + clarification workflow
- Требование: NEW→QUALIFICATION→IN_PROGRESS→CLARIFICATION→QUOTATION→NEGOTIATION→WON/LOST; qualification rules (deadline < min_prep → warning; позиций 0 → INCOMPLETE_RFQ; blacklist → BLOCK_RFQ); Clarification Request (question, reason, source, affected_requirement, priority) с EDIT→APPROVE→SEND.
- Источник: 01b_requirements_catalog_part2.md:117-126 (ТЗ Ч.10 §10.20–10.23, ст. 19635–19745)
- Статус: PARTIAL
- Frontend: переходы RFQ + уточнения (commercial.tsx:802-2329)
- API: POST /rfqs/{id}/transition (rfqs.py:156); /clarifications* (602-774)
- Backend: машина RFQ точно по ТЗ, вкл. CLARIFICATION↔IN_PROGRESS/QUOTATION и NEGOTIATION→WON (quote.approve) (domain/workflows.py:25-38); qualification rules ТЗ (deadline/blacklist/INCOMPLETE_RFQ) — НЕ реализованы (grep blacklist|minimum_preparation|INCOMPLETE_RFQ по app/ = 0)
- БД: ro: rfqs по статусам NEW 8 / IN_PROGRESS 37 / NEGOTIATION 23 / WON 65 — машина живая
- Права: rfq.update; quote.approve на NEGOTIATION→WON
- Автоматизация: рекомендация CLARIFICATION/QUOTATION из RFQ_ANALYZER (runners.py:76); Clarification Request с question/reason/source/affected_requirement — реализовано (clarification_requests)
- Тесты: hardening2 64/64 (уточнения); traceability 60/60 (reported)
- Доказательства: (1) статусная машина 1:1 с ТЗ; (2) clarification-подпуть реализован append-only
- Недостаток: qualification-правила отсутствуют (deadline/blacklist/пустой RFQ); «данных достаточно → QUOTATION» — авто-переход не реализован (рекомендация без действия)
- Зависимости: REQ-048, REQ-029
- Критерии готовности: 3 qualification-правила как правила Rules Engine (sys-набор) с действиями WARNING/ISSUE/BLOCK

### REQ-196 — Quote Workflow: машина + блокировки отправки + полосы согласования
- Требование: DRAFT→CALCULATED→MARGIN_CHECK→APPROVAL_REQUIRED→APPROVED→SENT→NEGOTIATION→WON/LOST; блокировки (missing items, invalid price, negative margin, expired supplier quote, missing approval); полосы: ≥25% без согласования; 18–25% manager; 10–18% director; <10% blocked (настройки организации).
- Источник: 01b_requirements_catalog_part2.md:127-136 (ТЗ Ч.10 §10.24–10.26, ст. 19750–19807)
- Статус: PARTIAL
- Frontend: StatusMenu зеркала + SendQuoteDialog + MarginOverrideDialog (commercial.tsx:2329,3021)
- API: POST /quotes/{id}/transition (quotes.py:65); /submit-approval (373); /send (508) с enforce_send_checklist
- Backend: машина QUOTE 1:1 (workflows.py:39-51); блокировки: negative margin (Guard BLOCKED), missing items/checklist FAIL (quote_send_checklist_service.py:16-33), missing approval (переход только через машину); полосы 25/18/10 с разными согласующими — НЕ реализованы: один пороговый пары (18/10) и одно право quote.approve
- БД: ro: quotes статусы покрывают всю машину (DRAFT 205 … WON 2); approval_requests 497 (PENDING 404 — legacy-хвост непиннутых, B.2:78)
- Права: quote.approve на APPROVED/WON/LOST (workflows.py:44-48)
- Автоматизация: Margin Guard BLOCKED запрещает submit+send (B.1:66); каждая попытка отправки → quote_send_checks (367 в ro: BLOCKED 184/PASSED 183)
- Тесты: e2e_p1_5_quote_approval_version; p15_contract_freeze (reported)
- Доказательства: (1) машина и блокировки работают на всех путях (transition/PATCH/approve/send — quote_transition_service.py:11-22); (2) «каждое блокирующее правило явно видно пользователю» — 409 с перечнем незакрытых пунктов (quote_send_checklist_service.py:17-18)
- Недостаток: дифференцированные полосы согласования (manager/director) по диапазонам маржи не реализованы — любые согласования идут на держателей quote.approve; expired supplier quote — нет проверки свежести поставщика в чеклисте
- Зависимости: REQ-053, REQ-205, REQ-213 (настройки org)
- Критерии готовности: конфигурируемые полосы (org.settings) с ролями согласующих; проверка свежести supplier quote

### REQ-A040 — Классификация требований — ТОЛЬКО вручную
- Требование: аддитивная таблица requirement_classifications (MANDATORY/DESIRABLE/ASSUMPTION/EXCLUSION/CONFLICT + note), PATCH-путь с правом requirement.update и аудитом; автоматическое присвоение по тексту/AI запрещено.
- Источник: 01c_requirements_addendum.md:438-446 (RR, ст. 263, 301)
- Статус: IMPLEMENTED
- Frontend: классификация в RequirementCard (PATCH из UI — commercial.tsx:1543)
- API: PATCH /rfqs/{id}/requirements/{rid} (rfqs.py:274-362) — аудит old→new
- Backend: model requirement_classifications (models/commercial.py:170-186); запрет автоклассификации сохранён в extractor'е («извлечение не создаёт requirement_classifications»)
- БД: ro: requirement_classifications 0 строк — функция существует, в живых данных не применялась
- Права: requirement.update
- Автоматизация: удаление требования API не предусмотрено (история не теряется)
- Тесты: hardening2 64/64 (сценарий 13 — автоклассификации нет; RR:307 reported)
- Доказательства: (1) модель/эндпоинт/права на месте; (2) негативный тест запрета авто-классификации зафиксирован
- Недостаток: — (0 записей в живой БД — процессная неиспользованность, не дефект кода)
- Зависимости: REQ-A042, REQ-A044
- Критерии готовности: реальное применение в пилоте

### REQ-A041 — Цикл уточнений: append-only, дедуп, детерминированные статусы
- Требование: ответы append-only (автор/время/источник); дедуп ручных вопросов 409; CANCEL; статусы требований; SEND — фиксация без SMTP; история не теряется никогда.
- Источник: 01c_requirements_addendum.md:448-456 (RR, ст. 264, 298, 311)
- Статус: IMPLEMENTED
- Frontend: ClarificationForm/AnswerDialog (commercial.tsx:2244+)
- API: GET/POST /rfqs/{id}/clarifications; POST /rfqs/clarifications/{id}/action (rfqs.py:602-774)
- Backend: clarification_answers append-only (models/commercial.py:153-167); правила статусов CLARIFICATION↔EXTRACTED; дедуп 409
- БД: ro: clarification_requests 1 ANSWERED, answers 0
- Права: requirement.update
- Автоматизация: —
- Тесты: hardening2 64/64 (сценарии 5–7; reported)
- Доказательства: (1) append-only структура; (2) дедуп и статусы детерминированы; (3) ограничение SMTP зафиксировано честно
- Недостаток: —
- Зависимости: REQ-048, REQ-A044
- Критерии готовности: подтверждено

### REQ-A042 — Покрытие КП только по доказанным связям
- Требование: статусы COVERED/PARTIAL/NOT_COVERED/PENDING_CLARIFICATION/ASSUMPTION/EXCLUSION/CONFLICT_UNRESOLVED/NEEDS_MANUAL_MATCH — только по QuoteItem.requirement_id; связь по совпадению названий/цен — никогда; пересчёт на лету.
- Источник: 01c_requirements_addendum.md:458-466 (RR, ст. 265, 299)
- Статус: IMPLEMENTED
- Frontend: CoveragePanel (commercial.tsx:1876)
- API: GET /quote-versions/{id}/coverage (quotes.py:270-286)
- Backend: requirement_coverage_service.py:38-48 (8 статусов), 143-242 (coverage_for_version), 219-233 (uncovered_mandatory; NEEDS_MANUAL_MATCH не покрывает)
- БД: quote_items.requirement_id — единственная база связей
- Права: quote.read
- Автоматизация: пересчёт на лету при новой версии/ответе (без кеша)
- Тесты: hardening2 64/64 (сценарий 8 — пересчёт; ловушка текстового совпадения; RR:307 reported)
- Доказательства: (1) приоритет: классификация человека → NEEDS_MANUAL_MATCH → открытый вопрос → факт связи; (2) названия/цены не используются нигде в связях
- Недостаток: —
- Зависимости: REQ-A040, REQ-A043
- Критерии готовности: подтверждено

### REQ-A043 — Политика готовности КП: WARN/BLOCK/CONTROLLED_OVERRIDE
- Требование: quote_readiness_policy — настройка организации; 7 категорий замечаний; WARN по умолчанию; BLOCK через существующие ворота enforce_send_checklist→409; CONTROLLED_OVERRIDE — 7 шагов с OverrideRecord REQUIREMENT_COVERAGE_INCOMPLETE, привязанным к конкретной версии.
- Источник: 01c_requirements_addendum.md:468-476 (RR, ст. 300, 311, 313)
- Статус: IMPLEMENTED
- Frontend: ReadinessPanel (commercial.tsx:2061)
- API: GET /quotes/{id}/send-readiness (quotes.py:643), /send-checklist (601), POST /readiness-override (665)
- Backend: quote_readiness_service.py:14-36 (политики, незнакомое значение → WARN+пометка), assess (36+); enforce_send_checklist — единые ворота на всех путях к SENT (quote_send_checklist_service.py:1-33; quote_transition_service.py:55-61)
- БД: quote_send_checks — каждая попытка (ro: 367 записей)
- Права: margin.override в CONTROLLED_OVERRIDE-последовательности
- Автоматизация: BLOCK-режим «не активирован: на живом стенде WARN» (01c:476 — решение владельца не вынесено в UI намеренно)
- Тесты: hardening2 64/64 (сценарии 10–12, 22; reported)
- Доказательства: (1) три режима и 7 категорий реализованы; (2) override не наследуется новой версией (как согласования P1-5)
- Недостаток: —
- Зависимости: REQ-A042, REQ-A003
- Критерии готовности: осознанное переключение режима владельцем (когда потребуется)

### REQ-A044 — Re-extraction: повторное извлечение без разрыва связей
- Требование: журнал requirement_extract_links (basis/decision/status); основания ARTICLE_EXACT/SOURCE_FRAGMENT_UNIQUE/TUPLE_EXACT_MULTIPISET; без признака → новое требование, прежнее SUPERSEDED; попытка связи по названию → NEEDS_REVIEW; MATCHED не трогаются; ручная проверка GET /extract-links + POST /review (CONFIRM/REJECT).
- Источник: 01c_requirements_addendum.md:478-486 (RR, ст. 291–298)
- Статус: IMPLEMENTED
- Frontend: ExtractLinksDialog (commercial.tsx:1925)
- API: POST /rfqs/{id}/requirements/extract (rfqs.py:427); GET /{id}/extract-links (451); POST /extract-links/{id}/review (505)
- Backend: document_extractor — повторное извлечение не удаляет требования (02_backend_architecture.md:144); журнал (models/commercial.py:189-223)
- БД: ro: requirement_extract_links 0 — механизм готов, пере-экстракций в живой БД не было
- Права: requirement.update на review
- Автоматизация: идемпотентность повторных прогонов; итог — audit REQUIREMENT_REEXTRACT
- Тесты: hardening2 64/64 (сценарии 1–5, 19–21: тройной прогон идемпотентен; reported)
- Доказательства: (1) 3 основания + NEEDS_REVIEW реализованы; (2) CONFIRM переносит открытые уточнения и классификацию, REJECT возвращает SUPERSEDED_NO_COUNTERPART
- Недостаток: —
- Зависимости: REQ-A041, REQ-A042
- Критерии готовности: подтверждено (наполнение — при реальных пере-экстракциях)

### REQ-A045 — Сквозная трассировка требования
- Требование: GET /rfqs/{id}/requirements/traceability: требование → позиции КП (по версиям) → договор → проект → спецификация → заявка/PO → поставка (принято) → монтаж; «отсутствующее звено = не подтверждено»; PO ≠ исполнение.
- Источник: 01c_requirements_addendum.md:488-496 (RR, ст. 268–269)
- Статус: IMPLEMENTED
- Frontend: RequirementTraceDialog (commercial.tsx:1744)
- API: GET /rfqs/{id}/requirements/traceability (rfqs.py:385-399)
- Backend: requirement_coverage_service (связи по явным FK: requirement_id → quote_item → specification_item.source_requirement_id → supply-trace); delivery_confirmed только по ACCEPTED
- БД: ro: живые данные показывают разрыв SPEC→PO (0/1109 po_items со spec-связью — D.8 #4) — трассировка механически работает, данные процессно не наполнены
- Права: rfq.read; org-фильтрация выборок
- Автоматизация: build_truth_traceability дополняет требованиями
- Тесты: regression_rfq_traceability 60/60 (reported; «закупка ≠ исполнение»)
- Доказательства: (1) цепочка с честными «не подтверждено»; (2) акт помечен «уровень проекта, связь с позицией не подтверждена»
- Недостаток: — (наполнение связей — процессный пробел, не кода: см. дефицит #7)
- Зависимости: REQ-A042, REQ-A048
- Критерии готовности: процессное использование link-spec/link-механик в реальном пилоте

### REQ-A003 — «Ворота вместо заборов после» (6 ворот)
- Требование: (1) Margin Guard; (2) pre-send checklist (версия пиннится при approve); (3) place-order gate; (4) delivery audit; (5) execution material gates; (6) closure gates.
- Источник: 01c_requirements_addendum.md:56-64 (PC, ст. 42–52)
- Статус: IMPLEMENTED
- Frontend: MarginOverrideDialog, SendQuoteDialog (мои); PlaceOrderDialog/ShortageResolveDialog/ClosureOverrideDialog (смежные — operations.tsx/projects.tsx)
- API: POST /quotes/{id}/margin-override (quotes.py:833-949); enforce_send_checklist на SENT; place-order (procurement.py); delivery transition; closure-override
- Backend: margin_guard_service.py:92-111 (единая защита APPROVED, все 4 пути); quote_send_checklist_service; place-order контракт P0-8; delivery_audit_service; execution_gate_service; closure_service
- БД: ro: override_records 65 EXECUTED; quote_send_checks 367; PO/поставки/акты с машинами
- Права: margin.override (OWNER/ADMIN/FINANCIAL_MANAGER), procurement.approve, supply.update, execution.update, project.update
- Автоматизация: негативные пути 422/409/403 (контракт PS:140)
- Тесты: p15_contract_freeze (ассерты 409/422); p1_6 material gates; dac 71/71; shortage_resolution 47/47 (reported)
- Доказательства: (1) ворота 1–2 проверены мною в коде напрямую; (3)–(6) — VERIFIED по B.3/B.4 master-audit + собственные точечные проверки машин (workflows.py, execution.py:254-307)
- Недостаток: —
- Зависимости: REQ-053, REQ-A043, REQ-A046
- Критерии готовности: подтверждено

### REQ-A007 — Каталог Supported Workflows W1–W12 (срез W1/W2/W8)
- Требование: W1 pre-sale (ввод/импорт RFQ текстовых форматов, извлечение с lineage, идемпотентная пере-экстракция, матчинг с подтверждением); W2 контроль маржи и pre-send; W8 финансы (операционные, единая CURRENT-формула маржи). Все VERIFIED.
- Источник: 01c_requirements_addendum.md:96-104 (PC, ст. 70–87)
- Статус: IMPLEMENTED
- Frontend: W1/W2 — commercial.tsx; W8 — FinanceTab (projects.tsx:1909-2035, единые kind-подписи mc-format.ts)
- API: W1: /rfqs/extract|import-excel|analyze; W2: /margin-check|margin-override|send-checklist|send; W8: /projects/{id}/margin|finance-summary|margin-waterfall
- Backend: W1: document_extractor + rfq_import + matching_service; W2: margin_guard + readiness + checklist; W8: finance_canon (единая формула для всех поверхностей — проверено 9+ потребителями, MASTER_SYSTEM_AUDIT D.2:187)
- БД: ro: canon-числа демо-проекта сходятся (REQ-T004)
- Права: соответствующие read/update/override
- Автоматизация: CURRENT-картина едина во всех точках (PS:118, критерий A5)
- Тесты: p15_pilot_trace FULL CHAIN; regression_financial_canon 82/82; regression_rfq_hardening2 64/64 (reported)
- Доказательства: (1) W1: идемпотентная пере-экстракция (REQ-A044) + матчинг с подтверждением человека (equipment_alternatives.approve); (2) W2: двухуровневый Guard + чеклист; (3) W8: один расчётный слой без копий формул
- Недостаток: — (в границах пилотных ограничений: mock-AI, без OCR)
- Зависимости: REQ-A002, REQ-A003, REQ-T004
- Критерии готовности: подтверждено

### REQ-A020 — P2-кандидаты не начаты (запрет-требование: «ни один не начат»)
- Требование: каталог 8 кандидатов P2 (вкл. P2-G Finance automation); ни один не начат на дату freeze; приоритизация только по метрикам после пилота.
- Источник: 01c_requirements_addendum.md:228-236 (PPC, ст. 56–73, 77–87, 89–98)
- Статус: IMPLEMENTED
- Frontend: P2-функций в UI нет (clarification loop без авто-диалога, OCR-загрузки нет, finance automation — ручные записи)
- API: P2-эндпоинтов нет
- Backend: P2-A (авто-диалог уточнений) — нет; P2-D (OCR) — нет (PILOT NOT SUPPORTED); P2-G — нет; P2-H (baseline per-item) — нет (B.2:76)
- БД: —
- Права: —
- Автоматизация: —
- Тесты: —
- Доказательства: (1) отсутствие признаков P2-реализаций в коде 17.10; (2) PRODUCT FREEZE/запрет нового кода (REQ-A021, PPC:121-125) соблюдён — с 07.10 только аудиторские/эксплуатационные циклы (worklog)
- Недостаток: —
- Зависимости: REQ-A016, REQ-A034
- Критерии готовности: постоянное соблюдение до решения по пилоту

---

# РАЗДЕЛ 4. ДОМЕН 3 — ФИНАНСЫ И ЗАЩИТА МАРЖИ

### REQ-013 — Финансовый контур: 8 областей
- Требование: выручка; закупочные расходы; дополнительные расходы; плановая маржа; фактическая маржа; отклонения; перерасход; финансовые риски.
- Источник: каталог:152-160 (ТЗ §3, ст. 148–158)
- Статус: IMPLEMENTED
- Frontend: FinanceTab проекта (projects.tsx:1909-2035): признанная выручка / поступления (авансы отдельно) / затраты факт+обязательства / маржа текущая+факт / FORECAST≠FACT
- API: GET /projects/{id}/margin|finance-summary|costs|revenues|budget (finance_api.py:75-231)
- Backend: канон 5 kinds (finance_canon.py:1-65,66-115): PLANNED/ACTUAL/CURRENT/FORECAST; отклонения/перерасход — budget_overrun в фактах правил (rule_engine.py:200-202); финриски — sys-budget-overrun → CREATE_RISK BUDGET_OVERRUN (domain/rules.py:183-186)
- БД: ro: costs 450 (COMMITTED PO 290 / ACTUAL 160), revenues 6, budgets 1
- Права: finance.read; финансовые записи — finance.* 
- Автоматизация: проводки PO→COMMITTED, приёмка→ACTUAL, акт→REVENUE (finance_service.py:66-77,226+)
- Тесты: regression_financial_canon 82/82; e2e_financial_write_guards 37 (reported)
- Доказательства: (1) все 8 областей имеют данные/расчёт; (2) «выручка ≠ аванс» разделено бакетами (FCI §2); (3) отклонения видны как PO_TOTAL_MISMATCH/warnings
- Недостаток: нет счетов/платежей (banking-контур): поступления вносятся вручную (B.5:111 — приоритет P1)
- Зависимости: REQ-068, REQ-124, REQ-T004
- Критерии готовности: контур счетов/платежей (P2) — по решению владельца

### REQ-068 — Finance Module: план/факт + Margin Waterfall
- Требование: план (Revenue, Purchase Cost, Labor, Logistics, Other, Gross Profit, Margin) и факт по тем же показателям; Margin Waterfall объясняет изменение прибыли (Initial margin → Supplier price increase → … → Current margin).
- Источник: каталог:704-712 (ТЗ Ч.2 §44–45, ст. 2204–2247)
- Статус: PARTIAL
- Frontend: waterfall-виджет + KPI (projects.tsx:1927-2035)
- API: GET /projects/{id}/margin-waterfall (finance_api.py:200-231)
- Backend: план/факт — канон (полное покрытие 7 показателей); waterfall — margin_waterfall с шагами по категориям затрат (domain/finance.py:97-123); итог честно назван «Маржа (плановая база)»
- БД: затраты by_category (EQUIPMENT/LOGISTICS/LABOR/SUBCONTRACT/OTHER — models/finance.py:25-30)
- Права: finance.read
- Автоматизация: —
- Тесты: regression_financial_canon (reported)
- Доказательства: (1) план/факт/текущая/прогноз в одной формуле; (2) waterfall рендерится из канонических затрат
- Недостаток: waterfall декомпозирует по категориям затрат, а не событийными факторами ТЗ (рост цены поставщика, допработы, скидка как отдельные шаги); параметр discounts передаётся 0 (B.5:112) — «объяснение причин» грубее ТЗ
- Зависимости: REQ-013, REQ-078
- Критерии готовности: событийная декомпозиция waterfall (дельты CR/скидки/цены) — расширение канона

### REQ-124 — Финансовые таблицы (budgets/costs/revenues/issues/risks)
- Требование: budgets (planned_*), costs (category, amount, source_type/source_id), revenues (source_type/source_id); issues с financial_impact…
- Источник: каталог:1238-1247 (ТЗ Ч.4 §4.11)
- Статус: IMPLEMENTED
- Frontend: бюджеты (operations.tsx:4084), вкладки Finance/Issues
- API: generic /budgets|/costs|/revenues + /projects/{id}/budget|costs|revenues
- Backend: models/finance.py:13-56 — статусы PLANNED/COMMITTED/ACTUAL (+PROJECTED/BASELINE семантика finance_service.py), source-идентификация каждой строки
- БД: ro: budgets 1, costs 450, revenues 6; source-пары уникальны (upsert идемпотентен)
- Права: finance.* 
- Автоматизация: производные записи синхронны первичным событиям (sync_*), ручные — с гардами D-3/D-7
- Тесты: e2e_financial_write_guards 37 (reported)
- Доказательства: (1) все таблицы ТЗ существуют с указанными полями; (2) двойной учёт исключён upsert по (source_type, source_id, project)
- Недостаток: —
- Зависимости: REQ-016, REQ-136
- Критерии готовности: подтверждено

### REQ-136 — Finance API: budget/costs/revenues/margin + POST /costs
- Требование: Finance API контракта ТЗ Ч.5.
- Источник: каталог:1360-1369 (ТЗ Ч.5 §5.23)
- Статус: IMPLEMENTED
- Frontend: FinanceView (operations.tsx:4075), FinanceTab (projects.tsx:1909)
- API: GET /projects/{id}/budget (finance_api.py:75), /costs (87), /revenues (104), /finance-summary (120), /deal-link (136), /margin (158), /margin-waterfall (200); POST /costs|/revenues — generic с гардами (resources.py:817-838)
- Backend: finance_canon.compute_project_financials — единственная точка расчёта (finance_canon.py:183-533)
- БД: ro: числа канона сходятся (см. REQ-T004)
- Права: finance.read/create/update
- Автоматизация: —
- Тесты: e2e_financial_write_guards 37; regression_p1_4_finance (reported)
- Доказательства: (1) полный контракт финанс-API реализован и расширен (waterfall, forecast); (2) ввод фактов защищён гардами (422 на некорректные, 409 на производные)
- Недостаток: —
- Зависимости: REQ-124, REQ-068
- Критерии готовности: подтверждено

### REQ-191 — Правило Margin Guard: CREATE_APPROVAL + BLOCK_QUOTE_APPROVAL + UI
- Требование: IF quote.margin_percent < minimum → CREATE_APPROVAL(LOW_MARGIN) + BLOCK_QUOTE_APPROVAL; UI показывает маржу, минимально допустимую и статус «Требуется согласование».
- Источник: 01b_requirements_catalog_part2.md:97-106 (ТЗ Ч.10 §10.11–10.12, ст. 19433–19483)
- Статус: IMPLEMENTED
- Frontend: MarginOverrideDialog показывает guard/пороги (commercial.tsx:3021); статус согласования в ApprovalsTab (3381)
- API: /quote-versions/{id}/margin-check; /quotes/{id}/submit-approval; /margin-override GET/POST
- Backend: builtin rules sys-margin-guard (lt minimum → CREATE_APPROVAL LOW_MARGIN) и sys-margin-critical (lt critical → BLOCK_ACTION) — domain/rules.py:143-156; Guard enforcement — margin_guard_service.py:92-111; правило ставится в БД как business_rules (P1-8 «БД — единый источник правил», PGG:387)
- БД: ro: margin_checks 271; approval_requests по LOW_MARGIN присутствуют; rule_executions 170 615
- Права: quote.approve на согласование; margin.override на исключение
- Автоматизация: rule_control_run — ежедневный прогон правил по активным КП/проектам (scheduler.py:242-290)
- Тесты: p0_integrity; smoke (сценарии обхода PATCH/transition/403/422 — B.1:66, reported)
- Доказательства: (1) два builtin-правила с действиями точно по ТЗ; (2) блокировка действует на все 4 пути к APPROVED; (3) UI отражает маржу/пороги/статус
- Недостаток: —
- Зависимости: REQ-053, REQ-187 (rule lifecycle), REQ-A036 (пороги как настройка C2)
- Критерии готовности: подтверждено

### REQ-053 — Margin Guard: пороги, блокировка, override (защита маржи)
- Требование: ниже установленного уровня — WARNING; ниже критического — APPROVAL REQUIRED; правила настраиваются компанией.
- Источник: каталог:554-562 (ТЗ Ч.2 §18, ст. 1673–1688)
- Статус: IMPLEMENTED
- Frontend: диалог override с причиной/влиянием/подтверждением (MarginOverrideDialog, commercial.tsx:3021-3156); дашборд-бейдж
- API: POST /quotes/{id}/margin-override (quotes.py:833-949) — 7-шаговый протокол: право margin.override → confirm=true → justification ≥10 символов → OverrideRecord(violation_snapshot, threshold/actual) → margin_check → 2 audit-записи (TRANSITION + MARGIN_OVERRIDE)
- Backend: margin_guard_service.py:38-46 — пороги single-source org.settings (minimum_margin 18, critical_margin 10; дефолты в коде); evaluate (54-72) пересчитывается всегда — override нарушение не «стирает»; enforce (92-111): BLOCKED без override → 409
- БД: ro: org MC-XH7AN9 settings {minimum_margin:18, critical_margin:10}; override_records 65 EXECUTED; margin_checks BLOCKED 197
- Права: margin.override — OWNER/ADMIN/FINANCIAL_MANAGER (PRM:31-42; 108 прав: permission check в эндпоинте quotes.py:877)
- Автоматизация: Guard встроен в lifecycle_service.enforce_patch_status (crud.py:347-355) — все пути PATCH/transition/approve/send защищены; обход A1 (нестроковый PATCH) закрыт _validate_status_value (crud.py:148-173,344-351 — P0, 15.10)
- Тесты: regression_p0_integrity 226/226 (вкл. A1-негативы); smoke Margin Guard (reported)
- Доказательства: (1) единая точка оценки (P0-2) подтверждена кодом; (2) override entity-scoped: не отключает Guard глобально (margin_guard_service.py:33-35); (3) evidence нарушения хранится вечно (FCI/RR)
- Недостаток: — (UI-константа 18% дублируется в dashboard.tsx:193 как текст-подсказка — шероховатость, не обход)
- Зависимости: REQ-052, REQ-191, REQ-196, REQ-184 (data integrity «Quote below margin → approval»)
- Критерии готовности: подтверждено

### REQ-205 — Approval Engine: универсальный механизм (пример Quote margin<18% → Director)
- Требование: Entity → Policy → Approvers → Request → Decision; sequential/parallel; отклонение → статус REJECTED + аудит с причиной.
- Источник: 01b_requirements_catalog_part2.md:147-156 (ТЗ Ч.10 §10.52–10.56, ст. 20377–20453)
- Статус: PARTIAL
- Frontend: ApprovalsTab approve/reject (commercial.tsx:3381-3444)
- API: GET /approval-requests; POST /approval-requests/{id}/approve|reject (app/api/v1/approvals.py:29-87)
- Backend: ApprovalRequest/ApprovalSteps SEQUENTIAL/PARALLEL (models/finance.py:112-136); quote-approval создаётся транзакционно при APPROVAL_REQUIRED (quote_transition_service.py:71-77); решение пиннит версию и пишет approved_by/at (approvals.py:89-141); отклонение → REJECTED + аудит
- БД: ro: approval_requests 497 (APPROVED 86 / PENDING 404 / CANCELLED 7); approval_steps заполнены
- Права: approve по праву сущности (quote.approve)
- Автоматизация: SLA 48ч + эскалация на роль org.settings.approval_escalation_role (scheduler.py:164-198; APPROVAL_SLA_HOURS)
- Тесты: smoke; p1_5 (пиннинг; reported)
- Доказательства: (1) универсальный механизм с шагами/mode существует; (2) quote-пример работает: маржа ниже минимума → согласование создано (86 APPROVED в живой БД)
- Недостаток: дифференциация approver'ов по порогам (manager vs director) не реализована — политика аппруверов не привязана к диапазонам маржи; 404 PENDING-хвостов legacy (данные, B.2:78)
- Зависимости: REQ-196, REQ-A030 (эскалации)
- Критерии готовности: approval policies по порогам с ролями; чистка legacy-хвоста (решение владельца)

### REQ-210 — Scheduled Rules, Daily Control Run, Financial Risk Rules
- Требование: расписание (overdue deliveries, expired quotes, deadline risks); ежедневный PROJECT HEALTH CHECK (budget, schedule, …); Financial Risk Rules: Forecast Cost > Budget → FINANCIAL RISK; Margin Forecast < Minimum Margin → MARGIN RISK.
- Источник: 01b_requirements_catalog_part2.md:197-206 (ТЗ Ч.10 §10.67–10.71, ст. 20715–20816)
- Статус: PARTIAL
- Frontend: прогнозные бейджи FORECAST≠FACT (projects.tsx:1991,2035); health-вкладка
- API: GET /projects/{id}/health|forecast; /risks
- Backend: rule_control_run — ежедневный прогон правил по проектам (scheduler.py:242-290, «Margin Guard и deadline/budget-правила»); sys-budget-overrun → CREATE_RISK (domain/rules.py:183-186); overdue_task_escalation (204-240); PROJECT_FORECAST_MARGIN в каноне (finance_canon.py:492-528)
- БД: ro: risks с BUDGET_OVERRUN присутствуют; rule_executions 170 615 — расписание работает
- Права: —
- Автоматизация: daily_maintenance + rule_control_run по интервалам (G-1-защищённый запуск)
- Тесты: p1_6 readiness 62/62 (reported)
- Доказательства: (1) scheduled-прогоны правил существуют; (2) budget-риск автоматизирован; (3) Margin Forecast < Minimum → MARGIN RISK — нет отдельного builtin-правила (прогноз есть, риск-правило по прогнозу маржи отсутствует)
- Недостаток: правило MARGIN RISK по прогнозу маржи не реализовано; expired quotes в расписании не проверяются
- Зависимости: REQ-013, REQ-212
- Критерии готовности: builtin-правило margin-forecast → CREATE_RISK(MARGIN_RISK) в sys-наборе

### REQ-212 — Calculation Trace: показать расчёт финансовых значений
- Требование: для финансовых значений (Margin = 18.4%) система показывает расчёт (Revenue 10M; Equipment 6.8M; …; Gross 1.84M) — не только результат.
- Источник: 01b_requirements_catalog_part2.md:217-226 (ТЗ Ч.10 §10.79–10.85, ст. 20961–21098)
- Статус: PARTIAL
- Frontend: FinanceTab раскрывает состав: «факт X · обязательства Y», предупреждения канона, waterfall-шаги (projects.tsx:1960-1990)
- API: GET /projects/{id}/margin — revenue_breakdown, committed_open, actual_cost, by_category, warnings (finance_api.py:158-199; FCI §4)
- Backend: rule_executions — лог каждого запуска правила (models/system.py:62-72; ro: 170 615 записей) с explainability; waterfall = декомпозиция расчёта
- БД: см. слева
- Права: finance.read
- Автоматизация: Rule Execution Log (rule_engine) — каждый запуск логируется
- Тесты: regression_financial_canon (reported)
- Доказательства: (1) составляющие маржи раскрыты через API/UI (breakdown + waterfall); (2) лог правил с input/condition/action существует
- Недостаток: формализованного пошагового «trace формулы» (как в примере ТЗ: перечисление всех слагаемых с итогом) нет как единого артефакта; декомпозиция покрывает категории затрат, но не источник каждого слагаемого (PO/акт/ручная)
- Зависимости: REQ-068, REQ-187 (Rule Execution Log)
- Критерии готовности: расчётный trace-объект в ответе /margin (список слагаемых с source_id)

### REQ-A004 — Project Truth: RESOLVED/CONFLICT/UNKNOWN, конфликт виден и блокирует закрытие
- Требование: ключевые значения имеют статус RESOLVED/CONFLICT/UNKNOWN с источниками; конфликт (договор 1 040 000 vs спецификация 1 120 000) не прячется — виден и блокирует закрытие до разрешения.
- Источник: 01c_requirements_addendum.md:66-74 (PC, ст. 54–55)
- Статус: PARTIAL
- Frontend: TruthTab + конфликты + resolve (projects.tsx:1111-1117)
- API: GET /projects/{id}/truth; GET/POST /truth/snapshots; POST /truth/conflicts/{cid}/resolve
- Backend: resolve_facts ранги 10–70, конфликт фиксируется с обеими сторонами, conflict_id стабилен (domain/source_priority.py:26-149; truth_snapshot_service.py:277-363 — право project.update, аудируемо, идемпотентно)
- БД: ro: project_truth_snapshots 0, conflict_resolutions 0 (финализация P1-3 добавила таблицы; снапшоты — только явные POST, живых нет)
- Права: project.update на resolve
- Автоматизация: детект конфликтов при пересчёте Truth
- Тесты: regression_p1_3_truth_conflicts 22/22; truth_persistence 34/34 (reported)
- Доказательства: (1) RESOLVED/CONFLICT/UNKNOWN реализованы, конфликт честно показан в Attention (категория UNRESOLVED-конфликты — attention_service.py:54); (2) денежная сверка CONTRACT vs APPROVED_SPECIFICATION работает (не расширена на PO/поставки — сознательно, RR:268)
- Недостаток: блокировка закрытия конфликтом НЕ найдена: в блокерах closure_service.py:87-143 (handover, shortages, critical issues, margin<0, as-built) Truth-конфликт отсутствует — «блокирует закрытие до разрешения» выполняется только через опосредованные механизмы (attention/ручной контроль); «истории значений» нет (audit+снапшоты)
- Зависимости: REQ-071 (домен Truth), REQ-A046
- Критерии готовности: добавить UNRESOLVED-конфликт денежных сверок в блокеры Closure Gate (или решение владельца)

### REQ-A011 — Automation Level: детерминированное/человеческое/ручное
- Требование: автоматически: статус-машины, ворота, Rules Engine, пересчёт CURRENT-маржи, акт→системный REVENUE, audit; человек: approve КП, margin.override, place-order, приёмка, акт, override; правило «бизнес-решение (деньги, сроки, качество) — всегда за человеком».
- Источник: 01c_requirements_addendum.md:136-144 (PC, ст. 120–128)
- Статус: IMPLEMENTED
- Frontend: действия решения — отдельные диалоги с подтверждением (MarginOverrideDialog, CreateActDialog, PlaceOrderDialog)
- API: approve/override-эндпоинты с правами (см. REQ-A029 01c)
- Backend: пересчёт CURRENT — канон на лету (finance_canon.compute_project_financials); акт APPROVED → sync_act_revenue (execution.py:294; finance_service.py:226+); Margin Guard/бюджетные правила — детерминированно; все AI-инструменты READ (D.4)
- БД: ro: costs/revenues производные только от системных событий (COMMITTED 290/ACTUAL 158/ACT 1)
- Права: 6 approve/override-прав разведены по ролям (PRM:31-42)
- Автоматизация: граница «автоматически/за человеком» соблюдена в коде (AI не пишет финансы: write-guards + tools READ)
- Тесты: e2e_financial_write_guards 37; p15_contract_freeze (reported)
- Доказательства: (1) ни один AI-путь не создаёт финансовых записей; (2) маржа пересчитывается без ручного действия; (3) акт→REVENUE автоматом, но утверждение акта — человек с approved_by
- Недостаток: —
- Зависимости: REQ-A013, REQ-A029
- Критерии готовности: подтверждено

### REQ-A046 — ACT Lifecycle: машина, Revenue-синхронизация, обходы закрыты
- Требование: DRAFT→SUBMITTED→APPROVED/REJECTED; APPROVED→REJECTED = аннулирование (Revenue снимается); REJECTED→DRAFT; единственный путь POST /acts/{id}/transition; обходы → 409/422; approved_by сервером; amount>0; Revenue синхронен; ограничения: одно право на подачу/утверждение, сумма APPROVED редактируема.
- Источник: 01c_requirements_addendum.md:498-506 (RR, ст. 329–332, 343)
- Статус: PARTIAL
- Frontend: CreateActDialog + переходы актов (operations.tsx:3423,3431,3992)
- API: POST /acts/{id}/transition (app/api/v1/execution.py:254-307); PATCH-байпас → 409 (ENDPOINT_ONLY)
- Backend: машина ACT (domain/workflows.py:189-210); assert_transition + право execution.update; amount>0 при утверждении (execution.py:279); approved_by сервер (287); sync_act_revenue на каждом переходе (294)
- БД: ro: acts 1 (АКТ-2025-0044 APPROVED), revenues ACT 502 250 ACTUAL — синхронно
- Права: execution.update (разделение подачи/утверждения не введено — зафиксировано как вопрос владельцу)
- Автоматизация: ACT_STATUS_CHANGED + аудит TRANSITION
- Тесты: regression_acts_lifecycle 34/34 (машина/финансы/права/аудит — RR:338, reported); p15_contract_freeze (409 на PATCH)
- Доказательства: (1) все переходы и Revenue-семантика подтверждены; (2) каноническая выручка 502 250 живой БД соответствует
- Недостаток: сумма утверждённого акта остаётся редактируемой (Revenue синхронна, но «утверждён → редактируем» — противоречие №7 01c:882; заморозка — изменение финансового контракта, решение владельца); одно право на подачу и утверждение
- Зависимости: REQ-A004, REQ-A011
- Критерии готовности: решение владельца по заморозке суммы и разделению прав

### REQ-T004 — Неприкосновенный бизнес-канон (PO-2025-0192 и инварианты)
- Требование: PO-2025-0192: заголовок 753 340 ₽; 6 позиций 763 340 ₽; Δ D-10 = 10 000; статус PARTIALLY_RECEIVED; предупреждение PO_TOTAL_MISMATCH активно; Cost-проводка 753 340; ACTUAL 82 000 (52 000 LOGISTICS + 30 000 LABOR); committed_total по позициям 763 340; выручка АКТ-2025-0044 502 250; план/прогноз/факт/обязательства не смешиваются. Не исправлять автоматически.
- Источник: 01c_requirements_addendum.md:594-602 (MR, ст. 56–78; P0, ст. 102–118)
- Статус: IMPLEMENTED
- Frontend: FinanceTab показывает предупреждение и обе суммы (FCI §4; PoDetailsDialog D-10 warning)
- API: GET /purchase-orders/{id}/total-check (procurement.py:227-255) — обе суммы + Δ + total_mismatch
- Backend: канон считает обязательства по Σ позиций (D-10, finance_canon.py:335-344 _warn_mismatch); сохранённые данные не исправляются; 422-валидация total=Σ позиций только для НОВЫХ записей (place-order/after_write — FCI §4)
- БД: **ro-сверка 17.10 (выполнена в этом аудите):** PO-2025-0192 total=753 340, status=PARTIALLY_RECEIVED; 6 позиций Σ=763 340; Δ=−10 000; Cost COMMITTED 753 340 (PURCHASE_ORDER); ACTUAL MANUAL 52 000+30 000; Revenue ACT АКТ-2025-0044 502 250 ACTUAL (акт APPROVED) — **канон идентичен, Δ=0**
- Права: —
- Автоматизация: авто-исправления нет (решение владельца 12.10 — FCI §3.1: seed F-07 исправлен только для будущих пересозданий)
- Тесты: regression_financial_canon; regression_demo_seed_canon 15 (свежий seed R1–R3; reported)
- Доказательства: (1) ro-сверка выше — все 6 инвариантов совпали; (2) предупреждение активно, запись не изменена; (3) разделение план/факт/прогноз подтверждается kind-системой канона
- Недостаток: —
- Зависимости: REQ-T019, REQ-124
- Критерии готовности: неизменность до решения владельца (продолжает выполняться)

### REQ-T019 — Повторная проверка бизнес-канона (read-only)
- Требование: все проверочные запросы к живой БД — read-only; сопоставить с baseline; «при расхождении — остановить и зафиксировать, не исправлять».
- Источник: 01c_requirements_addendum.md:744-752 (MR, ст. 551–591)
- Статус: IMPLEMENTED
- Frontend: — (процедурное требование)
- API: —
- Backend: —
- БД: настоящая сессия выполнена строго в mode=ro (uri ?mode=ro); канон сверён (см. REQ-T004) — расхождений нет
- Права: —
- Автоматизация: —
- Тесты: —
- Доказательства: (1) P0 §E — Δ=0 по всем инвариантам в цикле восстановления (reported); (2) мастер-аудит 15.10 D.2 — инвариант подтверждён read-only SQL; (3) текущая сверка 17.10 (эта сессия) — Δ=0
- Недостаток: —
- Зависимости: REQ-T004, REQ-T030 (изоляция тестового контура)
- Критерии готовности: повторять при каждом цикле изменений

---

# РАЗДЕЛ 5. ТОП-ДЕФИЦИТЫ ДОМЕНОВ 1–3

1. **Полосы согласования КП (REQ-196/REQ-205):** единый порог 18/10 и одно право quote.approve вместо дифференцированных полос ТЗ (≥25% — без согласования; 18–25% — manager; 10–18% — director; <10% — blocked) и привязки ролей согласующих к порогам. Риск: неуправляемая эскалация низкомаржевых КП. Локализация: quote_transition_service.py:46-115, workflows.py:44-48.
2. **Qualification-правила RFQ (REQ-195):** deadline < min_prep → warning; required_equipment_count = 0 → INCOMPLETE_RFQ; client_blacklist → BLOCK_RFQ — отсутствуют полностью (grep по app/ = 0). Также «данных достаточно → QUOTATION» не автоматизировано.
3. **Waterfall без событийной декомпозиции (REQ-068/REQ-212):** объяснение изменения маржи — по категориям затрат, без факторных шагов ТЗ (рост цены поставщика, допработы, скидка, замена); формализованного расчётного trace (перечень слагаемых с source_id) нет.
4. **Управление клиентами в UI (REQ-131/REQ-001):** создать/отредактировать клиента или поставщика нельзя (grep POST /clients|/suppliers в src = 0; 03_frontend §12 п.7) — замкнутость коммерческого цикла в UI нарушена; клиент возникает только через конверсию лида.
5. **Нет агрегатора метрик M1–M17 (REQ-A032/A033):** источники есть (журналы/статусы/канон), готовых метрик времени обработки запроса/подготовки КП, ручных операций, стоимости отклонений — нет; базлайн клиента не заполнен (условие C4).
6. **Финансовые риски по прогнозу (REQ-210):** MARGIN RISK (Margin Forecast < Minimum) не реализовано как правило; expired supplier quotes не проверяются расписанием; FINANCIAL RISK покрывает только budget-overrun.
7. **Разрыв данных трассировки (REQ-A045/ср. B.3):** SPEC→PO→DELIVERY-связность в живой БД ≈ 0 (0/1109 po_items со спецификацией; D.8 #4) — механика трассировки работает, процесс link-spec не применяется; loss_reason не заполняется (REQ-014/069) — win/loss-аналитика без данных.
8. **Настраиваемость процессов (REQ-029):** 16 статус-машин захардкожены; декларативные таблицы workflows/workflow_instances пустые; «разные процессы компаний» не поддерживаются без кода.
9. ** Truth-конфликт не блокирует закрытие (REQ-A004):** конфликт денежных сверок виден (Truth/Attention), но отсутствует в блокерах Closure Gate (closure_service.py:87-143) — формулировка PC «блокирует закрытие до разрешения» выполняется частично.
10. **Дедупликация лидов/контактов отсутствует** (домен 1, вне явных REQ): ни уникальных ограничений, ни механизма поиска дублей контактов/клиентов — при появлении реальных входящих потоков (email/импорт) вероятны дубли клиентов. Также авто-приём email выключен (пилотное ограничение) — конверсия «обращение→RFQ» полностью ручная.

---

# РАЗДЕЛ 6. ЧТО НЕ МОЖЕТ БЫТЬ ПРОВЕРЕНО СТАТИЧЕСКИ (передача 2-b)

1. **Фактическое поведение Margin Guard под конкурентной нагрузкой:** гонки read-evaluate-write в enforce_quote_margin_guard (два одновременных PATCH/transition) — нужен runtime-тест параллельных запросов.
2. **Идемпотентность производных проводок при повторных событиях:** sync_po_committed_cost/sync_act_revenue — upsert по (source_type, source_id) виден в коде, но поведение при коллизии/повторе события в транзакции — только прогоном (связь с REQ-209 «2 financial transactions» — статически недоказуемо).
3. **Корректность канона на «живых» данных полного цикла:** числа демо-проекта сверены read-only, но пересчёт CURRENT/waterfall при реальном обороте (многие PO/частичные поставки/несколько актов) требует прогона regression_financial_canon на изолированной БД с воспроизведённым набором.
4. **Фактическая доставка уведомлений/эскалаций:** SLA 48ч согласований (scheduler) — факт эскалации E1/E8 проверяется только живым прогоном времени.
5. **Поведение ролевых прав на отрицательных путях в UI:** 403/409/422-последовательности Margin Guard/checklist для каждой роли — smoke существует, но перезапуск запрещён; статусы тестов — reported.
6. **Качество извлечения требований на реальных документах клиента** (полнота 10 атрибутов RFQ, параметры, UOM): только pilot-прогон (M1/M3/M5).
7. **Отсутствие утечек маржевых данных в клиентский экспорт:** DOCX-экспорт отфильтровывает себестоимость/маржу (quotes.py:471-480 докстринг) — полноту фильтра подтверждает только осмотр сгенерированного файла.
8. **Конкурентная запись SQLite** (транзакции place-order/приёмка/акт одновременно) — определяется только нагрузочным прогоном; WAL выключен (D.7).
9. **Фактическое заполнение loss_reason менеджерами** и качество win/loss-аналитики — процессное поведение.
10. **Соответствие 108 прав матрице пилота 114** (противоречие №4 01c) — нужен diff-отчёт по правам, не статический подсчёт.

---

*Матрица составлена 2026-10-17 субагентом Task ID 2-a1 (trace 1a149bb5e527a2b1). Все утверждения с путями:строками проверены по коду 17.10; ro-сверки БД выполнены через sqlite3 uri ?mode=ro; тесты не запускались — их статусы приведены по зафиксированным источникам с пометкой. Записи ≤25 строк; реконструкции требований нет — все REQ взяты из каталогов 01/01b/01c.*
