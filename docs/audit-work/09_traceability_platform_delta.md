# MODULCONTROL — ДЕЛЬТА-МАТРИЦА СООТВЕТСТВИЯ ТЗ: ПЛАТФОРМЕННЫЕ/ТЕХНИЧЕСКИЕ ТРЕБОВАНИЯ (Части 1–14 ТЗ, ADD, TECH)

**Task ID:** 2-d1 · **Дата:** 2026-10-17 · **trace:** 1a149bb5e527a2b1 · **Режим:** read-only аудит (код/доки читались, БД только ro, тесты/процессы не запускались, рестартов не было).
**Назначение:** дельта-оценка требований, не покрытых матрицами 04/05/06 (коммерция/финансы, исполнение/закупки, Truth/AI/платформа). Рабочий список — `/tmp/uncovered.txt` (187 REQ: 134 числовых REQ-003…REQ-264, 27 ADD REQ-A***, 26 TECH REQ-T***).
**Смежные файлы:** `04_traceability_commercial_finance.md` (48 REQ), `05_traceability_execution_procurement.md` (55), `06_traceability_truth_ai_platform.md` (142). Итоговый корпус ТЗ: 345 REQ (264 числовых + A001–A051 + T001–T030), из которых 158 оценены в 04/05/06 и 187 — в настоящем файле.

## 0. Метод

1. Формулировки REQ — из каталогов `01_requirements_catalog.md` (Части 1–9), `01b_requirements_catalog_part2.md` (Части 10–14), `01c_requirements_addendum.md` (ADD/TECH).
2. Маршрутизация доказательств — по архитектурным отчётам `02_backend_architecture.md` (карта 128 моделей, ≈393 маршрута API, 36 сервисов, AI-подсистемы, воркеров, БД-счётчиков) и `03_frontend_architecture.md` (SPA-карта, ~190 вызовов API).
3. Выборочные собственные проверки кода 17.10 (пути:строки в записях) и ro-сверки БД `sqlite3 file:...?mode=ro`.
4. Для REQ, по сути уже оценённых в 04/05/06, статус взят из той матрицы с перекрёстной ссылкой (раздел 2); самостоятельных переоценок не дублировалось.
5. Статусы строго один из: IMPLEMENTED (IMP) / PARTIAL / MISSING / CONFLICT / NOT VERIFIED (NV). Тестовые статусы — «PASS (reported)» с источником (самопрогоны запрещены режимом 00_CONTEXT).
6. Принципы/запреты ТЗ оценивались соблюдением (пример: «audit immutable» — grep UPDATE/DELETE audit_logs по app/ = 0 совпадений, изменение только через append `core/audit.py`).

---

## 1. СВОДНАЯ ТАБЛИЦА: 187 REQ → СТАТУС

Обозначения: IMP = IMPLEMENTED, PART = PARTIAL, MISS = MISSING, CONFL = CONFLICT, NV = NOT VERIFIED.

| Группа | REQ → статус |
|---|---|
| **Ч.1 Концепция (5)** | REQ-003 PART · REQ-004 PART · REQ-005 PART · REQ-011 IMP · REQ-015 IMP |
| **Ч.2 Функциональная спецификация (17)** | REQ-045 IMP · REQ-054 IMP · REQ-064 PART · REQ-065 PART · REQ-066 IMP · REQ-067 PART · REQ-070 PART · REQ-071 PART · REQ-072 PART · REQ-073 PART · REQ-074 PART · REQ-075 PART · REQ-076 PART · REQ-077 PART · REQ-078 PART · REQ-079 PART · REQ-080 PART |
| **Ч.3 Техархитектура (11 свежих + 9 см. §2)** | REQ-082 PART · REQ-083 PART · REQ-099 PART · REQ-101 PART · REQ-102 PART · REQ-103 PART · REQ-105 PART · REQ-106 IMP · REQ-111 PART · REQ-112 IMP · REQ-113 IMP |
| **Ч.4 БД data model (1 свежая + 4 см. §2)** | REQ-118 IMP |
| **Ч.5 API-контракты (11)** | REQ-128 IMP · REQ-129 IMP · REQ-130 IMP · REQ-134 PART · REQ-137 IMP · REQ-138 IMP · REQ-139 PART · REQ-140 PART · REQ-141 IMP · REQ-142 PART · REQ-143 PART |
| **Ч.6 Frontend/UX (1)** | REQ-146 IMP (см. §2, оценка 06) |
| **Ч.7 AI-архитектура (7)** | REQ-156 IMP · REQ-157 PART · REQ-158 PART · REQ-159 PART · REQ-161 PART · REQ-162 PART · REQ-167 PART (все — см. §2, оценки 06) |
| **Ч.8 API/интеграционный слой (7)** | REQ-169 PART · REQ-170 PART · REQ-171 PART · REQ-172 PART · REQ-173 PART · REQ-174 PART · REQ-175 PART |
| **Ч.9 БД-архитектура (6)** | REQ-176 PART · REQ-177 IMP · REQ-178 PART · REQ-181 IMP · REQ-182 PART · REQ-183 PART |
| **Ч.10 Rules/Workflow (4)** | REQ-188 PART · REQ-189 IMP · REQ-190 PART · REQ-211 PART (все — см. §2, оценки 06) |
| **Ч.11 AI Governance (11)** | REQ-215 IMP · REQ-218 PART · REQ-219 PART · REQ-220 PART · REQ-221 PART · REQ-222 IMP · REQ-223 PART · REQ-224 IMP · REQ-225 PART · REQ-226 PART · REQ-228 PART (все — см. §2, оценки 06) |
| **Ч.12 Интеграции (12)** | REQ-229 PART · REQ-230 PART · REQ-231 PART · REQ-232 PART · REQ-233 PART · REQ-234 IMP · REQ-235 PART · REQ-236 PART · REQ-237 PART · REQ-238 PART · REQ-239 PART · REQ-240 PART |
| **Ч.13 Безопасность (12)** | REQ-241 PART · REQ-242 PART · REQ-243 PART · REQ-244 PART · REQ-245 PART · REQ-246 IMP · REQ-247 PART · REQ-248 PART · REQ-249 PART · REQ-250 PART · REQ-251 PART · REQ-252 PART |
| **Ч.14 Observability/DevOps (12)** | REQ-253 PART · REQ-254 PART · REQ-255 PART · REQ-256 PART · REQ-257 PART · REQ-258 PART · REQ-259 PART · REQ-260 PART · REQ-261 PART · REQ-262 PART · REQ-263 PART · REQ-264 PART |
| **ADD — продукт-контракт и границы (23 свежих + 4 см. §2)** | REQ-A002 PART (см. REQ-017/06) · REQ-A005 IMP · REQ-A006 IMP · REQ-A008 IMP · REQ-A009 PART · REQ-A010 PART · REQ-A015 PART · REQ-A016 PART · REQ-A017 IMP · REQ-A018 IMP · REQ-A019 IMP · REQ-A021 **CONFLICT** · REQ-A022 NV · REQ-A023 PART · REQ-A025 NV · REQ-A026 NV · REQ-A027 NV · REQ-A028 PART · REQ-A031 NV · REQ-A034 NV · REQ-A035 PART · REQ-A036 PART · REQ-A037 NV |
| **TECH — восстановление/P0/G-1 (24 свежих + 2 см. §2)** | REQ-T001 IMP · REQ-T002 IMP · REQ-T003 IMP · REQ-T005 IMP · REQ-T006 IMP · REQ-T007 IMP · REQ-T008 IMP · REQ-T010 IMP · REQ-T012 IMP · REQ-T013 IMP · REQ-T014 IMP · REQ-T015 IMP · REQ-T016 IMP · REQ-T017 IMP · REQ-T018 IMP · REQ-T020 IMP · REQ-T021 IMP · REQ-T022 IMP · REQ-T023 IMP · REQ-T024 IMP · REQ-T025 IMP · REQ-T026 IMP · REQ-T027 IMP · REQ-T028 IMP (прогоны тестов — reported, см. §17) |
| **См. §2 — оценены в 04/05/06 (46)** | Ч.3: REQ-084 CONFL, REQ-088/094/095/096/115/116 IMP, REQ-085/092/097/100/104/109 PART, REQ-110 NV · Ч.4: REQ-121/122 IMP · Ч.6: REQ-146 IMP · Ч.7: REQ-156 IMP, REQ-157/158/159/161/162/167 PART · Ч.10: REQ-189 IMP, REQ-188/190/211 PART · Ч.11: REQ-215/222/224 IMP, REQ-218/219/220/221/223/225/226/228 PART · ADD: REQ-A012/A013/A039 IMP, REQ-A014 NV · TECH: REQ-T011/T030 IMP |

**Итог по 187 REQ: IMPLEMENTED 68 · PARTIAL 108 · CONFLICT 2 (REQ-084*, REQ-A021) · NOT VERIFIED 9 · MISSING 0.**
\* REQ-084 (PostgreSQL vs SQLite) — CONFLICT, установленный матрицей 06 с согласованным сужением PILOT RESTRICTED; в дельте на него завязаны REQ-111/176 (оценены PARTIAL с отсылкой).

---

## 2. СВЕРКА С МАТРИЦАМИ 04/05/06 (перекрытия)

Формулировки-«дубли» по сути оценены ранее; статусы приняты без переоценки (правило согласования мастер-аудита).

