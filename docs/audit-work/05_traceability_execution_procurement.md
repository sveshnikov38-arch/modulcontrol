# MODULCONTROL — МАТРИЦА СООТВЕТСТВИЯ ТЗ (ЧАСТЬ 2-a2): ПРОЕКТЫ · ДОГОВОРЫ · ЗАКУПКИ · ПОСТАВКИ

**Task ID:** 2-a2 · **trace:** 1a149bb5e527a2b1 · **Дата:** 2026-10-17 · **Режим:** read-only аудит (код/доки/БД ro), тесты не запускались, БД не изменялась.
**Назначение:** часть сквозной матрицы «требование → реализация» для четырёх доменов: (1) проекты и проектное исполнение; (2) договоры и согласования; (3) закупки и потребности; (4) поставка и приёмка. Собирается main-агентом в `docs/MODULCONTROL_REQUIREMENTS_TRACEABILITY_2026-10-17.md`.

**Каталог-источники:** `01_requirements_catalog.md` (REQ-001…184), `01b_requirements_catalog_part2.md` (REQ-185…264), `01c_requirements_addendum.md` (REQ-A/T). Состояние-референс: `MASTER_SYSTEM_AUDIT_2026-10-15.md` (B.2, B.3, B.4, D.1, D.8) — всё, что изменилось ПОСЛЕ 15.10 (P0-hardening 15.10, реализации RR 14.10), проверено по коду отдельно и помечено.

**Правило статусов (00_CONTEXT):** `IMPLEMENTED` — только при связке UI→API→логика→БД (для чисто backend-REQ — с явной пометкой «backend-REQ»); `PARTIAL`; `MISSING`; `CONFLICT`; `NOT VERIFIED` (доказательств недостаточно). Наличие файла/эндпоинта ≠ функция.

---

## 1. СВОДНАЯ ТАБЛИЦА ПО СТАТУСАМ (55 REQ в этой части)

| Домен | REQ | IMPLEMENTED | PARTIAL | MISSING | CONFLICT | NOT VERIFIED |
|---|---|---|---|---|---|---|
| 1. Проекты и проектное исполнение | 15 (REQ-008, 025, 057, 058, 059, 120, 133, 149, 179, 193, 198, 201, 203, 204, A046) | 7 | 8 | 0 | 0 | 0 |
| 2. Договоры и согласования | 7 (REQ-007, 055, 056, 197, 205, A029, A030) | 3 | 4 | 0 | 0 | 0 |
| 3. Закупки и потребности | 9 (REQ-009, 060, 061, 062, 123, 180, 199, A050, 151) | 3 | 6 | 0 | 0 | 0 |
| 4. Поставка и приёмка | 11 (REQ-010, 063, 135, 191, 192, 200, A011, A047, A048, A049, A051) | 10 | 1 | 0 | 0 | 0 |
| 5. Сквозные: цепочка/трассировка/инварианты | 13 (REQ-017, 018, 184, 194, 206, 209, 213, A003, A004, A007, A024, A045, T029) | 7 | 5 | 0 | 0 | 1 |
| **Итого** | **55** | **30** | **24** | **0** | **0** | **1** |

Жёстких MISSINGS в четырёх доменах нет: ядро (машины статусов, ворота, приёмка, дефициты, трассировка) реализовано и окружено регрессиями. Основной профиль дефицитов — **PARTIAL из-за: неиспользования механизмов живыми данными/процессом (SPEC-линки 1/1018, shortage-решения 0, supplier-quotes 2, contract_versions 0), отсутствия правил-надстроек (закупочные аномалии, авто-эскалация замен AI-агентом), сужения базлайна (только количества) и ручных (несобытийных) пересчётов Demand**.

Методика и подробности: §2. Exercised-ность контуров по ro-счётчикам БД — §8. Топ-дефициты — §9. Не проверяемое статически — §10.

---

## 2. МЕТОДИКА, ЧТО ПРОВЕРЕНО КОДОМ НЕПОСРЕДСТВЕННО

Каждая запись опирается на: (а) каталог REQ с точными строками ТЗ; (б) документы реализации; (в) **прямую проверку кода** в этой задаче: `app/domain/workflows.py` (16 машин, стр. 40–256), `app/api/v1/supply.py` (receive/transition/link-spec/audit/shortages, стр. 98–802), `app/api/v1/procurement.py` (place-order/total-check/demand/PO-transition, стр. 104–409), `app/api/v1/projects.py` (baseline/changes/closure/transition/handover, стр. 52–1048), `app/api/v1/execution.py` (acts/as-built/verify, стр. 100–308), `app/api/v1/contracts.py` (from-quote/transition), `app/services/delivery_audit_service.py` (типы отклонений, дедуп, shortage-upsert), `app/services/demand_service.py` (GAP-формула, защита ручных статусов), `app/services/closure_service.py`, `app/services/issue_service.py`, `app/services/truth_service.py` (8 измерений health), `app/domain/rules.py` + `rule_engine.py` (в т.ч. отсутствие TRIGGER_AI_ANALYSIS в `_ACTION_EXECUTORS`), модели `procurement.py/supply.py/projects.py/execution.py`, frontend `operations.tsx` (PO_TRANSITIONS, диалоги) и `projects.tsx` (14 табов).

Запрещённые операции не выполнялись: БД только ro (2 сессии read-only), рестартов/миграций/записей нет, тесты не запускались (статусы тестов — по тексту источников-регрессий и не перепроверялись прогоном).

---

# 3. ДОМЕН 1 — ПРОЕКТЫ И ПРОЕКТНОЕ ИСПОЛНЕНИЕ