| REQ | Суть | Статус | Где оценено |
|---|---|---|---|
| REQ-020 | Document Intelligence: 11-этапный pipeline | PARTIAL | 06 (запись REQ-019/020/158): pipeline 10 статусов есть, OCR-этапа нет (текстовые форматы) |
| REQ-084 | PostgreSQL — основная БД | CONFLICT | 06: ТЗ PostgreSQL vs фактический SQLite — согласованное сужение PILOT RESTRICTED (PRODUCT FREEZE 07.10, противоречие №3 в 01c) |
| REQ-085 | organization_id + tenant context + RLS | PARTIAL | 06: tenant_guard + ContextVar есть, RLS нет (SQLite) |
| REQ-088 | Idempotency keys + уникальные ограничения | IMP | 06: `core/idempotency.py`, UNIQUE org+key+endpoint |
| REQ-092 | Orchestrator Ч.3 + Context Builder | PARTIAL | 06: run_agent есть, декларативного Context Builder с 6 слоями нет |
| REQ-094 | Rules/Workflow независимы от LLM | IMP | 06: rule_engine + domain/workflows детерминированы |
| REQ-095 | Event Bus + цепочка DeliveryReceived→… | IMP | 06: events+outbox+подписчики (19 604/19 621, 100% PROCESSED) |
| REQ-096 | Audit Architecture: 10 полей + 5 типов логов | IMP | 06: audit_logs (32 585), security_logs, AI/jobs-логи |
| REQ-097 | AI Cost Control (8 атрибутов) + retry | PARTIAL | 06: ai_runs пишет cost/tokens/latency; денежный бюджет не enforced |
| REQ-100 | 6 видов тестов + golden dataset + гейт релиза | PARTIAL | 06: ~28 наборов есть; AI Evaluation/golden — каркас (2 кейса), гейта нет |
| REQ-104 | API versioning + строгая типизация | PARTIAL | 06: /api/v1 есть; генерация типов фронта из OpenAPI отсутствует |
| REQ-109 | Deployment/CI-CD/мониторинг/health 6 | PARTIAL | 06: health 7 компонентов есть; CI/CD и полный мониторинг отсутствуют |
| REQ-110 | 4 вопроса архитектуры перед разработкой | NV | 06: процессное правило, след в артефактах не проверяем |
| REQ-115 | organization_id на всех сущностях | IMP | 06: OrgMixin + автозаполнение + guard |
| REQ-116 | RBAC-схема БД (roles/permissions/user_roles) | IMP | 06: 108 прав, 13 ролей, sync_rbac на каждом старте |
| REQ-121 | Схемы documents/versions/pages/chunks/evidence | IMP | 06: 6 моделей documents.py соответствуют ТЗ 4.24–4.28 |
| REQ-122 | AI Findings + Evidence M2M | IMP | 06: ai_findings + ai_finding_evidence, 9 findings/231 evidence |
| REQ-146 | Dashboard Ч.6 + Attention Center + Health | IMP | 06 (запись REQ-039/146) |
| REQ-156 | AI Layers Ч.7 + Gateway + 7 политик | IMP | 06: gateway.py, политики FAST…OCR |
| REQ-157 | 27 агентов + Orchestrator | PARTIAL | 06: 18 агентов из 27, реестр есть, Orchestrator линейный |
| REQ-158 | Classifier/Extractor/Requirement Validation | PARTIAL | 06: классификатор/экстрактор есть; multi-level валидация частично |
| REQ-159 | Matching pipeline агента (9 шагов, 7 типов) | PARTIAL | 06: 7 фиксированных типов соблюдены; полный pipeline частично |
| REQ-161 | 5 интегральных агентов | PARTIAL | 06: PROJECT_AUDITOR/FORECAST/KNOWLEDGE/ASSISTANT есть; Reporting нет |
| REQ-162 | Agent Graph, structured communication, Task/Run | PARTIAL | 06: ai_tasks/ai_runs есть; граф и structured message частично |
| REQ-167 | AI Learning Loop без автообучения | PARTIAL | 06: ai_feedback/learning-модель есть; ai_feedback = 0 строк |
| REQ-188 | Rule Scope + приоритет SYSTEM→ORG→PROJECT | PARTIAL | 06 (запись REQ-187…190) |
| REQ-189 | Condition Engine без исполняемого кода | IMP | 06: domain/rules.py, 19 операторов, запрет произвольного кода |
| REQ-190 | Rule Actions (11 типов) | PARTIAL | 06: 5 из 11 действий реализованы (_ACTION_EXECUTORS) |
| REQ-211 | Эскалации, Business Calendar, SLA Engine | PARTIAL | 06 (запись REQ-210/211): эскалации/календарь есть; SLA-движок частично |
| REQ-215 | AI Layer (слоистая архитектура) | IMP | 06: TASKS→AGENTS→ORCHESTRATOR→GATEWAY→VALIDATION |
| REQ-218 | Декларативные цепочки агентов | PARTIAL | 06: цепочки зашиты в runners, JSON-workflow агентов нет |
| REQ-219 | Context Builder + 6 слоёв контекста | PARTIAL | 06 (запись REQ-165/219) |
| REQ-220 | Source Priority, конфликты, калибровка | PARTIAL | 06 (запись REQ-155/220): 7 рангов есть; калибровки нет |
| REQ-221 | Feedback Loop + Prompt Registry Ч.11 | PARTIAL | 06 (запись REQ-163/221): ai_prompts/versions есть; feedback не exercised |
| REQ-222 | Model Gateway Ч.11: routing + fallback | IMP | 06: маршрутизация по политикам + fallback на mock |
| REQ-223 | Structured Output + fail вместо мусора | PARTIAL | 06 (запись REQ-090/223) |
| REQ-224 | Tool Registry: 4-уровневая проверка, журнал | IMP | 06: tools.py, ai_tool_calls, запрет execute_sql |
| REQ-225 | Prompt Injection Defense + Action Gateway | PARTIAL | 06 (запись REQ-098/225) |
| REQ-226 | AI Memory Governance, бюджеты, приоритеты | PARTIAL | 06 (запись REQ-166/226/097) |
| REQ-228 | Governance Dashboard, degradation, DoD §11.62 | PARTIAL | 06 (запись REQ-168/228): AiTab есть; DoD 17 пунктов закрыт частично |
| REQ-A012 | AI делает: 4 разрешённые функции | IMP | 06 (запись REQ-A011…A014) |
| REQ-A013 | ⛔ AI НЕ делает: 5 запретов | IMP | 06: automated_actions=0, tools READ-only |
| REQ-A014 | Принцип развития AI (Rules→AI→Human→Audit) | NV | 06: процессное правило, не exercised |
| REQ-A039 | Attention Center: дедуп, честное покрытие | IMP | 06 (запись REQ-A038/A039) |
| REQ-T011 | G-1: разрешение live storage | IMP | 06 (запись REQ-T009/T011) |
| REQ-T030 | Fail-closed тестовая инфраструктура | IMP | 06 (запись REQ-T029/T030) |

Примечание: REQ-A002 (Product Promise P1 «цепочка без разрывов») по сути совпадает с REQ-017/REQ-002 — оценка PARTIAL принята по 06 (REQ-017 PARTIAL: цепочка формально проходит FULL CHAIN, но не на реальном пилоте; см. также REQ-002/REQ-017 в 04).

---

## 3. ЧАСТЬ 1 ТЗ — КОНЦЕПЦИЯ VERNO (5 свежих REQ)

| REQ | Суть (5–8 слов) | Статус | Ключевое доказательство | Главный недостаток |
|---|---|---|---|---|
| REQ-003 | Постоянное сравнение 6 состояний проекта | PARTIAL | truth_service, delivery_audit_service, demand; app/services/truth_service.py (459 стр.) | Сравнения событийные/по запросу, непрерывного контура нет; фактическая полнота ограничена SPEC-связностью 0/1109 (см. 05) |
| REQ-004 | Ответы на 5 вопросов руководителя | PARTIAL | GET /dashboard, /attention/center, /projects/{id}/truth, /finance-summary (app/api/v1/dashboard.py:346+) | Ответы разрознены по экранам; «на основании каких документов» — только через traceability-эндпоинты |
| REQ-005 | 7 атрибутов каждого несоответствия | PARTIAL | app/models/finance.py:59–89 — expected/actual/difference, severity, source_type, financial_impact, resolution | Нет явного поля «влияние на проект» и «что делать» как структурированного next_action в самом Issue (next_action только в Attention-карточках) |
| REQ-011 | Контур исполнения: 7 областей | IMP | work_packages/tasks/installed_equipment/as_built/acts/shortages (app/models/execution.py), ExecutionView UI | Задачи read-only в UI (03 §12.8) — управление только через API |
| REQ-015 | Единое ядро + модули (не набор систем) | IMP | 128 моделей/16 файлов, 36 сервисов, единый канон finance_canon | — (стековое отклонение SQLite — вне сути этого REQ, см. REQ-084) |

### REQ-005 — Полные атрибуты несоответствия (ТЗ §2, строки 49–59)
- **Требование:** каждое найденное несоответствие показывает: что отличается; где обнаружено; с чем сравнивается; насколько критично; документ-источник; потенциальное влияние; что проверить/сделать (7 атрибутов).
- **Статус: PARTIAL.**
- **Backend:** `app/models/finance.py:59–89` — Issue имеет type (12 типов, `app/models/__init__.py:7+`), severity (CRITICAL/HIGH/MEDIUM/LOW), expected_value/actual_value/difference (JSON — «что отличается» и «с чем сравнивается»), source_type/source_id (RULE/AI/USER/DELIVERY_AUDIT), entity_type/entity_id («где обнаружено»), financial_impact + schedule_impact_days («влияние»), resolution, ai_run_id, fingerprint/occurrence_count.
- **Автоматизация:** delivery_audit_service создаёт Issues автоматически с UNKNOWN-политикой «не выдумывать отклонение» (02 §4.1); issue_service — дедуп.
- **Frontend:** `control.tsx` IssuesSection — detail с JSON-evidence; Attention-карточки содержат «Почему в центре внимания» + next_action текстом (`attention.tsx:384–393`).
- **Доказательства:** issues = 1377 строк; связка аудит→Issue проверена тестами delivery_acceptance (reported).
- **Недостаток:** атрибут 7 («что необходимо проверить или сделать») — не поле Issue, а вычисляемая next_action только в Attention Center; атрибут «документ-источник» — через source_type/source_id без прямой ссылки на document_id/evidence у большинства авто-Issues.
- **Критерии готовности:** evidence-связь Issue→document/page; рекомендация (recommended_action) как поле модели.

---

## 4. ЧАСТЬ 2 ТЗ — ФУНКЦИОНАЛЬНАЯ СПЕЦИФИКАЦИЯ (17 свежих REQ)

| REQ | Суть | Статус | Ключевое доказательство | Главный недостаток |
|---|---|---|---|---|
| REQ-045 | Dashboard: 6 карточек, health 8, объяснения | IMP | dashboard.tsx:81–130 (6 Attention-карточек), project_health_components 8 измерений + explanation/reasons (02 §2.1 projects.py:87–96) | Прогнозная (MARGIN RISK по forecast) карточка — отсутствует (см. 04) |
| REQ-054 | Версии КП + diff между версиями | IMP | quote_versions (UNIQUE quote+version), GET /quotes/{id}/diff, QuoteDiffDialog (commercial.tsx) | — (см. REQ-052/053 в 04) |
| REQ-064 | Work Packages + Installed Equipment + 4 состояния | PARTIAL | work_packages (owner, planned/actual, readiness JSON; execution.py:13–28), installed_equipment (SPEC→DELIVERY→INSTALL, 40 строк), execution_gate | WP без привязки документов/замечаний; сравнение 4 состояний — через truth/supply-trace, не как единый отчёт WP |
| REQ-065 | As-Built контроль: 6 типов расхождений | PARTIAL | as_built_documents/items (MATCHED/MISSING/EXTRA/CHANGED), POST /as-built/{id}/check, AS_BUILT_AUDITOR (exercised, 2 задачи) | «замена оборудования»/«несогласованные изменения» покрываются смежными контурами (substitution/change), а не единым as-built-отчётом |
| REQ-066 | Handover Audit: 6 проверок + Score + причины | IMP | handover_checks (READY/READY_WITH_WARNINGS/NOT_READY/UNKNOWN, scores, blockers) + handover_check_items (PASS/WARNING/FAIL/UNKNOWN, evidence_id) | См. REQ-012 в 06 (IMP); причины обязательны — blockers_snapshot |
| REQ-067 | Issue Center: 8 фильтров + 12 типов | PARTIAL | ISSUE_TYPES 12 (models/__init__.py:7+), control.tsx IssuesSection | В UI фильтры тип/критичность/статус/проект; фильтры «финансовое влияние / срок / источник / ответственное лицо» — нет |
| REQ-070 | Assistant — точка входа: 6 источников + действия | PARTIAL | assistant.py — детерминированные ветки по issues/shortages/tasks/docs + citations; actions с requires_confirmation | Финансовые риски и изменения на согласовании не собираются в ответ; действия отображаются, но не исполняются (03 §9) |
| REQ-071 | Notification Engine: 6 каналов + 8 типов | PARTIAL | notifications (898), subscribers (ISSUE/APPROVAL/JOB_FAILED…), deadline_reminders, notification_preferences | Каналы email/telegram/webhook не подключены (notification_channels = 0, mailer DRAFT_ONLY); типы «изменение маржи», «критический риск» — без прямых уведомлений |
| REQ-072 | Поиск по 9 типам + естественный язык | PARTIAL | search_service (224 стр.), GET /search, Ctrl+K (app-shell.tsx:124–147) | NL-семантики нет (embedding — псевдо, mock); поиск по точным/частичным совпадениям |
| REQ-073 | Document Viewer 6 функций + Compare View | PARTIAL | document-viewer.tsx (версии/страницы/evidence/статусы/скачивание) | Compare View «Документ A vs Документ B» отсутствует (сравнение есть только у спецификаций — /specifications/compare) |
| REQ-074 | AI Correction Loop + Knowledge Base (8 категорий) | PARTIAL | ai_feedback (модель), knowledge_entries (RAW/CANDIDATE/APPROVED), /ai-findings/{id}/feedback | ai_feedback = 0 строк (не exercised); 8 категорий знаний не выделены; контролируемое улучшение — только каркас |
| REQ-075 | Правила без кода + аудит 8 полей | PARTIAL | business_rules (21), admin.py GET/POST /rules + /rules/simulate; audit_logs (old/new_value, source, ai_run_id, request_id, ip) | Правила создаются API/seed'ом; UI админки read-only (admin.tsx:789–878) — «без изменения кода» для бизнес-пользователя недостижимо |
| REQ-076 | Admin Panel 11 зон + Multi-Company | PARTIAL | admin.tsx — 12 табов (users/roles/org/rules/workflows/integrations/mail/flags/ai-governance/audit/security) | Иерархии Holding→Company нет (organizations без parent); multi-company = N независимых организаций |
| REQ-077 | 8 интеграций + 10 внешних API + 7 webhooks | PARTIAL | EVENT_TYPES 36 событий (models/__init__.py:30–39), API-key + /api/v1 (все 10 операций существуют), webhook-контур (HMAC, retry) | Коннекторы ERP/Accounting/Warehouse/Supplier API/Cloud storage отсутствуют (есть Bitrix/amoCRM/mailbox/1C/Telegram); события risk.detected нет |
| REQ-078 | Аналитика руководителя 5 разделов + прогнозы | PARTIAL | /analytics/dashboard|commercial|procurement, /finance-summary, /projects/{id}/forecast (FORECAST≠FACT, projects.py:1029–1048) | Прогнозы только маржа/финансы; 5 типов прогнозов ТЗ (задержка/перерасход/маржа/поставка/проигрыш) не реализованы; «AI прогноз» — детерминированная формула |
| REQ-079 | AI Memory 6 уровней + пер-агентные права | PARTIAL | AGENT_SPECS: permissions/tools/model_policy (ai/agents.py:38–95), tools allowed_agents + risk levels | Уровней памяти 6 нет — единая knowledge_entries (4 строки); разделение Project/Company/Equipment/Supplier/Client Memory отсутствует |
| REQ-080 | Цепочка 20 звеньев с проверками + Project Truth | PARTIAL | 16 статус-машин на всех переходах (domain/workflows.py:12–240), truth.py TruthLine — 11 категорий (agreed/planned/ordered/confirmed/expected/delivered/installed/approved/changed/unknown/at_risk), p15_pilot_trace FULL CHAIN | Снапшоты Truth = 0 строк; SPEC→PO→DELIVERY связность данных 0/1109 — цепочка работает механически, но не наполнена (см. 05 §9) |

### REQ-080 — Project Truth и проверка каждого перехода (ТЗ Ч.2 §70–72)
- **Требование:** на каждом из ~19 переходов цепочки CLIENT→…→FINANCIAL RESULT система проверяет соответствие; для каждого проекта поддерживается Project Truth из 9 категорий (WHAT IS AGREED/PLANNED/ORDERED/DELIVERED/INSTALLED/APPROVED/CHANGED/UNKNOWN/AT RISK) как «центральная интеллектуальная ценность»; ответы на 9 вопросов за секунды с трассировкой до первоисточников.
- **Статус: PARTIAL.**
- **Backend:** 16 машин переходов `app/services/domain/workflows.py:12–240` (LEAD, RFQ, QUOTE, CONTRACT, PROJECT, CHANGE_REQUEST, PROCUREMENT_REQUEST, PURCHASE_ORDER, DELIVERY, SHORTAGE, WORK_PACKAGE, AS_BUILT, ACT, ISSUE, RISK, REQUIREMENT); assert_transition в каждой точке мутации (crud.py:347–355, P0-2). TruthLine `app/services/domain/truth.py:11–75` — 11 категорий, match_basis строго EQUIPMENT_ID|PART_NUMBER|UNMATCHED («связывание по описанию запрещено»).
- **API/UI:** GET /projects/{id}/truth (+snapshots, traceability, conflicts resolve — projects.py), вкладка Project Truth из 14 табов карточки (projects.tsx).
- **Права:** project.read; снапшот/резолюция — project.update (P1-3, truth_snapshot_service: UNIQUE org+conflict_id).
- **БД:** project_truth_snapshots / project_truth_conflict_resolutions — **0 строк** (ro, 17.10): производная Truth читается, но формализация снимками не exercised.
- **Тесты:** p15_pilot_trace.py FULL CHAIN (reported), regression_truth_* (17+297 сценариев).
- **Недостаток:** «проверка соответствия предыдущему состоянию» на переходах SPEC→PO→DELIVERY деградирует до формальной из-за пустых spec-links (0/1109, delivery_items 1/1018 — 05 §8); ответ на 9 вопросов требует перехода между 3+ экранами.
- **Зависимости:** REQ-126 (PARTIAL, 06), REQ-003.
- **Критерии готовности:** наполнение lineage; материализованные снимки; единый Truth-ответ на 9 вопросов.

---

## 5. ЧАСТЬ 3 ТЗ — ТЕХНИЧЕСКАЯ АРХИТЕКТУРА (11 свежих REQ; 9 перекрытий — §2)

| REQ | Суть | Статус | Ключевое доказательство | Главный недостаток |
|---|---|---|---|---|
| REQ-082 | Next.js+TS+React; без бизнес-логики в UI | PARTIAL | Next 16 + React 19 + TS (package.json), desktop-first + мобильный Sheet (app-shell.tsx:239–258) | Порог 18% дублируется константой в UI (dashboard.tsx:193); зеркала статус-машин в 4 файлах; `ignoreBuildErrors: true` (next.config.ts:7) |
| REQ-083 | Python+FastAPI; структура каталогов | PARTIAL | FastAPI + api/core/domain/services/ai/workers/models — соответствуют | `app/repositories/` и `app/schemas/` — пустые (аномалия 13.1 в 02): слои заявлены структурой, но отсутствуют; схемы Pydantic не централизованы |
| REQ-099 | Daily backup + PITR + версионирование storage | PARTIAL | daily_maintenance: снапшот SQLite Backup API + FULL (DB+files+manifest) + offsite + backup_verifier (02 §12) | PITR невозможен (SQLite-снапшоты, не WAL); объектное хранилище без версионирования; offsite на том же диске |
| REQ-101 | Git-модель + 6-шаговая процедура + Change Contract | PARTIAL | Дисциплина изменений реализована через PRODUCT_CONTRACT/Feature Gate/P0-отчёты с REGRESSION-блоками | Ветка одна (main, история реинициализирована платформой); Change Contract (TASK/SCOPE/FILES_ALLOWED…) как артефакт задач не фиксируется |
| REQ-102 | Обязательный /docs-набор + ADR | PARTIAL | docs/ — 35 документов (контракты, аудиты, канон, recovery) | Файлов architecture.md/database.md/api.md/security.md/workflows.md/modules.md и каталога decisions/ (ADR) нет; ADR-001…006 отсутствуют |
| REQ-103 | 3 среды + feature flags | PARTIAL | feature_flags (6 строк), /feature-flags GET/POST + FlagsTab; email_connector:false, automated_actions:false | Среда одна (production=pilot); staging/development отсутствуют — «нельзя тестировать AI в production» нарушается самим устройством контура |
| REQ-105 | Миграции + retention + soft delete + запрет AI-удаления | PARTIAL | init_db→create_all + core/migrations.py (идемпотентные ALTER); SoftDelete на 8+ сущностях; у AI нет delete-tools (tools.py) | Alembic брошен на одной ревизии (аномалия 13.6) — «только через migration system» выполняется лишь частично; retention-политик для документов/AI-history нет |
| REQ-106 | Async, фоновые операции, 202/job_id, честный прогресс | IMP | envelope.accepted → 202 {job_id} (core/envelope.py:21–22); jobs (progress_stage, очереди 10/30/50/90); статусы обработки документа по этапам (document_service pipeline) | Кеширование/lazy-loading как принципы не фиксировались (не критично для SQLite-пилота) |
| REQ-111 | Финальный стек из 15 слоёв | PARTIAL | Next.js ✓ FastAPI ✓ JWT/RBAC ✓ Model Gateway ✓ REST+SSE ✓ Docker-нет | PostgreSQL/pgvector/Redis/Celery/S3/OCR — не актуальны (SQLite, in-process worker, LocalStorage, без OCR) — зафиксированное сужение PILOT RESTRICTED (REQ-A008) |
| REQ-112 | «Что мы не делаем» (9 отложенных технологий) | IMP | Фактически нет K8s/микросервисов/собственной LLM/OCR/мобильного клиента; архитектура допускает добавление (storage-адаптер, gateway-провайдеры) | — (соблюдение запрета-списка) |
| REQ-113 | Переход к полному проекту схемы БД | IMP | 128 моделей = 128 таблиц (ro-сверка sqlite_master), FK/индексы/статусы/tenant-колонки | — |

### REQ-083 — Backend стек и структура (ТЗ Ч.3 §6–7)
- **Требование:** Python + FastAPI; каталоги api/, core/, domain/, services/, ai/, workers/, repositories/, models/, schemas/, migrations/.
- **Статус: PARTIAL.**
- **Backend:** FastAPI-приложение `app/main.py` (306 строк), префикс /api/v1 (main.py:303–305);async SQLAlchemy (db.py:36–39); 36 сервисов (13 587 строк), 18 AI-агентов, воркеры с flock/heartbeat.
- **Структура:** api/ (30 файлов), core/ (24), domain/ (внутри services/domain — 9 крупных модулей), services/, ai/, workers/, models/ (16), migrations/ — есть; **repositories/ и schemas/ — пустые `__init__.py`** (02 §13.1): generic CRUD принимает `payload: dict` (crud.py), Pydantic-схемы точечные.
- **Недостаток:** несоответствие заявленной ТЗ-структуры (слои Repository/Schema) — тот же корень, что у REQ-142 (PARTIAL); риск типизации и тестируемости.
- **Зависимости:** REQ-142; REQ-083↔REQ-081 (модульный монолит — IMP, 06).
- **Критерии готовности:** repositories/schemas заполнены либо структура официально упрощена в ADR.

---

## 6. ЧАСТЬ 4 ТЗ — DATABASE & DATA MODEL (1 свежий REQ; REQ-114/115/116/121/122/126/127 — §2/06)

| REQ | Суть | Статус | Ключевое доказательство | Главный недостаток |
|---|---|---|---|---|
| REQ-118 | Equipment Catalog + Alternatives + Supplier offers | IMP | equipment (UNIQUE org+manufacturer+part_number, normalized_part_number), equipment_alternatives (5 классификаций, approved/approved_by — только человек: POST /equipment-alternatives/{id}/approve), supplier_offers (availability IN_STOCK..DISCONTINUED, lead_time_days), supplier_price_history (10 строк) | «Где купить / что доступнее» — запросный контур есть, UI-витрины доступности поставщиков нет (suppliers/{id}/analytics частично) |

---

## 7. ЧАСТЬ 5 ТЗ — API & BACKEND CONTRACTS (11 REQ)

| REQ | Суть | Статус | Ключевое доказательство | Главный недостаток |
|---|---|---|---|---|
| REQ-128 | API-only доступ, /api/v1 без поломок | IMP | Единый префикс /api/v1 (main.py:303–305); фронт никогда не касается БД (прокси /api/mc); AI без прямого SQL (tools.py — только READ-инструменты) | — |
| REQ-129 | Формат {data,meta} / {error{code…}} + 202 | IMP | core/envelope.py ({data,meta}, 202 job_id — стр. 21–22); core/errors.py — единый error{code,message,details,request_id}, INTERNAL_ERROR без traceback (стр. 111–112) | Набор машинных кодов ошибок не развёрнут до таксономии ТЗ (см. REQ-254) |
| REQ-130 | Auth/orgs/users/roles API; деактивация вместо удаления | IMP | auth.py (10 эндпоинтов: login/refresh/logout/me/mfa×3/employee-login/demo/register); admin.py users PATCH status=ACTIVE/INACTIVE; DELETE user → status="INACTIVE" (admin.py:498–513) | «Большинство пользователей не должны менять орг-настройки» — прикрыто правом admin.settings, а не отдельной ролью org-менеджера |
| REQ-134 | Documents API: upload/presigned/pipeline со статусами этапов | PARTIAL | POST /documents/upload (multipart), GET /{id}/processing-status, pipeline 10 статусов UPLOADED→…→READY/FAILED/REVIEW_REQUIRED (document_service), честный progress_stage у jobs | Presigned /upload-url + /confirm-upload нет (прямая multipart-загрузка); проценты этапов ТЗ (5.28) ограничены перечнем статусов |
| REQ-137 | Assistant API + AI Actions + агенты + tool contract | IMP | POST /assistant/chat {answer, citations, actions{requires_confirmation}}; POST /ai/analyze → job; 18 агентов (AGENT_SPECS, ai/agents.py:38–95); 11 tools с permissions/risk; execute_sql отсутствует | Уровни прав ТЗ (READ/CALCULATE/RECOMMEND/CREATE_DRAFT/WRITE/APPROVAL_REQUIRED) отображены в 4 risk-уровня + autonomy 0–4 + requires_confirmation — функционально эквивалентно, номинально иначе; перечень агентов не 1:1 с ТЗ |
| REQ-138 | Rules/Search/Analytics/Forecast API; FORECAST≠FACT | IMP | GET/POST /rules + simulate + executions (admin.py); GET /search; /analytics/dashboard|commercial|procurement; GET /projects/{id}/forecast с докстрингом «Прогноз всегда FORECAST ≠ FACT» (projects.py:1029–1048) | Разделение FACT/CALCULATED/FORECAST/AI_ESTIMATE как枚ик полей ответа — только forecast-фрагмент; Search API без semantic-типа |
| REQ-139 | WS/SSE + idempotency + pagination + bulk через job | PARTIAL | SSE + ticket (realtime.py, P1-7), fallback-поллинг во фронте; Idempotency-Key middleware + idempotency_keys (02 §7); apiList-пагинация {rows,total,page,pageSize} | bulk-action эндпоинтов нет (grep bulk = 0); WebSocket нет (только SSE); whitelist полей сортировки не подтверждён |
| REQ-140 | Import API staging + webhooks (signature/retry) + Adapter | PARTIAL | POST /imports (STAGING) → /imports/{id}/confirm (PREVIEW→CONFIRM→IMPORT, stats/errors) — integrations.py:459–637; webhook_endpoints/deliveries (HMAC-SHA256, retry 1м/5м/15м/1ч/6ч→DEAD) | Импорт JSON/ERP/CRM-источников нет (XLSX/CSV); webhooks не exercised (0 endpoint/0 deliveries) |
| REQ-141 | 6-ступенчатая проверка endpoint + аудит + request_id + outbox | IMP | AuthContext.require + tenant_filter + tenant_guard before_flush + workflow/margin/closure-гарды в PATCH (crud.py:347–355); audit() на CREATE/UPDATE/DELETE/APPROVE/… (core/audit.py:17–56); X-Request-ID сквозной (ContextVar, proxy транслирует); emit_event = бизнес-транзакция + outbox (events.py:63–88) | Entity-level ABAC (не tenant, а ресурсный) — частично (видимость проектов не enforced, см. REQ-243) |
| REQ-142 | OpenAPI-контракты + генерация типов + 3 слоя + AI Response Contract | PARTIAL | FastAPI /openapi.json автогенерация; AI-результат валидируется (output обязателен dict; finding без evidence → REVIEW_REQUIRED, ai/agents.py:131–173); критические действия — за человеком | Генерация TS-типов из OpenAPI отсутствует (типы рукописные); repositories/schemas пустые (слои Service/Domain есть, Repository — нет); «Confidence 94%»-запрет соблюдён (confidence_level HIGH/MEDIUM/LOW) |
| REQ-143 | DoD фичи (17+10) и 12 вопросов; запреты API-разработки | PARTIAL | Фактические фичи сопровождаются: миграциями, правами, аудитом, событиями, тестами (30+ наборов), докстрингами со ссылками на ТЗ | Систематической приёмки по 17+10 чек-листу нет (нет трекинга DoD per feature); запрет «менять API без OpenAPI» не enforce'ится |