### REQ-008 — Проектный контур: состав (документация, версии, спецификации, ведомости, изменения, согласования, задачи, замечания, статусы)
- Требование: проектный контур покрывает проектную документацию, версии документов, спецификации, ведомости, изменения, согласования, задачи, замечания, статусы.
- Источник: `01_requirements_catalog.md` REQ-008 ← TZ §3 строки 93–104.
- Статус: PARTIAL
- Frontend: карточка проекта `projects.tsx` — табы Документы/Спецификации/Изменения/Проблемы (projects.tsx:757-865); отдельной «проектной документации/ведомостей» как типа нет — только общий документ-контур (documents.tsx).
- API: /projects/{id}/specifications, /specifications/compare, /changes/*, /documents/*, /issues/*, /approvals.
- Backend: specification_service (87 стр.), change_impact_service (896), issue_service (183), approvals (approvals.py:88-127).
- БД: projects, specifications/specification_versions/items, specification_diffs (16 строк), change_requests (289), issues, approval_requests (497).
- Права: project.*, specification.*, change.approve, issue.resolve.
- Автоматизация: apply изменений перегенерирует demand; пересчёт health с Truth.
- Тесты: smoke; p15_pilot_trace; e2e_p07_apply_chain (409).
- Доказательства: 02_backend_architecture.md §3 (projects, 33 эндпоинта); MASTER B.2 (TZ §24–26 VERIFIED).
- Недостаток: «ведомости» и целостная «проектная документация» как объекты не выделены (только универсальные документы); замечания = issues (семантически шире).
- Зависимости: REQ-059, REQ-058, REQ-121 (документы — другой субагент).
- Критерии готовности: явных в ТЗ нет; фактическая полнота — все перечисленные сущности существуют и связаны, кроме «ведомостей».

### REQ-025 — Проектная карточка: единый экран проекта
- Требование: единый экран проекта: шапка (клиент, договор, ответственный, срок, статус, финансы, риск), показатели, разделы (Документы…AI-анализ).
- Источник: `01_requirements_catalog.md` REQ-025 ← TZ §25 строки 994–1040.
- Статус: IMPLEMENTED
- Frontend: ProjectCard с 14 табами (projects.tsx:757, 849-865): Обзор, Project Truth, Health, Спецификации, Закупка, Поставки, Исполнение, Финансы, Изменения, Проблемы, Риски, Timeline, Документы, Обсуждение.
- API: GET /projects/{id}/dashboard (projects.py:52), /health, /truth, /timeline, /margin.
- Backend: project_dashboard собирает truth+finance+closure (projects.py:52-110).
- БД: projects + связанные таблицы; без денормализации (Truth — derived).
- Права: project.read.
- Автоматизация: — (read-экран).
- Тесты: smoke (цепочка), truth-наборы.
- Доказательства: 03_frontend_architecture.md строки 54, 67, 124.
- Недостаток: 14 разделов против 17 в ТЗ (нет отдельных Baseline/Handover/AI-Analysis табов — базлайны внутри «Изменений», handover — кнопкой, AI-аудит — кнопкой run-audit).
- Зависимости: REQ-149, REQ-126 (Truth — другой субагент).
- Критерии готовности: экран существует, разделы кликабельны; расхождение 14/17 — косметическое.

### REQ-057 — Создание проекта (7 привязок) + Project Baseline
- Требование: после сделки проект получает клиента/договор/КП/спецификацию/финансы/сроки/ответственных; baseline фиксирует состав, количества, параметры, цены, сроки, обязательства, документы; изменения сравниваются с baseline.
- Источник: `01_requirements_catalog.md` REQ-057 ← TZ Ч.2 §22–23 строки 1766–1803.
- Статус: PARTIAL
- Frontend: CreateMenu → /contracts/from-quote → /projects (create-menu.tsx:435, 557-576); базлайны — в ChangesTab (projects.tsx:2148+).
- API: POST /contracts/from-quote (contracts.py:153), POST /projects/{id}/baselines (projects.py:273), POST /baselines/{id}/approve (projects.py:307).
- Backend: from-quote создаёт договор+проект со связями; create_baseline запрещён при существующем APPROVED (BusinessRuleBlocked, projects.py:283); BASELINE_APPROVED событие (projects.py:320).
- БД: projects (project_manager_id, planned/actual даты/деньги, health_status, soft delete), project_baselines (47 записей, 42 APPROVED), project_baseline_items.
- Права: project.update; approve — OWNER/ADMIN/PROJECT_MANAGER.
- Автоматизация: Planned в Truth и Budget BASELINE берутся из утверждённого baseline (truth_service, finance_canon).
- Тесты: truth_persistence 34/34; smoke.
- Доказательства: MASTER B.2 (TZ §22 VERIFIED, §23 PARTIAL); код projects.py:273-326.
- Недостаток: **baseline per-item — только количества** (baseline_items: equipment/quantity/contract_value); цены, сроки, техпараметры, обязательства на уровне позиций не базлайнятся (P1-2); «команда проекта» как сущность отсутствует — только project_manager_id.
- Зависимости: REQ-120, REQ-198, REQ-190 (согласование baseline — подтверждение вручную).
- Критерии готовности: создание проекта из договора — связка работает; «baseline из 7 компонентов» — частично (3 из 7).

### REQ-058 — Change Management: CR с 10 атрибутами + согласование (последовательное/параллельное)
- Требование: любое существенное изменение = Change Request (причина, инициатор, позиции, обоснование, финлияние, сроки, документы, согласующие, статус); approval workflow DRAFT→…→APPROVED/REJECTED/CANCELLED с последовательным и параллельным согласованием.
- Источник: `01_requirements_catalog.md` REQ-058 ← TZ Ч.2 §24–25 строки 1806–1843.
- Статус: PARTIAL
- Frontend: ChangesTab + CreateCrDialog + CrImpactSection (projects.tsx:2148-2985); approve/reject/apply кнопки.
- API: /changes/{id}/submit|approve|reject|analyze|apply, CRUD /changes/{id}/items (projects.py:546-758).
- Backend: машина CHANGE_REQUEST DRAFT→SUBMITTED→ANALYSIS→APPROVAL_REQUIRED→APPROVED→IMPLEMENTED (workflows.py:73-82); apply только из APPROVED (projects.py:642-655, change_impact_service.apply_change_request); P0-7 impact-расчёт с evidence.
- БД: change_requests (248 DRAFT / 40 IMPLEMENTED / 1 APPROVED), change_items.
- Права: change.approve (OWNER/ADMIN) на APPROVED/REJECTED (workflows.py:79).
- Автоматизация: APPLY → новая версия спецификации + точечная перегенерация demand; событие CHANGE_APPROVED.
- Тесты: smoke (P0-7 сценарий), e2e_p07_apply_chain.
- Доказательства: MASTER B.2 TZ §24 VERIFIED; код workflows.py:73-82.
- Недостаток: согласование CR — одно право change.approve; **механизм ApprovalRequest/Steps (SEQUENTIAL/PARALLEL) существует, но к CR не привязан** (штатно применяется к КП); «согласующие» как список в CR не заполняются.
- Зависимости: REQ-205 (Approval Engine), REQ-193.
- Критерии готовности: CR-цикл с анализом последствий и контролируемым apply — IMPLEMENTED; multi-approver для CR — нет.

### REQ-059 — Specification Control: версии, атрибуты, сравнение версий
- Требование: у каждой спецификации версия/дата/источник/автор/статус/связанные документы/количество позиций; сравнение двух версий (добавлено/удалено/изменилось).
- Источник: `01_requirements_catalog.md` REQ-059 ← TZ Ч.2 §26 строки 1846–1869.
- Статус: IMPLEMENTED
- Frontend: SpecsTab c compare (projects.tsx:1575-1706).
- API: GET/POST /projects/{id}/specifications, GET /specifications/compare?from_id&to_id (projects.py:329-396), POST /specification-versions/{id}/approve (projects.py:500-527).
- Backend: specification_service; approve → статус LOCKED/APPROVED, предыдущие SUPERSEDED; specification_diffs пишутся при compare (16 записей в БД).
- БД: specifications, specification_versions, specification_items, specification_diffs.
- Права: specification.read/update; status_immutable в generic PATCH (resources.py:665-677).
- Автоматизация: apply CR создаёт версию v+1.
- Тесты: spec_linking 30/30 (связи спецификация↔поставка), smoke.
- Доказательства: MASTER B.2 TZ §26 VERIFIED; код projects.py:500-527.
- Недостаток: атрибуция diff «кто/когда/по какому CR» видна через CR+аудит, не встроена в сам diff-объект.
- Зависимости: REQ-193, REQ-150 (UI compare — часть 6).
- Критерии готовности: версии + сравнение + утверждение — все есть и связаны.

### REQ-120 — Схема БД: contracts + versions, projects, baselines + запрет переписывания
- Требование: contracts/contract_versions (is_current), projects (статусы, planned/actual, health), project_baselines (version, approved_by/at); утверждённый baseline нельзя переписать — изменения через CR.
- Источник: `01_requirements_catalog.md` REQ-120 ← TZ Ч.4 §4.19–4.21 строки 5518–5645.
- Статус: PARTIAL
- Frontend: — (backend-REQ; UI — projects.tsx ChangesTab).
- API: см. REQ-133.
- Backend: lifecycle-ворота + status_immutable; baseline approve → immutable (создание нового запрещено, projects.py:283).
- БД: contracts (80: 72 DRAFT/5 ACTIVE/3 COMPLETED), **contract_versions — 0 строк** (механизм есть, не используется), project_baselines 47, contract_clauses — 4.
- Права: contract.update на SIGNED/ACTIVE-переходы (workflows.py:58-60).
- Автоматизация: Planned из baseline.
- Тесты: truth_persistence 34/34.
- Доказательства: модели projects.py:13-56, 99-112; счётчики БД (ro, 17.10).
- Недостаток: версионирование договоров механически есть, но процессом не применяется (0 записей); baseline — только количества (см. REQ-057).
- Зависимости: REQ-057, REQ-257 (ADD, immutable baseline).
- Критерии готовности: схема соответствует; «is_current»/история версий договоров — не exercised.

### REQ-133 — API договоров/проектов/базлайнов/спецификаций/изменений
- Требование: Contracts API (+versions, /analyze); Projects API (+/dashboard, /health, /truth); Baseline API (GET/POST, /approve — immutable после); Specifications API (+/compare); Change Management API (+/submit, /approve, /reject).
- Источник: `01_requirements_catalog.md` REQ-133 ← TZ Ч.5 §5.21–5.25 строки 8158–8270.
- Статус: IMPLEMENTED
- Frontend: projects.tsx (стр. 189-199, 2165, 2213), control.tsx.
- API: полный набор из ТЗ присутствует (projects.py:52-1048, contracts.py:77-199); /truth/snapshots, /truth/conflicts/{id}/resolve, /truth/traceability — расширение.
- Backend: права через auth.require; org-изоляция 404; транзакции + аудит TRANSITION.
- БД: записи аудита TRANSITION по project 253, contract 28 (ro-счётчик).
- Права: project.update, contract.update, change.approve.
- Автоматизация: события BASELINE_APPROVED/CHANGE_APPROVED/SPECIFICATION_APPROVED.
- Тесты: smoke, truth-наборы.
- Доказательства: 03_frontend_architecture.md строки 189-199; код projects.py.
- Недостаток: /contracts/{id}/analyze (AI-сверка) нет как контурного эндпоинта — только общий /ai/analyze (см. REQ-055).
- Зависимости: REQ-055.
- Критерии готовности: эндпоинты + права + переходы — соответствуют ТЗ.

### REQ-149 — Project Workspace UI (17 разделов) + Truth-экран + Timeline
- Требование: воркспейс 17 разделов; Project Truth Screen с количественной раскладкой AGREED/PLANNED/ORDERED/DELIVERED/INSTALLED/APPROVED/UNKNOWN/AT RISK; Timeline критических объектов.
- Источник: `01_requirements_catalog.md` REQ-149 ← TZ Ч.6 §6.16–6.19 строки 10367–10501.
- Статус: PARTIAL
- Frontend: ProjectCard 14 табов; TruthTab (projects.tsx:1097-1518) — строки Truth с раскладкой и переходами; TimelineTab (projects.tsx:3188+); HealthTab.
- API: GET /projects/{id}/truth, /truth/traceability, /timeline (projects.py:136-257).
- Backend: build_project_truth (truth_service.py:24-289) — связывание только по доказуемым ключам (eq:/pn:/un:).
- БД: derived; снапшоты — project_truth_snapshots (0 строк в живой БД — механизм не использовался).
- Права: project.read.
- Автоматизация: пересчёт Truth при открытии/действиях.
- Тесты: truth_persistence 34/34, truth_matching_strictness 15/15.
- Доказательства: 03_frontend_architecture.md строки 67, 124; MASTER B.3/B.5.
- Недостаток: 14 из 17 разделов (нет отдельных Baseline/Handover/AI-Analysis); Truth-линии ограничены доказуемыми ключами (по ТЗ — сознательное строгое поведение, но часть позиций остаётся UNMATCHED).
- Зависимости: REQ-126 (Truth — другой субагент), REQ-080.
- Критерии готовности: Truth-экран и Timeline реализованы; счёт разделов — 14/17.

### REQ-179 — Project Health: 8 компонент + findings + spec diffs + change workflow
- Требование: health по 8 измерениям (financial/documentation/procurement/supply/execution/schedule/risk/handover) с причинами; specification_diffs структурированные; change workflow DRAFT→…→IMPLEMENTED.
- Источник: `01_requirements_catalog.md` REQ-179 ← TZ Ч.9 §9.32–9.46 строки 16850–17194.
- Статус: PARTIAL
- Frontend: HealthTab с объяснениями (projects.tsx:1519-1575).
- API: GET /projects/{id}/health (projects.py:111-134).
- Backend: compute_project_health — 8 компонент с explanation/reasons (truth_service.py:308-417); детерминированный расчёт (без «одной AI-оценки»).
- БД: health не персистится отдельно — derived; specification_diffs (16 строк).
- Права: project.read.
- Автоматизация: пересчёт при обращении; closure gate использует health (handover NOT_READY — блокер).
- Тесты: truth-наборы; p1_9 (handover dedup).
- Доказательства: код truth_service.py:308-417 (8 измерений, объяснения); MASTER B.2.
- Недостаток: **Project Health Findings как отдельная сущность/таблица не заведены** — причины живут в explanation/reasons ответа; data_quality_status (ТЗ 9.117) отсутствует.
- Зависимости: REQ-045 (Dashboard health — другой субагент), REQ-184.
- Критерии готовности: 8 измерений с объяснениями — IMPLEMENTED; persist-слой findings — нет.

### REQ-193 — Impact analysis изменения спецификации (автопроверка бюджета/договора/маржи/закупок/поставок)
- Требование: при изменении спецификации OLD→COMPARE→NEW→CHANGE ITEMS→IMPACT: quantity/equipment/params/price/сроки/бюджет; типы влияния TECHNICAL/FINANCIAL/SCHEDULE/PROCUREMENT/CONTRACT/DOCUMENTATION.
- Источник: `01b_requirements_catalog_part2.md` REQ-193 ← TZ Ч.10 §10.15–10.17 строки 19524–19600.
- Статус: IMPLEMENTED
- Frontend: CrImpactSection — «БЫЛО→СТАЛО→ПОСЛЕДСТВИЯ» ДО apply (projects.tsx:2797-2985).
- API: POST /changes/{id}/analyze, GET /changes/{id}/impact, POST /changes/{id}/apply (projects.py:601-670).
- Backend: change_impact_service (896 стр.) — расчётный слой P0-7: Δ денег, влияние на закупку/поставку, Issues дедуплицируются; apply только после APPROVED.
- БД: change_impact_runs; issue-следы с fingerprint.
- Права: change.approve для approve; apply — project.update.
- Автоматизация: apply → новая версия спеки + перегенерация demand (адресная).
- Тесты: e2e_p07_apply_chain 409; smoke.
- Доказательства: MASTER B.2 TZ §24 VERIFIED; код projects.py:642-670.
- Недостаток: из 6 типов влияния ТЗ расчёт закрывает финансовый/закупочный/технический; CONTRACT/DOCUMENTATION-влияния — качественные, не считаются.
- Зависимости: REQ-058, REQ-059.
- Критерии готовности: анализ до применения + управляемый apply — реализовано и протестировано.

### REQ-198 — Baseline Workflow + защита базлайна
- Требование: PROJECT CREATED→…→BASELINE LOCKED; после approval изменения не переписывают baseline, а создают Change; при изменении количества/оборудования/сроков/цен — вопрос «изменение утверждённого baseline?» → CREATE CHANGE.
- Источник: `01b_requirements_catalog_part2.md` REQ-198 ← TZ Ч.10 §10.30–10.31 строки 19899–19945.
- Статус: IMPLEMENTED
- Frontend: базлайны в ChangesTab; создание CR с привязкой к изменяемой позиции.
- API: POST /projects/{id}/baselines (409/422 при существующем APPROVED — projects.py:283), POST /baselines/{id}/approve.
- Backend: защита реализована детерминированно (BusinessRuleBlocked), не «вопросом» — изменение утверждённого невозможно, только CR; событие BASELINE_APPROVED.
- БД: project_baselines (42 APPROVED), baseline_items.
- Права: project.update.
- Автоматизация: Planned/Budget BASELINE синхронны утверждённому baseline.
- Тесты: truth_persistence; smoke.
- Доказательства: код projects.py:273-326; MASTER B.2.
- Недостаток: UI-диалог «Это изменение утверждённого baseline?» не собран — защита жёстче ТЗ (запрет вместо вопроса), что консервативно-безопасно.
- Зависимости: REQ-057, REQ-058.
- Критерии готовности: baseline не переписывается, изменения через CR — доказано кодом и тестами.

### REQ-201 — Execution Workflow (Work Package): PLANNED→…→ACCEPTED + материальные ворота
- Требование: WP-машина PLANNED→READY→IN_PROGRESS→BLOCKED→COMPLETED→ACCEPTED; readiness-проверки перед началом; монтаж создаёт Installed Equipment с проверкой несогласованных замен.
- Источник: `01b_requirements_catalog_part2.md` REQ-201 ← TZ Ч.10 §10.40–10.43 строки 20119–20198.
- Статус: PARTIAL
- Frontend: ExecutionView — переходы WP, создание/проверка монтажа (operations.tsx:3382-4074, 3466).
- API: POST /work-packages/{id}/transition (operations→API), POST /installed-equipment/{id}/verify (execution.py:92-123), /as-built/{id}/check.
- Backend: машина WORK_PACKAGE (workflows.py:156-165); ENDPOINT_ONLY; **→IN_PROGRESS требует delivered>0** (уровень проекта); COMPLETED под материальными воротами execution_gate_service (BLOCKED/PARTIAL/OPEN, override с reason+audit).
- БД: work_packages (19), installed_equipment (40), audit VERIFY.
- Права: execution.update; closure.override для override.
- Автоматизация: verify с отказом создаёт Issue UNAUTHORIZED_SUBSTITUTION (execution.py:107-118).
- Тесты: e2e_p1_6_material_gates 9; p15.
- Доказательства: MASTER B.4 TZ §36–38; код workflows.py:156-165.
- Недостаток: **WP без связанного монтажа закрывается свободно (warning)** — этап может быть закрыт без физического подтверждения (D.8#6); readiness-проверка «документы/разрешения» из ТЗ не собрана.
- Зависимости: REQ-T029 (as-built-инварианты), REQ-A003 (материальные ворота).
- Критерии готовности: машина+ворота — IMPLEMENTED; полная readiness — PARTIAL.

### REQ-203 — Issue Lifecycle + дедупликация (fingerprint)
- Требование: DETECTED→OPEN→ASSIGNED→IN_PROGRESS→RESOLVED→VERIFIED→CLOSED; AI может обнаружить, закрытие критического требует evidence+verification; дедуп: fingerprint = project+type+entity+field, одна проблема ≠ 15 issues.
- Источник: `01b_requirements_catalog_part2.md` REQ-203 ← TZ Ч.10 §10.47–10.49 строки 20261–20331.
- Статус: PARTIAL
- Frontend: Control Center IssuesSection + IssueDetailCard + EditIssueDialog (control.tsx); Resolve.
- API: POST /issues, PATCH /issues/{id}, POST /issues/{id}/resolve (issues.py).
- Backend: issue_service.create_issue — дедуп по fingerprint (project_id+type+entity+field) с occurrence_count++ и аудитом каждого переобнаружения (issue_service.py:29-130); авто-resolve только системных Issues (AUTO_RESOLVABLE_STATUSES), ручные USER — не трогаются (demand_service.py:41-48).
- БД: issues с fingerprint/occurrence_count; CLOSED/ACCEPTED_RISK терминалы (workflows.py:210-221).
- Права: issue.resolve.
- Автоматизация: авто-Issues из delivery audit/demand/rules; уведомления CRITICAL_ISSUE.
- Тесты: shortage_resolution 47/47 (авто-resolve), smoke.
- Доказательства: код issue_service.py; MASTER D.3.
- Недостаток: «закрытие критического Issue требует evidence+verification» — resolve принимает текст resolution без обязательного evidence/верификатора (для AI-findings верификация есть, для issues — нет); отдельной стадии VERIFIED нет.
- Зависимости: REQ-067 (Issue Center — другой субагент), REQ-A051.
- Критерии готовности: дедуп и lifecycle — IMPLEMENTED; evidence-гейт закрытия критических — нет.

### REQ-204 — Risk Workflow: кандидат→официальный риск, эскалация
- Требование: RISK DETECTED→ASSESSED→MITIGATION_PLANNED→MONITORED→CLOSED; AI создаёт Risk Candidate, официальным риск становится по правилам организации; эскалация критических (дедлайн < 3 дней + критическое оборудование не поставлено).
- Источник: `01b_requirements_catalog_part2.md` REQ-204 ← TZ Ч.10 §10.50–10.51 строки 20335–20373.
- Статус: IMPLEMENTED
- Frontend: RisksTab — матрица IMPACT×PROBABILITY 3×3 (projects.tsx:3129-3188); CreateRiskDialog/AssessRiskDialog; AI-анализ с поллингом job (control.tsx:924).
- API: POST /risks, POST /risks/{id}/assess, POST /projects/{id}/risk-analysis (issues.py, projects.py).
- Backend: машина RISK (workflows.py:223-231); risk_score = probability×impact (issues.py:7); AI-анализ — job PROJECT_AUDIT/RISK_ANALYST (фinding, не авто-риск); планировщик: deadline_reminders (окно 3 дня) + overdue-эскалации (scheduler.py).
- БД: risks.
- Права: risk.update на закрытие (workflows.py:227).
- Автоматизация: AI предлагает — человек регистрирует (создание только POST /risks); эскалации по расписанию.
- Тесты: smoke; планировщик — p1_6-профиль.
- Доказательства: код workflows.py:223-231; 03_frontend строки 218, 263.
- Недостаток: сценарий «deadline < 3 дня AND критическое оборудование не доставлено → CRITICAL RISK» как готовое правило не заведён (закрывается deadline_reminders + demand risk_flags, но не создаёт Risk автоматически).
- Зависимости: REQ-211 (эскалации), REQ-210 (health).
- Критерии готовности: риск-машина + оценка + AI-кандидат + эскалация сроков — связка есть.

### REQ-A046 — ACT LIFECYCLE: статус-машина актов (RR §15)
- Требование: ACT DRAFT→SUBMITTED→APPROVED/REJECTED; APPROVED→REJECTED аннулирует Revenue; единственный путь — POST /acts/{id}/transition; approved_by сервер; amount>0 при утверждении; обход PATCH → 409.
- Источник: `01c_requirements_addendum.md` REQ-A046 ← RR строки 329–343.
- Статус: IMPLEMENTED
- Frontend: ExecutionView «Акты — закрывающие документы»: список+создание+переходы (operations.tsx:3382-3431, 3972-4074 CreateActDialog).
- API: POST /acts/{act_id}/transition (execution.py:243-307).
- Backend: машина ACT (workflows.py:189-208); assert_transition; approved_by пишет сервер (execution.py:287); amount>0 (279-283); sync_act_revenue (294); ACT_STATUS_CHANGED + аудит TRANSITION; изоляция: _validate_act_create (проект своей org, WP принадлежит проекту).
- БД: acts (1 APPROVED в живой БД), revenues (source_type=ACT).
- Права: execution.update на все переходы.
- Автоматизация: Revenue ACTUAL синхронно статусу (аннулирование снимает).
- Тесты: regression_acts_lifecycle 34/34 (машина A1–A11, финансы B1–B7, права C0–C8, аудит D1–D3); p15_contract_freeze (ассерт 409).
- Доказательства: код execution.py:243-307, workflows.py:189-208; RR §15.
- Недостаток: подача и утверждение одним правом execution.update (разделение «подал/утвердил» — решение владельца); сумма APPROVED-акта остаётся редактируемой (Revenue синхронна) — противоречие №7; ворота «поставки приняты/работы закрыты» перед утверждением не введены (invent-запрет).
- Зависимости: REQ-A004, REQ-A005.
- Критерии готовности: все 34 проверки регрессии + живой кейс АКТ-2025-0044 (Revenue 502 250 сходится) — RR:338-339.

---

# 4. ДОМЕН 2 — ДОГОВОРЫ И СОГЛАСОВАНИЯ

### REQ-007 — Договорной контур: состав
- Требование: договоры; приложения; обязательства; сроки; финансовые условия; спецификации; ограничения; согласованные изменения; контроль соответствия КП.
- Источник: `01_requirements_catalog.md` REQ-007 ← TZ §3 строки 81–92.
- Статус: PARTIAL
- Frontend: ProjectsView «договоры» (projects.tsx:175-198), CreateMenu «Договор из КП» (create-menu.tsx:557-576).
- API: /contracts CRUD (generic), /contracts/from-quote, /contracts/{id}/transition, /contracts/next-number.
- Backend: машина CONTRACT (workflows.py:52-62); ContractClause модель (projects.py:41-43).
- БД: contracts 80 (72 DRAFT/5 ACTIVE/3 COMPLETED), contract_versions 0, contract_clauses 4.
- Права: contract.update (SIGNED/ACTIVE переходы), contract.create.
- Автоматизация:Truth-конфликт CONTRACT vs APPROVED_SPECIFICATION блокирует закрытие (truth_service).
- Тесты: truth_conflicts 22/22 (договор 1 040 000 vs спецификация 1 120 000).
- Доказательства: код workflows.py:52-62; счётчики БД ro.
- Недостаток: «приложения» и «ограничения» как отдельные сущности не выделены; contract_versions пуст — версионирование договоров процессом не используется; обязательства — только clauses (4 записи), без сроков/статусов исполнения.
- Зависимости: REQ-055, REQ-120.
- Критерии готовности: каркас договоров + КП-происхождение + сверка через Truth — есть; глубина (обязательства/приложения) — частичная.

### REQ-055 — Contract Intelligence: сравнение Договор ↔ утверждённое КП (10 параметров)
- Требование: после получения договора система сравнивает с КП: позиции, количество, цены, сроки, условия оплаты, гарантия, ответственность, допобязательства, приложения, спецификации.
- Источник: `01_requirements_catalog.md` REQ-055 ← TZ Ч.2 §20 строки 1716–1733.
- Статус: PARTIAL
- Frontend: кнопки AI-аудита договора в контуре договоров нет (MASTER B.1).
- API: только общий POST /ai/analyze (agent=CONTRACT_AUDITOR).
- Backend: CONTRACT_AUDITOR runner — построчная сверка договор↔КП (qty/цена, difflib≥0.6) с findings (runners.py:97-376), но **не встроен в контур**: триггеров в contracts.py нет (MASTER D.4 — dead code по кнопке).
- БД: ai_findings + evidence.
- Права: ai.run.
- Автоматизация: ручной запуск; событийного триггера CONTRACT_CREATED → аудит нет.
- Тесты: нет отдельного набора (MASTER B.1).
- Доказательства: MASTER B.1 TZ §20 PARTIAL; D.4 (не встроенные агенты).
- Недостаток: свера выполняется только по явному /ai/analyze; 10-параметрного покрытия нет (qty/цена/текст), «условия оплаты/гарантия/ответственность» — не извлекаются структурно (contract_clauses не наполняются pipeline).
- Зависимости: REQ-056, REQ-160 (AI — другой субагент).
- Критерии готовности: механика сверки есть; встраивание в процесс и полнота параметров — нет.

### REQ-056 — Contract Deviation (сущность отклонения договора)
- Требование: КП 20 vs договор 22 → CONTRACT DEVIATION (type QUANTITY_CHANGE, impact, status REVIEW REQUIRED).
- Источник: `01_requirements_catalog.md` REQ-056 ← TZ Ч.2 §21 строки 1737–1762.
- Статус: PARTIAL
- Frontend: TruthTab — карточка конфликта с обеими сторонами (projects.tsx:1097+).
- API: POST /projects/{id}/truth/conflicts/{cid}/resolve (projects.py:200-224).
- Backend: отклонение договора фиксируется как **CONFLICT Project Truth** (CONTRACT vs APPROVED_SPECIFICATION), с обеими сторонами, стабильным conflict_id; ручное разрешение с основанием (truth_snapshot_service, P1-3).
- БД: project_truth_conflict_resolutions (0 строк — резолюции не применялись живым процессом).
- Права: project.update на resolve.
- Автоматизация: детект при пересчёте Truth; конфликт виден в Attention Center.
- Тесты: truth_conflicts 22/22; truth_persistence 34/34.
- Доказательства: MASTER B.1 TZ §21 PARTIAL; D.1.
- Недостаток: отдельной сущности CONTRACT DEVIATION с типом/статусом нет — семантика сведена к Truth-конфликту; 4-сторонняя сверка (договор↔КП↔спецификация↔закупки) отсутствует; резолюция не меняет авторитетное значение в расчётах (нет financial override).
- Зависимости: REQ-055, REQ-126.
- Критерии готовности: обнаружение и видимость отклонения — есть; типизация и влияние как в ТЗ — частично.

### REQ-197 — Contract Workflow (DRAFT→SIGNED→ACTIVE→COMPLETED) + Project Creation
- Требование: машина договора DRAFT→INTERNAL_REVIEW→LEGAL_REVIEW→APPROVAL→SIGNED→ACTIVE→COMPLETED; проект возникает из RFQ WON/вручную/CRM и связывает Client/Contract/Specifications/Documents/Budget/Schedule.
- Источник: `01b_requirements_catalog_part2.md` REQ-197 ← TZ Ч.10 §10.27–10.29 строки 19811–19895.
- Статус: IMPLEMENTED
- Frontend: CreateMenu → договор из КП → проект (create-menu.tsx:557-576); переходы договора в UI договоров.
- API: POST /contracts/{contract_id}/transition (contracts.py:96-152), POST /contracts/from-quote (contracts.py:153-199), POST /projects.
- Backend: машина CONTRACT (workflows.py:52-62, permission на SIGNED/ACTIVE→COMPLETED); from-quote — атомарное создание договора+проекта со связями; PROJECT_CREATED событие → уведомление (subscribers.py:138).
- БД: contracts 80, contracts TRANSITION-аудит 28.
- Права: contract.update; project.create.
- Автоматизация: seed-сценарий и smoke проходят всю цепочку RFQ WON → договор → проект.
- Тесты: smoke (цепочка), p15_pilot_trace.
- Доказательства: код contracts.py, workflows.py:52-62; MASTER B.2 TZ §22 VERIFIED.
- Недостаток: clause extraction (Contract Intelligence часть) — вне этой записи (см. REQ-055); LEGAL_REVIEW как отдельная роль не выделена (право contract.update).
- Зависимости: REQ-057, REQ-055.
- Критерии готовности: машина + создание проекта со связями — реализовано и покрыто smoke.

### REQ-205 — Approval Engine: универсальные согласования (sequential/parallel)
- Требование: Entity → Policy → Approvers → Request → Decision; последовательные (Manager→Chief→Director) и параллельные (Finance+Technical) цепочки; reject меняет статус и аудируется с причиной.
- Источник: `01b_requirements_catalog_part2.md` REQ-205 ← TZ Ч.10 §10.52–10.56 строки 20377–20453.
- Статус: IMPLEMENTED
- Frontend: согласования в коммерческом контуре (commercial.tsx — очередь PENDING с approve/reject).
- API: GET /approvals, POST /approvals/{id}/decide (approvals.py:21-127).
- Backend: ApprovalRequest + ApprovalStep (step_order — последовательные; параллельные — шаги одного уровня), SLA-эскалация 48 ч планировщиком на роль org.settings.approval_escalation_role (scheduler.py:164-198, дедуп 24 ч); решение применяется к сущности (_apply_decision_to_entity); аудирование с причиной.
- БД: approval_requests 497 (404 PENDING — из них 402 «непиннутых» legacy, 86 APPROVED), approval_steps.
- Права: права целевой сущности (quote.approve и т.п.).
- Автоматизация: эскалации планировщиком; VERSION-пиннинг согласования к версии КП (P1-5).
- Тесты: smoke; e2e_p1_5_quote_approval_version 16.
- Доказательства: MASTER B.2 TZ §25 VERIFIED; код approvals.py.
- Недостаток: политик выбора аппруверов по условию (policy engine) нет — цепочки задаются при создании; legacy-хвост 402 PENDING вне SLA-механики (data-fix — решение владельца).
- Зависимости: REQ-A030, REQ-058.
- Критерии готовности: движок + эскалации + аудит — работают (86 APPROVED живых).

### REQ-A029 — Карта особых прав (approve/override)
- Требование: шесть прав определяют согласования: quote.approve; procurement.approve; change.approve; equipment.approve_alternative; margin.override; closure.override — с указанными наборами ролей; источник истины — код permissions.py.
- Источник: `01c_requirements_addendum.md` REQ-A029 ← PRM строки 31–42.
- Статус: PARTIAL
- Frontend: permission-aware UI (кнопки скрыты без права: PoDetailsDialog canApprove; SupplyView me-гейты).
- API: auth.require на каждом переходе (проверено: place-order 403, PO APPROVAL→SENT 403 без procurement.approve).
- Backend: core/permissions.py — 108 прав, 13 ролей; спец-права margin.override (FINANCIAL_MANAGER), closure.override (PROJECT_MANAGER) присутствуют; каждый переход ворота читает permission из машины.
- БД: permissions/role_permissions синхронизируются на каждом старте (sync_rbac).
- Права: см. требование.
- Автоматизация: эскалации «право только у OWNER/ADMIN» → ADMIN (REQ-A030).
- Тесты: e2e_p1_7_security (негативные 403); po_transitions RBAC-группа; spec_linking (VIEWER 403).
- Доказательства: 02_backend §7 (108 прав/13 ролей); RR §17 (RBAC-асимметрия честная).
- Недостаток: **противоречие №4 — документ обещает 114 прав, в коде 108** (подсчёт 17.10; по правилу PRM «код > документ» требуется ревизия матрицы); полный diff составов ролей по 6 правам в этой задаче не снимался поэлементно.
- Зависимости: REQ-A030, REQ-A003.
- Критерии готовности: права работают и проверены негативными тестами; численность/состав — конфликт документ↔код.

### REQ-A030 — Механизм эскалации согласований (SLA 48 ч)
- Требование: org.settings.approval_escalation_role (по умолчанию ADMIN); PENDING дольше SLA (48 ч) → CRITICAL-уведомление роли; просроченные задачи эскалируются; дедуп 24 ч; «Escalates to» по правам.
- Источник: `01c_requirements_addendum.md` REQ-A030 ← PRM строки 44–67.
- Статус: IMPLEMENTED
- Frontend: колокольчик уведомлений (app-shell), категории.
- API: GET /notifications (+/read, /read-all).
- Backend: scheduler.approval_sla_check (48 ч, раз в сутки), deadline_reminders (окно 3 дня, дедуп 24 ч), overdue_task_escalation, ROLE_ALIASES + fallback ADMIN (02_backend §6.1-6.2).
- БД: notifications 862+; approval_requests PENDING.
- Права: — (системная автоматизация).
- Автоматизация: полностью планировщиком.
- Тесты: W9 (PC:84); контрольный прогон PRM.
- Доказательства: 02_backend §6.2 (scheduler задачи); MASTER D.3 (эскалации работают).
- Недостаток: внешние каналы (EMAIL/TELEGRAM) не отправляются — эскалация только in-app; APPROVAL_* события не эмитятся проактивно (подписчики ждут, D.3).
- Зависимости: REQ-A029, REQ-A006.
- Критерии готовности: SLA-механика активна; состав уведомлений соответствует in-app-каналу пилота.

---

# 5. ДОМЕН 3 — ЗАКУПКИ И ПОТРЕБНОСТИ

### REQ-009 — Закупочный контур: состав
- Требование: потребность; закупочная спецификация; поставщики; запросы цен; заказы; счета; подтверждения; фактические закупочные цены.
- Источник: `01_requirements_catalog.md` REQ-009 ← TZ §3 строки 105–115.
- Статус: PARTIAL
- Frontend: ProcurementView — заявки/заказы/потребность/сравнение (operations.tsx:167-1529).
- API: /procurement-requests*, /purchase-orders*, /projects/{id}/demand*, /supplier-quotes, /compare-suppliers.
- Backend: demand_service (542), procurement.py (409), finance (COMMITTED по PO, фактические цены — delivery_items.unit_price).
- БД: procurement_requests (1090), purchase_orders (1105), purchase_order_items (1109), supplier_quotes (2).
- Права: procurement.read/create/update/approve.
- Автоматизация: place-order — производный путь; COMMITTED Cost синхронно.
- Тесты: po_transitions 49/49; smoke (сценарий 10, 51/51).
- Доказательства: счётчики БД ro; 02_backend §3.
- Недостаток: «счета» (supplier invoices) как сущность отсутствуют; «запросы цен» — supplier_quotes есть, но живых записей 2 (процесс почти не использовался); «подтверждения» поставщиков — статус CONFIRMED вручную.
- Зависимости: REQ-060, REQ-061.
- Критерии готовности: потребность→заказ→цена покрыты; счета — нет.

### REQ-060 — Закупочная потребность (PROJECT→REQUIRED→STOCK→ORDERED→AVAILABLE→PR) + PR с 8 полями
- Требование: закупка начинается с расчёта потребности (не «кнопка создать заказ»); PR: проект, позиция, количество, требуемая дата, приоритет, поставщик, плановая цена, статус.
- Источник: `01_requirements_catalog.md` REQ-060 ← TZ Ч.2 §27–28 строки 1873–1906.
- Статус: IMPLEMENTED
- Frontend: DemandDetailDrawer с раскладкой бакетов и drill-down источников (operations.tsx:1000-1416); создание PR из потребности.
- API: GET /projects/{id}/demand (procurement.py:302-322), POST /projects/{id}/demand/recalculate (325-367), POST /procurement-requests + /items.
- Backend: domain/demand.compute_demand — **11 непересекающихся бакетов** REQUIRED→STOCK→RESERVED→AVAILABLE→ORDERED→CONFIRMED→EXPECTED→RECEIVED→RECEIVED_PENDING→INSTALLED→GAP + row_status COVERED/PARTIAL/OPEN/RISK + риск остановки проекта; инварианты бакетов (domain/demand.py:42-62); PR-модель со всеми 8 полями (procurement.py:13-31).
- БД: procurement_requests 1090; stock_items; PO items received_quantity.
- Права: procurement.read на расчёт (recalculate — procurement.read с побочными синхронизациями — см. недостаток).
- Автоматизация: recalc синхронизирует Issues и shortage-lifecycle.
- Тесты: smoke (demand coverage), dac.
- Доказательства: код demand_service.py:59-313; MASTER B.3 (различение статусов количества VERIFIED).
- Недостаток: recalc — ручной/по открытию вкладки (не событийный) — GAP может устаревать между приёмкой и пересчётом (D.8#10); право на recalc с побочными эффектами — procurement.read (лёгкое право для мутаций статусов shortage/Issue).
- Зависимости: REQ-199, REQ-063.
- Критерии готовности: формула потребности и PR — соответствуют ТЗ; «6-шаговый расчёт» реализован расширенно (11 бакетов).

### REQ-061 — Supplier Quotes: загрузка, сравнение (8 параметров + последствия)
- Требование: загрузка предложений поставщиков; AI сравнивает цену/количество/срок/условия/производителя/модель/гарантию/доставку; сравнительная таблица с последствиями, не только «кто дешевле».
- Источник: `01_requirements_catalog.md` REQ-061 ← TZ Ч.2 §29–30 строки 1910–1938.
- Статус: PARTIAL
- Frontend: сравнение поставщиков в ProcurementView (operations.tsx:249).
- API: GET /procurement-requests/{id}/supplier-quotes, /compare-suppliers (procurement.py:258-299).
- Backend: сравнение детерминированное: coverage_percent по требуемым позициям, is_cheapest/is_fastest, payment_terms/warranty; ai_comment — поле модели (рекомендация, не решение).
- БД: supplier_quotes 2 (1 ACCEPTED/1 REJECTED), supplier_quote_items.
- Права: procurement.read.
- Автоматизация: нет авто-загрузки предложений (email-канал выключен в пилоте — REQ-A018).
- Тесты: нет отдельного набора (MASTER B.3 «smoke частично»).
- Доказательства: код procurement.py:270-299; счётчик БД.
- Недостаток: «AI-сравнение» — эвристики без AI-раннера; таблица последствий ограничена покрытием/ценой/сроком (рейтинг поставщика, history — в Supplier Intelligence отдельно); живых данных почти нет — процесс не exercised.
- Зависимости: REQ-199, REQ-069 (Supplier Intelligence — другой субагент).
- Критерии готовности: сравнительная таблица есть; полнота 8 параметров и AI-слой — частично.

### REQ-062 — Purchase Order + Purchase Deviation (5 контрольных вопросов при замене)
- Требование: PO связан с проектом/потребностью/позициями/поставщиком/согласованной ценой; при закупке другой позиции — проверка: допустимый аналог? подтверждение? характеристики? цена? изменение проектной документации?
- Источник: `01_requirements_catalog.md` REQ-062 ← TZ Ч.2 §31–32 строки 1941–1972.
- Статус: PARTIAL
- Frontend: PoDetailsDialog с D-10-предупреждением и трассировкой (operations.tsx:656-900).
- API: GET /purchase-orders/{id}/items (с specification_item_id — procurement.py:202-224), /total-check (227-255).
- Backend: отклонение цен — PRICE_DEVIATION аудита поставки (baseline = POItem.unit_price, факт = DeliveryItem.unit_price; UNKNOWN без данных); замены — WRONG_ITEM/UNAUTHORIZED_SUBSTITUTION; сумма заказа ≠ Σ позиций — PO_TOTAL_MISMATCH (D-10, без авто-исправления).
- БД: purchase_orders 1105 (147 SENT…242 CLOSED), delivery_audits: price DEVIATIONS 103, substitution 35.
- Права: procurement.update.
- Автоматизация: аудит при приёмке; issues с дедупом.
- Тесты: dac 71/71; canon (D-10 сценарии).
- Доказательства: код delivery_audit_service.py:48-55, 413-443; MASTER B.3 TZ §32 VERIFIED.
- Недостаток: «5 вопросов» как последовательная процедура не собрана (аналог → approval через equipment.approve_alternative; изменение документации — через CR), но нужные атомарные механизмы существуют по отдельности.
- Зависимости: REQ-192, REQ-A003.
- Критерии готовности: связи PO и контрольные суммы — IMPLEMENTED; агрегированная процедура отклонения — PARTIAL.

### REQ-123 — Схемы БД закупок/поставок (ч.4 §4.30–4.38) — backend-REQ
- Требование: procurement_requests+items (specification_item_id), supplier_quotes+items, purchase_orders+items (specification_item_id, quantity, unit_price), deliveries+items (ordered/delivered, condition, serial_numbers JSONB), warehouses+stock_items, acts, as_built.
- Источник: `01_requirements_catalog.md` REQ-123 ← TZ Ч.4 §4.30–4.38 строки 5962–6316.
- Статус: IMPLEMENTED
- Frontend: — (backend-REQ; UI потребляет).
- API: generic CRUD 33 ресурса + спец-эндпоинты.
- Backend: модели procurement.py/supply.py/execution.py — состав полей соответствует; расширения против ТЗ: accepted/rejected_quantity, unit_price на delivery_items (P0-6), overdelivery/schedule/price статусы в delivery_audits.
- БД: все таблицы существуют и заполнены (кроме warehouses/stock_items — см. недостаток).
- Права: RBAC-каталог.
- Автоматизация: — .
- Тесты: e2e_p1_8_foreign_keys (FK enforcement).
- Доказательства: модели (проверено 17.10); счётчики БД.
- Недостаток: справочники warehouses/stock_items — свободные статусы, в живой БД склад почти не использовался (приёмка не создаёт StockItem — осознанно, чтобы не дублировать учёт REQ-A017).
- Зависимости: REQ-180, REQ-063.
- Критерии готовности: операционная схема полностью развёрнута.

### REQ-180 — Операционные таблицы (ч.9 §9.47–9.64) + Project Truth Relations
- Требование: purchase_requests (items с source_type/source_id), delivery_audits (quantity/equipment/document/substitution), acts, handover_checks+items; Truth-отношения REQUIRED→…→APPROVED, каждый этап связан с реальным объектом.
- Источник: `01_requirements_catalog.md` REQ-180 ← TZ Ч.9 §9.47–9.64 строки 17196–17600.
- Статус: PARTIAL
- Frontend: TruthTab/Pipeline (проект), SupplyView.
- API: /projects/{id}/truth/traceability (projects.py:225-236), /specification-items/{id}/supply-trace.
- Backend: truth_service связывает линии по доказуемым идентификаторам (eq:/pn:/un:) — «каждый этап связан с реальным объектом» соблюдён строго (без эвристик).
- БД: delivery_audits с 7 статус-колонками (ТЗ-4 + P0-6 3 новых), handover_checks 370, acts, as_built.
- Права: specification.read на supply-trace.
- Автоматизация: Truth-пересчёт при действиях.
- Тесты: truth-наборы (34/15/22).
- Доказательства: код truth_service.py:24-289; счётчики БД.
- Недостаток: **source_type/source_id в PR items не реализованы** — связь позиции заявки с проектом через specification_item_id/equipment_id (семантический эквивалент, но отклонение от буквы схемы); связность SPEC→PO в живых данных 0/1109 (см. REQ-A048) — «связь этапов с реальными объектами» механически возможна, но процессом не заполняется.
- Зависимости: REQ-123, REQ-A048.
- Критерии готовности: таблицы/связи есть; схема отклоняется от буквы ТЗ по source_type/source_id; наполнение — процессная проблема.

### REQ-199 — Procurement Workflow (DEMAND→…→PO) + Demand Engine + правила закупок
- Требование: DEMAND IDENTIFIED→PR→SUPPLIER RFQ→QUOTES→COMPARISON→APPROVAL→PO; net_need = Required − Stock − Reserved − Ordered; правила: net_need>0→PR, expired quote→new quote, price>historical+threshold→warning; сравнение поставщиков без «одного AI score».
- Источник: `01b_requirements_catalog_part2.md` REQ-199 ← TZ Ч.10 §10.32–10.35 строки 19949–20031.
- Статус: PARTIAL
- Frontend: потребность → «добавить в заявку» → place-order (operations.tsx:477-497, 1416-1529).
- API: place-order (procurement.py:104-199), demand GET/recalculate.
- Backend: Demand Engine полностью (GAP-формула); place-order — единственный путь ORDERED (контракт FROZEN); сравнение — детерминированное (см. REQ-061).
- БД: PR 1087 ORDERED — машина exercised.
- Права: procurement.approve на IN_REVIEW→APPROVED.
- Автоматизация: события PURCHASE_REQUEST_CREATED/PURCHASE_ORDER_CREATED → уведомления закупщикам (subscribers.py:193).
- Тесты: po_transitions 49/49; smoke 51/51 (все bypass-строки §4 контракта).
- Доказательства: PROCUREMENT-PLACE-ORDER-CONTRACT.md (весь файл); код workflows.py:84-104.
- Недостаток: правила «expired supplier quote → request_new_quote» и «price > historical_average + threshold → warning» не реализованы (история цен поставщиков не ведётся); SUPPLIER RFQ-этап (запрос цен из системы) — ручной.
- Зависимости: REQ-060, REQ-061, REQ-A003.
- Критерии готовности: workflow и demand — IMPLEMENTED; 2 из 3 правил закупок — нет.

### REQ-A050 — PO Lifecycle UI (RR §18)
- Требование: карточка заказа: связи (проект, заявка ZK), позиции с покрытием поставками, D-10 предупреждение, счётчик позиций без связи со спецификацией; переходы по зеркальной карте машины; APPROVAL→SENT требует procurement.approve; производные статусы получения вручную не ставятся; AlertDialog последствий; RBAC.
- Источник: `01c_requirements_addendum.md` REQ-A050 ← RR строки 399–405.
- Статус: IMPLEMENTED
- Frontend: PoDetailsDialog + PO_TRANSITIONS-зеркало (operations.tsx:46-70, 656-900); self-loop PARTIALLY_RECEIVED не предлагается; статусы получения — read-only в UI.
- API: POST /purchase-orders/{id}/transition (procurement.py:370-409), GET /total-check, /items.
- Backend: серверная валидация всегда (422 WORKFLOW_ERROR); COMMITTED Cost синхронен (394-399); аудит TRANSITION.
- БД: audit purchase_order TRANSITION 1045.
- Права: procurement.update; procurement.approve на SENT (PO_APPROVE_REQUIRED, operations.tsx:61-62); VIEWER/PM/FINANCIAL — без кнопок.
- Автоматизация: авто-статусы только из приёмки поставок (receive, supply.py:180-221).
- Тесты: regression_po_transitions 49/49 (данные, 422, RBAC, чужая org 404, COMMITTED не дублируется).
- Доказательства: код operations.tsx:46-70; RR §18.
- Недостаток: интерактивный клик OWNER на живом стенде не выполнялся (write-запрет аудита) — покрыто изолированной регрессией (RR:404).
- Зависимости: REQ-A003, REQ-A047.
- Критерии готовности: 49/49 + зеркало машины в UI — полное соответствие RR.

### REQ-151 — Procurement/Supply UI-экраны (операционные, с негативными индикациями)
- Требование: экраны: Open Requests/Waiting Quotes/Orders/Delayed; сравнение поставщиков с обоснованием-рекомендацией; Supply Control (Ordered/Delivered/Missing/Delayed); Delivery Audit UI (SHORTAGE/POTENTIAL SUBSTITUTION).
- Источник: `01_requirements_catalog.md` REQ-151 ← TZ Ч.6 §6.23–6.27 строки 10589–10773.
- Статус: PARTIAL
- Frontend: ProcurementView (сводки + потребность + place-order), SupplyView (реестр, приёмка, осмотр, аудит-findings, shortage-карточки — operations.tsx:2972-3382).
- API: те же, что REQ-060/063.
- Backend: findings аудита с expected/actual/difference/evidence/impact/action (delivery_audit_service.py:399-443).
- БД: delivery_audits 1157 (904 DEVIATIONS).
- Права: procurement.read / supply.read.
- Автоматизация: аудит автоматом при receive.
- Тесты: dac 71/71 (данные UI-карточки).
- Доказательства: 03_frontend строки 55-56, 122, 259-260.
- Недостаток: AI-комментарий-рекомендация при сравнении поставщиков в UI не выводится (поле ai_comment есть, рантайм-заполнения нет); агрегат «Delayed 47» — есть через ETA/risk_flags, но отдельного сводного блока «Supply Control» с цвет-статусами проектов нет (есть Demand-таб и Attention).
- Зависимости: REQ-061, REQ-063.
- Критерии готовности: операционные экраны с отклонениями — есть; рекомендательный AI-слой — нет.

---

# 6. ДОМЕН 4 — ПОСТАВКА И ПРИЁМКА

### REQ-010 — Контур поставок: состав
- Требование: отгрузки; поставки; количество; артикулы; серийные номера; комплектность; недопоставки; замены; повреждения; отклонения.
- Источник: `01_requirements_catalog.md` REQ-010 ← TZ §3 строки 116–128.
- Статус: IMPLEMENTED
- Frontend: SupplyView — реестр, карточка поставки, аудиты, недопоставки (operations.tsx:2972-3382).
- API: /deliveries*, /shortages*, /stock.
- Backend: delivery_audit_service — SHORTAGE/WRONG_ITEM/UNAUTHORIZED_SUBSTITUTION/OVERDELIVERY/LATE_DELIVERY/PRICE_DEVIATION + condition OK|DAMAGED|REPLACED|DEVIATION (models/supply.py:47).
- БД: deliveries 1052 (370 ACCEPTED/355 PARTIALLY_ACCEPTED/242 RECEIVED/49 INSPECTION/36 EXPECTED), delivery_items с serial_numbers, delivery_audits 1157.
- Права: supply.read/update.
- Автоматизация: аудит при receive; Issues/Shortage автоматически.
- Тесты: dac 71/71.
- Доказательства: счётчики БД; код models/supply.py:13-67.
- Недостаток: «отгрузка» и «поставка» — одна сущность (shipments отдельно нет — семантическое слияние допустимое).
- Зависимости: REQ-063, REQ-A047.
- Критерии готовности: все 10 элементов ТЗ имеют реализацию (artikul/serial/condition/shortage/substitution/damage).

### REQ-063 — Supply Control + Shortage Engine + частичные поставки
- Требование: атрибуты поставки (заказ, дата, количество, позиции, серийные, документы, фактическое получение); авто-выявление ORDERED 20 / DELIVERED 18 / SHORTAGE 2 со связью с потребностью; «проект не может быть полностью укомплектован»; частичные поставки до Complete.
- Источник: `01_requirements_catalog.md` REQ-063 ← TZ Ч.2 §33–35 строки 1975–2025.
- Статус: IMPLEMENTED
- Frontend: карточка поставки + findings; Demand-строки с GAP и риском остановки.
- API: POST /deliveries/{id}/receive, GET /shortages, GET /projects/{id}/demand.
- Backend: shortage дедуп по PO-позиции (P0-6), связь с проектной потребностью через demand GAP; risk-флаг остановки (eta_risk_flags); частичность: EXPECTED = Σ max(qty−received,0) активных PO, авто PARTIALLY_RECEIVED/RECEIVED (demand_service.py:147-155; supply.py:170-183).
- БД: shortages 623 (439 OPEN/180 CLOSED/4 PARTIALLY_CLOSED), po_items.received_quantity.
- Права: supply.update.
- Автоматизация: полный цикл: приёмка → аудит → shortage → Issue → Demand GAP.
- Тесты: dac 71/71; shortage_resolution 47/47.
- Доказательства: код demand_service, supply.py; MASTER B.3 TZ §33–35 VERIFIED.
- Недостаток: двойной учёт предотвращён бакетами; неатомарность receive-инкремента исправлена P0 (атомарный UPDATE, supply.py:169-178); OPEN 439 в живых данных — накопленный демо-хвост (D.8#19), не дефект механики.
- Зависимости: REQ-191, REQ-A051.
- Критерии готовности: shortage-математика, частичность, связь с потребностью — соответствуют ТЗ.

### REQ-135 — Deliveries API: receive + авто-проверка ORDERED vs DELIVERED vs SPECIFICATION
- Требование: GET/POST/PATCH + POST /deliveries/{id}/receive; после получения — DELIVERY_RECEIVED и автопроверка.
- Источник: `01_requirements_catalog.md` REQ-135 ← TZ Ч.5 §5.29–5.31 строки 8370–8462.
- Статус: IMPLEMENTED
- Frontend: RegisterDeliveryDialog / ReceiveDeliveryDialog / InspectionDialog (operations.tsx:1529-2086).
- API: POST /deliveries (generic + _validate_delivery_create изоляция), POST /receive (supply.py:98-238), POST /transition (311-439), GET /items (442-499), GET/POST /audit (551-600).
- Backend: receive — один commit (приёмка+позиции+PO-статус через машину+аудит+DELIVERY_RECEIVED+аудит поставки, supply.py:223-237); PATCH статуса → 409 ENDPOINT_ONLY; org-изоляция кросс-заказных ссылок (P0-6, 130-153).
- БД: deliveries/audits/events (outbox 0 необработанных).
- Права: supply.update.
- Автоматизация: аудирование запускается всегда после receive.
- Тесты: dac 71/71; p0_integrity (S3).
- Доказательства: код supply.py:98-238.
- Недостаток: generic PATCH самой поставки (не статуса) ограничен write_fields; PATCH-эндпоинт ТЗ реализован с ограничениями ENDPOINT_ONLY — осознанное ужесточение.
- Зависимости: REQ-200, REQ-T029.
- Критерии готовности: контракт приёмки полностью реализован и защищён.

### REQ-191 — Правило Shortage (с учётом частичных поставок) [+ Margin Guard как правило]
- Требование: IF delivered < ordered THEN CREATE_ISSUE(SHORTAGE), но с учётом частичных поставок (partial_delivery_allowed и срок следующей поставки — заказано 100, поставлено 60 «не обязательно ошибка»).
- Источник: `01b_requirements_catalog_part2.md` REQ-191 ← TZ Ч.10 §10.11–10.12 строки 19433–19483.
- Статус: IMPLEMENTED
- Frontend: shortage-карточки с ожидаемой датой следующей поставки.
- API: GET /shortages, GET /deliveries/{id}/audit.
- Backend: shortage создаётся с expected_delivery_date (из PO expected), дедап по PO-item: повторная частичная поставка ОБНОВЛЯЕТ открытую запись (models/supply.py:69-77; delivery_audit_service._upsert_shortage_record:236-305); sync при recalc: физическое покрытие → CLOSED, компенсация EXPECTED → PARTIALLY_CLOSED, реальный дефицит → без изменения статуса.
- БД: shortages 623; delivery_audits quantity DEVIATIONS 623.
- Права: supply.update (ручные решения).
- Автоматизация: авто-создание/закрытие.
- Тесты: shortage_resolution 47/47 (включая частичные).
- Доказательства: код demand_service.py:452-542.
- Недостаток: требование маржи той же записи ТЗ (Margin Guard) — коммерческий контур, здесь не оценивалось (см. каталог части коммерции).
- Зависимости: REQ-063, REQ-A051.
- Критерии готовности: правило shortage с частичностью — реализовано по семантике ТЗ.

### REQ-192 — Wrong Equipment / Unauthorized Substitution (детекция без AI)
- Требование: IF delivered.equipment != ordered.equipment THEN CREATE_ISSUE(WRONG_ITEM) + TRIGGER_AI_COMPATIBILITY; IF != specification AND no approved change THEN UNAUTHORIZED_SUBSTITUTION — «должно работать без AI».
- Источник: `01b_requirements_catalog_part2.md` REQ-192 ← TZ Ч.10 §10.13–10.14 строки 19487–19520.
- Статус: PARTIAL
- Frontend: findings-таблица аудита с типами WRONG_ITEM/UNAUTHORIZED_SUBSTITUTION (operations.tsx FindingsTable).
- API: GET/POST /deliveries/{id}/audit; /ai/analyze (SUBSTITUTION_ANALYST).
- Backend: детекция без AI — delivery_audit_service перехватывает sys-wrong-item/sys-unauthorized-substitution: Issue + SUBSTITUTION_DETECTED событие (delivery_audit_service.py:413-443); авто-верификация монтажа → Issue UNAUTHORIZED_SUBSTITUTION (execution.py:107-118).
- БД: substitution DEVIATIONS 35.
- Права: supply.read (аудит), ai.run (анализ).
- Автоматизация: Issue создаётся автоматически; **TRIGGER_AI_ANALYSIS как action в rule_engine._ACTION_EXECUTORS не реализован** (rule_engine.py:639-650) — авто-эскалация к SUBSTITUTION_ANALYST не работает, анализ по кнопке.
- Тесты: dac (группы замены); truth_matching_strictness.
- Доказательства: код delivery_audit_service.py:413-443; rule_engine.py:639-650 (отсутствие действия).
- Недостаток: первая половина ТЗ-требования (AI compatibility analysis) не автоматизирована — созданное Issue нужно анализировать вручную; «Potentially compatible / …» классификация — только через /ai/analyze.
- Зависимости: REQ-062, REQ-160 (AI).
- Критерии готовности: детекция и Issue — без AI работает (IMPLEMENTED-часть); автоматический AI-анализ совместимости — нет.

### REQ-200 — PO Workflow + Delivery Workflow + инспекция + обработка расхождений
- Требование: PO DRAFT→REVIEW→APPROVAL→SENT→CONFIRMED→PARTIALLY_RECEIVED→RECEIVED→CLOSED; DELIVERY EXPECTED→IN_TRANSIT→RECEIVED→INSPECTION→ACCEPTED/PARTIALLY_ACCEPTED/REJECTED; инспекция quantity/equipment/article/manufacturer/serial/condition/documentation/substitution; расхождение → WRONG_ITEM + AI-check + BLOCKED/ACCEPTED_WITH_APPROVAL.
- Источник: `01b_requirements_catalog_part2.md` REQ-200 ← TZ Ч.10 §10.36–10.39 строки 20035–20115.
- Статус: IMPLEMENTED
- Frontend: зеркала обеих машин (operations.tsx:46-70 PO; DELIVERY-переходы SupplyView).
- API: /purchase-orders/{id}/transition; /deliveries/{id}/transition (inspect→terminal с items).
- Backend: обе машины в workflows.py:105-127; приёмка PO через машину (P0, supply.py:180-221: старт только CONFIRMED/PARTIALLY_RECEIVED/RECEIVED, assert_transition, аудит, событие); инспекция: quantity (accepted/rejected), equipment/manufacturer/model (equipment_status, WRONG_ITEM), condition, serial (запись), documentation (document_status), substitution (substitution_status).
- БД: PO-статусы распределены по всей машине (147 SENT…242 CLOSED); deliveries INSPECTION 49.
- Права: supply.update; procurement.approve (APPROVAL→SENT).
- Автоматизация: авто-статусы PO при приёмке; BLOCKED-семантика расхождения — Issue + статус DEVIATIONS (вместо блокировки статуса поставки).
- Тесты: p0_integrity 226/226 (S3 приёмка PO); dac 71/71; po_transitions 49/49.
- Доказательства: код supply.py:180-238; workflows.py:105-127.
- Недостаток: «STATUS: BLOCKED / ACCEPTED_WITH_APPROVAL» ТЗ реализован как фиксация Issue (поставка может быть принята, расхождение остаётся в аудите) — семантика зафиксирована в RR §16 как осознанная (решение по поставке — осмотр с reason); CONFLICT №1 (IN_TRANSIT обязателен?) — в реализации не обязателен (receive из EXPECTED допустим) — вопрос владельцу.
- Зависимости: REQ-T029, REQ-A047.
- Критерии готовности: машины, инспекция, расхождения — соответствуют; блокирующая семантика — упрощена до фиксации несоответствия.

### REQ-A047 — Delivery Acceptance: результаты осмотра через единственный путь (RR §16)
- Требование: items [{delivery_item_id, accepted, rejected, condition}] только для INSPECTION→terminal; валидации (позиция принадлежит, неотрицательные, принят+отклонён ≤ поставлено); ACCEPTED требует полной приёмки всех позиций; REJECTED отклоняет всё; отклонение требует reason; повтор невозможен.
- Источник: `01c_requirements_addendum.md` REQ-A047 ← RR строки 351–366.
- Статус: IMPLEMENTED
- Frontend: InspectionDialog с по-позиционными результатами (operations.tsx:1849-2086).
- API: POST /deliveries/{id}/transition (supply.py:311-439).
- Backend: _parse_inspection_items (241-286) — все валидации; _full_acceptance/_full_rejection (298-308); reason обязателен при rejected>0 (401-406); терминальные без исходящих → 422 повтор; LATE-issues резолвятся при приёмке (409-415); ACTUAL Cost по принятым (416-420).
- БД: delivery_items.accepted/rejected/condition.
- Права: supply.update.
- Автоматизация: финансовый синк при ACCEPTED/PARTIALLY_ACCEPTED.
- Тесты: regression_delivery_acceptance 71/71 (чужая позиция 422, ACCEPTED при отклонённой 422, сумма > поставленного 422, reason обязателен, частичная 7/3).
- Доказательства: код supply.py:241-439; RR §16.
- Недостаток: разграничение ACCEPTED vs PARTIALLY_ACCEPTED для «полностью принятой частичной поставки» — за оператором (RR:364); «кратность приёмки» из задания не найдена в RR (оговорка 6 каталога ADD).
- Зависимости: REQ-A048, REQ-A003.
- Критерии готовности: 71/71 + код — полное соответствие RR.

### REQ-A048 — Lineage SPEC → PO → DELIVERY + изоляция (RR §16)
- Требование: позиция поставки наследует specification_item_id позиции заказа (явный FK, не эвристика); валидация явной ссылки (org 422, проект, противоречие); ручное сопоставление link-spec с аудитом SPEC_LINK_UPDATE; терминальная поставка — заморозка; чтение позиций с basis PO_LINE/EXPLICIT/MANUAL/UNCONFIRMED; supply-trace только по FK.
- Источник: `01c_requirements_addendum.md` REQ-A048 ← RR строки 356–366.
- Статус: IMPLEMENTED
- Frontend: DeliveryDetailsDialog с бейджами basis + LinkSpecDialog (operations.tsx:2087-2437).
- API: POST /deliveries/{id}/items/{item_id}/link-spec (supply.py:500-548), GET /deliveries/{id}/items (442-499), GET /specification-items/{item_id}/supply-trace.
- Backend: наследование при receive (supply.py:155-168); _validate_spec_item_link (57-97) — org/проект/противоречие 422; заморозка терминала (516-520); идемпотентность повторной связи без второй аудиторной записи (536-539).
- БД: purchase_order_items.specification_item_id — **0/1109 заполнено; delivery_items — 1/1018** (живые данные ro 17.10).
- Права: supply.update (link), specification.read (trace).
- Автоматизация: наследование автоматом при регистрации поставки по PO.
- Тесты: dac 71/71 (группы C–E), spec_linking 30/30.
- Доказательства: код supply.py:57-168, 500-548; счётчики БД.
- Недостаток: **функция IMPLEMENTED, но живой процесс линков не использует** (0/1109) — трассировка до спецификации в существующих данных недоказуема (MASTER D.8#4, P1); механизм и процессный разрыв разделены.
- Зависимости: REQ-A049, REQ-A045.
- Критерии готовности: механика + валидации + заморозка + аудит — по RR полностью; наполнение данных — вне кода.

### REQ-A049 — Manual Specification Linking UI (RR §17)
- Требование: LinkSpecDialog поверх неизменного backend: выбор из позиций спецификации проекта поставки, бейдж basis, предупреждение о последствиях, только явный клик, 403-состояние (WAREHOUSE_MANAGER без specification.read), история связи, идемпотентный повтор.
- Источник: `01c_requirements_addendum.md` REQ-A049 ← RR строки 377–393.
- Статус: IMPLEMENTED
- Frontend: LinkSpecDialog + «Подтвердить связь» в UNCONFIRM-строках (operations.tsx:2087-2437, me-гейт).
- API: POST link-spec; GET /specifications/{id}/items.
- Backend: backend не менялся (RR:393).
- БД: SPEC_LINK_UPDATE аудитов 0 — диалог живым процессом не применялся.
- Права: supply.update + specification.read (асимметрия показывается честно).
- Автоматизация: — (ручное сопоставление).
- Тесты: regression_spec_linking 30/30 (A–E: разрешённое → EXPLICIT, отказы, идемпотентность, VIEWER 403).
- Доказательства: RR §17; код operations.tsx:2087+.
- Недостаток: RBAC-асимметрия (WAREHOUSE_MANAGER не может выполнить сопоставление) — зафиксирована, расширение — решение владельца; живых применений 0.
- Зависимости: REQ-A048.
- Критерии готовности: 30/30; браузерная верификация GET-only (RR:392).

### REQ-A051 — Shortage Resolution & Cancellation (RR §19)
- Требование: машина SHORTAGE — только ручные переходы OPEN/PARTIALLY_CLOSED → CANCELLED | RESOLVED_ADMIN (reason ≥ 10, supply.update); POST /shortages/{id}/resolve; защита от автопересчёта (ручные статусы не перезаписываются, новая недопоставка → новая запись); решение не меняет финансы/количества/приёмки/покрытие; аудит RESOLVE + событие; связанный системный Issue закрывается; UI-карточка с предупреждениями; Closure Gate снимается.
- Источник: `01c_requirements_addendum.md` REQ-A051 ← RR строки 413–427.
- Статус: IMPLEMENTED
- Frontend: ShortageResolveDialog — количества, связи, предупреждение «Физический дефицит существует», кнопка disabled до 10 символов (operations.tsx:2759-2970).
- API: POST /shortages/{shortage_id}/resolve (supply.py:703-778), GET /shortages/{id} (635-700).
- Backend: машина SHORTAGE (workflows.py:128-155); SHORTAGE_DECISION_TARGETS (supply.py:630-632); assert_transition 422; защита: селекты только OPEN/PARTIALLY_CLOSED (_SHORTAGE_SYNC_STATUSES, delivery_audit_service.py:114); решение не трогает costs/received/coverage (докстринг 708-723); авто-resolve только source_type=DELIVERY_AUDIT Issue (757-776).
- БД: shortages CANCELLED 0 / RESOLVED_ADMIN 0; RESOLVE-аудитов 0 — **ручные решения в живых данных не применялись ни разу**.
- Права: supply.update (OWNER/ADMIN/WAREHOUSE_MANAGER).
- Автоматизация: авто-цикл не изменён; recalc не возрождает ручные решения.
- Тесты: regression_shortage_resolution 47/47 (штатное закрытие, CANCEL_NEED, 422, идемпотентность, recalc-защита, RBAC, 404, GET-чистота, снятие блокера).
- Доказательства: код supply.py:625-778; счётчики БД.
- Недостаток: право supply.update vs расширение на PROCUREMENT_MANAGER — вопрос владельцу; reopen не предусмотрен; analytics open_shortages считает только OPEN при каноне (OPEN, PARTIALLY_CLOSED) — противоречие №5.
- Зависимости: REQ-A047, REQ-A038.
- Критерии готовности: 47/47 + код — по RR полностью; живая exercised-ность решений — нулевая.

### REQ-A011 — Уровни автоматизации: приёмка поставки и бизнес-решения — за человеком
- Требование: автоматизируется детерминированно: статус-машины, ворота, demand, аудит; требует человека: approve закупки, приёмка поставки, верификация монтажа/акта, override; «бизнес-решение (деньги, сроки, качество) — всегда за человеком».
- Источник: `01c_requirements_addendum.md` REQ-A011 ← PC строки 120–128.
- Статус: IMPLEMENTED
- Frontend: все решения — кнопки с правами и подтверждениями (AlertDialog последствий).
- API: все мутирующие эндпоинты требуют права (supply.update/procurement.approve/…).
- Backend: AI-контур write-способностей не имеет (11 tools все READ — tools.py); авто-действия ограничены статус-машинами/аудитом/уведомлениями.
- БД: audit_logs actor_type USER/AI/SYSTEM — разделение сохраняется.
- Права: как выше.
- Автоматизация: ровно в границах контракта.
- Тесты: e2e_p1_7_security; A4 сценария (PS:142).
- Доказательства: код tools.py; 02_backend §5.
- Недостаток: нет — граница соблюдена; отмечается, что «авто-resolve» системных Issues и авто-статусы PO — детерминированные, в границах.
- Зависимости: REQ-A013 (AI-запреты — другой субагент).
- Критерии готовности: раскладка «автомат/человек/вручную» соблюдена во всех проверенных связках.

---

# 7. СКВОЗНЫЕ: ЦЕПОЧКА · ТРАССИРОВКА · ИНВАРИАНТЫ

### REQ-017 — Центральная цепочка сущностей CLIENT→…→HANDOVER, связь этапов
- Требование: каждый этап сохраняет связь с предыдущими (FK-цепочка всей поставки).
- Источник: `01_requirements_catalog.md` REQ-017 ← TZ §6 строки 293–334.
- Статус: IMPLEMENTED
- Frontend: переходы по карточкам, trace-экраны.
- API: traceability-эндпоинты (project + RFQ).
- Backend: FK-цепочка: requirement → quote_items.requirement_id → specification_items.source_requirement_id → procurement_request_items.specification_item_id → po_items.specification_item_id → delivery_items (наследование) → installed_equipment; валидация FK (e2e_p1_8).
- БД: FK включены (PRAGMA ON + санация 701 сирот).
- Права: org-изоляция на каждом звене (404).
- Автоматизация: события связывают этапы.
- Тесты: e2e_p1_8_foreign_keys; rfq_traceability 60/60; p15 FULL CHAIN.
- Доказательства: acceptance-trace (PC P1 «Цепочка без разрывов»).
- Недостаток: слабое звено — опциональные FK спецификации (см. REQ-A048: 0/1109 живых).
- Зависимости: REQ-018, REQ-A045.
- Критерии готовности: цепочка проходит целиком в acceptance-trace и p15.

### REQ-018 — Обратная трассировка до источника (пример 18 из 20) + недопоставка с доказательствами
- Требование: любая информация проходит обратный путь до источника; система обнаруживает недопоставку и показывает доказательства.
- Источник: `01_requirements_catalog.md` REQ-018 ← TZ §7 строки 337–388.
- Статус: PARTIAL
- Frontend: TruthTab → Timeline/Documents; findings с evidence.
- API: GET /projects/{id}/truth/traceability, GET /rfqs/{id}/requirements/traceability, /specification-items/{id}/supply-trace.
- Backend: трассировка по доказанным связям, отсутствующее звено = «не подтверждено» (честно); evidence-объекты в findings аудита (документ/позиция/цена).
- БД: link-данные — SPEC-звено пустое (0/1109) → сквозной обратный путь обрывается на «UNCONFIRMED» для legacy-данных.
- Права: specification.read.
- Автоматизация: — .
- Тесты: rfq_traceability 60/60.
- Доказательства: MASTER B.3 (D-дефект #4); RR §16.
- Недостаток: механика есть, живые данные не наполнены SPEC-связями — обратная трассировка «до источника» на реальном массиве недоказуема (процессное решение + наполнение, P1).
- Зависимости: REQ-A048, REQ-A045, REQ-126 (Evidence — другой субагент).
- Критерии готовности: код-путь есть; data-path — нет.

### REQ-184 — Data Integrity Rules (запреты) + Truth Lineage/Provenance
- Требование: нельзя Delivery > ordered без статуса/override; Installed > delivered без обоснования; Approved change без approval; Quote ниже порога без approval; lineage каждого значения; source priority конфигурируем.
- Источник: `01_requirements_catalog.md` REQ-184 ← TZ Ч.9 §9.107–9.126 строки 18594–19189.
- Статус: PARTIAL
- Frontend: D-10-предупреждение, override-диалоги с причинами.
- API: — .
- Backend: Overdelivery — фиксированный Issue OVERDELIVERY (не «тихий перелив», supply-аудит P0-6); Installed > delivered — материальные ворота BLOCKED при 0 принятого; Approved change без approval — невозможно (машина CR); Quote ниже порога — Margin Guard (единая точка, 4 пути закрыты); source_priority — ранги 10–70 конфигурируемы кодом, не настройкой.
- БД: overdelivery DEVIATIONS 140; closure_override_records 57 (все с причинами).
- Права: margin.override/closure.override — отдельные права.
- Автоматизация: ворота в переходах.
- Тесты: p0_integrity 226/226; canon 82/82; smoke (обходы).
- Доказательства: код execution_gate_service.py:65-129; margin_guard_service.py:92-111.
- Недостаток: source_priority не настраивается владельцем (ранги в коде); «истории значений» отдельной нет (только audit+снапшоты); spec-links пустые (см. выше).
- Зависимости: REQ-126, REQ-191.
- Критерии готовности: 4 из 4 запретов-инвариантов реализованы; lineage/provenance — частично.

### REQ-194 — Workflow Engine = States+Transitions+Conditions+Actions+Approvals+Notifications
- Требование: workflow — не просто статус: определяет условия, действия, согласования, уведомления, события.
- Источник: `01b_requirements_catalog_part2.md` REQ-194 ← TZ Ч.10 §10.18–10.19 строки 19604–19631.
- Статус: PARTIAL
- Frontend: зеркала машин в UI (подсказки, валидация серверная).
- API: /transition-эндпоинты + PATCH-enforcement.
- Backend: WORKFLOW_DEFINITIONS — 16 машин (states/transitions/permission/terminal/notes — workflows.py:12-256); Conditions — только permission (условий-выражений на переходах нет); Actions/Side-effects — зашиты в коде эндпоинтов (не декларативны); Approvals — отдельный движок (REQ-205); Notifications — подписчики событий (7 хендлеров).
- БД: workflows/workflow_instances/workflow_transitions — таблицы есть, инстансы 0 (статусы в колонках сущностей — осознанно).
- Права: permission на переходах.
- Автоматизация: события → правила (rule_runner RULED_EVENTS) → действия.
- Тесты: p0_integrity; po_transitions; acts_lifecycle.
- Доказательства: код workflows.py; 02_backend §3-4.
- Недостаток: «Conditions» и «Actions» декларативно не выражены (только permission + императивный код); workflow-версионирование (ТЗ 10.88) отсутствует; business_rules-движок — параллельная система (REQ-187, другой субагент), к машинам переходов не привязана.
- Зависимости: REQ-209, REQ-205.
- Критерии готовности: машины+права+уведомления — да; полный декларативный workflow-движок — нет.

### REQ-206 — Event-Driven Automation (DELIVERY_RECEIVED цепочка)
- Требование: 22+ события; обработка DELIVERY_RECEIVED: Audit → Compare PO → Compare Specification → Update Truth → Create Issues → Update Risk → Notify.
- Источник: `01b_requirements_catalog_part2.md` REQ-206 ← TZ Ч.10 §10.57–10.58 строки 20457–20508.
- Статус: PARTIAL
- Frontend: уведомления in-app.
- API: — .
- Backend: события эмитятся атомарно (outbox, core/events.py:63-88); подписчики: ISSUE/PROJECT/CONTRACT/PURCHASE_*/APPROVAL_*/JOB_FAILED (7); rule_runner RULED_EVENTS (DELIVERY_RECEIVED/AUDITED, SHORTAGE_DETECTED, SUBSTITUTION_DETECTED и др.); фактически при receive: аудит+Issues+Shortage+PO-статус+Cost — синхронно в транзакции; Risk/Truth — не обновляются событием (Truth — derived при чтении; demand recalc — ручной).
- БД: outbox 0 необработанных (конвейер чистый).
- Права: системные.
- Автоматизация: at-least-once + retry/backoff (P1-1).
- Тесты: regression_p1_1_outbox 298; smoke.
- Доказательства: 02_backend §6.1; D.3.
- Недостаток: Notify — только in-app; «Update Risk» событием не выполняется; APPROVAL_* события не эмитятся проактивно (D.3); recalc Demand не событийный (D.8#10).
- Зависимости: REQ-135, REQ-209.
- Критерии готовности: событийный каркас + главный сценарий поставки — работает; полнота 8-шаговой цепочки ТЗ — частичная.

### REQ-209 — State Machine Integrity + Idempotency + Retry + DLQ
- Требование: каждый transition с условием/актором/аудитом; запрет DRAFT→COMPLETED; повтор DELIVERY_RECEIVED не создаёт дублей; retry с backoff; DLQ с inspect/retry/discard.
- Источник: `01b_requirements_catalog_part2.md` REQ-209 ← TZ Ч.10 §10.63–10.66 строки 20627–20711.
- Статус: IMPLEMENTED
- Frontend: 422-подсказки легальных путей.
- API: transition-эндпоинты + generic PATCH enforcement.
- Backend: assert_transition на всех машинах (запрет прыжков); Idempotency-Key middleware → idempotency_keys UNIQUE org+key+endpoint (core/idempotency.py); receive дважды — 422 «уже принята» (supply.py:113-114); jobs retry + revive_zombie_jobs; outbox retry/backoff → FAILED (виден как dead letter); webhook-доставка retry 1м/5м/15м/1ч/6ч → DEAD.
- БД: idempotency_keys 3; outbox 0 необработанных.
- Права: переходы + permissions из машин.
- Автоматизация: планировщик обрабатывает зомби/retry.
- Тесты: p0_integrity (S3 идемпотентность RECEIVED→RECEIVED перепоставка), p1_1_outbox.
- Доказательства: код workflows.py:259-297; supply.py:113-114.
- Недостаток: отдельной админ-консоли DLQ (inspect/retry/discard) нет — FAILED-события видны в данных/логах, ручной retry — перезапуском job.
- Зависимости: REQ-200, REQ-194.
- Критерии готовности: инвариант машин + идемпотентность + retry/DLQ-семантика — подтверждены.

### REQ-213 — Conflict Resolution правил + Rule Safety + Workflow Versioning + приоритет BLOCK
- Требование: BLOCK > REQUIRE_APPROVAL > WARNING > INFO; правила не исполняют SQL/shell/URL/permissions/delete; workflow версионируется; ядро защиты не отключается настройкой.
- Источник: `01b_requirements_catalog_part2.md` REQ-213 ← TZ Ч.10 §10.86–10.90 строки 21102–21193.
- Статус: PARTIAL
- Frontend: блокировки с объяснением (Margin Guard/closure).
- API: — .
- Backend: приоритет блокирующих ворот — Margin Guard запрещает APPROVED ниже критического (не обходится), closure gate 409, place-order 422 — конфликтов «approve vs block» в переходах нет по построению; condition engine без исполняемого кода (19 операторов, domain/rules.py); feature-флаги не отключают машины/ворота (feature_flags отдельные, на ворота не влияют).
- БД: business_rules (DRY_RUN поддержан), rule_executions-лог.
- Права: rules.manage — настройка правил, но core-машины — код.
- Автоматизация: rule_engine с DRY_RUN.
- Тесты: smoke (обходы margin guard).
- Доказательства: код domain/rules.py:167-176; rule_engine.py.
- Недостаток: workflow-версионирования нет (машины — константы кода; «RFQ Workflow v1/v2» не реализовано); приоритезация правил при одновременном срабатывании — по порядку builtin, явного resolver BLOCK>… нет (конфликт конструкцией исключён, но механизм не универсален).
- Зависимости: REQ-187/REQ-189 (Rules Engine — другой субагент), REQ-194.
- Критерии готовности: безопасность правил и неизменяемое ядро — да; версионирование workflow — нет.

### REQ-A003 — Шесть ворот вместо «заборов после»
- Требование: Margin Guard; pre-send checklist; place-order gate (PO только из APPROVED, байпасы закрыты); delivery audit (приёмка против потребности/спецификации, расхождения = несоответствия); execution material gates; closure gates (закрытие с блокерами только через override с причинами).
- Источник: `01c_requirements_addendum.md` REQ-A003 ← PC строки 42–52.
- Статус: IMPLEMENTED
- Frontend: диалоги override/переходов с перечнем последствий; D-10-предупреждение.
- API: 422/409 на байпасах (PLACE-ORDER-CONTRACT §4); PATCH-гарды crud.py:347-355.
- Backend: margin_guard_service (единая точка, закрыты 4 пути к APPROVED); quote_send_checklist; place-order (assert_transition + derived-контракт FROZEN); delivery_audit (авто при приёмке, «не тихое принятие»); execution_gate (BLOCKED при 0 принятого); closure_service (детерминированные блокеры, override по каждому блокеру).
- БД: closure_override_records 57; margin_checks 271; delivery_audits 904 DEVIATIONS.
- Права: margin.override, closure.override, procurement.approve.
- Автоматизация: ворота встроены в переходы и PATCH (lifecycle_service.enforce_patch_status).
- Тесты: smoke (сценарии обходов), po_transitions, dac, p1_6, canon; p15_contract_freeze.
- Доказательства: код всех пяти сервисов; PC-таблица W1–W12.
- Недостаток: об universally: «обход через не-строковый PATCH (A1)» из аудита 15.10 закрыт P0-1 (валидация статуса ДО setattr, 226/226) — остаточный риск снят регрессией; pre-send BLOCK-режим не активирован (WARN — REQ-A043, решение владельца).
- Зависимости: REQ-A046…A051, REQ-A029.
- Критерии готовности: шесть ворот работают как контракт; негативные пути продемонстрированы тестами.

### REQ-A004 — Project Truth: конфликт виден и блокирует закрытие
- Требование: ключевые значения RESOLVED/CONFLICT/UNKNOWN с источниками; конфликт (договор 1 040 000 vs спецификация 1 120 000) виден и блокирует закрытие до разрешения.
- Источник: `01c_requirements_addendum.md` REQ-A004 ← PC строки 54–55.
- Статус: IMPLEMENTED
- Frontend: TruthTab — карточка конфликта с обеими сторонами; ClosureOverrideDialog перечисляет блокеры.
- API: GET /projects/{id}/truth (+snapshots/conflicts/resolve).
- Backend: resolve_facts ранги 10-70; конфликт CONTRACT vs APPROVED_SPECIFICATION не схлопывается; FINANCIAL_DISCREPANCY — блокер Closure Gate (closure_service.py:141-145); ручная резолюция с основанием (P1-3, идемпотентно).
- БД: project_truth_conflict_resolutions (UNIQUE org+conflict_id); closure_overrides 57.
- Права: project.update (resolve), closure.override.
- Автоматизация: детект при пересчёте.
- Тесты: truth_conflicts 22/22; truth_persistence 34/34 (сценарий «1 040 000 vs 1 120 000»).
- Доказательства: closure_service.py:141-158; PC-доказательство (PPC:25).
- Недостаток: RESOLVED_BY_USER не влияет на авторитетное значение расчётов (нет financial override) — конфликт «закрыт» административно, числа остаются (решение владельца, P1-1 расширение).
- Зависимости: REQ-A003, REQ-126.
- Критерии готовности: конфликт виден, блокирует закрытие, разрешается с основанием — по контракту.

### REQ-A007 — Supported Workflows W1–W12 (закупочно-поставочные W4/W5/W6/W7)
- Требование: все 12 workflows VERIFIED в P0–P1.6, включая W4 закупку (demand→PR→procurement.approve→PO, единственный путь), W5 поставку/приёмку, W6 изменения, W7 исполнение (акт → REVENUE).
- Источник: `01c_requirements_addendum.md` REQ-A007 ← PC строки 70–87.
- Статус: IMPLEMENTED
- Frontend: все W4/W5/W6/W7 имеют пользовательские пути (ProcurementView/SupplyView/ChangesTab/ExecutionView).
- API: place-order; deliveries; changes; acts.
- Backend: связки проверены в этой задаче по коду (см. REQ-199/135/193/A046).
- БД: exercised-ность: PR 1087 ORDERED, deliveries 1016 принятых, CR 40 IMPLEMENTED, акт 1 APPROVED.
- Права: системные роли.
- Автоматизация: производные финансы (COMMITTED/ACTUAL/REVENUE) синхронны.
- Тесты: smoke 235/235; p15 FULL CHAIN; профильные регрессии.
- Доказательства: PC-таблица «Что подтверждено» (PC:74-87); код.
- Недостаток: примечание противоречия №4 (114 vs 108 прав) относится к W11; W4/W5 живые данные в основном демо/seed-генезиса.
- Зависимости: REQ-A003, REQ-A017.
- Критерии готовности: W4/W5/W6/W7 — связки подтверждены кодом и регрессиями.

### REQ-A024 — Пилотный сценарий: 10 этапов с воротами на негативных путях
- Требование: воспроизведение acceptance-trace реальными ролями клиента; ворота: place-order 6.2 (байпас 422), delivery audit 7.2, material gate 8.2, акт 8.3, closure 10.3 (409); A1–A7.
- Источник: `01c_requirements_addendum.md` REQ-A024 ← PS строки 47–145.
- Статус: NOT VERIFIED
- Frontend: — .
- API: — .
- Backend: — .
- БД: — .
- Права: — .
- Автоматизация: — .
- Тесты: p15_pilot_trace — автоматический прогон цепочки (469 строк) существует и числится PASS в источниках; но это не реальный пилот.
- Доказательства: отсутствие в БД/логах следов реального прогона с ролями клиента (пилот не проводился; живые данные — seed/smoke-генезис, D.8#19).
- Недостаток: требование по своей природе требует эксплуатации реальными пользователями — статически не проверяемо; негативные пути ворот подтверждены только автотестами.
- Зависимости: REQ-A022, REQ-A026, REQ-A031.
- Критерии готовности: A1–A7 (заполнение M1–M17, аудит прогонов) — не существует на 17.10.

### REQ-A045 — Сквозная трассировка требования (RFQ→КП→договор→проект→спецификация→заявка/PO→поставка→монтаж)
- Требование: GET /rfqs/{id}/requirements/traceability — цепочка по доказанным связям, «отсутствующее звено = не подтверждено»; PO ≠ исполнение (ordered/delivered/accepted/installed раздельно, delivery_confirmed только по ACCEPTED); акт помечен «уровень проекта»; всё org-filtered, read-only.
- Источник: `01c_requirements_addendum.md` REQ-A045 ← RR строки 268–275.
- Статус: IMPLEMENTED
- Frontend: trace-представления в коммерции/проектах.
- API: GET /rfqs/{id}/requirements/traceability; GET /projects/{id}/truth/traceability.
- Backend: requirement_coverage_service (531) — только доказанные связи (QuoteItem.requirement_id, source_requirement_id, specification_item_id); «закупка ≠ исполнение» — разделение статусов количеств.
- БД: выборки org-filtered; нулевые связи показываются честно.
- Права: rfq.read/project.read.
- Автоматизация: — (read-only).
- Тесты: regression_rfq_traceability 60/60 (сквозная цепочка, «закупка ≠ исполнение», отсутствие эвристик).
- Доказательства: код requirement_coverage_service.py:143-242; RR §13.
- Недостаток: для legacy-данных звенья SPEC→PO пусты (см. REQ-A048) — трассировка честно показывает «не подтверждено».
- Зависимости: REQ-A042, REQ-A048.
- Критерии готовности: 60/60; семантика «не подтверждено» соблюдена.

### REQ-T029 — P0-инварианты целостности (статус-гарды, API-key tenant, контракт приёмки PO, as-built)
- Требование: (1) валидация статуса до setattr, allowed_statuses, machines не тронуты; (2) API-key fail-closed tenant; (3) контракт приёмки PO: старт из CONFIRMED/PARTIALLY_RECEIVED/RECEIVED, assert_transition+sync COMMITTED+аудит+событие, RECEIVED→RECEIVED идемпотентно, атомарный инкремент; (4) as-built машина RECEIVED→CHECKED|CONFLICT→APPROVED, ENDPOINT_ONLY, checked_by сервер, APPROVED не пересверкивается.
- Источник: `01c_requirements_addendum.md` REQ-T029 ← P0 строки 36–57.
- Статус: IMPLEMENTED
- Frontend: 409/422-подсказки легальных путей.
- API: confirmация по коду: supply.py:180-221 (п.3), execution.py:126-240 (п.4), crud.py:148-256 (п.1).
- Backend: один механизм enforcement (без параллельных веток); один commit приёмки (supply.py:229-237); atomic UPDATE инкремент (169-178); as-built APPROVED только из CHECKED (execution.py:203-240).
- БД: — .
- Права: execution.update/supply.update из машин.
- Автоматизация: — .
- Тесты: regression_p0_integrity 226/226 (S1–S4).
- Доказательства: код (проверено в этой задаче); P0:64-99 (смежные батареи зелёные).
- Недостаток: нет — контуры подтверждены и кодом, и регрессией; это устраняет дефекты №1/№3/№5 из D.8-реестра аудита 15.10 (bypass PATCH A1 — закрыт F1, receive-bypass — закрыт F3, as-built свободный PATCH — закрыт F-серией).
- Зависимости: REQ-T030, REQ-T001.
- Критерии готовности: 226/226 — записано VERIFIED (P0:147).

---

## 8. EXERCISED-НОСТЬ КОНТУРОВ (ro-счётчики БД 17.10.2026)

| Контур | Факт (живая БД) | Интерпретация |
|---|---|---|
| procurement_requests | 1087 ORDERED, 2 DRAFT, 1 CLOSED; IN_REVIEW/APPROVED — 0 | place-order массово exercised (все заявки доведены до заказа) |
| purchase_orders | 147 SENT / 149 CONFIRMED / 213 PARTIALLY_RECEIVED / 354 RECEIVED / 242 CLOSED | PO-машина пройдена по всем веткам |
| deliveries | 370 ACCEPTED / 355 PARTIALLY_ACCEPTED / 242 RECEIVED / 49 INSPECTION / 36 EXPECTED | приёмка/осмотр/частичность exercised |
| delivery_audits | 1157 (904 DEVIATIONS); quantity 623, overdelivery 140, price 103, schedule 72, substitution 35 | все 7 детекторов давали срабатывания |
| shortages | 439 OPEN / 180 CLOSED / 4 PARTIALLY_CLOSED; CANCELLED 0, RESOLVED_ADMIN 0; RESOLVE-аудитов 0 | авто-цикл exercised; **ручные решения не применялись ни разу** |
| SPEC-линки | po_items 0/1109; delivery_items 1/1018; SPEC_LINK_UPDATE 0 | lineage-механизм реализован, **живым процессом не используется** |
| acts | 1 APPROVED | акт-контур exercised точечно (живой кейс с Revenue 502 250) |
| as_built | 1 CHECKED | P0-машина exercised точечно |
| baselines | 47 (42 APPROVED) | exercised |
| change_requests | 248 DRAFT / 1 APPROVED / 40 IMPLEMENTED | apply exercised; approve-этап редок в данных |
| supplier_quotes | 2 (1 ACCEPTED/1 REJECTED) | сравнение поставщиков почти не exercised |
| contracts | 72 DRAFT / 5 ACTIVE / 3 COMPLETED; contract_versions 0; clauses 4 | версионирование договоров не exercised |
| approval_requests | 404 PENDING (402 legacy-непиннутых) / 86 APPROVED | движок exercised, данные с legacy-хвостом |
| idempotency/outbox | ключи 3; outbox необработанных 0 | конвейер чистый |
| closure_overrides | 57 (с причинами) | override exercised |

Общий вывод: **автоматические ветви (машины, аудит, финансы-производные) интенсивно exercised; ручные управленческие решения (shortage RESOLVE, SPEC-linking, версионирование договоров, сравнение поставщиков) — не exercised** (механизмы свежие 14.10 либо процессные привычки не сформированы).

---

## 9. ТОП-ДЕФИЦИТЫ ЧАСТИ (по убыванию значимости для 4 доменов)

1. **SPEC→PO→DELIVERY lineage не наполнен живым процессом** — 0/1109 po_items, 1/1018 delivery_items, 0 SPEC_LINK_UPDATE: трассировка до спецификации на реальных данных недоказуема (функция IMPLEMENTED, процесс не использует; MASTER D.8#4). Требуется: процессное правило заполнения link при place-order + ретро-линковка или решение владельца (P1).
2. **Demand recalc не событийный** — GAP/shortage-статусы синхронизируются только кнопкой/открытием вкладки (procurement.py:325; D.8#10): между приёмкой и пересчётом данные устаревают; право procurement.read на мутирующий recalc. Требуется: подписчик DELIVERY_ACCEPTED/PO-статусов + отдельное право (P1).
3. **Ручные shortage-решения не exercised и семантика «открытости» расходится** — RESOLVE-аудитов 0; analytics open_shortages считает только OPEN при каноне (OPEN, PARTIALLY_CLOSED) (противоречие №5); PARTIALLY_CLOSED не блокирует Closure Gate (D.8#12); reopen не предусмотрен. Решения владельцу по RR §19 (P1).
4. **Baseline сужен до количеств** — цены/сроки/параметры/обязательства не базлайнятся на уровне позиций (P1-2); сравнение «факт vs baseline» по деньгам/срокам невозможно (P1).
5. **Правила-надстройки закупок и замен**: expired supplier quote → запрос нового КП; price > historical average + threshold → warning (ТЗ 10.35) — не реализованы; история цен поставщиков не ведётся; авто-эскалация замены к SUBSTITUTION_ANALYST мертва (TRIGGER_AI_ANALYSIS не в _ACTION_EXECUTORS) — анализ только по кнопке (P1–P2).
6. **Договорной контур мелководен**: contract_versions 0 записей, clauses 4, CONTRACT_AUDITOR не встроен в контур (нет контурного триггера/кнопки), 4-сторонняя сверка отсутствует, ДС/приложения как сущности нет (P1–P2).
7. **Согласование CR не многоступенчатое** — один right change.approve; ApprovalRequest/Steps (sequential/parallel) к CR не привязаны; 402 legacy-PENDING вне SLA-механики (P2, data-fix).
8. **WP может быть закрыт без физического подтверждения** — WP без связанного монтажа закрывается свободно (warning), с монтажом — через override; readiness-проверка документов/разрешений не собрана (D.8#6, P1, решение владельца default-off).
9. **Issue-закрытие критических без evidence-гейта** — resolve принимает текст без обязательных доказательств/верификатора (ТЗ 10.47) (P2).
10. **Схемные отклонения от буквы ТЗ** (осознанные, но требующие фиксации): PR items без source_type/source_id; delivery-машина без обязательного IN_TRANSIT (CONFLICT №1); warehouse-контур не связан с приёмкой (StockItem не наполняется) (P2–P3, решения владельца).

## 10. ЧТО НЕ МОЖЕТ БЫТЬ ПРОВЕРЕНО СТАТИЧЕСКИ (в этой части)

1. **Поведение под конкурентной нагрузкой** — атомарность receive/recalc/shortage-sync под параллельными запросами SQLite (единственный бэкенд) проверяется только нагрузочными тестами; код-анализ (атомарный UPDATE P0) снижает, но не снимает вопрос.
2. **Фактический пилот A1–A7 / метрики M1–M17** (REQ-A022…A027) — требуют реальных пользователей, ролей и клиента; на 17.10 не проводился.
3. **Интерактивные клики OWNER/ADMIN на живом стенде** (переходы PO, shortage-решения, link-spec, утверждение акта) — write-операции в живом контуре запрещены аудитом; покрыты изолированными регрессиями (49/49, 47/47, 30/30, 34/34), но не живой сессией.
4. **Долговременная корректность финансов-производных** (COMMITTED/ACTUAL/REVENUE) при будущих правках статусов задним числом — требуются контрольные сверки канона на регулярной основе (verifier покрывает backup-базлайн, не семантику).
5. **Результативность SUBSTITUTION_ANALYST/CONTRACT_AUDITOR при реальном LLM-провайдере** — провайдер mock; качество совместимостных выводов не измерено (golden-набор есть каркас, наполнение — процесс).
6. **DLQ-операции администратором** (inspect/retry/discard) — UI-консоли нет; поведение проверяется только семантикой данных.
7. **Exercised-ность ручных решений на реальной дисциплине** (shortage RESOLVE, SPEC-linking, versions договоров) — процессная, не кодовая величина; требуется пилотная эксплуатация.

---

*Матрица составлена 2026-10-17 субагентом Task ID 2-a2 (trace 1a149bb5e527a2b1). Все ссылки файл:строки проверены по фактическому содержимому на дату аудита. Read-only режим соблюдён: БД — только ro-сессии, код/конфиги/БД не изменялись, тесты не запускались, перезапусков не было.*