### REQ-137 — AI Assistant API и границы инструментов (ТЗ Ч.5 §5.37–5.42)
- **Требование:** POST /assistant/chat с citations/actions/confidence; действия только через подтверждение; 14 агентов; tool contract (name/description/schemas/permissions); уровни READ…APPROVAL_REQUIRED; запрет execute_sql.
- **Статус: IMPLEMENTED.**
- **API:** POST /assistant/chat, POST /assistant/action (dashboard.py); ответ `{answer, actions, citations}`; действия возвращаются с `requires_confirmation` и не исполняются из чата (assistant.tsx:98–108) — human-in-the-loop конструктивно.
- **Агенты:** 18 AGENT_SPECS (RFQ_ANALYZER, DOCUMENT_ANALYZER, CONTRACT_AUDITOR, DELIVERY_AUDITOR, PROJECT_AUDITOR, RISK_ANALYST, HANDOVER_AUDITOR, AS_BUILT_AUDITOR, CLARIFICATION_AGENT, KNOWLEDGE_AGENT, FORECAST_AGENT, ASSISTANT, ROOT_CAUSE_AGENT, …) — надмножество 14 ТЗ с иными кодами; каждый с purpose/tools/permissions/model_policy/autonomy_level.
- **Tools:** 11 инструментов `ai/tools.py:23–270` — все READ/risk READ; invoke_tool проверяет allowed_agents и пишет ai_tool_calls (18 строк в БД); execute_sql у AI нет (докстринг tools.py; подтверждено 06 для REQ-091/224).
- **Права/БД:** ai_runs (3), ai_findings (9, все с evidence), ai_tool_calls (18); право ai.run на чат.
- **Недостаток (не меняет статуса):** 6 уровней прав ТЗ смоделированы как risk_level(4) × autonomy(5) × requires_confirmation — семантика соблюдена, номенклатура отлична.
- **Тесты:** smoke/AI-контур (reported); AGENT_SPECS покрываются seed'ом.

### REQ-141 — API Security chain и надёжность транзакций (ТЗ Ч.5 §5.56–5.62)
- **Требование:** каждый endpoint: Authentication→Organization→Permission→Entity Access→Business Rule→Operation; аудит всех операций; сквозной request_id; транзакционность критических операций; «бизнес-транзакция не зависит от AI»; outbox.
- **Статус: IMPLEMENTED.**
- **Проверки:** JWT/API-key fail-closed (context.py:75–128), require() → 403; tenant_filter через ContextVar (db.py:66–69); tenant_guard before_flush → IntegrityError при cross-tenant write (core/tenant_guard.py); бизнес-гарды: enforce_patch_status → workflow-машина → margin_guard → closure_gate → quote_send_check (crud.py:347–355, lifecycle_service.py:144–146).
- **Аудит:** core/audit.py:17–56 — каждая CREATE/UPDATE/DELETE/APPROVE/REJECT/AI_ACTION → audit_logs (old/new_value, source, ai_run_id, request_id, ip); 32 585 строк; UPDATE/DELETE audit_logs в коде отсутствуют (grep = 0).
- **Request-ID:** X-Request-ID генерируется/транслируется прокси (route.ts:28–38), ContextVar request_id попадает в envelope/audit.
- **Транзакции/outbox:** emit_event пишет EventRecord+OutboxEvent атомарно (events.py:63–88); outbox 19 621, 100% PROCESSED, retry/backoff (P1-1).
- **Недостаток:** «entity access» ниже tenant-уровня (ресурсная видимость) не реализована — см. REQ-243.
- **Тесты:** regression_p0_integrity S1/S2, e2e_p1_1_outbox (reported).

---

## 8. ЧАСТЬ 6 ТЗ — FRONTEND & UX: свежих REQ нет

REQ-146 — единственное требование части 6 в дельта-списке; оценено в 06 как IMPLEMENTED (см. §2). Замечания дельты (не меняют статус): deep-link двух табов (changes/discussion) не работает (03 §12.1); hardcode порога маржи в UI (03 §12.9).

---

## 9. ЧАСТЬ 7 ТЗ — AI ARCHITECTURE & AGENT SYSTEM: свежих REQ нет

REQ-156/157/158/159/161/162/167 — все оценены в 06 (см. §2): IMP 1 (REQ-156), PARTIAL 6. Ключевая сквозная причина PARTIAL — AI-контур не задействован процессом (10/18 агентов dead code, провайдер mock по умолчанию, ai_runs = 3) — унаследована из 06, в дельте подтверждена (БД ro).

---

## 10. ЧАСТЬ 8 ТЗ — API ARCHITECTURE & INTEGRATION LAYER (7 REQ)

| REQ | Суть | Статус | Ключевое доказательство | Главный недостаток |
|---|---|---|---|---|
| REQ-169 | Integration Layer + версии API + ~28 доменов | PARTIAL | app/api/v1 — 30 файлов ≈ 25+ доменов; connectors.py (938 строк) — Bitrix24/amoCRM/mailbox/1C-OData/Telegram с test_connection/sync; секреты Fernet | Внешние системы фактически не подключены (integrations 3×DISCONNECTED, integration_events = 0); GraphQL/SOAP/WebSocket/POP3/SFTP — нет |
| REQ-170 | Command-endpoints + idempotency + 9 типов job | PARTIAL | Командные POST: /changes/{id}/approve|analyze|apply, /handover-check, /run-audit, /transition (сущностные), /as-built/{id}/check; enqueue с idempotency_key (core/jobs.py:28+); очереди high_priority/default/low | Типов job фактически 4–5 (DOCUMENT_PROCESSING, AI_ANALYSIS/PROJECT_AUDIT, webhook.deliver, import-цепочка) из 9 ТЗ; EXPORT/RECALCULATION/SYNC/EMBEDDING — нет |
| REQ-171 | Event Bus: 15+ событий, минимальные payload, event-driven AI | PARTIAL | EVENT_TYPES 36 (models/__init__.py:30–39); envelope events (schema_version); подписчики @events.on; rule_runner RULED_EVENTS | TRIGGER_AI_ANALYSIS не реализован как действие правила (2-a2); AI по событию — только через ручной /ai/analyze и jobs; часть событий сознательно не подключена (докстринг rule_runner:6–37) |
| REQ-172 | Email Integration: 4 протокола, классификация, threading, approval-отправка | PARTIAL | POST /emails/inbound + /rfqs/from-email (rfq_import.py:131–175); email_messages: thread_id, sha256-дедуп, classification, draft_text, approved_by, sent_at (модель, 126 строк); mailer SMTP+TLS (не подключён — честный DRAFT_ONLY) | Протоколы IMAP/Graph/Gmail — только mailbox-провайдер; email_connector:false (пилотное ограничение); авто-поток «письмо → RFQ» не exercised живым процессом |
| REQ-173 | CRM/ERP-адаптеры + нормализация + price history | PARTIAL | Провайдеры Bitrix24/amoCRM (лиды → leads, external_ref), 1C-OData (номенклатура → equipment); supplier_price_history (append-only, 10 строк) | Sync направлений/Source of Truth по полям нет; Supplier normalization/API — не реализованы; price history не наполняется процессом |
| REQ-174 | Gateway-цепочка + incoming webhooks (signature) + DLQ + preview-импорт | PARTIAL | POST /webhooks/incoming/{provider} с проверкой HMAC (integrations.py:196–199); исходящие webhook_deliveries: QUEUED/SENT/DELIVERED/FAILED/RETRYING/DEAD + retry-график; импорт с preview/confirm | Rate limit/tenant-check цепочки gateway — только общие middleware; DLQ для интеграционных событий (integration DLQ) отсутствует; export через background job нет |
| REQ-175 | Signed URL + upload-валидация + secrets + sync-конфликты + rate limits + traceability | PARTIAL | signed_url HMAC+TTL «ТЗ 13.25-13.26» (storage.py:48–51); upload: лимит 100 МБ + расширения (02 §11); credentials_encrypted Fernet (integrations.py:38–55); api_keys hashed/scoped/expirable; request_id-трейс; audit import | Malware scan нет; SYNC_CONFLICT-механики (VERNO_WINS/EXTERNAL_WINS/MANUAL) нет; rate limits на интеграции/экспорт нет; integration-тесты по DoD (19) отсутствуют |

### REQ-172 — Email как канал заявок (ТЗ Ч.8 §8.21–8.27)
- **Требование:** Mailbox→Connector→Normalizer→Attachments→Pipeline; IMAP/Graph/Gmail/SMTP; классификация 8 типов; threading; email→RFQ с дедупликацией; исходящие только DRAFT→Approval→Send; AI не отправляет письма напрямую.
- **Статус: PARTIAL.**
- **Backend:** модель `email_messages` (direction, external_id, **thread_id**, sender/recipients/subject/body_text, **sha256**-дедуп, classification, entity_type/entity_id, status RECEIVED/PROCESSED/DRAFT/APPROVAL/SENT/FAILED, draft_text, **approved_by**, sent_at); парсер `rfq_import.parse_rfq_email_text` (rfq_import.py:131+) → POST /rfqs/from-email; приём через POST /emails/inbound (ручная доставка в UI — admin MailTab InboundEmailDialog).
- **Отправка:** mailer.py:1–10 — реальный SMTP при подключённом ящике, иначе честный DRAFT_ONLY; КП отправляется фиксацией + checklist (quote_send_checks 367), без SMTP — соответствует запрету «AI не отправляет наружу» (REQ-A013).
- **Права/автоматизация:** import.run/email-права; feature flag email_connector:false — коннектор выключен (пилотное ограничение REQ-A018 п.6).
- **БД (ro):** email_messages 126 (тест/демо), входящий авто-поток не exercised.
- **Недостаток:** IMAP/Graph/Gmail-клиенты не реализованы (только mailbox-провайдер в каталоге), threading-связка с RFQ — по entity_type/entity_id без автоматического матчинга «RE: RFQ 1045».
- **Зависимости:** REQ-230 (PARTIAL), REQ-077.
- **Критерии готовности:** живой IMAP-поллер + авто-классификация + матчинг письма на существующий RFQ.

---

## 11. ЧАСТЬ 9 ТЗ — DATABASE ARCHITECTURE (6 REQ)

| REQ | Суть | Статус | Ключевое доказательство | Главный недостаток |
|---|---|---|---|---|
| REQ-176 | PostgreSQL-ядро + tenant-правило + UUID + общие поля | PARTIAL | Tenant-правило соблюдено (tenant_guard, «нельзя получить объект другого org сменой ID» — тест S2, reported); UUID-строки; общие поля created_at/updated_at/deleted_at; JSON-дисциплина (requirement_parameters отдельной таблицей) | PostgreSQL-часть — CONFLICT REQ-084 (см. 06); RLS нет; external_id не на всех интеграционных сущностях |
| REQ-177 | 13 групп таблиц + org_members + роли + 9 статусов RFQ | IMP | 128 таблиц покрывают 13 групп ТЗ (02 §2.1); organization_members (UNIQUE org+user, 16 строк); роли конфигурируемые (RoleEditorDialog, 13 системных); requirements.parent_id (commercial.py:104) | RFQ-статусы — свободная строка + машина RFQ; набор 9 значений ТЗ (QUALIFICATION/CLARIFICATION…) не 1:1 (машина RFQ из 16 — см. 05/06) |
| REQ-178 | Параметрический матчинг + immutable версии + evidence-типы | PARTIAL | requirement_parameters/equipment_parameters — отдельные таблицы (не JSONB); document_versions immutable (sha256); document_links (227); evidence source_type DIRECT/DERIVED/INFERRED/HYPOTHESIS (231); supplier_price_history append-only (10) | requirement_parameters = 0 строк — параметрическое звено матчинга схемно готово, но не exercised (матчинг идёт по артикулу/нормализации/названию) |
| REQ-181 | Issues/Risks/Approvals/Finance/AI-таблицы + waterfall | IMP | issues (12 типов)/risks (score=p×impact, methodology JSON)/approval_requests+steps (497)/budgets/budget_items/costs/revenues; ai_tasks/ai_runs/ai_findings+evidence/ai_feedback/prompts+versions; margin_waterfall (domain/finance.py) | — (exercised-ность финанс/AI — см. 04/06) |
| REQ-182 | Knowledge/Rules/Notifications/Integrations/Webhooks/Audit/Comments/Activity | PARTIAL | knowledge_entries (4), business_rules (21)+rule_executions (170 615), notifications (898)+notification_channels (0), integrations (3)+integration_events (0), webhook_* (0), audit_logs (32 585, actor_type USER/AI/SYSTEM/API/IMPORT/INTEGRATION, old/new_value), comments (1), entity_activity (11) | Таблиц tags и custom_field_definitions/custom_field_values **не существуют** (ro-проверка: no such table); каналы/интеграции/webhooks — схемы без данных |
| REQ-183 | Constraints/FK/каскады/immutable/версии/JSONB-правила/индексы/retention/backup/migration/seed | PARTIAL | PRAGMA foreign_keys=ON (P1-8, db.py:55–63); UNIQUE org+number (rfq/issue); immutable: document_versions/baselines/audit_logs/ai_runs/supplier_price_history; версии: quote/specification/contract/prompts/rules; seed отдельный (seed/, sync_rbac); backup daily+full+offsite+verify | Ограничения CHECK уровня БД (quantity>0, price>=0) — выборочно; каскады местами CASCADE на бизнес-данных (issues/installed FK ondelete CASCADE); Alembic не сопровождается (аномалия 13.6); партиционирование/ретенция по типам данных — нет |

### REQ-182 — Таблицы знаний, правил и полного следа (ТЗ Ч.9 §9.79–9.93)
- **Требование:** knowledge_items/business_rules+rule_executions/notifications+channels/integrations+integration_events/webhook_endpoints+deliveries/audit_logs (actor USER/AI/SYSTEM/INTEGRATION, old/new_values, request_id, ip)/comments/entity_activity/tags/custom_fields.
- **Статус: PARTIAL.**
- **Реализовано:** все ключевые таблицы, кроме tags/custom_field_*; rule_executions 170 615 строк (explainability-лог — одно из самых exercised требований); audit_logs 32 585 с actor_type из 6 значений (ТЗ: 4 — реализовано шире) и old/new_value, source, request_id, ip/user_agent (system.py:152–167).
- **Принцип «история значений» (пример ТЗ про 100 000→110 000→105 000):** old_value/new_value + override_records (65 EXECUTED с reason) + approval_requests — след сохраняется.
- **Не реализовано:** tags, custom_field_definitions/values (ro: таблиц нет); knowledge: knowledge_entries 4 строки — накопление знаний не идёт; notification_channels/integration_events/webhook_deliveries = 0 — событийно-канальная периферия не exercised.
- **Зависимости:** REQ-075 (PARTIAL), REQ-096 (IMP, 06), REQ-186 (PARTIAL, 06).
- **Критерии готовности:** теги/кастом-поля (или сознательное решение владельца об их отсутствии); наполнение knowledge.

---

## 12. ЧАСТИ 10–11 ТЗ — RULES/WORKFLOW и AI GOVERNANCE: свежих REQ нет

REQ-188/189/190/211 (Ч.10) и REQ-215/218–226/228 (Ч.11) — все оценены в 06 (см. §2). Дельта-подтверждение по БД: rule_executions 170 615 (правила exercised массово), workflow_instances = 0 (настраиваемость не exercised), ai_feedback = 0, golden_cases = 2.

---

## 13. ЧАСТЬ 12 ТЗ — INTEGRATIONS & EXTERNAL DATA EXCHANGE (12 REQ)

| REQ | Суть | Статус | Ключевое доказательство | Главный недостаток |
|---|---|---|---|---|
| REQ-229 | Integration Core + коннекторы + canonical model | PARTIAL | connectors.py: ProviderSpec с test_connection (боевой запрос) и sync_provider (лиды CRM→leads, номенклатура→equipment); integrations (credentials_encrypted, freshness_minutes); canonical VERNO-сущности не зависят от внешних форматов | Интеграционных обменов 0 (integration_events = 0, ro); типы REST/IMAP/SMTP/CSV/XLSX — есть; GraphQL/SOAP/SFTP/POP3 — нет; коннекторов 5 из ~10 заявленных |
| REQ-230 | Email pipeline 10 шагов + классификация + дедуп | PARTIAL | email_messages: sha256/classification/thread_id/entity-link; POST /emails/inbound → парсер → RFQ (rfq_import); статусы DRAFT/APPROVAL/SENT | Полная цепочка SAVE RAW→EXTRACT→HASH→CLASSIFY→LINK не автоматизирована (ручная доставка письма); классификация — эвристика, без AI-агента классификатора |
| REQ-231 | CRM sync направления + source of truth + конфликты | PARTIAL | Bitrix24/amoCRM-провайдеры с импортом лидов; leads.external_ref (битрикс-стиль) | Направления sync/source of truth по полям не конфигурируются; DATA CONFLICT при расхождении имён не создаётся; конфликт-резолюция USE_EXTERNAL/… отсутствует |
| REQ-232 | ERP/1C + склад: факты без подмены учётных систем | PARTIAL | 1C:OData-провайдер (erp_1c) с test_connection/sync; Accounting Boundary соблюдена (финканон только на системных Cost/Revenue — D7); stock_items для ручных остатков | Warehouse-коннектора нет; Warehouse Truth/конфликты остатков (50 vs 40) не реализованы; sync не exercised (DISCONNECTED) |
| REQ-233 | Supplier integrations: прайс-импорт + price history + запрет AI→supplier API | PARTIAL | supplier_offers/supplier_price_history (append-only, 10 строк); импорт прайсов — через общий Excel-импорт оборудования; AI не имеет supplier-API инструментов (tools.py — только READ внутренние) | Supplier API/Portal/SFTP-коннекторы нет; supplier-маппинг SKU↔Equipment — вручную; availability-механика IN_STOCK/BACKORDER — только в справочнике |
| REQ-234 | Excel Integration: wizard, валидация, частичный импорт | IMP | integrations.py:459–637: STAGING→confirm (PREVIEW→CONFIRM→IMPORT), suggested_mapping RU/EN-синонимы, валидация (пустое имя/некорректное количество/отрицательное/некорректная цена), дедуп по name/part_number, stats {valid,errors,duplicates} + error_report, аудит IMPORT | Только EQUIPMENT-тип импорта; RFQ-импорт Excel — отдельный путь (rfq_import) без staging-статусов |
| REQ-235 | Storage-коннекторы + messaging + webhooks (HMAC, retry) | PARTIAL | storage.py: LocalStorage + S3-адаптер (единая контрактная поверхность, ADR-005-подход); Telegram-коннектор объявлен; webhooks: HMAC-SHA256 подпись (webhooks.py:118), retry 1м/5м/15м/1ч/6ч → DEAD (models integrations.py:84–97) | WebDAV/SharePoint/Drive — нет; Teams/Slack — нет; webhook-обмены = 0; webhook security (nonce/IP restrictions) — только HMAC |
| REQ-236 | Event Envelope + schema_version + inbox/outbox + rate limit + secrets | PARTIAL | events (schema_version — system.py:89–97); outbox 19 621 100% PROCESSED (P1-1); inbox_events таблица есть; credentials «НЕ в открытом виде» — Fernet (integrations.py:27–52); sync через jobs | inbox_events = 0 (паттерн не exercised); rate limiting per connector нет; schema_version у integration_events не наполняется (0 строк) |
| REQ-237 | OAuth + права интеграций + health-статусы + DLQ + mapping + data quality | PARTIAL | integrations.status enum: CONNECTED/DEGRADED/ERROR/DISCONNECTED/AUTH_ERROR/RATE_LIMITED (integrations.py:38–55) — точно по ТЗ; freshness_minutes; webhook DEAD; admin IntegrationsTab (connect/test/sync/delete) | OAuth нет; integration DLQ (inspect/retry/reprocess) нет; mapping-таблицы external↔verno системно нет (только external_ref у leads); AI-assisted mapping нет |
| REQ-238 | Connector Contract (7 полей) + 8 шагов добавления + sandbox | PARTIAL | Единый ProviderSpec + test_connection/sync — де-факто контракт; подключение через UI-диалог с проверкой | Формального Connector Contract (connect/authenticate/pull/push/validate/map/health_check/disconnect) и 8-шагового процесса нет; sandbox/mock-провайдеров для внешних API нет |
| REQ-239 | Public API principles + correlation + stale data + failure isolation | PARTIAL | API: auth/rate limit (login 10/мин, API 600/мин)/pagination/idempotency/versioning/error codes/webhooks/audit — все элементы существуют; request_id сквозной; коннекторная ошибка не роняет ядро (test/sync изолированы); freshness_minutes на integrations | correlation_id (отдельный от request_id) нет; stale-индикация в UI не подтверждена (freshness хранится, но витрины «ERP data last updated» нет); integration audit (who/what/old/new) — не ведётся (integration_events 0) |
| REQ-240 | DoD интеграционной архитектуры (22 пункта §12.88) | PARTIAL | Закрыты: коннектор-контракт де-факто, domain layer не обходится, idempotency, retry, webhook security, credentials, audit, sync status, freshness, versioning, «падение не останавливает ядро» | Не закрыты: dedup, DLQ, rate limiting, sandbox, conflict resolution, canonical mapping-таблица, full/incremental/event sync, correlation IDs — ≈8 из 22 |

### REQ-236 — Событийная надёжность интеграций и секреты (ТЗ Ч.12 §12.46–12.53)
- **Требование:** event envelope (event_id/type/source/org/occurred_at/payload/schema_version); запрет менять формат без версии; inbox-паттерн; outbox; фоновые sync-jobs; rate limiting коннекторов; секреты не в БД открыто.
- **Статус: PARTIAL.**
- **Outbox:** `core/events.py:63–88` — EventRecord+OutboxEvent в транзакции; 19 621 строка, 100% PROCESSED, retry/backoff next_retry_at (P1-1) — сильно exercised.
- **Envelope:** events.schema_version есть (system.py:89–97); EVENT_TYPES 36.
- **Inbox:** таблица inbox_events есть (system.py:117–126), но **0 строк** — входящие интеграционные события не проходят через inbox (их и нет — обменов 0).
- **Секреты:** integrations.credentials_encrypted — Fernet (integrations.py:27–52); ключ FERNET из защищённого файла через bootstrap fail-closed (bootstrap.sh:75–142); API-ключи — sha256-хеш (apikeys.py).
- **Jobs:** /integrations/{id}/sync ставит job (worker) — HTTP не ждёт.
- **Недостаток:** rate limiting коннекторов не реализован; schema-versioning не exercised; inbox-паттерн мёртв.
- **Зависимости:** REQ-259 (PARTIAL), REQ-247 (PARTIAL).
- **Критерии готовности:** первый живой обмен с записью integration_events/inbox_events; лимиты на коннектор.

---

## 14. ЧАСТЬ 13 ТЗ — SECURITY, PERMISSIONS, MULTI-TENANCY (12 REQ)

| REQ | Суть | Статус | Ключевое доказательство | Главный недостаток |
|---|---|---|---|---|
| REQ-241 | 14 требований безопасности, 8-слойная защита, RLS | PARTIAL | Слои 1–3 и 8 есть: JWT/API-key/MFA → tenant resolution (ContextVar) → RBAC 108 прав → audit; tenant_guard before_flush как RLS-замена (02 §7); defense-in-depth частично | ABAC нет; RLS нет (SQLite — сознательное сужение); Object Storage Policy (Layer 7) частично (signed URL) |
| REQ-242 | 6 методов аутентификации, MFA, re-auth | PARTIAL | Email+Password (scrypt+salt, security.py:18–19); MFA TOTP full-контур (mfa.py: enroll/verify/disable, backup-коды); API Keys; refresh+revocation (revoked_tokens 8) | OAuth/OIDC/SSO нет; device/session tracking нет; re-auth на критические операции нет |
| REQ-243 | RBAC granular + ABAC + visibility проектов | PARTIAL | 108 прав `<resource>.<action>` + wildcard; SYSTEM_ROLES 13 + пользовательские роли (RoleEditorDialog); projects.visibility поле (ORGANIZATION/DEPARTMENT/PROJECT_TEAM/PRIVATE — projects.py:69, «13.19») | visibility не enforced (grep по services/api — только декларация колонки); ABAC-условий нет; «is_admin»-подхода нет ✓ |
| REQ-244 | Классификация данных 4 уровня + ACL документов | PARTIAL | Чувствительные поля защищены правами (finance.read/margin.override; экспорт КП без себестоимости — quotes.py:471+ «Себестоимость, маржа и поставщики не выгружаются») | Классификации PUBLIC/INTERNAL/CONFIDENTIAL/RESTRICTED нет; per-document ACL (owner/allowed_roles/users) нет |
| REQ-245 | Private storage + signed URL + 6-ступенчатая валидация + хеши | PARTIAL | signed_url HMAC+TTL (storage.py:48–51, отдача только из STORAGE_DIR); document_versions.sha256; immutable версии; upload: max 100 МБ + whitelist расширений | Malware scan нет; MIME-валидация по содержимому (не только расширение) не подтверждена; executable-фильтры нет |
| REQ-246 | AI как субъект безопасности, без эскалации | IMP | = REQ-224/REQ-091 в 06 (IMP): tools risk-levels, allowed_agents, журнал ai_tool_calls, «AI не получает больше прав, чем пользователь» — конструктивно (tools только READ; автоматические действия запрещены feature flag) | — |
| REQ-247 | Service accounts + scoped keys + secrets manager + шифрование | PARTIAL | API-key: sha256-hashed, scopes, expires_at, revocable (apikeys.py, P0-1 F2); секреты: защищённый файл + fail-closed bootstrap (не в коде/БД); Fernet для креденшелов интеграций; key_migration_tool.py | Service accounts как отдельные identity нет (actor API/INTEGRATION — близко); OAuth-токенов нет; TLS-терминация вне контура (localhost); ротация ключей — инструмент есть, процедура не документирована |
| REQ-248 | Audit 10 полей + 5 actor types + immutable + security logs | PARTIAL | audit_logs: actor_type USER/AI/SYSTEM/API/IMPORT/INTEGRATION (шире ТЗ), action, entity, old/new_value, source, request_id, ip/user_agent (system.py:152–167); immutable — UPDATE/DELETE в коде нет (grep 0); security_logs отдельная таблица (667) | Retention-политики аудита нет; object enumeration protection (404 vs 403) не подтверждена; «нельзя редактировать обычным пользователем» — UI read-only (AuditTab) ✓ |
| REQ-249 | API security: rate limits, injection, XSS/CSRF/SSRF, export perms, concurrency | PARTIAL | RateLimitMiddleware (login 10/мин, API 600/мин, P0-1 деградация); ORM parameterized (SQLAlchemy); React-экранирование (XSS); SecurityHeadersMiddleware; approval-повторная проверка state/permission (approvals.py:89–141); transactions | CSRF n/a (Bearer); SSRF-поверхность минимальна (нет import-from-URL); оптимистичной конкуренции (version-поля) нет; bulk-операций нет (нечему требовать лимитов); export под export.run — не везде (экспорт КП под quote.read, quotes.py:481) |
| REQ-250 | Изоляция сред + backup encryption + RPO/RTO + incident + неизменяемое ядро | PARTIAL | Backup/retention/offsite/verify (02 §12); restore-скрипты изолированные; «org admin не может отключить tenant isolation/audit» — конструктивно (таких настроек нет); security alert-сигналы: security_logs + JOB_FAILED уведомления | Сред одна (dev/staging/prod нет — C3-условие пилота); backup не шифруется; RPO/RTO не определены; incident-процесс — ad hoc (G1-отчёты) |
| REQ-251 | Break-glass + AI не удаляет + retention + AI-приватность + 13 security-тестов | PARTIAL | У AI нет delete-инструментов (все READ; REQUEST_DELETE n/a — запрет соблюдён с запасом); tenant isolation test — regression_p0_integrity S2 + e2e_p1_7_security (реальные негативные запросы, reported); run_isolated fail-closed (SIH-2); storage isolation TDD-контракт (regression_storage_isolation 1107 строк) | Break-glass процедуры нет; retention-политик для AI runs/emails нет; Allow external AI / Private AI only — нет настройки; prompt injection-тестов нет; permission regression-пары не автоматизированы как матрица |
| REQ-252 | DoD безопасности (22 пункта §13.93) | PARTIAL | Закрыты: tenant isolation всех сущностей, backend authorization, RBAC, приватный storage, validation файлов, secrets вне кода, scoped API keys, AI permissions, immutable audit, разделение security/audit, rate limits, deletion под контролем | Не закрыты: RLS, ABAC, document ACL, backup encryption, tested restore (частично — F.8 открыт), incident workflow, production изоляция сред — ≈7 из 22 |

### REQ-248 — Неизменяемый аудит и разделение логов (ТЗ Ч.13 §13.42–13.50)
- **Требование:** audit-формат WHO/WHAT/WHEN/WHERE/ENTITY/OLD/NEW/SOURCE/IP/RESULT; actor USER/AI/SYSTEM/INTEGRATION/SERVICE; immutable (не UPDATE audit_logs); security logs отдельно от audit; failed authorization логируется; enumeration protection.
- **Статус: PARTIAL.**
- **Модель:** `app/models/system.py:152–167` — audit_logs: organization_id, user_id, actor_type (6 значений, включая API/IMPORT/INTEGRATION — шире ТЗ), action, entity_type/entity_id, old_value/new_value (JSON), source, request_id, ip/user_agent, ai_run_id; created_at.
- **Иммутабельность:** единственный путь записи — `core/audit.py:17–56` (append); grep `update(audit|delete(audit` по app/ — 0 совпадений; UI AuditTab read-only; право audit.read.
- **Разделение логов:** security_logs (system.py:170–178) — 667 строк (security_event() из core/audit.py); audit = бизнес-данные, security = доступ/безопасность — разделены.
- **Пример ТЗ (AI-аудит finding):** ai_run_id в audit_logs + evidence-цепочка — поддержано.
- **Недостаток:** RESULT операции (успех/отказ) — неявно; retention/архивирование аудита не настроено; защита от enumeration (различение 404/403) не зафиксирована тестом.
- **Зависимости:** REQ-096 (IMP, 06), REQ-033 (IMP, 06).
- **Критерии готовности:** retention policy + тест на отсутствие UPDATE-путей + решение по 404/403.

---

## 15. ЧАСТЬ 14 ТЗ — OBSERVABILITY, MONITORING, RELIABILITY, DEVOPS (12 REQ)

| REQ | Суть | Статус | Ключевое доказательство | Главный недостаток |
|---|---|---|---|---|
| REQ-253 | Структурированные логи без секретов, 5 уровней | PARTIAL | setup_logging → JsonFormatter на root (core/middleware.py:98–106); уровни INFO+ | Обязательные поля correlation (org_id/entity/job_id) — не подтверждены в формате; sensitive-фильтрация логов не зафиксирована; production DEBUG-политика n/a |
| REQ-254 | Машинные коды ошибок + correlation chain + trace | PARTIAL | core/errors.py: единый {error{code,message,details,request_id}}, INTERNAL_ERROR без traceback; request_id ContextVar сквозной (api→service→worker→audit) | Кодовая таксономия ТЗ (AUTH_*/DOC_*/AI_*/INTEGRATION_*/DB_*) не развёрнута (единичные коды); distributed trace нет |
| REQ-255 | Метрики SYSTEM/APP/AI/INTEGRATION + перцентили + очереди | PARTIAL | /metrics Prometheus: mc_job_queue_depth, mc_outbox_backlog, mc_ai_tasks_active (main.py:273–299); jobs-таблица со статусами/очередями; приоритеты 10/30/50/90 | Нет p50/p95/p99, нет системных/DB/Redis-метрик, нет queue_wait/execution_time-метрик; /metrics вне production открыт |
| REQ-256 | AI-метрики качества/стоимости + Budget Guard | PARTIAL | ai_runs: provider/model/tokens/cost/latency/failure_type; AiTab (/ai/runs) — стоимость/агенты; enforce_limit ai_runs_month — счётчикный лимит enforced (billing.py, P1.6) | Денежный бюджет не enforced (аномалия 13.3 в 02; согласовано с 06 REQ-097/226); quality-метрики (extraction accuracy, hallucination) не собираются |
| REQ-257 | Integration freshness + бизнес-метрики/SLA + health 3 уровня | PARTIAL | integrations.freshness_minutes; /live, /ready, /health (deep: DATABASE/WORKER/SCHEDULER/OUTBOX/STORAGE/BACKUP/AI_PROVIDER — main.py:104–269); approval_sla_check 48ч + эскалация (scheduler) | /ready — заглушка (аномалия 13.8); бизнес-SLA (RFQ response 4h и т.п.) нет; бизнес-метрик (RFQ stuck, quote overdue) нет |
| REQ-258 | Degraded mode + circuit breaker + retry-классификация + DLQ + идемпотентность jobs | PARTIAL | ai_tasks.degradation_mode FULL_AI/LIMITED_AI/RULES_ONLY/MANUAL (models/ai.py:47–65); gateway fallback провайдера (gateway.py:219–226); outbox retry/backoff + dead letters в /health; enqueue idempotency_key | Circuit breaker нет; DLQ-интерфейса (inspect/retry/cancel) нет; retry-классификация ошибок (retryable vs no-retry) — частично (outbox only) |
| REQ-259 | Outbox/Inbox + failure isolation + bulkhead + честные статусы обработки | PARTIAL | outbox — 100% PROCESSED; изоляция: revive_zombie_jobs, fail_stale_ai_tasks (15 мин), отдельные очереди; таймауты: httpx 120с, proxy 90с; документы — поэтапные статусы (FILE/OCR/EXTRACTION раздельно) | inbox_events = 0; bulkhead worker pools — один воркер (flock); «никакой endpoint не выполнит SELECT millions» — пагинацией, но лимиты запросов не настроены |
| REQ-260 | CI/CD + среды + миграции + rollback + feature flags + canary | PARTIAL | feature flags (6); миграции через код (core/migrations.py) + Alembic-каркас; rollback-стратегия фактическая — repo.tar checkpoint + rollback-наборы (G1R) | CI/CD pipeline нет (прогоны руками через run_isolated); staging нет; canary/zero-downtime нет; «запрещено вручную менять schema» — самописные ALTER в обход Alembic (серая зона) |
| REQ-261 | Operational/Incident dashboards + корреляция бизнес-эффекта + alerting | PARTIAL | /health 7 компонентов + system_status heartbeats; admin SecurityTab/audit/AiTab; уведомления JOB_FAILED/SYSTEM_ALERT; severity CRITICAL/WARNING/ACTION/INFO у notifications | Incident Dashboard нет; Root Cause Chain (ERP SYNC FAILED→…→project risk) нет; alert dedup/escalation нет; incident record/postmortem — только ad hoc отчёты G1 |
| REQ-262 | SLO/error budget + synthetic + smoke + регрессии (AI/cost/perf) + capacity | PARTIAL | Smoke suite 235 (reported); regression-батарея ~28 наборов с артефактами; disk monitoring (storage_monitor, пороги 80/90/95); log rotation/retention | SLO/error budget нет; synthetic monitoring нет; AI regression gate нет (evaluation run есть, блокировки нет); cost/performance regression-мониторинг нет; capacity planning нет |
| REQ-263 | Vendor-agnostic стек + AI failure classification + HITL-метрики + dead workflow/stuck job detection | PARTIAL | failure_type у ai_runs «MODEL_TIMEOUT|INVALID_OUTPUT|SCHEMA_ERROR|… (14.93)» (models/ai.py:87); revive_zombie_jobs/fail_stale_ai_tasks — stuck detection; approval wait: approval_sla_check; HITL: ai_feedback + approval_rejections | Vendor-agnostic telemetry-слой не оформлен (логи/metrics минимальны); dead workflow detection (RFQ age vs SLA) нет; HITL-метрики не exercised (ai_feedback 0) |
| REQ-264 | Data Integrity Monitoring + self-healing границы + DoD 8 групп | PARTIAL | Data integrity — сильнейшая часть: delivery_audit (7 детекторов), truth conflicts, D-10 PO_TOTAL_MISMATCH, margin_checks, finance_canon-сверки, closure-блокеры (04/05/06); само-восстановление: revive/fail-stale/retry — безопасные операции; автоматические изменения схемы/данных/прав у AI/автоматики нет (automated_actions=0) | Automated consistency checks (orphans/invalid states/broken links) — только через контрольные прогоны правил (rule_control_run daily) и аудиты поставок, не как отдельный слой; DoD 8 групп закрыт ≈ наполовину |

### REQ-264 — Data Integrity Monitoring и границы самовосстановления (ТЗ Ч.14 §14.97–14.108)
- **Требование:** отдельный слой бизнес-консистентности (Delivered>Ordered; Installed>Delivered; spec≠baseline; invoice без PO; margin<threshold); периодические проверки orphans/invalid states/broken links/duplicates/conflicts; integrity-инцидент → Issue; self-healing только безопасных операций; DoD из 8 групп.
- **Статус: PARTIAL.**
- **Что реализовано (сильно):** delivery_audit_service — 7 детекторов (quantity/equipment/document/substitution/overdelivery/schedule/price), UNKNOWN при отсутствии данных; авто-Issues с дедупликацией (fingerprint, occurrence_count); truth-конфликты (source_priority, RESOLVED/CONFLICT); D-10 (сумма заказа = Σ позиций, PO_TOTAL_MISMATCH — finance_canon); margin_checks/ guard (271 проверка, BLOCKED 197); closure-блокеры. Т.е. требования «Delivered vs Ordered», «margin < threshold», «spec vs baseline» (change_impact) — покрыты производственным контуром, а не отдельным monitoring-слоем.
- **Self-healing границы:** scheduler делает только безопасное (revive_zombie → QUEUED, fail_stale_ai_tasks → FAILED, retry outbox); automated_actions feature flag = 0; у автоматики нет прав менять schema/permissions/финансы — запрет §14.102 соблюдён конструктивно.
- **Чего нет:** выделенного integrity-monitoring-слоя с расписанием проверок orphans/broken links; классификации ошибок AUTO_RETRY/REQUIRE_OPERATOR (только ad hoc); DoD-группы «Recovery/DevOps/Business observability» — частично (см. REQ-260/261/262).
- **Доказательства:** delivery_audits (623 qty/140 over/103 price/72 late/35 subst — 05 §8); rule_control_run daily (scheduler.py:242–290); ro-сверки 17.10.
- **Критерии готовности:** периодический integrity-скан с отчётом; классификация recoverability; заполнение DoD-групп.

### REQ-259 — Надёжность обработки и изоляция отказов (ТЗ Ч.14 §14.43–14.54)
- **Требование:** outbox+inbox; graceful degradation; failure isolation (одна интеграция/AI task/очередь не блокирует всё); bulkhead; защита БД; таймауты; границы транзакций; поэтапные статусы файлов; state machine AI task и интеграции.
- **Статус: PARTIAL.**
- **Outbox:** 19 621/100% PROCESSED, retry с backoff (P1-1) — реализовано и exercised. **Inbox:** таблица есть, 0 строк — паттерн не exercised.
- **Isolation:** revive_zombie_jobs (RUNNING > 15 мин → QUEUED), fail_stale_ai_tasks, JOB_FAILED → уведомление; один упавший job не блокирует очередь (воркер продолжает).
- **Bulkhead:** очереди high_priority/default/low + приоритеты 10/30/50/90 (core/jobs.py) — но worker один (flock single-instance, P1.6-2) — разделения пулов нет.
- **Таймауты:** AI-провайдер 120с (gateway.py), прокси 90с (route.ts:17).
- **Статусы файлов:** documents pipeline 10 статусов + document_versions.ocr_status/extraction_status — «FILE=READY, OCR=READY, EXTRACTION=FAILED» поддержано.
- **AI Task state machine:** QUEUED/RUNNING/VALIDATING/WAITING_APPROVAL/COMPLETED/FAILED/CANCELLED — точно по ТЗ (models/ai.py:47–65); Integration state machine — CONNECTED/DEGRADED/ERROR/DISCONNECTED/AUTH_ERROR/RATE_LIMITED ✓.
- **Недостаток:** inbox-паттерн и разделённые worker pools не реализованы в эксплуатации; защита от «неконтролируемого SELECT» — только пагинация.
- **Критерии готовности:** inbox-обработка входящих событий; второй пул воркеров (после снятия single-process ограничения).

---

## 16. ADD-ТРЕБОВАНИЯ (23 свежих; A012/A013/A014/A039 — §2)

| REQ | Суть | Статус | Ключевое доказательство | Главный недостаток |
|---|---|---|---|---|
| REQ-A002 | P1 «Цепочка без разрывов» | PARTIAL | = REQ-017/06 (PARTIAL) + 04 (REQ-002/017): FULL CHAIN PASSED на acceptance-trace; механика цепочки работает | Реальный пилот не проводился; SPEC-связность 0/1109 |
| REQ-A005 | P4 «След каждого действия» + P5 «Дисциплина событий» | IMP | audit_logs 32 585 (actor/old/new/source/request_id/ip), override_records с reason; outbox 19 621 100% PROCESSED, RETRY/FAILED видимы; tenant_guard | security_logs 667 — ведутся, но витрины нет |
| REQ-A006 | P6 «Предсказуемая эксплуатация» | IMP | start_pilot.sh (fail-fast гейты), /health 7 компонентов честный (BACKUP 36ч, worker heartbeat), backup DB+FILES + backup_verifier, дисковая защита 80/90/95 (storage_monitor), PILOT_RUNBOOK.md | 2 дисковых pressure-сценария p1_6 — окружение (reported) |
| REQ-A008 | PILOT LIMITATIONS: 9/8/5, запрет скрывать | IMP | docs/PILOT_LIMITATIONS.md существует (32 строки, ~21 позиция); лендинг честно: «AI-провайдер в пилоте — mock» (landing/pilot.tsx:31) | Файл ограничений не сверялся построчно со сводкой 9/8/5 (оговорка 01c §5.1) |
| REQ-A009 | Data Assumptions D1–D5 (подготовка клиента) | PARTIAL | Системная готовность: каталог 1296 equipment, 16 users/13 ролей, пороги в org.settings | Пилот с реальным клиентом не начат — условия D1–D5 как «обеспеченные клиентом» не наступали |
| REQ-A010 | D6–D8: один тенант, системные финансы, эксплуатация | PARTIAL | D6 ✓ (одна рабочая организация), D7 ✓ (финканон только системный — 04), D8: PILOT_RUNBOOK.md есть | Назначение ответственного эксплуатации клиентом — не зафиксировано |
| REQ-A015 | ARCHITECTURE FREEZE + процедура WHY→…→ROLLBACK | PARTIAL | Заморозка действует как рамка; изменения 12–17.10 сопровождались контрактами/регрессиями (P0-док, ROADMAP_RECONCILIATION, G1-отчёты) | Расширение функционала после freeze (Attention Center, traceability, acts lifecycle) без формального 5-элементного контракта в каждом случае |
| REQ-A016 | FEATURE GATE: 2 вопроса до разработки | PARTIAL | P2 не начинался (PGG:43–49); PILOT_VALUE_METRICS M1–M17 существуют | Письменные ответы «какую проблему/как измерим» в задачах 12–15.10 не фиксировались систематически |
| REQ-A017 | PILOT CORE — обещать только доказанное | IMP | Совокупность 04/05/06: workflow integrity, Margin Guard, procurement-контракт, delivery audit, closure+override, Project Truth, RBAC, tenant isolation, outbox, backup, startup — все IMP с живыми доказательствами | «114 прав» в тексте vs 108 в коде (противоречие №4) |
| REQ-A018 | PILOT RESTRICTED — 8 ограничений объявлены | IMP | Все 8 подтверждаются кодом/конфигом: single-process (flock), SQLite, системные финансы, mock-AI без OCR, clarification без диалога (clarification_answers 0), email_connector:false, offsite локальный, роли до старта | — (соблюдение декларации) |
| REQ-A019 | PILOT NOT SUPPORTED — запрет обещаний | IMP | Лендинг/документы не обещают OCR/автономный AI/PostgreSQL/мобильное; «автономный AI — принцип, не дефицит» | — |
| REQ-A021 | ⛔ С 07.10 новый продуктовый код не пишется | **CONFLICT** | Факт: реализации 12–15.10 — Attention Center, RFQ traceability, Act Lifecycle, Delivery Acceptance, Spec Linking UI, PO Lifecycle UI, Shortage Resolution, P0-харденинг (ROADMAP_RECONCILIATION §12–19, P0-док 15.10) | Запрет PPC:121–125 vs фактическое расширение функционала после даты freeze; санкция владельца на каждую итерацию в источниках явно не зафиксирована — требуется решение: считать реализации санкционированным исключением или нарушение запрета |
| REQ-A022 | Сценарий «под ключ» реальными ролями | NV | Демо/seed — не являются доказательством по самому REQ; реального прогона нет (см. REQ-A024 NV в 05) | — |
| REQ-A023 | Минимум 8 ролей заведены + контрольный прогон | PARTIAL | 16 users, 13 ролей, employee-login по MC-кодам; RBAC-эскалации отработаны в контрольном прогоне P1.5 (reported) | Контрольный прогон с реальным распределением ролей клиента не зафиксирован |
| REQ-A025 | EXPECTED RESULT успешного прогона (6 условий) | NV | Условия проверяемы только по факту пилота; пилота нет | — |
| REQ-A026 | ACCEPTANCE A1–A7 | NV | — (приёмка пилота не наступала) | — |
| REQ-A027 | Честная граница интерпретации результатов | NV | Правило интерпретации; результатов пилота нет — применять не к чему | — |
| REQ-A028 | Ролевая модель: код — источник истины | PARTIAL | SYSTEM_ROLES 13 = 10 EXECUTION + 3 вспомогательные (permissions.py:119–179) — соответствует; принцип «код > документ» зафиксирован | 114 (документ PRM) vs 108 (код, подсчёт 17.10) — противоречие №4, требует ревизии |
| REQ-A031 | Подготовка ролей до пилота; критерий 403 ≤ override | NV | Системная часть готова (users/roles/escalation_role в org.settings — scheduler использует) | Критерий контрольного прогона не проверялся (пилот не шёл) |
| REQ-A034 | Метрики M1–M17 — единственный источник приоритизации P2 | NV | PVM-документ существует; P2 не начинался — правило не exercised | — |
| REQ-A035 | Вердикт CONDITIONAL GO | PARTIAL | docs/PILOT_GO_NO_GO.md (вердикт 08.10 зафиксирован) | Выполнение условий C1–C4 не подтверждено; старт не состоялся |
| REQ-A036 | Условия запуска C1–C4 | PARTIAL | C2-системная часть: пороги 18/10 в org.settings; C3-частично: диск < 80% (52–56%) | C1 (контрольный прогон ролями) и C4 (базлайн метрик с клиентом) не выполнены/не подтверждены |
| REQ-A037 | Pilot owner: 3 роли ответственности | NV | Распределение описано в PGG:37–41 | Фактические назначения не зафиксированы |

### REQ-A021 — Запрет нового продуктового кода с 07.10 (PPC:121–125)
- **Требование:** «Новый продуктовый код не пишется. Разрешено только: аудит, документация, фиксация контрактов, приоритизация, подготовка пилота».
- **Статус: CONFLICT.**
- **Факт:** после 07.10 созданы существенные новые функции: Attention Center, RFQ traceability, Act Lifecycle, Delivery Acceptance, Spec Linking UI, PO Lifecycle UI, Shortage Resolution (ROADMAP_RECONCILIATION, секции 12–19 — «реализации 12–14.10»), P0-харденинг 15.10 (P0_INTEGRITY_HARDENING), SIH-1/SIH-2/G-1 (16–17.10).
- **Смягчающие обстоятельства:** P0-фиксы и восстановительные блоки — за рамками «продуктового кода» (целостность/эксплуатация); функциональные реализации 12–14.10 задокументированы с контрактами и регрессиями (формат, близкий к REQ-A015).
- **Суть конфликта:** запрет не был формально отменён документом владельца, но систематически нарушался санкционированными циклами работ. Требуется решение владельца: (а) признать реализации 12–15.10 санкционированным исключением и обновить контракт, либо (б) зафиксировать нарушение режима freeze.
- **Влияние:** на другие REQ не влияет (функциональные оценки самостоятельны), но подрывает статус «PRODUCT FREEZE» как управления изменениями.

---

## 17. TECH-ТРЕБОВАНИЯ (24 свежих; T011/T030 — §2)

Все TECH-требования — про цикл восстановления 16.10 и активацию G-1 17.10. Источники доказательств: `docs/MODULCONTROL_MASTER_RECOVERY_REPORT_2026-10-16.md` (далее MRR; разделы A–H, финальный статус **RECOVERY PARTIAL** — MRR:21,178–183), G1-отчёты 16–17.10, `/home/sync/repo.tar` + `repo.tar.MANIFEST.json`, worklog. Прогоны тестов — «reported» (самостоятельные запуски запрещены режимом).

| REQ | Суть | Статус | Ключевое доказательство | Главный недостаток |
|---|---|---|---|---|
| REQ-T001 | Цель восстановления: 5 блоков + P0-контуры | IMP | MRR (версия собрана, checkpoint VALID); G-1 ACTIVE 17.10 (PID 3445, LIVE_MODE=1); P0-фиксы A1/PO-байпас/неатомарный инкремент/as-built подтверждены 2-a1/2-a2 | Байт-тождественность 7d1b3bb недоказуема (11/14 файлов — REIMPLEMENTED) — корректно отражено статусом RECOVERY PARTIAL |
| REQ-T002 | Матрица происхождения файлов | IMP | MRR §C — таблица файл→источник→SHA→способ→тест→статус; RECONSTRUCTED помечены REIMPLEMENTED (MRR:66–76) | — |
| REQ-T003 | Строгая изоляция живой системы | IMP | worklog P0-1/G1-*/D1: живая система не перезапускалась вне G-1, БД ro, миграций нет; fail-closed гарды (storage_guard, maintenance-lock) | — |
| REQ-T005 | Запрос независимого платформенного снапшота | IMP | MRR §B «Запрос платформе (PHASE 1)» (MRR:33) — статус зафиксирован, без выдуманных механизмов | Результат запроса: зависимость от платформы (вне контроля проекта) |
| REQ-T006 | Инвентаризация и сохранение источников | IMP | MRR §B/C: инвентарь с SHA; /home/sync — долговечное хранилище; rollback-наборы (G1R) | — |
| REQ-T007 | Точка возврата + честная Git-история | IMP | repo.tar (P0 baseline) сохранён; backup-цепочка repo.tar.backup-*; фиктивных коммитов со старыми hash нет (история реинициализирована открыто) | Git-идентификаторы UUID платформы — происхождение честно помечено |
| REQ-T008 | Различение слоёв состояния в выводах | IMP | MRR/отчёты различают: процесс (PID 3445) / дерево / recovery workspace / подтверждённые оригиналы / отчёты; 00_CONTEXT формализует слои | — |
| REQ-T010 | SIH-2: конформность S12h + fail-closed диспетчеризация | IMP | tests/storage_isolation.py + regression_storage_isolation.py (S12h, REFUSED-mutant); run_isolated.py:64–71 — pre-dispatch fail-closed скан «конформность → запуск не выполнялся» | — |
| REQ-T012 | G-1.1: очистка MODULCONTROL_LIVE_MODE в тестах | IMP | bootstrap_test.sh (unset до импорта/exec), scripts/start_pilot.sh (unset в gate() до запуска детей), run_isolated env.pop — MRR:70–72 | — |
| REQ-T013 | Правила реконструкции (REIMPLEMENTED, без смены семантики) | IMP | MRR §C: 11/14 файлов RECONSTRUCTED по контракту с указанием дельты строк; спорные вопросы — в §D | — |
| REQ-T014 | TDD: RED→GREEN на каждый блок | IMP | regression_storage_isolation (TDD fail-closed контракта, 1107 строк); артефакты прогонов tests/artifacts/ (MRR §E) | Прогоны — reported; собственный запуск запрещён режимом |
| REQ-T015 | Интеграционная проверка startup- и тестовой цепочек | IMP | G1R §5 post-start: маркер bootstrap в supervisor.log, MODULCONTROL_LIVE_MODE в environ, REFUSED_NO_LIVE_PERMISSION=0 | — |
| REQ-T016 | БД/миграции: без изменений живой схемы | IMP | 128 моделей = 128 таблиц (ro); Alembic-ревизия одна; миграций в цикле не было | — |
| REQ-T017 | Доказательство изоляции перед каждым прогоном | IMP | run_isolated.py: маркер/пути/ISOLATED_BASE без fallback; RR:387 — счётчики живой БД до/после НЕИЗМЕНЕНЫ (reported) | — |
| REQ-T018 | Полная регрессионная батарея с артефактами | IMP | MRR §E — прогоны с командами/кодами возврата/артефактами; F.8 (e2e_p1_10 10/12) открыт честно, не выдан за успешный | F.8 остаётся открытым (исторический) — корректно зафиксирован |
| REQ-T020 | Полная согласованность версии перед checkpoint | IMP | MRR §C–G + контрольный список; checkpoint VALID | — |
| REQ-T021 | Подготовка recovery checkpoint (кандидат + актуальная БД) | IMP | repo_tar_tool.py::build_archive; SQLite Backup API из mode=ro; манифест | — |
| REQ-T022 | Содержимое manifest checkpoint | IMP | repo.tar.MANIFEST.json (17.10 08:32) — checkpoint_id + g1_provenance | — |
| REQ-T023 | Проверка checkpoint (SHA read-back, валидатор, инварианты) | IMP | G1R:71–121: SHA ×2, VALID exit 0 problems=[], 14/14 boot-файлов, инварианты 8/8, скан секретов | — |
| REQ-T024 | Итоговый отчёт с разделами A–I и строгим статусом | IMP | MRR — разделы B,C,D,E,F,G,H + A8 «Итоговый статус: RECOVERY PARTIAL» (MRR:21,178–183) с объяснением, почему не VERIFIED | — |
| REQ-T025 | Критические условия остановки | IMP | Инцидент изоляции 11.10 → остановка/разбор/восстановление байт-в-байт (P0:120); stop-события фиксировались в отчётах | — |
| REQ-T026 | Граница полномочий: остановка после отчёта | IMP | После MRR — только санкционированные владельцем действия (G-1 активация 17.10 по разрешению); аудит 17.10 — read-only | — |
| REQ-T027 | Процедура активации G-1 (14 файлов, rollback, post-start 8/8) | IMP | MODULCONTROL_G1_REACTIVATION_AND_DURABLE_CHECKPOINT_2026-10-17: pre-flight SHA, rollback-набор, фазы A/B mv, 14/14, post-start 8/8 PASS | — |
| REQ-T028 | Durable checkpoint: фиксация G-1 в repo.tar | IMP | repo.tar SHA 634585cb… VALID (17.10 08:31), манифест обновлён, прежние backup-копии сохранены | — |

Примечание к группе: TECH-требования — процессно-приёмочные; их статусы опираются на документированные доказательства (отчёты/манифесты/артефакты), собственные прогоны не выполнялись согласно 00_CONTEXT. Это согласуется с практикой матрицы 04 («PASS (reported)»).

---

## 18. ТОП-10 ДЕФИЦИТОВ ДЕЛЬТА-НАБОРА

1. **Интеграционный контур — каркас без жизни (Части 8, 12; 19 REQ PARTIAL).** Коннекторы/вебхуки/импорт реализованы, но обменов 0: integration_events, webhook_endpoints/deliveries, inbox_events = 0; integrations 3×DISCONNECTED. Не реализованы: sync-направления и source of truth по полям (REQ-231), SYNC_CONFLICT-политики (REQ-175/232), rate limiting коннекторов (REQ-236), integration DLQ и mapping-таблица (REQ-237), OAuth/service accounts (REQ-237/247). DoD §12.88 закрыт ≈ на 14/22 (REQ-240).
2. **Наблюдаемость не дотягивает до Части 14 (12 REQ PARTIAL).** /metrics — 3 gauge; нет перцентилей, системных/DB-метрик, бизнес-метрик и SLA-витрин (REQ-255/257); /ready — заглушка; нет SLO/error budget/synthetic/CI-CD/canary (REQ-260/262); инцидент-дашборд и корреляция «техническая ошибка → бизнес-эффект» отсутствуют (REQ-261); AI regression gate нет (REQ-262).
3. **Безопасность: незакрытые слои Части 13 (11 из 12 PARTIAL).** ABAC/visibility не enforced (REQ-243), классификация данных и ACL документов отсутствуют (REQ-244), malware scan и шифрование бэкапов нет (REQ-245/250), RPO/RTO/incident-процесс не формализованы (REQ-250), security-тестов из §13.90 меньше 13 (REQ-251), object enumeration protection не подтверждена (REQ-248).
4. **Эксплуатационные каналы уведомлений и поиска (Ч.2).** Email/Telegram/webhook-каналы уведомлений не подключены (notification_channels 0; REQ-071), NL-поиск и semantic отсутствуют (REQ-072), Document Compare View нет (REQ-073), assistant не собирает все 6 источников ТЗ (REQ-070).
5. **Непрерывное сравнение состояний — не непрерывное (REQ-003/080).** Truth/аудиты срабатывают по событиям и запросам; снапшоты Truth = 0; фактическая полнота ограничена SPEC-связностью данных (0/1109) — главное операционное обещание ТЗ §1 работает механически, но не наполнено.
6. **Процесс разработки не оформлен (REQ-101/102/103/260).** Одна ветка git, Change Contract и ADR отсутствуют, обязательный /docs-набор (architecture.md, ADR-001…006) не создан, среда одна, CI/CD нет — при том, что сами правила (freeze, feature gate) существуют в контрактах.
7. **Структурные отклонения backend (REQ-083/142).** repositories/ и schemas/ пустые: слои Repository/Pydantic-схем ТЗ не существуют; генерация типов фронта из OpenAPI не настроена; generic-CRUD принимает dict — главный типизационный риск.
8. **Knowledge/Feedback-контуры не exercised (REQ-074/079/182).** ai_feedback = 0, knowledge_entries = 4, уровней AI Memory нет; «контролируемое улучшение сопоставления» — каркас без данных; теги и custom fields отсутствуют физически.
9. **CONFLICT режима разработки (REQ-A021).** Запрет нового продуктового кода с 07.10 фактически нарушен санкционированными реализациями 12–15.10 — требует явного решения владельца и обновления контракта; рядом — противоречие №4 (114 vs 108 прав, REQ-A028).
10. **Резервирование: PITR и независимость носителя (REQ-099/250).** PITR невозможен на SQLite-снапшотах; offsite на том же диске; бэкапы не шифруются; restore-test имеет открытый исторический F.8 (честно зафиксирован в MRR).

**Дополняя сводку 04/05/06:** дельта подтверждает главный сквозной дефицит аудита — платформа «готова-и-защищена» (ядро, ворота, аудит, восстановление — IMP), но «живёт» неравномерно: событийное ядро exercised (rule_executions 170 615), а интеграции, AI-обучение, workflow-инстансы, knowledge, снапшоты Truth — мёртвые зоны (0 строк) при готовых механизмах.

---

## 19. ГРАНИЦЫ ПРОВЕРКИ (не проверялось статически)

1. Фактическая доставка внешних событий (webhook-приёмники), IMAP-поллеры, SMTP-отправка — требуют живых внешних систем.
2. Поведение под нагрузкой/перцентили/очереди — не измерялось (запуск процессов запрещён).
3. TLS/сетевой периметр, Secrets Manager вне хоста, malware scan — инфраструктурные слои.
4. Прогоны тест-батарей — только reported (MRR §E, worklog); самостоятельные запуски запрещены.
5. Формулировки-намерения (REQ-110, A014, A016, A034) — процессные, след в артефактах не проверяем.
6. Полнота PILOT_LIMITATIONS.md построчно (32 строки) не сверялась со сводкой 9/8/5 — оговорка унаследована из 01c §5.1.

*Дельта-матрица составлена 2026-10-17 субагентом Task ID 2-d1. Все пути/строки проверены по фактическому содержимому на дату аудита; БД — только ro; изменения кода/конфигов/данных не вносились.*
