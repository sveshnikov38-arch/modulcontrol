# MODULCONTROL — Матрица соответствия ТЗ: Truth + AI + платформа (сектор 2-a3)

**trace:** 1a149bb5e527a2b1 · **дата:** 2026-10-17 · **режим:** READ-ONLY (код/логи/БД ro; тесты не запускались; REST/G-1 не активировались)
**Субагент:** Task ID 2-a3 (сектор «Truth+AI+платформа» мастер-аудита)
**Домены:** (1) спецификации/документы/Project Truth; (2) закрытие проекта; (3) AI и автоматизация; (4) UI/уведомления/отчётность; (5) платформа (права, multi-tenant, API-first, события, аудит, масштабируемость) + Document Intelligence + движки Matching/Confidence/Rules/Issue/Risk/Evidence/Workflow.

## 0. Метод и границы

- Источники требований: `docs/audit-work/01_requirements_catalog.md` (2.1 §7–19, §20–29; 2.3; 2.4; 2.6; 2.7), `01b_requirements_catalog_part2.md` (REQ-185…228 — Части 10–11 ТЗ), `01c_requirements_addendum.md` (REQ-A011…A016, A038/A039, A046, A007, REQ-T004/T009/T011/T029/T030).
- Источники фактов: `02_backend_architecture.md`, `03_frontend_architecture.md` (Task 1-b/1-c), `docs/MASTER_SYSTEM_AUDIT_2026-10-15.md` (B.6, B.7, D.1–D.8), `docs/FINANCIAL_TRUTH_AUDIT.md`, `docs/MODULCONTROL_PRODUCT_CONTRACT.md`; собственная проверка кода (пути:строки ниже) и БД ro 17.10 (раздел 9).
- Статусы: IMPLEMENTED (связка UI/API→логика→БД→доказательство) | PARTIAL | MISSING | CONFLICT | NOT VERIFIED. Для «принципов/запретов» статус = оценка соблюдения. Различаются: **работающий** (маршрут + живые следы в БД), **зарегистрирован-но-не-exercised** (код есть, живых вызовов нет), **заглушка**.
- Группировка: REQ одного движка, реализованные одним модулем, объединены в одну запись; каждый REQ оценён отдельно (строка «Оценка по REQ»). Смежные REQ других секторов (2.5/2.8/2.9 ТЗ — API-контракты/интеграции/БД-архитектура) здесь не дублируются.

---

## 1. Сводная таблица статусов (сектор 2-a3)

| REQ | Тема | Статус |
|---|---|---|
| REQ-008 | Проектный контур: версии документов, согласования | PARTIAL |
| REQ-017 | Сквозная цепочка CLIENT→…→HANDOVER | PARTIAL |
| REQ-018 | Обратная трассировка факта до источника | PARTIAL |
| REQ-019 | Document Intelligence: форматы | PARTIAL |
| REQ-020 | Document Intelligence: 11-этапный pipeline | PARTIAL |
| REQ-158 | Document Classifier/Extractor/Requirement Validation (агентный уровень) | PARTIAL |
| REQ-086 | Object Storage, неизменяемые версии, SHA-256 | IMPLEMENTED |
| REQ-121 | Схемы documents/versions/pages/chunks/evidence | IMPLEMENTED |
| REQ-122 | AI Findings + Evidence M2M | IMPLEMENTED |
| REQ-117 | RFQ/Requirements: происхождение, 8 статусов | IMPLEMENTED |
| REQ-120 | Contracts/Projects/Baselines (схемы) | PARTIAL |
| REQ-126 | Project Truth: derived-модель, снапшоты, цепочка AI→approval | PARTIAL |
| REQ-127 | Источники истины (формула) + порядок миграций | PARTIAL |
| REQ-149 | Project Workspace + Truth Screen + Timeline | PARTIAL |
| REQ-150 | Specification COMPARE + Evidence View | PARTIAL |
| REQ-193 | Impact-анализ изменений спецификации | IMPLEMENTED |
| REQ-198 | Baseline Protection | PARTIAL |
| REQ-012 | Контур сдачи: 6 проверок готовности | IMPLEMENTED |
| REQ-202 | Handover Workflow + блокеры | IMPLEMENTED |
| REQ-043 | «Критерий успешной архитектуры» (11 вопросов) | PARTIAL |
| REQ-A007 | Продукт-контракт W10 (закрытие/handover: gates, override) | IMPLEMENTED |
| REQ-A046 | Act Lifecycle (акты, Revenue-канон) | IMPLEMENTED |
| REQ-T004 | Неприкосновенный бизнес-канон (финитог, read-only сверка) | IMPLEMENTED |
| REQ-021 | «AI не является источником истины» | IMPLEMENTED |
| REQ-022 | 7 обязательных полей AI-операции | PARTIAL |
| REQ-155 | 7-уровневый приоритет источников | IMPLEMENTED |
| REQ-220 | Source Priority фактов, конфликты, калибровка confidence | PARTIAL |
| REQ-024 | Confidence Model (градации + критичность) | PARTIAL |
| REQ-023 | Matching Engine (контекстное сопоставление, 9 факторов) | PARTIAL |
| REQ-159 | Technical Matching pipeline агента (9 шагов, 7 типов) | PARTIAL |
| REQ-025 | Rules Engine + AI вместе | IMPLEMENTED |
| REQ-094 | Независимость Rules/Workflow от LLM | IMPLEMENTED |
| REQ-186 | Два типа логики (детерминированная vs AI) | IMPLEMENTED |
| REQ-215 | AI Layer (слоистая архитектура) | IMPLEMENTED |
| REQ-185 | Конвейер DATA→RULES→WORKFLOW→AI→HUMAN→ACTION→AUDIT | IMPLEMENTED |
| REQ-187 | Модель Business Rule (поля, lifecycle, версии) | PARTIAL |
| REQ-188 | Rule Scope + приоритет SYSTEM→ORG→PROJECT | PARTIAL |
| REQ-189 | Condition Engine (структурные условия, без кода) | IMPLEMENTED |
| REQ-190 | Rule Actions (11 типов) | PARTIAL |
| REQ-191 | Builtin-правила: Margin Guard, shortage с частичными поставками | IMPLEMENTED |
| REQ-192 | Wrong Equipment / Unauthorized Substitution без AI | IMPLEMENTED |
| REQ-026 | Issue Model (~19 атрибутов, 8 статусов) | IMPLEMENTED |
| REQ-203 | Issue Lifecycle + дедупликация (fingerprint) | IMPLEMENTED |
| REQ-027 | Risk Engine (score = probability × impact, объяснение) | PARTIAL |
| REQ-204 | Risk Workflow (кандидат → официальный риск) | PARTIAL |
| REQ-028 | Evidence Engine (доказательная цепочка по кнопке) | PARTIAL |
| REQ-029 | Workflow Engine (настраиваемые переходы) | PARTIAL |
| REQ-030 | 10 специализированных агентов (Ч.1) | PARTIAL |
| REQ-157 | 27 агентов + Orchestrator (Ч.7) | PARTIAL |
| REQ-217 | 12 агентов + запрет Super Agent (Ч.11) | PARTIAL |
| REQ-031 | Центральный Orchestrator (5 обязанностей) | PARTIAL |
| REQ-092 | Orchestrator Ч.3 + Context Builder | PARTIAL |
| REQ-162 | Orchestrator Ч.7: Agent Graph, structured communication, AI Task/Run | PARTIAL |
| REQ-218 | Декларативные цепочки агентов | PARTIAL |
| REQ-160 | 15 аналитических агентов | PARTIAL |
| REQ-161 | 5 интегральных агентов (Audit/Forecast/Knowledge/Reporting/Assistant) | PARTIAL |
| REQ-032 | 3 режима (AUTO/APPROVAL/MANUAL) | PARTIAL |
| REQ-089 | AI Layer Ч.3 / Model Gateway / Model Routing | IMPLEMENTED |
| REQ-156 | AI Layers Ч.7 + Gateway + 7 политик моделей | IMPLEMENTED |
| REQ-222 | Model Gateway Ч.11: routing + fallback | IMPLEMENTED |
| REQ-090 | Structured AI Output + 5-ступенчатая валидация | PARTIAL |
| REQ-223 | Structured Output Ч.11 + fail вместо мусора | PARTIAL |
| REQ-091 | Tool whitelist, запрет SQL/критических операций | IMPLEMENTED |
| REQ-224 | Tool Registry Ч.11: 4-уровневая проверка, журнал, запрет SQL | IMPLEMENTED |
| REQ-164 | Finding Lifecycle + HITL + Action Permissions + Tool Risk Levels | PARTIAL |
| REQ-163 | Prompt Registry, versioning, evaluation, 4 уровня Evidence | PARTIAL |
| REQ-221 | Feedback Loop + Prompt Registry Ч.11 | PARTIAL |
| REQ-093 | RAG / pgvector / гибридный ретривал | PARTIAL |
| REQ-165 | AI Memory, Rules vs AI, Context Budget, инъекционная защита | PARTIAL |
| REQ-219 | Context Builder + 6 слоёв контекста | PARTIAL |
| REQ-166 | AI Audit (9 полей), cost per dimension, failure handling, 7-ступенчатая валидация | PARTIAL |
| REQ-226 | AI Memory Governance, бюджеты, приоритеты, телеметрия | PARTIAL |
| REQ-097 | AI Cost Control (8 атрибутов вызова) + retry policy | PARTIAL |
| REQ-098 | Security-минимум + prompt injection + AI Output Security | PARTIAL |
| REQ-225 | Prompt Injection Defense + AI Action Gateway | PARTIAL |
| REQ-227 | AI Trace, evaluation-метрики, golden dataset, regression gate, Assistant-структура | PARTIAL |
| REQ-167 | AI Learning Loop без автообучения | PARTIAL |
| REQ-100 | 6 видов тестов + AI Evaluation + Golden Dataset + Regression Gate | PARTIAL |
| REQ-168 | 5 уровней автономности, DoD агента (17), вопросник | PARTIAL |
| REQ-228 | AI Governance Dashboard, degradation modes, DoD §11.62 (17 пунктов) | PARTIAL |
| REQ-195 | RFQ Workflow + квалификация + уточнения | PARTIAL |
| REQ-196 | Quote Workflow + блокировки + пороги согласования | IMPLEMENTED |
| REQ-197 | Contract Workflow + Contract Intelligence + создание проекта | PARTIAL |
| REQ-199 | Procurement Workflow + Demand Engine + сравнение поставщиков | IMPLEMENTED |
| REQ-200 | PO/Delivery Workflow + инспекция + расхождения | IMPLEMENTED |
| REQ-201 | Execution Workflow + готовность + контроль монтажа | IMPLEMENTED |
| REQ-205 | Approval Engine (sequential/parallel, аудит отклонений) | IMPLEMENTED |
| REQ-206 | 22+ события + цепочка обработки поставки | IMPLEMENTED |
| REQ-207 | ⛔ AI Cannot Bypass Workflow (6 запретов) | IMPLEMENTED |
| REQ-208 | AI Action Levels 0–4 + Critical Action Matrix | PARTIAL |
| REQ-209 | State Machine Integrity, идемпотентность, retry, DLQ | IMPLEMENTED |
| REQ-210 | Scheduled Rules, Daily Control Run, детерминированный health | IMPLEMENTED |
| REQ-211 | Эскалации, Business Calendar, SLA Engine | PARTIAL |
| REQ-212 | Rule Testing/Simulator/Dry Run/Explainability/Calculation Trace | PARTIAL |
| REQ-213 | Конфликт-резолюшн правил, Rule Safety, версионирование workflow | PARTIAL |
| REQ-214 | Сквозные примеры RFQ (17 шагов) и проекта | PARTIAL |
| REQ-216 | AI Task (статусы, 19 типов) | PARTIAL |
| REQ-A011 | Automation Level: автоматизируется/человек/вручную | IMPLEMENTED |
| REQ-A012 | AI делает: 4 разрешённые функции | IMPLEMENTED |
| REQ-A013 | ⛔ AI НЕ делает: 5 запретов | IMPLEMENTED |
| REQ-A014 | Принцип развития AI (Rules→AI→Human→Audit) | NOT VERIFIED |
| REQ-038 | Единая проектная карточка (3 блока) | PARTIAL |
| REQ-039 | Главная панель «Требует внимания» (5 блоков) | IMPLEMENTED |
| REQ-146 | Dashboard Ч.6 + Attention Center + объяснимый Health | IMPLEMENTED |
| REQ-A038 | Attention Center: 8 категорий из существующих источников | IMPLEMENTED |
| REQ-A039 | Attention Center: дедуп, честное покрытие, UI без фиктивных действий | IMPLEMENTED |
| REQ-040 | AI Assistant: запросы к данным + цепочка причин со ссылками | PARTIAL |
| REQ-041 | ⛔ «НЕ ГЕНЕРИРОВАТЬ — ДОКАЗЫВАТЬ» | IMPLEMENTED |
| REQ-144 | UX-цепочка СИГНАЛ→…→ДЕЙСТВИЕ + layout | IMPLEMENTED |
| REQ-145 | Global Header: поиск 10 типов, «+ Создать», command palette | PARTIAL |
| REQ-147 | RFQ Workspace + Requirement Matrix + Clarification Center | IMPLEMENTED |
| REQ-148 | Matching UI («Почему предложено?») + Quote Builder маржа-панель | IMPLEMENTED |
| REQ-151 | Операционные экраны (закупки/поставки/исполнение, 7 UI) | IMPLEMENTED |
| REQ-152 | Finance UI, Margin Waterfall, Control Center, Issue/Risk UI | PARTIAL |
| REQ-153 | Assistant UI, Knowledge UI, Notification-центр + предпочтения | PARTIAL |
| REQ-154 | Design System, permission-aware UI, AI Transparency, DoD Ч.6 | PARTIAL |
| REQ-033 | История изменений: 8 обязательных элементов | IMPLEMENTED |
| REQ-096 | Audit Architecture: 10 полей + 5 типов логов | IMPLEMENTED |
| REQ-034 | RBAC: 13 базовых ролей + группы прав | IMPLEMENTED |
| REQ-116 | RBAC-схема БД (roles/permissions/user_roles) | IMPLEMENTED |
| REQ-035 | SaaS multi-tenant: строгая изоляция организаций | PARTIAL |
| REQ-085 | Multi-tenancy Ч.3: org_id + tenant context + RLS | PARTIAL |
| REQ-036 | API-first: внутренние API всех операций | IMPLEMENTED |
| REQ-104 | API versioning + строгая типизация схем | PARTIAL |
| REQ-037 | ~19 событий, запуск цепочек действий | IMPLEMENTED |
| REQ-095 | Event Bus + цепочка DeliveryReceived→…→Notify | IMPLEMENTED |
| REQ-081 | Modular Monolith + Event-Driven + AI Services | IMPLEMENTED |
| REQ-084 | PostgreSQL как основная БД | CONFLICT |
| REQ-087 | Фоновые Jobs (очередь, 6 статусов) | IMPLEMENTED |
| REQ-088 | Idempotency (ключи + уникальные ограничения) | IMPLEMENTED |
| REQ-107 | Масштабирование, AI-очереди, приоритеты | PARTIAL |
| REQ-108 | Rate Limiting + Billing + Usage Metering | PARTIAL |
| REQ-109 | Deployment/CI-CD/мониторинг/health | PARTIAL |
| REQ-110 | 4 вопроса архитектуры перед разработкой | NOT VERIFIED |
| REQ-114 | Единая реляционная модель бизнеса (связанный контур) | IMPLEMENTED |
| REQ-115 | organization_id на всех сущностях | IMPLEMENTED |
| REQ-124 | Финансы/Issues/Risks/Workflow-схемы БД | PARTIAL |
| REQ-125 | AI/аудит/события/jobs-таблицы, версионность промптов | IMPLEMENTED |
| REQ-T009 | SIH-1: storage guard, fail-closed | IMPLEMENTED |
| REQ-T011 | G-1: разрешение live storage | IMPLEMENTED |
| REQ-T029 | P0-инварианты (статус-гарды, API-key, PO, as-built) | IMPLEMENTED |
| REQ-T030 | Fail-closed тестовая инфраструктура | IMPLEMENTED |

**Счёт (по REQ):** IMPLEMENTED 65 · PARTIAL 74 · CONFLICT 1 · MISSING 0 · NOT VERIFIED 2 — всего 142 REQ (сводная таблица; групповые записи в матрицах покрывают их все, оценки по каждому REQ внутри записей).

---
## 2. Матрица A — Спецификации, документы, Project Truth

### REQ-008 — Проектный контур (версии документов, согласования, статусы)
- Требование: проектная документация, версии документов, спецификации, ведомости, изменения, согласования, задачи, замечания, статусы — 9 областей проектного контура.
- Источник: TZ §3 «Проектный контур», 01_requirements_catalog.md:102-110
- Статус: PARTIAL
- Frontend: карточка проекта 14 табов (`src/components/mc/views/projects.tsx:849-865`), SpecsTab/ChangesTab/Тimeline/Документы; deep-link табов неполный (12 из 14, `mc-hash.ts:33-36`)
- API: `/projects/{id}/specifications`, `/specifications/compare`, `/specification-versions/{id}/approve`, `/changes/*` (`app/api/v1/projects.py:329-497`), generic-CRUD 33 ресурса (`crud.py`)
- Backend: `specification_service.py` (87), `change_impact_service.py` (896), машины SPEC/CHANGE/PROJECT (`domain/workflows.py:64-84,240`)
- БД: `specification_versions` 58 строк, `document_versions` 227 (immutable), `change_requests` 289
- Права: specification.read/update, project.*; approve — отдельные POST (`projects.py:497`)
- Автоматизация: approve версии — вручную; SPECIFICATION_CHANGED/APPROVED события эмитятся (БД: по 1294-1302)
- Тесты: e2e_p07_apply_chain 409 строк (CR APPROVED→APPLY→новая версия)
- Доказательства: живые данные + `MASTER_SYSTEM_AUDIT_2026-10-15.md` §B.2, C.4
- Недостаток: «ведомости», документные согласования как отдельная сущность отсутствуют; табы «Изменения»/«Обсуждение» теряются при перезагрузке (03_frontend_architecture §12.1)
- Зависимости: REQ-150, REQ-193
- Критерии готовности: 9 областей контура доступны в UI из живых данных без ручных обходов

### REQ-017 — Сквозная цепочка CLIENT→…→HANDOVER
- Требование: каждый этап сохраняет связь с предыдущими.
- Источник: TZ §6, 01_requirements_catalog.md:192-200
- Статус: PARTIAL
- Frontend: RequirementTraceDialog (`commercial.tsx:1750`), supply-trace (`operations.tsx`)
- API: `/rfqs/{id}/requirements/traceability` (`rfqs.py`), `/specification-items/{id}/supply-trace` (`projects.py:412-413`), `/projects/{id}/truth/traceability` (`projects.py:225-226`)
- Backend: `requirement_coverage_service.py` (531) — только по доказанным связям (QuoteItem.requirement_id, SpecificationItem.source_requirement_id)
- БД: **живая связность SPEC→PO = 0/1109, SPEC→DELIVERY = 1018/1019 NULL** (ro-запрос 17.10); QuoteItem→requirement_id: 25
- Права: read-права цепочки; org-фильтрация выборок (REQ-A045)
- Автоматизация: связи создаются руками (link-spec) или при создании; AUTOfill нет
- Тесты: regression_rfq_traceability 60/60, regression_delivery_acceptance 71/71 (группы C–E)
- Доказательства: `RR:268-269` (REQ-A045); `MASTER_SYSTEM_AUDIT_2026-10-15.md` D.8 №4
- Недостаток: механизм трассировки есть, но процесс его не использует — цепочка в живых данных недоказуема
- Зависимости: REQ-018, REQ-A048
- Критерии готовности: ≥90% позиций PO/поставок имеют specification_item_id

### REQ-018 — Обратная трассировка факта до источника (+ поиск недопоставки по цепочке)
- Требование: «любая важная информация должна иметь возможность пройти обратный путь до источника»; пример 18/20 с доказательствами.
- Источник: TZ §7, 01_requirements_catalog.md:202-210
- Статус: PARTIAL
- Frontend: trace-диалоги требования, карточка поставки с трассировкой, Evidence в document-viewer (`document-viewer.tsx:136-177`)
- API: traceability-эндпоинты (см. REQ-017), `/ai-findings/{id}/evidence` (`dashboard.py:215-235`)
- Backend: delivery-линзы truth_service; дедуп issues с source_id; «не подтверждено» вместо эвристик
- БД: evidence 231, shortages 623, delivery_audits (DEVIATIONS/FAILED)
- Права: просмотр по правам read-доменов
- Автоматизация: недопоставка детектируется автоматически (аудит поставки → Shortage → Issue)
- Тесты: rfq_traceability 60/60 («закупка ≠ исполнение»)
- Доказательства: живые 623 shortage против заказов; демо-сценарий 18/20 в seed
- Недостаток: обратный путь «до страницы документа» есть только для AI-findings и извлечённых требований; для ручных фактов (Cost/Revenue MANUAL) — только audit_logs
- Зависимости: REQ-017, REQ-028
- Критерии готовности: для любого количества Truth-линии доступна цепочка до документа

### REQ-019 / REQ-020 / REQ-158 — Document Intelligence: форматы, pipeline, агентный уровень
- Требование: (019) архитектурная поддержка 9 форматов (PDF/DOCX/XLSX/CSV/TXT/изображения/сканы/письма/архивы); (020) 11-этапный pipeline UPLOAD→…→PROJECT DATA с human review; (158) классификатор с вероятностями, экстрактор с multi-level валидацией (Rules+DB+Evidence → VALIDATED).
- Источник: TZ §8 (391-432), Ч.7 §7.9-7.12; каталог: 212-230, 1614-1622
- Статус: PARTIAL (все три REQ)
- Frontend: загрузка multipart (`documents.tsx:412`), processing-status с поллингом, DocumentViewer
- API: `POST /documents/upload` → 202+job (`documents.py:24`), `GET /{id}/processing-status|versions|pages|evidence`
- Backend: pipeline `document_service.py:1-206` — статусы UPLOADED→PROCESSING→OCR→EXTRACTING→VALIDATING→MATCHING→INDEXING→READY/FAILED/REVIEW_REQUIRED (= `models/__init__.py:30`); классификация детерминированная по ключевым словам с confidence (`document_service.py:174`, review_required<0.6); извлечение таблиц pdf/docx/xlsx/csv + text-fallback (`document_extractor.py`); HARDENING II — переизвлечение без удаления (`document_extractor.py:1-42,258-334`)
- БД: documents 227 (все READY), document_versions 227, pages 241, chunks 228
- Права: document.read/upload; изоляция storage-путей (`storage.py:24-38`)
- Автоматизация: обработка воркером (jobs DOCUMENT_PROCESSING 224 OK); LLM-раннер DOCUMENT_CLASSIFIER из pipeline не вызывается (MASTER B.6)
- Тесты: hardening2 64/64 (повторное извлечение), smoke
- Оценка по REQ: REQ-019 PARTIAL — 6 форматов реально, изображения → пустая страница, OCR-движка нет, архивов нет (PILOT NOT SUPPORTED по REQ-A008); REQ-020 PARTIAL — этапы entity/relation detection как отдельные шаги отсутствуют, human review есть (REVIEW_REQUIRED); REQ-158 PARTIAL — валидация требования (rules+evidence+confidence) реализована, классификация — ключевые слова вместо агента
- Доказательства: `MASTER_SYSTEM_AUDIT_2026-10-15.md` B.6 (строки 119-126)
- Недостаток: сканы/фото не обрабатываются (P1), классификация без LLM
- Зависимости: REQ-086, REQ-A008 (PILOT LIMITATIONS), выбор OCR-провайдера (вопрос владельцу)
- Критерии готовности: pipeline проходит для заявленных форматов; review_required при низкой уверенности

### REQ-086 / REQ-121 / REQ-122 — Хранение документов, версии, evidence-схема, AI findings
- Требование: (086) документы вне БД (S3-compatible), файл не заменяется, SHA-256; (121) documents/versions/pages/chunks/evidence-схемы, Evidence указывает документ/версию/страницу/фрагмент/координаты; (122) ai_findings + m2m с evidence.
- Источник: Ч.3 §12-14; Ч.4 §4.24-4.29; каталог: 886-894, 1238-1256
- Статус: REQ-086 IMPLEMENTED · REQ-121 IMPLEMENTED · REQ-122 IMPLEMENTED
- Frontend: DocumentViewer — версии/страницы/evidence/статусы/скачивание (`document-viewer.tsx:136-177`); control.tsx — evidence по finding
- API: `/documents/{id}/files/{key}` (только из STORAGE_DIR), `/documents/{id}/evidence`, `/ai-findings/{id}/evidence` (`dashboard.py:215-235`)
- Backend: `services/storage.py` (Local+адаптер S3, signed URL), `models/documents.py` (immutable версии, sha256, ocr/extraction статусы), `models/ai.py` (AiFinding, AiFindingEvidence)
- БД: documents 227 / versions 227 / pages 241 / chunks 228 / **evidence 231 (все source_type=DIRECT)** / ai_findings 9 со связями
- Права: document.*; signed URL TTL 600 (HMAC)
- Автоматизация: evidence создаётся экстрактором и агентами автоматически (`agents.py:160-172`)
- Тесты: regression_storage_isolation 1107 (изоляция), smoke (загрузка/версии)
- Доказательства: живые счётчики; `02_backend_architecture.md` §4.1 (documents), §11
- Недостаток: подпись файла ключом jwt_secret и без привязки к org/user (MASTER D.8 №15, P2); levels DIRECT/DERIVED/INFERRED/HYPOTHESIS (REQ-163) — в БД только DIRECT
- Зависимости: REQ-019/020, REQ-028
- Критерии готовности: ни одна версия не перезаписывается; evidence доступен по кнопке из UI

### REQ-117 — RFQ/Requirements: происхождение и статусы
- Требование: rfq-схема; requirement_items с source_document_id/page/confidence; 8 статусов UNKNOWN…REJECTED.
- Источник: Ч.4 §4.10-4.12, каталог: 1198-1206
- Статус: IMPLEMENTED
- Frontend: RequirementCard с confidence/источником, статусы, классификация человеком (`commercial.tsx`)
- API: `/rfqs/{id}/requirements` GET/PATCH, `/transition`, `/match`, `/extract` (`rfqs.py`)
- Backend: модель Requirement (confidence, status, source-поля), машина REQUIREMENT (`domain/workflows.py:240`), классификация ТОЛЬКО человеком (REQ-A040), безопасное переизвлечение (REQ-A044)
- БД: requirements 13 (MATCHED 7, APPROVED 6) — малый объём живых данных; requirement_classifications 0 (не использовалась)
- Права: requirement.update (PATCH с аудитом old→new)
- Автоматизация: извлечение из документов ставит статус+confidence автоматически
- Тесты: rfq_traceability 60/60, hardening2 64/64 (13a — автоклассификации нет)
- Доказательства: `RR:263-265, 291-298`
- Недостаток: живой объём данных микроскопический (13 требований на 133 RFQ) — функциональность exercised слабо
- Зависимости: REQ-019/020, REQ-042
- Критерии готовности: требование невозможно без источника/confidence

### REQ-120 — Contracts/Projects/Baselines (схемы)
- Требование: contracts+contract_versions; projects с planned/actual; project_baselines версионные, «после утверждения нельзя переписать».
- Источник: Ч.4 §4.19-4.21, каталог: 1228-1236
- Статус: PARTIAL
- Frontend: список договоров, базлайны + approve (`projects.tsx:2165,2213`)
- API: `/contracts*`, `/projects/{id}/baselines`, `/baselines/{id}/approve` (`projects.py:258-328`)
- Backend: машины CONTRACT/PROJECT; baseline approve; «изменения не переписывают baseline» — через CR (REQ-198)
- БД: **contract_versions 0 строк**; baselines; projects 1397; planned_* заполняются, actual_* — deprecated-кэш (канон их не читает)
- Права: contract.*, project.*
- Автоматизация: контракт из КП (`/contracts/from-quote`), проект из WON
- Тесты: p15_contract_freeze 256 строк
- Доказательства: `02_backend_architecture.md` §2.1 (projects.py), §13 №10
- Недостаток: contract_versions не используются (версии договора живут иначе); базлайн фиксирует количества без цен/сроков (MASTER C.4 ⛔)
- Зависимости: REQ-198, REQ-126
- Критерии готовности: утверждённый baseline не мутирует; изменения только через CR

### REQ-126 — Project Truth: derived-модель, снапшоты, Source Priority, цепочка AI→approval
- Требование: Project Truth — производная из нормализованных данных (13 источников-состояний AGREED/PLANNED/…/AT RISK); снапшоты не источник истины; AI-вывод не меняет данные мимо finding→CR→approval→DB→audit; RLS-рекомендация; soft delete; версионность.
- Источник: Ч.4 §4.52-4.61, каталог: 1288-1296
- Статус: PARTIAL
- Frontend: TruthTab (фильтры, количественная раскладка, клик→Timeline/Evidence/Issues), HealthTab (`projects.tsx`)
- API: GET `/projects/{id}/truth` (чистое чтение), POST `/truth/snapshots`, `/truth/conflicts/{cid}/resolve`, `/truth/traceability` (`projects.py:136-236`)
- Backend: `truth_service.py` (459) + `truth_snapshot_service.py` (599, P1-3 финализация: UNIQUE org+conflict_id, append-only решения) + `domain/truth.py:11-75` (TruthLine, match_basis — связывание по описанию запрещено) + `domain/source_priority.py`
- БД: **project_truth_snapshots 0, conflict resolutions 0 в живой БД** (механизм реализован и протестирован, но не exercised процессом)
- Права: project.read (чтение), project.update (снимок/резолюция)
- Автоматизация: Truth пересчитывается из связанных сущностей; конфликт CONTRACT vs APPROVED_SPECIFICATION — CONFLICT, не схлопывается
- Тесты: regression_truth_persistence 461 (17 сценариев), truth_conflicts 22/22, truth_matching_strictness 297
- Доказательства: `MASTER_SYSTEM_AUDIT_2026-10-15.md` D.1; `02_backend_architecture.md` §4.2
- Оценка частностей: derived-модель + запрет AI-обхода — IMPLEMENTED; снапшоты — реализованы, не exercised; сверка покрывает 2/8 групп источников (CONTRACT vs APPROVED_SPECIFICATION); RESOLVED_BY_USER не влияет на финансовые расчёты (D.1); RLS отсутствует (SQLite, REQ-085)
- Недостаток: 0 снимков в живой БД = функция не подтверждена процессом, только тестами
- Зависимости: REQ-155, REQ-198, REQ-085
- Критерии готовности: снапшоты создаются в реальном цикле; ≥4 группы источников в сверке

### REQ-127 — Формула источников истины + порядок миграций
- Требование: PostgreSQL=Business Truth, Object Storage=File Truth, Evidence=Source Truth, Audit=Change Truth, AI Run=Decision Trace, Truth=Derived Truth; 15 миграций по порядку; баланс нормализации/JSONB.
- Источник: Ч.4 §4.62-4.64, каталог: 1298-1306
- Статус: PARTIAL
- Frontend: —
- API: — (архитектурное требование)
- Backend: формула фактически реализована распределённо (см. REQ-121/125/126/033); JSONB — только для динамики (условия правил, readiness, payloads) — соблюдено
- БД: SQLite вместо PostgreSQL (см. REQ-084 — CONFLICT); alembic 1 ревизия + самописные идемпотентные ALTER (`core/migrations.py`) — «миграции по порядку» нарушены
- Права: —
- Автоматизация: init_db → create_all + run_migrations
- Тесты: e2e_p1_8_foreign_keys (FK + санация 701 сирот)
- Доказательства: `02_backend_architecture.md` §1.3, §8, §13 №6
- Недостаток: заявленная схема эволюции схемы (migration system) фактически bypass'ится; PG-истина недостижима без проекта переноса (6 блокеров)
- Зависимости: REQ-084, REQ-105 (вне сектора)
- Критерии готовности: все изменения схемы через migration system; PG-старт возможен

### REQ-149 — Project Workspace + Project Truth Screen + Timeline
- Требование: воркспейс 17 разделов; Overview-карточка; Truth-экран с количественной раскладкой; Timeline критических объектов.
- Источник: Ч.6 §6.16-6.19, каталог: 1522-1530
- Статус: PARTIAL
- Frontend: ProjectCard 14 табов (ТЗ — 17): нет отдельных Handover/AI Analysis/As-Built табов как разделов (as-built внутри Исполнения, AI-анализ — кнопка run-audit, handover-check — действие) (`projects.tsx:849-865,851-864`)
- API: `/projects/{id}/dashboard|truth|health|timeline` (`projects.py:111-257`)
- Backend: truth_service (delivery-линзы), timeline
- БД: см. REQ-126
- Права: project.read
- Автоматизация: Truth/Health пересчитываются на чтении
- Тесты: truth-наборы (см. REQ-126)
- Доказательства: живой UI; браузерная проверка в RR
- Недостаток: 14/17 разделов; deep-link 12/14 табов; Timeline — только для проекта
- Зависимости: REQ-038, REQ-126
- Критерии готовности: все 17 разделов доступны, deep-link полный

### REQ-150 — Specification Workspace COMPARE + Evidence View
- Требование: сравнение версий спецификаций с атрибуцией изменений (кто/когда/почему/CR); Document Viewer 3 области; Evidence View с фрагментом и кнопкой «Открыть страницу».
- Источник: Ч.6 §6.20-6.22, каталог: 1532-1540
- Статус: PARTIAL
- Frontend: сравнение спецификаций (`projects.tsx:1582-1604`), diff КП QuoteDiffDialog (`commercial.tsx`), document-viewer с evidence-панелью
- API: `/specifications/compare?from_id&to_id` (`projects.py:386-387`), `/quotes/{id}/diff`, evidence-эндпоинты
- Backend: SPECIFICATION_ANALYST агент зарегистрирован, не exercised; compare — детерминированный
- БД: specification_versions 58; evidence 231
- Права: specification.read
- Автоматизация: события SPECIFICATION_CHANGED при apply CR
- Тесты: e2e_p07_apply_chain
- Доказательства: живой UI
- Недостаток: сравнение документ↔документ отсутствует (MASTER B.6); PDF-рендер страниц — текстовый просмотр, «[Открыть страницу]» без визуальной подсветки
- Зависимости: REQ-121, REQ-193
- Критерии готовности: каждая строка diff имеет CR-атрибуцию и evidence

### REQ-193 — Impact-анализ изменений спецификации
- Требование: OLD→COMPARE→NEW→CHANGE ITEMS→IMPACT (техн./финанс./сроки/закупки/договор/документация) с автоматическим пересчётом последствий.
- Источник: Ч.10 §10.15-10.17, каталог part2:107-115
- Статус: IMPLEMENTED
- Frontend: CrImpactSection, CreateCrDialog (`projects.tsx`), CHANGE IMPACT — категория Attention Center (REQ-A038)
- API: `/changes/{id}/analyze|impact` (`projects.py`), apply после APPROVED
- Backend: `change_impact_service.py` (896, P0-7: БЫЛО→СТАЛО→ПОСЛЕДСТВИЯ с evidence, Δ цены, бюджет/договор/маржа/закупки), Issues дедуплицируются
- БД: change_requests 289, issues CHANGE_IMPACT 41
- Права: change.approve — отдельное право
- Автоматизация: анализ по кнопке/при submit; apply только после approve (e2e_p07)
- Тесты: e2e_p07_apply_chain 409 строк
- Доказательства: живые CR с impact; `02_backend_architecture.md` §4.1
- Недостаток: расчёт последствий на прочие проекты (межпроектный) не выполняется
- Зависимости: REQ-198, REQ-199
- Критерии готовности: каждый CR даёт 6 категорий последствий с числами

### REQ-198 — Baseline Protection
- Требование: PROJECT CREATED→…→BASELINE LOCKED; изменения не переписывают baseline, а создают Change; при изменении quantity/equipment/deadline/price — вопрос «утверждённый baseline?».
- Источник: Ч.10 §10.30-10.31, каталог part2:157-165
- Статус: PARTIAL
- Frontend: базлайны в ChangesTab, approve (`projects.tsx:2165,2213`)
- API: POST `/baselines/{id}/approve` (`projects.py:307-308`), CR submit/approve/apply
- Backend: baseline APPROVED фиксируется; изменения — через CR (REQ-193); автодиалог «это изменение утверждённого baseline?» не реализован (UX-интерпретация)
- БД: baselines (аппрувы есть в audit APPROVE_VERSION 1261)
- Права: project.update (approve)
- Автоматизация: BASELINE_APPROVED событие → rule_runner (RULED_EVENTS)
- Тесты: p15_contract_freeze, smoke
- Доказательства: живые базлайны + audit-записи
- Недостаток: «BASELINE LOCKED» без цен/сроков (см. REQ-120); интерактивная защита при правке quantity — не реализована как диалог
- Зависимости: REQ-120, REQ-193
- Критерии готовности: попытка править approved-baseline ведёт к CR, а не к изменению
## 3. Матрица B — Закрытие проекта

### REQ-012 — Контур сдачи: 6 проверок готовности
- Требование: проверка комплектности; соответствия проекту/договору; наличия обязательных документов; открытых замечаний; готовности к сдаче.
- Источник: TZ §3 «Контур сдачи», каталог: 142-150
- Статус: IMPLEMENTED
- Frontend: handover-check из карточки проекта (`projects.tsx:2996`), результат в HealthTab (измерение HANDOVER)
- API: `POST /projects/{id}/handover-check` (`projects.py:991` рядом), health
- Backend: handover-проверка по 6 измерениям (Equipment/Documents/As-built/Issues/Finance/Approvals) → score → NOT_READY пороги; HANDOVER NOT_READY — блокер Closure Gate (`closure_service.py:14-27`); health-измерения HANDOVER (HEALTH_DIMENSIONS, `models/__init__.py:31-32`)
- БД: handover_checks 370 (все COMPLETED)
- Права: project.read/update
- Автоматизация: HANDOVER_* события (HANDOVER_CHECK_STARTED/READY/FAILED — в EVENT_TYPES), дедуп CRITICAL-issue при NOT_HEALTHY
- Тесты: e2e_p1_9_handover_dedup 107
- Доказательства: живые 370 проверок; `MASTER_SYSTEM_AUDIT_2026-10-15.md` B.4, C.7
- Недостаток: «соответствие договору» как отдельная сверка договора со сдачей не выделена (см. REQ-197 недостаток)
- Зависимости: REQ-202, REQ-126
- Критерии готовности: сдача без проверок невозможна — блокеры структурны

### REQ-202 — Handover Workflow + блокеры
- Требование: PROJECT EXECUTION→HANDOVER CHECK→…→READY FOR HANDOVER; блокеры (missing as-built/serials, unresolved critical issue, missing acceptance, unapproved substitution, incomplete delivery); критический блокер → HANDOVER=BLOCKED.
- Источник: Ч.10 §10.44-10.46, каталог part2:197-205
- Статус: IMPLEMENTED
- Frontend: результат handover-check, замок закрытия
- API: handover-check, `/projects/{id}/transition` (PROJECT), closure-override
- Backend: `closure_service.py` — единая точка: открытые shortage, критические issues, неподписанные обязательные документы, финансовые расхождения, handover NOT_READY → блокеры с id/типом/влиянием; «все пути COMPLETED обязаны проходить enforce_project_closure_gate» (transition + PATCH, докстринг `closure_service.py:1-27`)
- БД: 114 проектов COMPLETED; closure_override_records 57
- Права: project.update; override — **closure.override**
- Автоматизация: ворота пересчитываются при каждой попытке закрытия; override — только через POST `/projects/{id}/closure-override` (7-шаговый протокол, аудит)
- Тесты: smoke P0-4, financial_write_guards
- Доказательства: живая БД: 56 COMPLETED-проектов имеют OPEN shortage и 57 override-записей — закрытия шли через документированный override, не мимо ворот (согласуется 1:1)
- Недостаток: PARTIALLY_CLOSED не блокирует ворота (closure_service.py:54-57 — решение владельцу, противоречие №5 аддендума); reopen override не предусмотрен
- Зависимости: REQ-012, REQ-A046, REQ-203
- Критерии готовности: COMPLETED невозможен мимо ворот ни одним маршрутом (проверено аудитом путей P0-4 п.9)

### REQ-043 — «Критерий успешной архитектуры» (11 вопросов §31)
- Требование: сотрудник открывает любой проект и получает достоверные ответы с доказательствами на 11 вопросов.
- Источник: TZ §31, каталог: 452-460
- Статус: PARTIAL
- Frontend: карточка проекта (14 табов) + Attention Center + Assistant — все 11 вопросов имеют целевой экран
- API: dashboard/truth/health/timeline/finance/attention
- Backend: ответы строятся из канона и Truth (см. A)
- БД: живые агрегаты
- Права: project.read
- Автоматизация: —
- Тесты: p15_pilot_trace (полный user-flow 15+ шагов)
- Доказательства: сумма реализаций REQ-149/012/152/A038
- Недостаток: достоверность ограничена связностью данных (0/1109 SPEC-связей), отсутствием OCR и слабым AI-провайдером; вопрос «какие документы подтверждают вывод» — полный только для AI-findings/extraction
- Зависимости: REQ-017, REQ-028, REQ-149
- Критерии готовности: сквозной демо-прогон с 11 ответами и кликабельными доказательствами

### REQ-A007 (W10) — Продукт-контракт: закрытие и handover (closure gates, override с причинами)
- Требование: W10 VERIFIED — closure gates, override с причинами; конфликты Truth блокируют закрытие.
- Источник: PC:70-87 (W10), аддендум:96-104
- Статус: IMPLEMENTED
- Frontend: closure-override UI (`projects.tsx:430,554,686`)
- API: `/projects/{id}/closure-override` GET/POST
- Backend: closure_service (см. REQ-202); Truth-конфликты UNRESOLVED — категория Attention Center; блокируются ли конфликты воротами — через обязательные документы/финансовые расхождения
- БД: closure_override_records 57 (кто/почему/влияние по каждому)
- Права: closure.override
- Автоматизация: ворота детерминированы
- Тесты: smoke 235/235, p15
- Доказательства: PPC:11-30 (VERIFIED-список), живые записи override
- Недостаток: «конфликты блокируют закрытие» — напрямую в evaluate_closure_gate конфликты Truth не перечислены (блокеры: shortage/issues/документы/финансы/handover) — требуется сверка формулировки W10 с кодом (решение владельца)
- Зависимости: REQ-202, REQ-126
- Критерии готовности: перечисленные в PC поведения воспроизводятся

### REQ-A046 — Act Lifecycle (акты, канон выручки)
- Требование: машина акта DRAFT→SUBMITTED→APPROVED/REJECTED; аннулирование снимает Revenue; единственный путь через transition; amount>0 при утверждении; Revenue синхронно.
- Источник: RR:329-343 (аддендум:498-506)
- Статус: IMPLEMENTED
- Frontend: создание акта, переходы (`operations.tsx` ExecutionView)
- API: `POST /acts/{id}/transition` (`execution.py`); PATCH статуса акта → 409 WORKFLOW_TRANSITION_REQUIRED
- Backend: машина ACT (`domain/workflows.py:189`); `finance_service.sync_act_revenue` (идемпотентно, ACT APPROVED → Revenue ACTUAL)
- БД: acts 1 (живой контур почти не exercised — см. аномалию №5 backend-аудита)
- Права: execution.update (разделение подачи/утверждения не введено — решение владельцу)
- Автоматизация: ACT_STATUS_CHANGED + аудит TRANSITION
- Тесты: regression_acts_lifecycle 34/34 (машина/финансы/права/аудит)
- Доказательства: RR:338-339
- Недостаток: сумма утверждённого акта остаётся редактируемой (противоречие №7); «поставки приняты/работы выполнены» перед утверждением не проверяются (invent-запрет)
- Зависимости: REQ-T004, REQ-202
- Критерии готовности: обходы закрыты, Revenue = f(акт APPROVED)

### REQ-T004 — Неприкосновенный бизнес-канон (финитог)
- Требование: PO-2025-0192 и финансовые инварианты не изменяются; расхождения фиксируются, не исправляются автоматически.
- Источник: MR:56-78 + P0:102-118 (аддендум:594-602)
- Статус: IMPLEMENTED
- Frontend: PO-карточка показывает PO_TOTAL_MISMATCH предупреждение (без автоисправления, REQ-A050)
- API: `/purchase-orders/{id}/total-check`
- Backend: канон `finance_canon.py:335-344` отображает расхождение; STOP-протокол соблюдён (P0 §E Δ=0)
- БД: заголовок 753 340 / Σ позиций 763 340 / Δ −10 000 / PARTIALLY_RECEIVED — подтверждено read-only сверкой 15.10 и 17.10 (мастер-аудит D.2)
- Права: write-гарды финансовых записей (e2e_financial_write_guards)
- Автоматизация: канонические производные (PO→COMMITTED, приёмка→ACTUAL, акт→Revenue) идемпотентны
- Тесты: regression_financial_canon 903 (16 сценариев + 4 воспроизведения D-10), write_guards ALL
- Доказательства: `FINANCIAL_TRUTH_AUDIT.md` §12 → решения владельца 11.10 → канон; `MASTER_SYSTEM_AUDIT_2026-10-15.md` D.2
- Недостаток: нет счетов/платежей (авансы вручную Revenue CONTRACT)
- Зависимости: REQ-A046, REQ-T029
- Критерии готовности: Δ=0 по всем инвариантам до/после любых работ
## 4. Матрица C — AI и автоматизация

### REQ-021 — «AI не является источником истины» (соблюдение принципа)
- Требование: AI — механизм анализа; источники истины — документы/подтверждённые данные/интеграции/утверждённые записи/правила.
- Источник: TZ §9, каталог: 232-240
- Статус: IMPLEMENTED (принцип соблюдён кодом)
- Frontend: —
- API: —
- Backend: `agents.py:1-5` (докстринг: «агенты НЕ меняют критические данные — только findings/черновики/рекомендации»); `agents.py:138` («AI finding — НЕ бизнес-факт; становится Issue/Change только через правила/approval»); source_priority AI_EXTRACTION=60/AI_INFERENCE=70 (`source_priority.py:32-33`); Issue из finding только после CONFIRMED человеком (`dashboard.py:200-210`)
- БД: ai_findings 9 (ни один не создал сущность мимо человека)
- Права: ai.* (ai.run, ai.approve_action)
- Автоматизация: —
- Тесты: e2e_p1_7_security (негативные AI-запросы), smoke
- Доказательства: `MASTER_SYSTEM_AUDIT_2026-10-15.md` B.7 «Не генерировать — доказывать — VERIFIED»
- Недостаток: при подключении реального LLM валидация ответов слабее ТЗ (см. REQ-090)
- Зависимости: REQ-041, REQ-155
- Критерии готовности: ни один AI-вывод не изменяет бизнес-данные без approval

### REQ-022 — 7 обязательных полей AI-операции
- Требование: каждая AI-операция: value, confidence, source, evidence, timestamp, model, processing_version.
- Источник: TZ §9, каталог: 242-250
- Статус: PARTIAL
- Frontend: FindingsSection — confidence/level/evidence/время (`control.tsx`)
- API: `/ai-findings`, `/ai-findings/{id}/evidence`, `/ai/runs`
- Backend: AiFinding (confidence, confidence_level, evidence_level, ai_run_id, ai_task_id, payload — value внутри), AiRun (provider/model/prompt_name/prompt_version/tokens/latency/cost/input_hash/completed_at — `gateway.py:228-235`)
- БД: ai_runs 3, ai_findings 9
- Права: ai.run
- Автоматизация: поля пишутся автоматически
- Тесты: —
- Доказательства: модели `app/models/ai.py`; живые записи
- Недостаток: evidence-строки заполняются не во всех агентах (evidence_count>0 не гарантирован); processing_version ~ prompt_version — заполняется только при явной передаче
- Зависимости: REQ-121, REQ-163
- Критерии готовности: каждый finding имеет непустой evidence

### REQ-155 / REQ-220 — Source Priority: 7 уровней, конфликты, калибровка
- Требование: (155) 7-уровневый приоритет источников; AI не может заменить данные более высокого уровня — создаёт CONFLICT; (220) конфликт не разрешается молча, оба факта сохраняются; confidence_type/evidence_count; калибровка по человеческим решениям.
- Источник: Ч.7 §7.1-7.2; Ч.11 §11.17-11.21; каталог: 1584-1592, 379-388
- Статус: REQ-155 IMPLEMENTED · REQ-220 PARTIAL
- Frontend: TruthTab — CONFLICT-карточки с обеими сторонами; FindingsSection
- API: `/projects/{id}/truth`, `/truth/conflicts/{cid}/resolve`
- Backend: `domain/source_priority.py:27-44` — ровно 7 рангов (APPROVED_SYSTEM_RECORD 10 … AI_INFERENCE 70); `resolve_facts()` (107-149): RESOLVED/CONFLICT, стабильный conflict_id (52-68), resolution UNRESOLVED до явного решения; «система и AI конфликт автоматически не разрешают» (146)
- БД: конфликтов в живых данных — механика exercised тестами (truth_conflicts 22/22), снапшоты 0
- Права: project.update для резолюции
- Автоматизация: конфликты детектируются при каждом пересчёте Truth
- Тесты: regression_p1_3_truth_conflicts 219, truth_matching_strictness 297
- Оценка по REQ: 155 — IMPLEMENTED; 220 — PARTIAL: калибровки нет (feedback сохраняется, не анализируется), сверка 2/8 групп источников
- Доказательства: `MASTER_SYSTEM_AUDIT_2026-10-15.md` D.1
- Недостаток: EXTENDED-источники (PO/DELIVERY/AI) в сверке не участвуют
- Зависимости: REQ-126, REQ-024
- Критерии готовности: конфликт виден обеими сторонами, решение — только человеком

### REQ-024 — Confidence Model (градации + критичность операции)
- Требование: HIGH 95-100 / MEDIUM 80-94 / LOW 60-79 / <60 HUMAN REVIEW; confidence не единственный критерий — учитывается критичность (пример: замена на 3 млн запрещена автоматом).
- Источник: TZ §11, каталог: 262-270
- Статус: PARTIAL
- Frontend: бейджи confidence в findings/требованиях
- API: —
- Backend: CONFIDENCE_LEVELS с точными границами ТЗ (`models/__init__.py:33`); `domain/matching.confidence_level` + `needs_human_review`; finding<0.6 → REVIEW_REQUIRED (`agents.py:153`); критичность по деньгам — в Rules (Margin Guard критический порог), а не в confidence-модели
- БД: живые confidence в requirements/findings
- Права: —
- Автоматизация: автоматические решения при низкой уверенности блокируются (REVIEW_REQUIRED)
- Тесты: smoke (маржа), matching-тесты
- Доказательства: константы + код
- Недостаток: стоимостной порог «критичность операции» не встроен в решение о HUMAN REVIEW для matching/substitution — только через отдельные правила
- Зависимости: REQ-023, REQ-208
- Критерии готовности: low-confidence объекты физически не проходят автоматические пути

### REQ-023 / REQ-159 — Matching Engine (ядро + агентный pipeline)
- Требование: (023) контекстное сопоставление с 9 факторами; результаты MATCHED/POSSIBLE_MATCH/ALTERNATIVE/CONFLICT/UNKNOWN; (159) 9-шаговый pipeline агента; 7 фиксированных match-типов; matched/missing parameters, conflicts, evidence.
- Источник: TZ §10; Ч.7 §7.13-7.17; каталог: 252-260, 1624-1632
- Статус: PARTIAL (оба)
- Frontend: подбор оборудования с % и «Почему предложено?» (`commercial.tsx:1480-1512`, `catalog.tsx`)
- API: `/equipment/search`, `/equipment/match`, `/equipment/{id}/alternatives`, `/equipment-alternatives/{id}/approve` (`equipment.py`)
- Backend: `domain/matching.py` — normalize_article с омоглифами (15-25), score_requirement_to_equipment (47+) по артикулу→производителю→названию→параметрам; `matching_service.py`; MatchCandidate (score/type/result/reasons/matched/missing/conflicts — 28-44); MATCH_TYPES/MATCH_RESULTS точно по ТЗ (`models/__init__.py:32-33`)
- БД: requirements MATCHED 7/13; EQUIPMENT_MATCHER агент — 0 живых задач (детерминированный скоринг идёт мимо агента)
- Права: equipment.read; approve альтернатив — только человек (REQ-118)
- Автоматизация: матчинг при извлечении/по кнопке; «история подтверждённых соответствий», supplier availability, compatibility rules из ТЗ-списка — не реализованы (5 из 9 факторов)
- Тесты: smoke (матчинг), rfq-наборы
- Оценка по REQ: 023 PARTIAL (ядро и типы — да; 9 факторов — 4-5); 159 PARTIAL (pipeline агента существует, семантика/совместимость — без LLM, UOM не сравнивается — MASTER C.2 ⛔)
- Доказательства: `MASTER_SYSTEM_AUDIT_2026-10-15.md` B.6, C.2
- Недостаток: EQUIPMENT_MATCHER/SUBSTITUTION_ANALYST — dead code без триггера из процесса
- Зависимости: REQ-117, REQ-118 (вне сектора)
- Критерии готовности: 7 типов фиксированы; подтверждение аналогов — только человеком

### REQ-025 / REQ-094 — Rules Engine + AI вместе; независимость от LLM
- Требование: (025) детерминированные правила (shortage/substitution/budget) работают совместно с AI; (094) Rules Engine и Workflow не зависят от AI.
- Источник: TZ §12; Ч.3 §34-35; каталог: 272-280, 966-974
- Статус: IMPLEMENTED (оба)
- Frontend: RULE_BLOCK-уведомления (CRITICAL 25 в БД), правила в админке (read-only)
- API: `/rules`, `/rules/simulate`, `/rules/{id}/test`, `/rules/executions` (`admin.py`)
- Backend: `domain/rules.py` (19 операторов ТЗ 10.8, без произвольного кода) + `rule_engine.py` (760: build_facts, календарь, DRY_RUN, RuleExecution-лог) + builtin (margin); AI-раннеры — отдельный контур
- БД: business_rules 21 (20 ACTIVE + 1 DRY_RUN); **rule_executions 170 615** — самый exercised механизм системы
- Права: admin.settings (управление)
- Автоматизация: правила запускаются событиями (rule_runner RULED_EVENTS 15+) и планировщиком
- Тесты: rule-покрытие в smoke/регрессиях (Margin Guard 4 пути)
- Доказательства: живые 170k исполнений; `02_backend_architecture.md` §4.1, §6.1
- Недостаток: версии правил (v1→v2) отсутствуют — только статусы (см. REQ-187)
- Зависимости: REQ-187, REQ-206
- Критерии готовности: кратко-срочное отключение LLM не меняет ни одного правила/перехода

### REQ-186 / REQ-215 — Два типа логики + слоистая AI-архитектура
- Требование: (186) автоматическое изменение состояния — только детерминированной логикой; AI-логика создаёт finding/recommendation; (215) AI Layer: TASKS+AGENTS+ASSISTANT→ORCHESTRATOR→CONTEXT→RETRIEVAL→GATEWAY→VALIDATION→POLICY→WORKFLOW.
- Источник: Ч.10 §10.2; Ч.11 §11.1-11.2; каталог part2:37-45, 329-337
- Статус: IMPLEMENTED (оба, каркас)
- Frontend: —
- API: `/ai/analyze` (generic), `/assistant/*`, `/ai-findings/*`
- Backend: run_agent = Orchestrator (`agents.py:189-214`): start_task→RUNNING→runner→validation→finish/fail; runners детерминированы поверх tools, LLM — только формулировки (`runners.py`); findings через save_finding
- БД: ai_tasks 19, ai_runs 3
- Права: ai.run; действия — ai.approve_action
- Автоматизация: AI_ANALYSIS jobs через очередь (ai-queue)
- Тесты: evaluation-эндпоинт; smoke
- Доказательства: живой конвейер (12 AI_ANALYSIS OK)
- Недостаток: degradation_mode всегда FULL_AI (не выставляется по состоянию провайдера)
- Зависимости: REQ-216, REQ-207
- Критерии готовности: при выключенном LLM остальной слой продолжает работать (mock-fallback)

### REQ-185 — Конвейер DATA→RULES→WORKFLOW→AI→HUMAN→ACTION→AUDIT
- Требование: критические решения не принимаются только на основании ответа LLM; ограничения — обычным программным кодом.
- Источник: Ч.10 §10.1, каталог part2:27-35
- Статус: IMPLEMENTED (соблюдение)
- Frontend: —
- API: —
- Backend: см. связку REQ-025+094+207+033: правила (170k прогонов) → машины (16) → AI findings → человек (approve/override-права) → аудит (32 585 записей)
- БД: —
- Права: approve-цепочки
- Автоматизация: —
- Тесты: p15_pilot_trace, smoke 235/235
- Доказательства: живая БД показывает порядок: правила→статусы→findings→approvals→аудит
- Недостаток: дефект A1 (нестроковый PATCH) был контрпримером — закрыт 15.10 (`crud.py:148-168`, P0)
- Зависимости: REQ-207, REQ-T029
- Критерии готовности: негативные тесты обходов — зелёные

### REQ-187 / REQ-188 / REQ-189 / REQ-190 — Rules Engine: модель правила, scope/приоритет, conditions, actions
- Требование: (187) поля правила + lifecycle DRAFT→TESTING→ACTIVE→PAUSED→ARCHIVED + версионирование; (188) scope 10 уровней + приоритет SYSTEM→ORG→PROJECT→ENTITY; (189) структурные условия JSON, 17+ операторов, запрет исполняемого кода; (190) 11 типов действий.
- Источник: Ч.10 §10.3-10.10, каталог part2:47-85
- Статус: REQ-189 IMPLEMENTED; REQ-187 PARTIAL; REQ-188 PARTIAL; REQ-190 PARTIAL
- Frontend: RulesTab read-only (`admin.tsx:156,789-792`), симулятор в UI не подключён (03_frontend §12 доп.)
- API: GET/POST `/rules`, `/rules/simulate`, `/rules/{id}/test`, `/rules/executions`
- Backend: `rule_engine.py` — lifecycle статусы VALIDATION/GUARD/AUTOMATION + DRAFT/TESTING/ACTIVE/DRY_RUN/PAUSED/ARCHIVED (`models/system.py` business_rules); условия JSON без кода (`domain/rules.py:8-27` — 19 операторов, вкл. changed/decreased/increased/before/after/within_days/overdue); действия CREATE_ISSUE/CREATE_APPROVAL/NOTIFY/ESCALATE/TASK (+BLOCK через margin guard) — 6-7 из 11
- БД: business_rules 21; rule_executions 170 615
- Права: admin.settings
- Автоматизация: см. REQ-210
- Тесты: rule-исполнения в smoke
- Оценка по REQ: 187 — версий правил нет (изменение активного = правка, не v2); 188 — scope: org-level + event-scope; иерархии SYSTEM/ORG/PROJECT/ENTITY нет; 190 — 11 действий ТЗ реализованы частично (нет CHANGE_STATUS/RECALCULATE/TRIGGER_AI_ANALYSIS как действий правила)
- Доказательства: живые правила Margin Guard/shortage/substitution/budget/deadline
- Недостаток: незаметное изменение активного правила возможно (нет версий)
- Зависимости: REQ-212, REQ-213
- Критерии готовности: изменение правила = новая версия + аудит

### REQ-191 / REQ-192 — Builtin-правила: Margin Guard, shortage, substitution
- Требование: (191) Margin Guard (блок + approval) и shortage с учётом частичных поставок; (192) WRONG_ITEM + триггер AI-анализа; UNAUTHORIZED_SUBSTITUTION «без AI».
- Источник: Ч.10 §10.11-10.14, каталог part2:87-105
- Статус: IMPLEMENTED (оба)
- Frontend: маржа-панель КП, аудит поставки с findings
- API: `/quote-versions/{id}/margin-check`, `/quotes/{id}/margin-override`, `/deliveries/{id}/audit`
- Backend: `margin_guard_service.py` (111, P0-2: единственный источник оценки, блок ниже критического порога «не проходит ни одним путём») + builtin margin rules в `domain/rules.py`; shortage — `delivery_audit_service.py` (763: quantity/equipment/substitution + P0-6, UNKNOWN при отсутствии данных «не выдумываем отклонение»); UNAUTHORIZED_SUBSTITUTION — правило + verify монтажа → Issue
- БД: Margin Guard rules ACTIVE ×2 на орг; issues SHORTAGE 623, UNAUTHORIZED_SUBSTITUTION живые
- Права: margin.override (override → override_records)
- Автоматизация: полностью автоматические детекции
- Тесты: smoke сценарии маржи; dac 71/71; p1_6 (ворота)
- Доказательства: живые 623 shortage
- Недостаток: SUBSTITUTION_ANALYST (AI-триггер после WRONG_ITEM) не exercised
- Зависимости: REQ-196, REQ-200
- Критерии готовности: блок маржи обходонезависим; недопоставка/подмена детектируются без AI

### REQ-026 / REQ-203 — Issue Model + lifecycle + дедупликация
- Требование: (026) Issue ~19 атрибутов, 8 статусов NEW…CLOSED; (203) lifecycle DETECTED→…→CLOSED; закрытие критического требует evidence+verification; дедуп по fingerprint.
- Источник: TZ §13; Ч.10 §10.47-10.49; каталог: 282-290, каталог part2:207-215
- Статус: IMPLEMENTED (оба)
- Frontend: IssuesSection + IssueDetailCard с expected/actual/impact (`control.tsx`), resolve
- API: `/issues*`, `/issues/{id}/resolve` (`issues.py`)
- Backend: ISSUE_STATUSES = ровно 8 статусов ТЗ (`models/__init__.py:10`), ISSUE_TYPES 12; `issue_service.py` (183) — make_fingerprint(project,type,entity,field), occurrence_count; закрытие — resolve с правом
- БД: issues 1377 (NEW 930, RESOLVED 445, CONFIRMED 1, IN_PROGRESS 1); дедуп доказан (OCCURRENCE 2343 в аудите)
- Права: issue.read/update/resolve
- Автоматизация: создание — правилами/аудитом поставок/AI-confirm; авто-resolve системных (DELIVERY_AUDIT ∩ AUTO_RESOLVABLE)
- Тесты: shortage_resolution 47/47 (дедуп, авто-резолв)
- Доказательства: живой реестр
- Недостаток: ACCEPTED_RISK/UNDER_REVIEW переходы в UI не выделены (машина ISSUE есть)
- Зависимости: REQ-027, REQ-A051
- Критерии готовности: одна проблема = один Issue при множественных источниках

### REQ-027 / REQ-204 — Risk Engine + Risk Workflow
- Требование: (027) RISK SCORE = PROBABILITY × IMPACT (6 видов impact), объяснение «почему высокий»; (204) workflow DETECTED→…→CLOSED; AI-candidate ≠ официальный риск; эскалация примера.
- Источник: TZ §14; Ч.10 §10.50-10.51; каталог: 292-300, каталог part2:217-225
- Статус: PARTIAL (оба)
- Frontend: RisksSection: матрица 3×3, CreateRisk/AssessRisk, AiRiskAnalysis с поллингом (`control.tsx:527-947`)
- API: POST `/risks`, `/risks/{id}/assess` (score=p×i, `issues.py:309-312`), `/projects/{id}/risk-analysis` → RISK_ANALYST
- Backend: машина RISK (`domain/workflows.py:223`); RISK_ANALYST runner («не придумывает риски из воздуха» — из truth/issues); DEADLINE_RISK builtin-правила (3012 прогонов)
- БД: risks живые; RISK_ANALYST ai_tasks 2 (COMPLETED)
- Права: risk.*
- Автоматизация: risk-правила по расписанию/событиям
- Тесты: смоук (риски)
- Оценка по REQ: 027 — формула и матрица есть; 6 видов impact (безопасность/репутация/остановка работ) не моделируются; 204 — «кандидат→официальный» через AI finding ≠ Risk соблюдён (создание риска — человек), но отдельного статуса CANDIDATE нет
- Недостаток: эскалация риск→PM→задача — через общие задачи, не специализирована
- Зависимости: REQ-203, REQ-208
- Критерии готовности: риск без причины не отображается

### REQ-028 — Evidence Engine (доказательная цепочка по кнопке)
- Требование: «каждое существенное утверждение должно иметь доказательную цепочку»; пример «поставлено 18 из 20» → цепочка спецификация→заказ→накладная.
- Источник: TZ §15, каталог: 302-310
- Статус: PARTIAL
- Frontend: Evidence-панели findings и документов (`control.tsx`, `document-viewer.tsx`)
- API: `/ai-findings/{id}/evidence` (`dashboard.py:215-235`), `/documents/{id}/evidence`
- Backend: evidence-модель (документ/версия/страница/цитата/source_type), связка finding↔evidence M2M; truth-линии с источниками
- БД: evidence 231 (только DIRECT)
- Права: домен-специфичные read
- Автоматизация: evidence создаётся экстрактором/агентами
- Тесты: smoke, truth-наборы
- Доказательства: живой UI-проход в RR
- Недостаток: количественные утверждения Truth (18/20) раскрывают цепочку через trace-эндпоинты (REQ-017), но «кнопка Доказательства» с цепочкой документ→заказ→накладная в одном экране не собрана; levels (DERIVED/INFERRED/HYPOTHESIS) не используются
- Зависимости: REQ-121, REQ-017
- Критерии готовности: любое количество/сумма раскрывается до первоисточника из UI

### REQ-029 / REQ-124 — Workflow Engine: настраиваемые переходы (+ БД-схемы workflow)
- Требование: (029) настраиваемые workflow («разные компании — разные процессы»); (124) таблицы workflows/workflow_instances/workflow_transitions/approval_requests.
- Источник: TZ §16; Ч.4 §4.43-4.44; каталог: 312-320, 1268-1276
- Статус: PARTIAL (оба)
- Frontend: WorkflowsTab read-only (`admin.tsx`)
- API: GET `/workflows`, transition-эндпоинты 16 машин
- Backend: WORKFLOW_DEFINITIONS — 16 машин декларативно в коде (`domain/workflows.py:11-240`: LEAD, RFQ, QUOTE, CONTRACT, PROJECT, CHANGE_REQUEST, PROCUREMENT_REQUEST, PURCHASE_ORDER, DELIVERY, SHORTAGE, WORK_PACKAGE, AS_BUILT, ACT, ISSUE, RISK, REQUIREMENT); can/assert/allowed_targets (272-295); ENDPOINT_ONLY + enforce_patch_status (P0-1) закрывают обходы
- БД: **workflow_instances 0, workflow_transitions 0** — статусы живут в колонках сущностей, переходы — в audit_logs (TRANSITION 4430); approval_requests 497
- Права: transition-права по доменам (procurement.approve и т.д.)
- Автоматизация: авто-переходы (receive → PO статусы через машину)
- Тесты: po_transitions 49/49, acts 34/34, p0_integrity 226
- Оценка по REQ: функционально переходы валидируются и аудируются — IMPLEMENTED-уровень; но «настраиваемость организацией» отсутствует (машины в коде, admin read-only) и workflow_instances из ТЗ не используются → PARTIAL/отклонение архитектуры
- Недостаток: см. выше; версий workflow (REQ-213) нет
- Зависимости: REQ-209, REQ-205
- Критерии готовности: организация может настроить машину без релиза

### REQ-030 / REQ-157 / REQ-217 — Реестр агентов: 10 (Ч.1) / 27 (Ч.7) / 12 (Ч.11) + запрет Super Agent
- Требование: реестр агентов с identity/purpose/tools/permissions/status; Orchestrator координирует; НЕ делать Super Agent.
- Источник: Ч.1 §17; Ч.7 §7.7-7.8; Ч.11 §11.5-11.7; каталог: 322-330, 1604-1612, 349-357
- Статус: PARTIAL (все три)
- Frontend: AgentsCard в Assistant (`assistant.tsx:159`), AI Governance (`admin.tsx:1577+`)
- API: GET `/ai/agents`, `/ai/runs`
- Backend: AGENT_SPECS — 18 агентов с purpose/task_types/tools/permissions/model_policy/output_schema/autonomy_level (`agents.py:38-95`); 18 @runner (`runners.py:66-1080`); Super Agent отсутствует (соответствует запрету)
- БД: ai_agents seed; exercised — см. раздел «Оценка 18 агентов» ниже
- Права: permissions агентов — подмножества RBAC-кодов
- Автоматизация: вызовы через очередь ai
- Тесты: evaluation (запуск агента и сверка expected)
- Оценка по REQ: 217 — состав 18 ≠ 12 ТЗ (расширение, супер-агента нет — запрет соблюдён); 157 — 18 ≠ 27 (недобор); 030 — 10 базовых Ч.1 покрыты 18-ю
- Недостаток: половина агентов без триггера из процесса (MASTER D.4)
- Зависимости: REQ-031, REQ-216
- Критерии готовности: каждый агент имеет живой маршрут вызова из процесса

### REQ-031 / REQ-092 / REQ-162 / REQ-218 — Orchestrator: обязанности, контекст, граф, декларативные цепочки
- Требование: (031) определяет агента/данные/инструменты/проверку/человека; (092) Context Builder выбирает только нужные данные; (162) Agent Graph, structured message, AI Task/Run модели; (218) цепочки декларативны (JSON), не в prompts.
- Источник: Ч.1 §18; Ч.3 §27-29; Ч.7 §7.38-7.42; Ч.11 §11.8-11.9
- Статус: PARTIAL (все четыре)
- Frontend: —
- API: `/ai/analyze` (любой агент), jobs AI_ANALYSIS/PROJECT_AUDIT
- Backend: run_agent — единая точка (`agents.py:189-214`): реестр + start/finish/fail + валидация dict; контекст собирают раннеры через tools (`tools.py` — org-фильтр 88-93); HANDLERS цепочек нет — каждый job = 1 агент (`handlers/ai_analysis.py:7-33`)
- БД: ai_tasks (priority, input_context), ai_runs
- Права: ai.run
- Автоматизация: PROJECT_AUDIT job-цепочка → PROJECT_AUDITOR
- Тесты: evaluation
- Оценка по REQ: 031 — базовые 3 из 5 обязанностей (агент/данные/инструменты; «когда человек» — на уровне requires_confirmation, не оркестратора); 092 — выборка контекста есть, явного Context Builder с бюджетами нет; 162 — Task/Run модели есть, Agent Graph и structured agent-to-agent messaging нет; 218 — декларативных цепочек нет (императивные HANDLERS)
- Недостаток: сложные многоагентные сценарии (ТЗ-пример Project Audit → Supply/Finance → …) не собираются автоматически
- Зависимости: REQ-216, REQ-219
- Критерии готовности: цепочка из ≥3 агентов описана конфигурацией, не кодом

### REQ-160 / REQ-161 — Аналитические и интегральные агенты
- Требование: 15 аналитических (Quote/Margin/Contract/Specification/Change/Procurement/Supplier/Delivery/Substitution/Execution/As-Built/Handover/Financial/Risk/RootCause) + 5 интегральных (Project Audit, Forecast, Knowledge, Reporting, Assistant) с ограничениями (FORECAST≠FACT, отчёты из structured data).
- Источник: Ч.7 §7.18-7.37, каталог: 1634-1652
- Статус: PARTIAL (оба)
- Frontend: FORECAST-подписи в финансах (`projects.tsx:1928`), audit-кнопка
- API: `/projects/{id}/run-audit`, `/risk-analysis`, `/as-built/{id}/check` (AI), `/assistant/chat`
- Backend: раннеры: FINANCIAL_ANALYST, RISK_ANALYST, DELIVERY_AUDITOR, SPECIFICATION_ANALYST, ROOT_CAUSE_AGENT, AS_BUILT_AUDITOR, HANDOVER_AUDITOR, CONTRACT_AUDITOR, PROJECT_AUDITOR (truth+LLM-summary), FORECAST_AGENT (всегда FORECAST), KNOWLEDGE_AGENT, ASSISTANT (`runners.py`)
- БД: findings FINANCIAL_ANALYST 1 CONFIRMED, AS_BUILT_AUDITOR 1, CONTRACT_AUDITOR 1; PROJECT_AUDITOR — единственный живой job FAILED
- Права: ai.run
- Автоматизация: по кнопке/задаче
- Тесты: evaluation (4 типа сущностей)
- Оценка по REQ: Reporting Agent и WIN/LOSS-анализ отсутствуют (MASTER B.6 «Win/Loss — MISSING»); HANDOVER_AUDITOR не exercised (handover-check детерминированный)
- Недостаток: half агентов — dead code (см. оценку агентов)
- Зависимости: REQ-030/157/217
- Критерии готовности: каждый аналитический агент вызывается своим процессом

### REQ-032 — Три режима (AUTO/APPROVAL/MANUAL)
- Требование: 3 режима автономности; критические операции по умолчанию MANUAL/APPROVAL (изменение договора, замена оборудования, отправка КП, финпараметры, закрытие критического риска).
- Источник: TZ §19, каталог: 342-350
- Статус: PARTIAL
- Frontend: кнопки approve/override с правами
- API: approve/override-эндпоинты
- Backend: ai_agents.autonomy_level 0..4 (модель), automated_actions=false (feature flag, БД), requires_confirmation в assistant-действиях; критические операции — через права (contract.*, margin.override, closure.override, procurement.approve)
- БД: feature_flags.automated_actions = 0
- Права: см. REQ-A011
- Автоматизация: —
- Тесты: p1_5 (approve к версии КП), p15_contract_freeze
- Доказательства: факт: ни одного AI-действия без подтверждения (REQ-A013)
- Недостаток: режим — глобальный флаг, а не per-operation политика; уровень 0-4 не связан с маршрутами
- Зависимости: REQ-208, REQ-A013
- Критерии готовности: попытка автоматического критического действия невозможна по построению

### REQ-089 / REQ-156 / REQ-222 — Model Gateway: слои, политики, маршрутизация, fallback
- Требование: (089) единый слой: Gateway/Prompt Registry/Agent Runtime/Tool Registry/…; несколько провайдеров; routing по сложности; (156) «ни один модуль не вызывает Gemini/OpenAI напрямую»; 7 политик; (222) Agent→Gateway→Provider, fallback с учётом совместимости/стоимости.
- Источник: Ч.3 §19-22; Ч.7 §7.3-7.6; Ч.11 §11.26-11.28
- Статус: IMPLEMENTED (все три, как механизм)
- Frontend: use-ai-provider (показ режима mock) (`use-ai-provider.ts:19-48`)
- API: — (внутренний слой)
- Backend: `gateway.py` — MODEL_POLICIES 7 (стр. 20), model_for_policy (192-201), провайдеры Mock/OpenAICompatible/Gemini (56-178), «ни один модуль не вызывает провайдера напрямую» (докстринг 1-5), fallback→mock с meta.fallback_reason (219-226), журнал ai_run на каждый вызов (228-235)
- БД: ai_runs 3 (mock 1, openai/zai-glm 2 — реальный провайдер через Next-прокси работал)
- Права: —
- Автоматизация: —
- Тесты: smoke (mock-детерминизм)
- Оценка по REQ: 089 — IMPLEMENTED (Prompt Registry/Cost Tracking есть отдельными модулями; Embeddings — mock); 156 — IMPLEMENTED; 222 — IMPLEMENTED с нюансом: fallback всегда на mock, «совместимость/стоимость/регион» не оцениваются
- Недостаток: провайдер по умолчанию mock (`config.py:45-50`); ai_runs=3 — реальная нагрузка мизерная
- Зависимости: REQ-097, REQ-226
- Критерии готовности: замена провайдера через .env без изменения агентов (доказано zai-glm прогоном)

### REQ-090 / REQ-223 — Structured Output + schema validation
- Требование: (090) LLM→JSON Schema→Pydantic→Business Rules→DB; некорректная структура → RETRY/REPAIR/HUMAN REVIEW; (223) broken JSON → validate→repair/retry→FAILED, «а не запись мусора в БД».
- Источник: Ч.3 §23-24; Ч.11 §11.29-11.30
- Статус: PARTIAL (оба)
- Frontend: findings с типизированным payload
- API: —
- Backend: json_schema передаётся провайдеру (`gateway.py:141-142`), `_parse_model_json` чинит фенсеры (101-121), run_agent требует dict и фейлит task иначе (`agents.py:207-209,211-213`)
- БД: ai_tasks FAILED 1 (PROJECT_AUDITOR) — fail вместо мусора соблюдён
- Права: —
- Автоматизация: —
- Тесты: —
- Оценка по REQ: JSON-Schema-валидация вывода не выполняется (только isinstance-dict; MASTER B.6 «LLM-ответы не валидируются по JSON-схеме»); RETRY/REPAIR-цикла нет
- Недостаток: см. выше
- Зависимости: REQ-166
- Критерии готовности: невалидный по схеме ответ отклоняется автоматически

### REQ-091 / REQ-224 — Tool Registry и права AI
- Требование: (091) Agent→Tools→VERNO APIs→DB; AI не получает SQL; whitelist per agent; DELETE/CHANGE CONTRACT/TRANSFER MONEY запрещены; (224) 4-уровневая проверка прав; журнал tool calls; запрет raw SQL.
- Источник: Ч.3 §25-26; Ч.11 §11.31-11.34
- Статус: IMPLEMENTED (оба)
- Frontend: —
- API: —
- Backend: `tools.py` — 11 tools, ВСЕ READ/CALCULATE (risk READ), allowed_agents, `invoke_tool` проверяет агент-доступ и пишет AiToolCall (50-78); org-изоляция внутри tools (88-93 — чужой проект → {}); execute_sql отсутствует
- БД: ai_tool_calls 18 (COMPLETED)
- Права: agent permissions — подмножество RBAC
- Автоматизация: —
- Тесты: e2e_p1_7 (негативные), task 26-e (org-изоляция tools)
- Оценка по REQ: 4-уровневая проверка (Agent+Org+User+Entity) реализована как агент-уровень + org-контекст; per-user/per-entity — через org-фильтр read-инструментов
- Доказательства: `MASTER_SYSTEM_AUDIT_2026-10-15.md` B.6 «TZ §68 AI Security — VERIFIED»
- Недостаток: write-инструментов нет вовсе (ТЗ предполагает LOW_WRITE/HIGH_WRITE с approval) — безопасно, но функционально заужено
- Зависимости: REQ-164, REQ-207
- Критерии готовности: попытка AI выполнить запрещённый tool → PermissionError + журнал

### REQ-164 — Finding Lifecycle + Human-in-the-loop + Action Permissions + Tool Risk Levels
- Требование: lifecycle DETECTED→VALIDATED→REVIEW_REQUIRED→CONFIRMED→RESOLVED/REJECTED; 6 зон обязательного человека; action permissions; Tool Risk Levels READ/LOW_WRITE/HIGH_WRITE/EXTERNAL_ACTION.
- Источник: Ч.7 §7.50-7.55, каталог: 1674-1682
- Статус: PARTIAL
- Frontend: feedback-кнопки findings (`control.tsx:1068`), «Действия (требуют подтверждения)» (`assistant.tsx:98-108`)
- API: `/ai-findings/{id}/feedback` (CONFIRMED → Issue, `dashboard.py:200-210`), `/assistant/action` (101+)
- Backend: save_finding ставит DETECTED/REVIEW_REQUIRED (агенты.py:153); feedback: CONFIRMED/REJECTED → статус + Issue; risk levels объявлены (`tools.py:14`), фактически все READ
- БД: ai_feedback 0 — HITL-контур не exercised
- Права: ai.approve_action
- Автоматизация: исполнение подтверждённого действия реализовано только для CREATE_TASK (MASTER B.6)
- Тесты: —
- Недостаток: lifecycle-звенья VALIDATED/RESOLVED не автоматизированы; UI кнопку /assistant/action не вызывает — HITL не замкнут в интерфейсе
- Зависимости: REQ-032, REQ-224
- Критерии готовности: каждое AI-действие с эффектом проходит подтверждение в UI

### REQ-163 / REQ-221 — Prompt Registry + versioning + feedback
- Требование: (163) промпты в реестре с версиями/ACTIVE, eval перед выпуском, 4 уровня evidence; (221) feedback ACCEPT/REJECT/EDIT/CORRECT сохраняется, не меняет production rules; Prompt Registry с полями.
- Источник: Ч.7 §7.43-7.49; Ч.11 §11.22-11.25
- Статус: PARTIAL (оба)
- Frontend: —
- API: GET `/ai/runs` (prompt_name/version), admin AiTab
- Backend: таблицы AiPrompt/AiPromptVersion (seed 4 записи); ai_runs.prompt_name/prompt_version пишутся (`gateway.py:231`); **runtime читает промпты из кода, а не из реестра** (MASTER D.4)
- БД: ai_prompts 4, ai_prompt_versions 4; ai_feedback 0
- Права: admin
- Автоматизация: —
- Тесты: evaluation-эндпоинт (golden cases)
- Оценка по REQ: реестр существует как данные, не как механизм; evidence levels — только DIRECT (см. REQ-121)
- Недостаток: смена промпта = изменение кода
- Зависимости: REQ-227, REQ-100
- Критерии готовности: версия промпта переключается без релиза и видна в каждом run

### REQ-093 — RAG / pgvector / гибридный ретривал
- Требование: RAG для документации/правил/истории; не заменяет реляционную БД; pgvector; гибридный поиск; graph — перспектива.
- Источник: Ч.3 §30-33, каталог: 936-964
- Статус: PARTIAL
- Frontend: — (KB-раздела нет)
- API: —
- Backend: document_chunks (228 строк, embedding_json — pgvector-fallback), MockProvider.embed — хеш-мешок 64 (gateway.py:88-97), cosine-поиск; LIKE/FTS — search_service; RAG в промпты агентов не встроен (MASTER D.4)
- БД: document_chunks 228, knowledge_entries 4
- Права: —
- Автоматизация: индексация в pipeline (INDEXING)
- Тесты: —
- Недостаток: качество эмбеддингов фиктивно (mock); отдельного RAG-ретривера в runners нет
- Зависимости: REQ-121, REQ-165
- Критерии готовности: агент получает релевантные фрагменты при ответе

### REQ-165 / REQ-219 — AI Memory, границы, Context Builder
- Требование: (165) 7 уровней памяти; Rules vs AI; context budget; инъекционная защита; tenant-фильтр контекста; (219) 6 слоёв контекста, «AI не получает всю базу».
- Источник: Ч.7 §7.56-7.66; Ч.11 §11.10-11.16
- Статус: PARTIAL (оба)
- Frontend: —
- API: `/assistant/chat` (context.project_id из UI)
- Backend: контекст по сущностям собирается tools с org-фильтром; assistant ограничивает выборки (top-5, лимиты — `assistant.py:25-60`); память — только entity_type/entity_id у runs/findings (MASTER B.6 «AI Memory — PARTIAL»); системная инъекционная оговорка в докстрингах
- БД: knowledge_entries 4
- Права: —
- Автоматизация: —
- Тесты: task 26-e (изоляция tools)
- Оценка по REQ: tenant-фильтр контекста — IMPLEMENTED (org в каждом tool); слоёв памяти/context budget нет
- Недостаток: Project/Company/Supplier Memory отсутствуют
- Зависимости: REQ-093, REQ-226
- Критерии готовности: промпт не содержит данных чужих тенантов/сущностей

### REQ-166 / REQ-226 / REQ-097 — AI-аудит, стоимость, бюджеты, приоритеты
- Требование: (166) 9-полевой AI-аудит, cost per organization/project/agent/model/task, failure handling (retry→fallback→failed→notify), 7-ступенчатая валидация, self-check; (226) memory governance, daily/monthly budget, per-user/agent лимиты, WARNING/BLOCK, приоритеты очередей; (097) 8 атрибутов вызова + ограниченный retry.
- Источник: Ч.7 §7.67-7.72; Ч.11 §11.39-11.45; Ч.3 §40-41
- Статус: PARTIAL (все три)
- Frontend: AiTab — runs/total_cost/cost_by_agent (`admin.tsx:1577-1650`)
- API: GET `/ai/runs`, POST `/ai/analyze` (проверка лимита `dashboard.py:262`)
- Backend: AiRun: provider/model/policy/tokens/latency/cost/input_hash/prompt/agent (`gateway.py:228-235`); fallback→mock (219-226); fail_task; планировщик fail_stale_ai_tasks 15 мин (`scheduler.py`); **бюджет**: план-лимит ai_runs_month=30 для FREE — enforced (`billing.py:57,171-207`), денежный `ai_monthly_budget_limit` — НЕ enforced (аномалия №3 backend-аудита)
- БД: ai_runs 3; usage_counters 0 (счёт on-the-fly)
- Права: ai.run
- Автоматизация: приоритеты job-очередей 10/30/50/90 (`core/jobs.py`)
- Тесты: —
- Оценка по REQ: 166 — аудит/telemetry да, 7-ступенчатая валидация и self-check нет; 226 — приоритеты/лимит счётчика да, денежный бюджет и memory governance нет; 097 — атрибуты да, retry-policy для провайдера — только fallback, повторов нет
- Недостаток: превышение денежного лимита не остановит LLM-расходы
- Зависимости: REQ-222, REQ-228
- Критерии готовности: BLOCK при превышении бюджета

### REQ-098 / REQ-225 — Security AI: контент как данные, Action Gateway
- Требование: (098) документы = данные не инструкции; AI не меняет права/организации/финансы/SQL/URL; (225) UNTRUSTED CONTENT boundary; Action Gateway: POLICY→PERMISSION→WORKFLOW→HUMAN→EXECUTION→AUDIT.
- Источник: Ч.3 §42-45; Ч.11 §11.35-11.38
- Статус: PARTIAL (оба)
- Frontend: —
- API: `/assistant/action` — единственный шлюз действий
- Backend: инструменты все READ; write-эффекты ограничены Task(source=AI) и findings; Issue — после CONFIRMED человеком; документы попадают в модель как извлечённый текст (данные); формального sanitizer/boundary-слоя нет
- БД: —
- Права: ai.approve_action
- Автоматизация: —
- Тесты: e2e_p1_7
- Оценка по REQ: запреты соблюдены архитектурно (нет write-инструментов) — сильнее ТЗ; Action Gateway как явный конвейер — реализован точечно (requires_confirmation + approve), не универсально
- Недостаток: dedicated prompt-injection фильтр/маркировка untrusted-блоков отсутствует
- Зависимости: REQ-164, REQ-224
- Критерии готовности: инъекция в документе не приводит к действию

### REQ-227 / REQ-167 / REQ-100 — Evaluation, golden dataset, learning loop, тесты
- Требование: (227) AI Trace, метрики (extraction accuracy/precision/recal/calibration), golden dataset, regression gate, Assistant-структура ANSWER/WHY/EVIDENCE/IMPACT/ACTION, no hallucinations (UNKNOWN), evidence requirement, AI Decision Record; (167) learning loop 8 шагов без автообучения; (100) 6 видов тестов, 100×4 эталонов, release gate.
- Источник: Ч.11 §11.46-11.56; Ч.7 §7.73-7.75; Ч.3 §47-50
- Статус: PARTIAL (все три)
- Frontend: Assistant ответ как ANSWER/WHY/EVIDENCE/IMPACT/ACTION (`assistant.py:1-10`, `assistant.tsx`)
- API: GET/POST `/ai/evaluation/cases`, POST `/ai/evaluation/run` (`evaluation.py`)
- Backend: GoldenCase-модель + прогон run_agent против expected (JSONPath-стиль); feedback сохраняется; «если данных нет — UNKNOWN» частично (assistant честные пустые ответы)
- БД: **golden_cases 2** (ТЗ — 400), ai_feedback 0
- Права: admin
- Автоматизация: evaluation по кнопке; regression gate отсутствует
- Тесты: смоук/регрессии функциональные (не AI-качество)
- Оценка по REQ: каркас evaluation есть; golden dataset/калибровка/гейт — нет
- Недостаток: качество AI не измеряется системой
- Зависимости: REQ-163, REQ-228
- Критерии готовности: регрессия качества блокирует релиз

### REQ-168 / REQ-228 — Уровни автономности, DoD агента, Governance Dashboard, degradation
- Требование: (168) LEVEL 0-4 (по умолчанию 1-2), списки разрешённого/запрещённого, DoD 17 пунктов, вопросник 10 вопросов; (228) governance dashboard (runs/success/failure/cost/latency/top agents/errors/human rejections), деградация FULL→LIMITED→RULES_ONLY→MANUAL, DoD §11.62 (17), «AI можно отключить без остановки системы».
- Источник: Ч.7 §7.76-7.83; Ч.11 §11.57-11.63
- Статус: PARTIAL (оба)
- Frontend: AI Governance таб (`admin.tsx:148-161`), honest-плашки mock (`landing/pilot.tsx:31`)
- API: GET `/ai/runs|agents|provider`
- Backend: autonomy_level 0-4 в модели; degradation_mode поле AiTask (всегда FULL_AI); отключение AI не останавливает систему (правила/машины/секретарь не зависят — REQ-094)
- БД: —
- Права: admin
- Автоматизация: —
- Тесты: smoke при mock-провайдере (де-факто MANUAL/RULES-режим)
- Оценка по REQ: 168 — уровни объявлены, связь с поведением не внедрена; DoD-чеклисты не кодифицированы; 228 — dashboard показывает runs/cost/agents; нет failure rate/top errors/human rejections/latency; degradation-режимы не переключаются автоматически
- Недостаток: «AI может быть отключён» — истинно, но governance-полнота ниже DoD
- Зависимости: REQ-032, REQ-166
- Критерии готовности: дашборд покрывает 10 метрик §11.57

### REQ-195 — RFQ Workflow + квалификация + уточнения
- Требование: RFQ NEW→…→WON/LOST; авто-конвейер после загрузки; qualification rules; clarification workflow (draft→edit→approve→send).
- Источник: Ч.10 §10.20-10.23, каталог part2:127-135
- Статус: PARTIAL
- Frontend: RfqDetail/ClarificationForm/AnswerDialog (`commercial.tsx`)
- API: `/rfqs/{id}/transition`, `/analyze`, `/requirements/extract`, clarifications CRUD+action (`rfqs.py`)
- Backend: машина RFQ (9 статусов ТЗ — `models/__init__.py:14`); RFQ_ANALYZER (пробелы/вопросы) — exercised (6 задач); уточнения: append-only ответы, дедуп 409, CANCEL, SEND без SMTP (REQ-A041, PILOT LIMITATIONS)
- БД: rfqs 133
- Права: rfq.*
- Автоматизация: авто-перехода «данных достаточно → QUOTATION» нет (мастер C.2); квалификационные правила (deadline/count/blacklist→BLOCK) не реализованы как правила
- Тесты: rfq_traceability 60/60 (цикл уточнений)
- Недостаток: конвейер «upload→classify→extract→…→clarification» не запускается одной цепочкой
- Зависимости: REQ-020, REQ-191
- Критерии готовности: обработка RFQ до QUOTATION без ручных статусов

### REQ-196 — Quote Workflow + блокировки + пороги
- Требование: DRAFT→CALCULATED→MARGIN_CHECK→…→WON/LOST; блокировки видны; пороги согласования — настройки организации.
- Источник: Ч.10 §10.24-10.26, каталог part2:137-145
- Статус: IMPLEMENTED
- Frontend: маржа-панель, readiness-панель, override-диалоги (`commercial.tsx`)
- API: `/quotes/{id}/transition`, `/quote-versions/{id}/calculate|margin-check`, submit-approval, send-checklist/send/readiness-override (`quotes.py`)
- Backend: машина QUOTE (9 статусов ТЗ); margin_guard единая точка (P0-2); approval по порогам org (margin≥порог); pre-send checklist (quote_send_checks); apply_quote_status_change — обе точки смены через одну функцию
- БД: approval_requests quote 403 PENDING/86 APPROVED; margin-override записи
- Права: quote.approve, margin.override
- Автоматизация: расчёт/гвард автоматичны; approve — человек
- Тесты: smoke 2/9/10, p1_5_quote_approval_version 140 (approve привязан к версии)
- Доказательства: живые согласования
- Недостаток: отправка без внешней доставки email (фиксация факта)
- Зависимости: REQ-191, REQ-205
- Критерии готовности: обход гварда невозможен (4 пути закрыты)

### REQ-197 / REQ-199 — Contract Workflow + Procurement Workflow
- Требование: (197) DRAFT→…→COMPLETED; Contract Intelligence (clauses/risk); проект создаётся из WON; (199) DEMAND→…→PO; Demand Engine формула; правила закупок; сравнение поставщиков без «одного AI-score».
- Источник: Ч.10 §10.27-10.35, каталог part2:147-175
- Статус: REQ-197 PARTIAL · REQ-199 IMPLEMENTED
- Frontend: договоры из КП, PR/PO UI, сравнение поставщиков, DemandDetailDrawer (`operations.tsx`)
- API: `/contracts/from-quote`, `/contracts/{id}/transition`; `/procurement-requests*`, `/purchase-orders*`, `/projects/{id}/demand(/recalculate)`, `/compare-suppliers` (`procurement.py`)
- Backend: машина CONTRACT (7 статусов ТЗ); contract_clauses (4 записи — Contract Intelligence есть, AI CONTRACT_AUDITOR не встроен в процесс — MASTER C.4 ⛔); Demand Engine: REQUIRED−STOCK−RESERVED−ORDERED→GAP (`domain/demand.py:209+`), place-order — единственный путь PO (P0-8 контракт); supplier_quotes.ai_comment — рекомендация, не решение
- БД: contracts; PR 1090, PO 1105, supplier_quotes 2
- Права: procurement.approve (APPROVAL→SENT)
- Автоматизация: COMMITTED Cost автоматичен; recalc — по кнопке (событийность — дефект №10)
- Тесты: po_transitions 49/49, p15_contract_freeze, smoke P0-8
- Оценка по REQ: 197 — clauses-таблица есть, четырёхсторонняя сверка договор↔КП не выполняется; 199 — formula/rules/comparison да
- Недостаток: см. выше
- Зависимости: REQ-200, REQ-A042
- Критерии готовности: PO не создаётся мимо place-order

### REQ-200 — PO/Delivery Workflow + инспекция + расхождения
- Требование: PO DRAFT→…→CLOSED; DELIVERY EXPECTED→…→ACCEPTED/PARTIALLY_ACCEPTED/REJECTED; инспекция (quantity/equipment/serial/condition/docs/substitution); WRONG_ITEM → Issue + AI check + BLOCKED/ACCEPTED_WITH_APPROVAL.
- Источник: Ч.10 §10.36-10.39, каталог part2:177-185
- Статус: IMPLEMENTED
- Frontend: приёмка простая/позиционная, InspectionDialog, аудит Ordered vs Delivered (`operations.tsx` SupplyView)
- API: `/deliveries/{id}/receive|transition|audit`, `/shortages/{id}/resolve` (`supply.py`)
- Backend: машины PO/DELIVERY (статусы ТЗ); receive: ge=0, атомарный инкремент, авто-статус PO через assert_transition + аудит (P0-3); delivery_audit_service: 8 подстатусов, Shortage upsert, SUBSTITUTION-детект; REQ-A047 (полная приёмка всех позиций для ACCEPTED; reason в immutable аудите)
- БД: deliveries 1052 (ACCEPTED 370, PARTIALLY_ACCEPTED 355, REJECTED 0), delivery_audits, shortages 623
- Права: supply.update
- Автоматизация: аудит поставки автоматически при приёмке; Issue/Shortage авто
- Тесты: dac 71/71, po_transitions 49/49, shortage 47/47
- Недостаток: IN_TRANSIT не обязателен (противоречие №1 аддендума — вопрос владельцу)
- Зависимости: REQ-192, REQ-A047/A048
- Критерии готовности: расхождение не может быть принято без решения

### REQ-201 — Execution Workflow: готовность, монтаж, подмены
- Требование: PLANNED→READY→…→ACCEPTED; Execution Readiness (5 проверок); Installed Equipment с серийниками; Installation Mismatch → authorized/unauthorized.
- Источник: Ч.10 §10.40-10.43, каталог part2:187-195
- Статус: IMPLEMENTED
- Frontend: верификация монтажа, as-built check с предзаполнением (`operations.tsx` ExecutionView)
- API: `/work-packages/{id}/transition`, `/installed-equipment/{id}/verify`, `/as-built/{id}/check|transition` (`execution.py`)
- Backend: машина WORK_PACKAGE + readiness JSON; материальные ворота `execution_gate_service.py` (P1-6: BLOCKED при принятом 0); installed_equipment связывает SPEC→DELIVERY→INSTALL; verify → approve/CONFLICT → Issue UNAUTHORIZED_SUBSTITUTION
- БД: installed_equipment 40; задачи only-read в UI (дефект №8 frontend)
- Права: execution.update
- Автоматизация: ворота пересчитываются; VERIFICATION conflicts детектируются
- Тесты: e2e_p1_6_material_gates 149
- Недостаток: WP→COMPLETED без связанного монтажа возможен (MASTER D.8 №6 — P1)
- Зависимости: REQ-200, REQ-012
- Критерии готовности: монтаж без приёмки невозможен (без override)

### REQ-205 — Approval Engine
- Требование: Entity→Policy→Approvers→Request→Decision; последовательные/параллельные; отклонение → статус + аудит с причиной.
- Источник: Ч.10 §10.52-10.56, каталог part2:227-235
- Статус: IMPLEMENTED
- Frontend: согласования в Коммерческом (`commercial.tsx:3383-3388`), колокольчик
- API: GET `/approval-requests`, POST `/{id}/approve|reject` (`approvals.py`)
- Backend: approval_requests/эскалации; mode SEQUENTIAL/PARALLEL; SLA 48ч → эскалация роли из org.settings (`scheduler.py` approval_sla_check); reject → статус сущности + аудит причины
- БД: approval_requests 497 (quote 403 PENDING / 86 APPROVED / 7 CANCELLED; procurement 1)
- Права: quote.approve/procurement.approve и т.п.
- Автоматизация: создание — Margin Guard/правилами; эскалация — планировщиком
- Тесты: smoke (согласования), p1_5
- Недостаток: APPROVAL_* события исторически не эмитились проактивно — сейчас rule_engine эмитит APPROVAL_REQUESTED (`rule_engine.py:476`); подписчики ждут оба (`subscribers.py:250`)
- Зависимости: REQ-196, REQ-211
- Критерии готовности: согласование без права невозможно; эскалация работает

### REQ-206 — События (22+) и цепочки обработки
- Требование: 22+ событий; DELIVERY_RECEIVED → Audit→Compare→Truth→Issues→Risk→Notify.
- Источник: Ч.10 §10.57-10.58, каталог part2:237-245
- Статус: IMPLEMENTED
- Frontend: SSE-лента (`mc-live.ts`), attention reload
- API: `/realtime/ticket|stream`
- Backend: EVENT_TYPES 33 (`models/__init__.py:34-40` — надмножество ТЗ); emit атомарен с транзакцией + outbox (`core/events.py:63-88`); подписчики 7 групп (`events/subscribers.py:99-305`); rule_runner на 15+ событий (`rule_runner.py:48-66`)
- БД: events 19 604, outbox 19 621 (100% PROCESSED, 0 failed/dead)
- Права: —
- Автоматизация: см. выше — цепочка поставки: DELIVERY_AUDITED 1161 → SHORTAGE_DETECTED 908 → ISSUE_CREATED 1392 живые
- Тесты: p1_1_outbox (multi-org, retry, poisoned-context)
- Недостаток: часть цепочки ТЗ (CalculateRisk → Notify Responsible) — риск создаётся правилами, прямой риск-подписчик отсутствует
- Зависимости: REQ-095, REQ-210
- Критерии готовности: событие не теряется; повтор безопасен

### REQ-207 — ⛔ AI Cannot Bypass Workflow (6 запретов)
- Требование: AI не имеет права approve contract/low-margin quote/approve substitution/close critical issue/change baseline/delete audit вне разрешённого workflow.
- Источник: Ч.10 §10.59-10.60, каталог part2:247-255
- Статус: IMPLEMENTED (соблюдение)
- Frontend: —
- API: —
- Backend: AI-инструменты все READ (REQ-091/224); approve-операции требуют пользовательских прав и идут через approval-эндпоинты; place-order контракт (P0-8); baseline через CR; delete audit отсутствует (audit immutable); submit-approval прямо заявляет запрет (`quotes.py:377` — MASTER B.6)
- БД: контрпримеров нет; automated_actions=0
- Права: —
- Автоматизация: —
- Тесты: e2e_p1_7, p15_contract_freeze, p0_integrity 226 (обходы PATCH закрыты)
- Доказательства: код-ревизия MASTER B.6; A1-обход закрыт 15.10 (`crud.py:148-168`)
- Недостаток: нет специализированного негативного тест-набора «AI × 6 запретов» (соблюдение доказано конструкцией, не тестами)
- Зависимости: REQ-021, REQ-091, REQ-208
- Критерии готовности: негативные тесты по всем 6 позициям

### REQ-208 — AI Action Levels 0-4 + Critical Action Matrix
- Требование: 5 уровней (Observe/Suggest/Draft/Execute with Approval/Automatic для безопасных); матрица критических действий (12 строк: Analyze ✓ … Delete project AI ✗).
- Источник: Ч.10 §10.61-10.62, каталог part2:257-265
- Статус: PARTIAL
- Frontend: —
- API: —
- Backend: ai_agents.autonomy_level 0..4 (модель/seed); automated_actions flag; разрешённые «автоматические» операции ТЗ (создать notification/draft task/finding) соответствуют текущим write-эффектам AI (Task source=AI, findings)
- БД: flag automated_actions=0
- Права: ai.approve_action
- Автоматизация: —
- Тесты: —
- Недостаток: матрица как конфигурация/проверка не кодифицирована — соответствие матрице держится на отсутствии write-инструментов
- Зависимости: REQ-032, REQ-207
- Критерии готовности: матрица машина-читаема и тестируется

### REQ-209 — State Machine Integrity, идемпотентность, retry, DLQ
- Требование: transition с условием/актором/правами/side_effects/audit; повтор события не дублирует; retry backoff; DLQ с inspect/retry/discard + аудит.
- Источник: Ч.10 §10.63-10.66, каталог part2:267-275
- Статус: IMPLEMENTED
- Frontend: —
- API: —
- Backend: assert_transition/can_transition (права проверяются вызывающим, аудит TRANSITION пишут сервисы); HTTP IdempotencyMiddleware + idempotency_keys UNIQUE org+key+endpoint (`core/idempotency.py`); jobs: idempotency_key, retry backoff, зомби-ревайв; outbox: at-least-once, retry 60/300с, 3 попытки → FAILED/dead-letter (MASTER B.7 VERIFIED)
- БД: idempotency_keys 3; outbox 0 failed
- Права: —
- Автоматизация: планировщик
- Тесты: p1_1_outbox, p0_integrity (приёмка PO идемпотентна, перепоставка RECEIVED→RECEIVED)
- Недостаток: админ-интерфейса DLQ (inspect/retry/discard) нет — только данные
- Зависимости: REQ-088, REQ-206
- Критерии готовности: дубль-событие не создаёт второй поставки/шортеджа/проводки

### REQ-210 / REQ-211 — Планировщик: расписания, health, эскалации, SLA, календарь
- Требование: (210) hourly-проверки overdue/expired/deadline; Daily Control Run; health 8 измерений детерминированно, «AI объясняет причины»; финансовые risk-правила; (211) эскалация T+0/T+1/T+3/T+5; business calendar; SLA для 4 процессов.
- Источник: Ч.10 §10.67-10.78
- Статус: REQ-210 IMPLEMENTED · REQ-211 PARTIAL
- Frontend: HealthTab 8 индикаторов с причинами
- API: `/projects/{id}/health`, `/rules/executions`
- Backend: планировщик: deadline_reminders (окно 3 дня, дедуп 24ч), approval_sla_check (48ч), overdue_task_escalation, revive_zombie, fail_stale_ai, rule_scheduled, daily_maintenance (`scheduler.py`); health — 8 измерений детерминированно (truth_service; HEALTH_STATUSES); BusinessCalendarDay (пн-пт + overrides) в rule_engine
- БД: rule_executions scheduled-правил ~30k; system_status heartbeat
- Права: —
- Автоматизация: полностью
- Тесты: smoke (health), scheduler-прогонами
- Оценка по REQ: 210 — да; 211 — SLA реализован только для approvals (ТЗ — RFQ clarification, supplier response, issue resolution тоже); эскалация задач — двухступенчатая, не T+5 лестница
- Недостаток: SLA Engine не универсален
- Зависимости: REQ-205, REQ-196
- Критерии готовности: ежедневный health-прогон создаёт issues/risks автоматически

### REQ-212 / REQ-213 — Explainability, тестирование правил, конфликты, Rule Safety
- Требование: (212) Given/When/Then тесты правил; Rule Simulator (без исполнения); DRY_RUN; объяснение каждого автоматического действия; Calculation Trace; Rule Execution Log; (213) приоритет BLOCK>REQUIRE_APPROVAL>WARNING>INFO; запреты правил (SQL/shell/URL/permissions/delete); версионирование workflow; неизменяемое ядро защиты.
- Источник: Ч.10 §10.79-10.90, каталог part2:297-315
- Статус: PARTIAL (оба)
- Frontend: RulesTab read-only; симулятор UI не подключён
- API: `/rules/simulate`, `/rules/{id}/test`, `/rules/executions`
- Backend: DRY_RUN-статус правила (1 в БД); rule_executions — журнал с input/condition/action (объяснимость); calculation trace — margin_waterfall + канон kind-ы; Rule Safety: условия декларативны, произвольного кода нет (`domain/rules.py`); core protection не отключается настройкой (allowed-контракты)
- БД: rule_executions 170 615
- Права: admin
- Автоматизация: —
- Тесты: smoke (margin guard объяснение)
- Оценка по REQ: 212 — симулятор API есть, UI нет; Given/When/Then-наборов нет; 213 — конфликт-приоритет BLOCK>… реализован в margin guard; версий workflow нет
- Недостаток: см. выше
- Зависимости: REQ-187, REQ-029
- Критерии готовности: новое правило проверяется симулятором и dry-run до ACTIVE

### REQ-214 — Сквозные примеры (RFQ 17 шагов, полный проект)
- Требование: полные примеры как приёмочная траектория: «каждый шаг записан».
- Источник: Ч.10 §10.91-10.95, каталог part2:317-325
- Статус: PARTIAL
- Frontend: —
- API: —
- Backend: p15_pilot_trace (469 строк, полный user-flow «Техническая поставка» 15+ шагов), smoke 12 сценариев P0 (сквозная цепочка SMOKE-{ts})
- БД: SMOKE-артефакты в живой БД
- Права: —
- Автоматизация: —
- Тесты: p15, smoke
- Недостаток: 17-шаговый RFQ-сценарий (147 requirements, clarifications, margin approval) как один прогон не автоматизирован
- Зависимости: REQ-195…200
- Критерии готовности: e2e-прогон по §10.91 шаг за шагом
### REQ-216 — AI Task: статусы и 19 типов
- Требование: AI Task с 16 полями; статусы QUEUED/RUNNING/WAITING/COMPLETED/FAILED/CANCELLED/RETRYING; 19 task-типов.
- Источник: Ч.11 §11.3-11.4, каталог part2:339-347
- Статус: PARTIAL
- Frontend: —
- API: GET `/ai/runs` (по task), `/jobs/{id}` поллинг
- Backend: AiTask: org/agent/task_type/entity/priority/status/requested_by/input_context/degradation_mode (`agents.py:102-126`); статусы QUEUED/RUNNING/VALIDATING/WAITING_APPROVAL/COMPLETED/FAILED/CANCELLED (модель ai.py — 7 из 7 ТЗ-смыслов)
- БД: ai_tasks 19; фактические типы: RFQ_ANALYSIS, REQUIREMENT_EXTRACTION, CONTRACT_ANALYSIS/AUDITOR, AS_BUILT_ANALYSIS, RISK_ANALYSIS, DELIVERY_AUDIT (6-7 из 19)
- Права: ai.run
- Автоматизация: очередь ai
- Тесты: —
- Недостаток: WAITING/RETRYING не используются; 12 типов ТЗ без исполнителей (LOSS/WIN/PROJECT_SUMMARY и др.)
- Зависимости: REQ-031
- Критерии готовности: все 19 типов имеют маршруты

### REQ-217 (доп.) — см. REQ-030/157 запись выше.

### REQ-A011 / REQ-A012 / REQ-A013 / REQ-A014 — Границы автоматизации и AI (продукт-контракт)
- Требование: (A011) три уровня: детерминированная автоматизация / решение за человеком (12 перечисленных) / вручную; «бизнес-решение (деньги, сроки, качество) — всегда за человеком»; (A012) AI делает 4 функции: извлечение/интерпретация/рекомендация/evidence; (A013) ⛔ AI не принимает решений, не обходит ворота, не отправляет наружу, не заменяет правила, не работает со сканами; (A014) развитие AI только по измеримой ценности (Rules→AI→Human→Audit).
- Источник: PC:120-158 (аддендум:136-175)
- Статус: A011 IMPLEMENTED · A012 IMPLEMENTED · A013 IMPLEMENTED · A014 NOT VERIFIED
- Frontend: honest-плашки mock (`landing/pilot.tsx:31`), confirm-диалоги действий
- API: все AI-эндпоинты требуют ai.run; действия — ai.approve_action
- Backend: перечисленные 12 «решений за человеком» требуют отдельных прав (margin.override, procurement.approve=place-order, change approve, alternatives approve, приёмка, верификация, closure.override, ai.approve_action) — сверено с permissions.py; ворота идентичны для AI-путей (write-инструментов нет); отправка наружу — mailer DRAFT_ONLY без подключения
- БД: feature_flags.automated_actions=0
- Права: см. выше
- Автоматизация: см. REQ-A011 список
- Тесты: A4 сценария (PS:142) «AI не совершил ни одного действия без подтверждения» — по тексту источника
- Оценка по REQ: A014 — процессное правило (Feature Gate/метрики); статически не проверяемо → NOT VERIFIED
- Недостаток: A013 п.5 (сканы) — код подтверждает (OCR нет), но без негативного теста
- Зависимости: REQ-032, REQ-207, REQ-A016
- Критерии готовности: ни одного действия AI без человека — по аудиту/логам

---

## 5. Матрица D — UI / уведомления / отчётность

### REQ-039 / REQ-146 — Главная панель «Требует внимания» + Dashboard + объяснимый Health
- Требование: (039) 5 проблемно-ориентированных блоков; (146) дашборд «что требует внимания», верхняя строка счётчиков, Attention Center кликабельный, Health 8 индикаторов с объяснением и источником.
- Источник: TZ §26; Ч.6 §6.6-6.8; каталог: 412-420, 1492-1500
- Статус: IMPLEMENTED (оба)
- Frontend: `dashboard.tsx` (счётчики, attention-карточки, финснимок), `attention.tsx` (398 строк, read-only), HealthTab с причинами
- API: `/dashboard`, `/analytics/dashboard`, `/attention/center` (meta counts/coverage/excluded)
- Backend: attention_service (1063 строк) — 8 категорий из 8 источников, дедуп, caps, next_action (endpoint+permission); health 8 измерений
- БД: живая агрегация; счётчики согласованы (attention 31/31 — MASTER B.7)
- Права: project.read; категории фильтруются правами, скрытые показываются честно (`attention.tsx:216-225`)
- Автоматизация: SSE-обновление по доменным событиям (`attention.tsx:133-136`)
- Тесты: regression_attention_center (28/28 по RR; 15 обязательных сценариев ТЗ §8)
- Доказательства: `MASTER_SYSTEM_AUDIT_2026-10-15.md` B.7 (VERIFIED), RR:235-251
- Недостаток: действия из центра — только навигация (по дизайну честно)
- Зависимости: REQ-144, REQ-A038/A039
- Критерии готовности: каждое число дашборда воспроизводимо из источников

### REQ-A038 / REQ-A039 — Attention Center: агрегация и целостность представления
- Требование: (A038) 8 категорий из существующих источников, priority_reason, GET без записей/аудита/снимков; (A039) дедуп «одна проблема = одна карточка», сортировка, фильтры, caps+truncated, честные плашки, живое обновление.
- Источник: RR:235-251 (аддендум:418-436)
- Статус: IMPLEMENTED (оба)
- Frontend: фильтры category/severity/project, «Открыть объект», coverage-плашки (`attention.tsx:110-140,216-236`)
- API: GET `/attention/center` + envelope meta (`attention.py:29-30`)
- Backend: attention_service — только существующие правила; money-расчёты не дублируются; конфликт CONTRACT vs APPROVED_SPECIFICATION не расширен
- БД: GET — чистое чтение (проверено тестами)
- Права: category_permissions
- Автоматизация: SSE
- Тесты: regression_attention_center 28/28 (вкл. tenant isolation, дедуп, GET-чистоту) — RR:247
- Доказательства: браузерная проверка desktop/mobile без ошибок консоли (RR:248)
- Недостаток: ручные shortage-решения снимают блокер, но PARTIALLY_CLOSED-разночтение — противоречие №5
- Зависимости: REQ-039, REQ-A051
- Критерии готовности: GET не создаёт ни одной записи

### REQ-038 — Единая проектная карточка
- Требование: верхняя часть (клиент/договор/ответственный/срок/статус/финансы/риск) + 8 показателей + 11 разделов.
- Источник: TZ §25, каталог: 402-410
- Статус: PARTIAL
- Frontend: ProjectCard (14 табов, финансы/risks/issues/timeline/documents/обсуждение) (`projects.tsx:849-865`)
- API: `/projects/{id}/dashboard|margin|truth|health|timeline`
- Backend: канон/Truth дают показатели
- БД: —
- Права: project.read
- Автоматизация: —
- Тесты: p15
- Недостаток: 14/17+ разделов ТЗ (нет Handover/AI-Analysis/As-Built как отдельных вкладок); deep-link 12/14
- Зависимости: REQ-149
- Критерии готовности: все разделы ТЗ доступны из карточки

### REQ-040 — AI Assistant: запросы к данным + цепочка причин
- Требование: «покажи проекты с маржой ниже 15%» → выполнение запроса; «почему снизилась маржа» → разложение со ссылками на документы.
- Источник: TZ §27, каталог: 422-430
- Статус: PARTIAL
- Frontend: чат с suggestions, citations, actions-with-confirmation (`assistant.tsx:57-108`)
- API: POST `/assistant/chat` (`dashboard.py:77-93`), `/assistant/action` (не вызывается из UI)
- Backend: `assistant.py` — детерминированные ветки (внимание/проект/почему) + LLM freeform с grounding и citations; разложение маржи через канон/waterfall; **свободные фильтрующие запросы («маржа < 15%») не выполняются** — нет query-движка
- БД: ai_runs 2 assistant.chat (zai-glm) — реальный LLM-прогон был
- Права: ai.run
- Автоматизация: —
- Тесты: —
- Недостаток: произвольные аналитические запросы не поддержаны; действия из ответа не исполняются из UI
- Зависимости: REQ-153, REQ-166
- Критерии готовности: примеры §27 воспроизводятся

### REQ-041 — ⛔ «НЕ ГЕНЕРИРОВАТЬ — ДОКАЗЫВАТЬ»
- Требование: утверждение о расхождении всегда подкреплено показом данных.
- Источник: TZ §28, каталог: 432-440
- Статус: IMPLEMENTED (соблюдение)
- Frontend: FindingsSection: evidence + feedback; Truth: конфликтные стороны; Assistant: citations
- API: `/ai-findings/{id}/evidence`
- Backend: findings с evidence_level; Issue — после CONFIRMED; Knowledge — CANDIDATE; truth не схлопывает конфликты
- БД: evidence 231
- Права: —
- Автоматизация: —
- Тесты: smoke; demo
- Доказательства: MASTER B.7 — VERIFIED
- Недостаток: feedback не влияет на прогоны (см. REQ-227)
- Зависимости: REQ-028, REQ-021
- Критерии готовности: ни одного утверждения без drill-down

### REQ-144 — UX-цепочка СИГНАЛ→ПРОБЛЕМА→ПРИЧИНА→ДОКАЗАТЕЛЬСТВО→ПОСЛЕДСТВИЕ→ДЕЙСТВИЕ
- Требование: за секунды показать проблему/причину/основание/влияние/действие; layout header+sidebar, mobile drawer.
- Источник: Ч.6 §6.1-6.2, каталог: 1472-1480
- Статус: IMPLEMENTED
- Frontend: AttentionCard — причина/источник/влияние/next_action (`attention.tsx`); app-shell (sidebar, mobile Sheet `app-shell.tsx:239-258`); Issue detail — 6 звеньев
- API: attention/center
- Backend: next_action = endpoint+permission
- БД: —
- Права: —
- Автоматизация: —
- Тесты: attention 28/28
- Недостаток: — (minor: mobile-табличные превращения частичны)
- Зависимости: REQ-039
- Критерии готовности: путь от сигнала до действия без выхода из системы

### REQ-145 — Global Header: поиск, «+ Создать», command palette
- Требование: поиск по 10 типам; «+ Создать»; уведомления; Ctrl/Cmd+K палитра действий.
- Источник: Ч.6 §6.3-6.5, каталог: 1482-1490
- Статус: PARTIAL
- Frontend: Ctrl+K поиск (`app-shell.tsx:124-147`), «+ Создать» — 5 диалогов с валидацией (`create-menu.tsx:913`), колокольчик
- API: GET `/search` (search_service — сущности), CRUD-POST
- Backend: поиск LIKE-based (FTS нет)
- БД: —
- Права: поиск фильтруется правами
- Автоматизация: —
- Тесты: —
- Недостаток: command palette с действиями (создать/запустить аудит) — нет; semantic search нет; поиск ведёт к разделу, не к объекту (MASTER D.8 №20)
- Зависимости: REQ-154
- Критерии готовности: палитра с действиями доступна глобально

### REQ-147 — RFQ Workspace + Requirement Matrix + Clarification Center
- Требование: RFQ — рабочее пространство (5 вкладок); матрица требований с источником; центр уточнений с draft-письмом.
- Источник: Ч.6 §6.11-6.13, каталог: 1502-1510
- Статус: IMPLEMENTED
- Frontend: RfqDetail + RequirementCard (source/confidence) + ClarificationForm/AnswerDialog (`commercial.tsx`)
- API: requirements/clarifications/analyze (см. REQ-195)
- Backend: clarification-цикл REQ-A041; «сформировать письмо» — draft, отправка — фиксация факта (PILOT LIMITATIONS)
- БД: rfqs 133
- Права: rfq.read/update
- Автоматизация: AI-статусы Extracted/Validated/Conflict
- Тесты: rfq_traceability 60/60
- Недостаток: email-отправка — заглушка по контракту
- Зависимости: REQ-117, REQ-195
- Критерии готовности: матрица открывает деталь с источником

### REQ-148 — Matching UI + Quote Builder
- Требование: варианты с % и классификацией + «Почему предложено?» + [Открыть источник]; конструктор КП с постоянной панелью TOTAL/маржи и предупреждением о согласовании.
- Источник: Ч.6 §6.14-6.15, каталог: 1512-1520
- Статус: IMPLEMENTED
- Frontend: match-панель с reasons (`commercial.tsx:1480-1512`), маржа-панель с «✓/⚠»
- API: `/equipment/match`, `/quote-versions/{id}/calculate|margin-check`
- Backend: MatchCandidate.reasons (`domain/matching.py:36-44`)
- БД: —
- Права: —
- Автоматизация: пересчёт на ввод
- Тесты: smoke
- Недостаток: «Открыть источник» — к документу, подсветка строки — нет
- Зависимости: REQ-023, REQ-196
- Критерии готовности: объяснение у каждого кандидата

### REQ-151 — Операционные экраны (закупки/поставки/исполнение)
- Требование: 7 экранов с негативными индикациями (Procurement UI, Supplier Comparison, Supply Control, Delivery Audit, Execution UI, Installed Equipment, As-Built Control).
- Источник: Ч.6 §6.23-6.29, каталог: 1542-1550
- Статус: IMPLEMENTED
- Frontend: operations.tsx (4257 строк): ProcurementView (+PlaceOrderDialog), SupplyView (+InspectionDialog, LinkSpecDialog, ShortageResolveDialog), ExecutionView (+AsBuiltCheckDialog) — связанность «полная» (03_frontend §6)
- API: см. REQ-199/200/201
- Backend: негативные индикации = аудит/шортеджи/ворота
- БД: живые
- Права: procurement/supply/execution
- Автоматизация: —
- Тесты: dac/po/shortage/p1_6
- Недостаток: задачи (/tasks) — только список без действий (03_frontend §12.8)
- Зависимости: REQ-200/201
- Критерии готовности: PLAN vs FACT виден на каждом экране

### REQ-152 — Finance UI, Waterfall, Control Center, Issue/Risk UI
- Требование: финансы с FACT/FORECAST; waterfall «где исчезла прибыль»; Control Center с фильтрами; Issue Detail полный; Risk матрица.
- Источник: Ч.6 §6.30-6.34, каталог: 1552-1560
- Статус: PARTIAL
- Frontend: FinanceTab (waterfall/forecast, канонические kind-подписи), Контроль (issues/risks/findings), Risk матрица 3×3
- API: `/projects/{id}/margin|margin-waterfall|forecast` (`finance_api.py`), `/issues*`, `/risks*`
- Backend: канон — единый расчёт для всех поверхностей (82/82)
- БД: —
- Права: finance.read
- Автоматизация: —
- Тесты: canon 82/82
- Недостаток: ввод бюджетов/затрат/поступлений из UI отсутствует (03_frontend §6 Финансы — «частичная»; мёртвый err-контракт operations.tsx:4081)
- Зависимости: REQ-T004
- Критерии готовности: FACT и FORECAST визуально разделены и подписаны kind

### REQ-153 — Assistant UI, Knowledge UI, Notifications
- Требование: assistant с источниками и контекстом; подтверждение действий; Knowledge-разделы; notification-центр с каналами Email/Telegram/In-app/Webhook и категориями.
- Источник: Ч.6 §6.35-6.43, каталог: 1562-1570
- Статус: PARTIAL
- Frontend: чат + AgentsCard (`assistant.tsx`), колокольчик + prefs (каналы in_app/email, muted_types, digest — `notification-prefs-dialog.tsx`)
- API: `/assistant/*`, `/notifications*` (+preferences GET/PATCH)
- Backend: `models/notifications.py` (preferences), notification_channels модель есть — отправителей EMAIL/TELEGRAM/WEBHOOK нет (MASTER B.6)
- БД: notifications 898 (in-app), notification_channels 0 строк, preferences 1
- Права: —
- Автоматизация: подписчики событий + планировщик
- Тесты: —
- Недостаток: Knowledge UI отсутствует (MASTER B.6 — «нет UI-раздела KB»); внешние каналы — заглушки
- Зависимости: REQ-040, REQ-093
- Критерии готовности: внешний канал доставляет хотя бы один класс уведомлений

### REQ-154 — Design System, permission-aware UI, AI Transparency, DoD Ч.6
- Требование: 20 базовых компонентов (вкл. EvidenceCard, IssueCard); единые статусы; permission-aware (скрытие+tooltip, backend перепроверяет); AI Transparency (источник/уверенность/время/модель); deep linking; DoD 13 пунктов + AI-экраны (Evidence, Confidence, run status, approval, confirmation, error state).
- Источник: Ч.6 §6.44-6.69, каталог: 1572-1580
- Статус: PARTIAL
- Frontend: shadcn-база + бизнес-компоненты; can()-гейты ~70 точек, NAV-фильтр (`app-shell.tsx:175`), 403-состояния (REQ-A049); Saved Views; comments; онбординг
- API: backend перепроверяет права в каждом обработчике (auth.require)
- Backend: —
- БД: —
- Права: см. выше
- Автоматизация: —
- Тесты: роли в regression-наборах (VIEWER 403 — spec_linking 30/30)
- Недостаток: AI Transparency неполна (модель/время — только в admin); «Почему AI так решил?» — нет; deep-linking частичен; accessibility не проверялась; DoD-чеклист не внедрён как процесс
- Зависимости: REQ-034, REQ-040
- Критерии готовности: каждый AI-экран показывает evidence+confidence+run-status
## 6. Матрица E — Платформа: права, multi-tenant, API-first, события, аудит, масштабируемость

### REQ-034 / REQ-116 — RBAC: роли и схема БД
- Требование: 13 базовых ролей + 6 групп доп. прав; БД-схема roles/permissions/role_permissions/user_roles; права `<resource>.<action>`; users UNIQUE(org,email).
- Источник: TZ §21; Ч.4 §4.5-4.6; каталог: 362-370, 1188-1196
- Статус: IMPLEMENTED (оба)
- Frontend: RolesTab с матрицей прав, InviteDialog (`admin.tsx`); UI-скрытие по can()
- API: `/roles`, `/permissions`, `/users` CRUD (`admin.py`)
- Backend: 108 прав + wildcard `task.*`, 13 ролей, sync_rbac на каждом старте (`main.py:37-40`); спец-права margin.override/closure.override; спец-право export.run упомянуто в справке, в каталоге прав отсутствует (несостыковка 03_frontend §12.6)
- БД: roles 13, permissions 108, users 16, organizations 8
- Права: —
- Автоматизация: sync_rbac идемпотентен
- Тесты: e2e_p1_7 (403/404), permission-покрытие в регрессиях (po_transitions RBAC, spec_linking VIEWER)
- Доказательства: живой контур
- Недостаток: 108 ≠ 114 по PC/PRM (противоречие №4 аддендума); OWNER=ADMIN неразличимы; project-level/document-level ACL нет (MASTER B.7)
- Зависимости: REQ-035, REQ-154
- Критерии готовности: матрица прав кода = матрице документов

### REQ-035 / REQ-085 — Multi-tenant изоляция
- Требование: organization_id везде; tenant context в каждом запросе; RLS для критических таблиц; изоляция данных организаций строгая.
- Источник: TZ §22; Ч.3 §10-11; каталог: 372-380, 876-884
- Статус: PARTIAL (оба)
- Frontend: одна организация на сессию
- API: tenant_filter на запросах; 404-семантика чужих объектов
- Backend: OrgMixin + `core/tenant_guard.py` (before_flush: cross-tenant write → IntegrityError, autofill org, GLOBAL_TABLES — 30-74); ContextVar-контекст (`db.py:66-69`); RLS отсутствует (SQLite) — рекомендация ТЗ невыполнима на стеке
- БД: 8 организаций в одной БД; SMOKE/«чужие» org-записи присутствуют
- Права: —
- Автоматизация: —
- Тесты: e2e_p1_7, p1_1_outbox (multi-org), tenant-сценарии в dac/shortage (чужая org → 404)
- Недостаток: **API-key-запросы вне tenant_guard** (org-контекст не выставляется — MASTER D.8 №2, P0); чтения защищены дисциплиной кода, не механикой
- Зависимости: REQ-034, REQ-T001
- Критерии готовности: Tenant Isolation Test §13.91 зелёный включая API-key-путь

### REQ-036 / REQ-104 — API-first + версионирование и типизация
- Требование: (036) внутренние API всех операций; (104) /api/v1, /api/v2 при несовместимых изменениях; строгая типизация схем (Pydantic/TS).
- Источник: TZ §23; Ч.3 §58-59; каталог: 382-390, 1066-1074
- Статус: REQ-036 IMPLEMENTED · REQ-104 PARTIAL
- Frontend: весь UI через `/api/mc`-прокси; типы в TS-интерфейсах
- API: ≈393 маршрута (228 спец + 165 generic), envelope `{data,meta}`/`{error{code,message,details,request_id}}`, 202 для долгих, OpenAPI
- Backend: v1 префикс (`main.py:303-305`); **generic-CRUD принимает payload: dict** — типизация на спец-маршрутах; v2 не существует (не требовалась)
- БД: —
- Права: —
- Автоматизация: —
- Тесты: smoke/регрессии через API
- Недостаток: хаотический JSON в generic-слое — отклонение от «строгой типизации» (частично закрыто _validate_status_value/write_fields)
- Зависимости: REQ-088
- Критерии готовности: schemas централизованы

### REQ-037 / REQ-095 — События + Event Bus
- Требование: (037) ~19 событий и запуск цепочек; (095) event layer + цепочка DeliveryReceived→CompareWithOrder→…→NotifyResponsible.
- Источник: TZ §24; Ч.3 §36-37; каталог: 392-400, 976-984
- Статус: IMPLEMENTED (оба)
- Frontend: SSE-лента
- API: realtime ticket/stream
- Backend: см. REQ-206; outbox-паттерн; подписчики уведомлений + правил
- БД: 19 604 события, 19 621 outbox — все PROCESSED
- Права: —
- Автоматизация: цепочки работают (DELIVERY_AUDITED→SHORTAGE→ISSUE живые)
- Тесты: p1_1_outbox 298
- Недостаток: цепочка ТЗ частично распределена между правилами и подписчиками (см. REQ-206)
- Зависимости: REQ-206
- Критерии готовности: события не теряются при сбое (retry/DLQ)

### REQ-033 / REQ-096 — Audit Log (история + архитектура)
- Требование: (033) 8 элементов истории («ничто важное не исчезает бесследно»); (096) audit — отдельная подсистема с 10 полями; 5 типов логов (application/audit/AI/job/security).
- Источник: TZ §20; Ч.3 §38-39; каталог: 352-360, 986-994
- Статус: IMPLEMENTED (оба)
- Frontend: AuditTab (`admin.tsx:1654`), timeline/история карточек, security-лог
- API: GET `/audit-logs` (admin.audit), `/security-logs`
- Backend: `core/audit.py:17-56` — actor/action/old/new/source/ai_run_id/request_id/ip/user_agent; source из контекста (API vs WEB_UI, P0); activity()/notify()/security_event()
- БД: audit_logs 32 585 (USER 32 318 / SYSTEM 267; 64 entity_type)
- Права: admin.audit
- Автоматизация: запись в транзакции операции
- Тесты: p0 (аудит TRANSITION), smoke
- Недостаток: retention аудита отсутствует (≈47% объёма БД — MASTER D.8 №9); смешение ед./мн. entity_type; ip в web-потоке None
- Зависимости: REQ-105 (вне сектора)
- Критерии готовности: любая операция восстанавливается по логам

### REQ-042 — Отраслевая масштабируемость (конфигурация вместо ядра)
- Требование: ядро не связано с отраслью; Industry → Rules → Document Types → Equipment Types → Workflows → Validation Rules как конфигурация.
- Источник: TZ §29, каталог: 442-450
- Статус: PARTIAL
- Frontend: —
- API: —
- Backend: правила/календарь/пороги/статусные списки — настраиваемы (business_rules, org settings, BusinessCalendarDay); но документные типы/классификация и workflow-машины — в коде (REQ-029)
- БД: business_rules 21 (конфигурация)
- Права: admin
- Автоматизация: —
- Тесты: —
- Недостаток: full industry-pack без релиза невозможен
- Зависимости: REQ-029, REQ-187
- Критерии готовности: новая отрасль = конфигурация + контент

### REQ-081 / REQ-084 — Стек: модульный монолит; PostgreSQL
- Требование: (081) Modular Monolith + Event-Driven + AI Services, готовность к выносу модулей; (084) PostgreSQL — главный источник; JSON только для динамики; запрет projects→data JSON.
- Источник: Ч.3 §1, §8-9; каталог: 836-844, 866-874
- Статус: REQ-081 IMPLEMENTED · REQ-084 CONFLICT
- Frontend: —
- API: —
- Backend: монолит FastAPI с модульным разделением (ai/domain/services/events/workers); SQLite живая, PG-декларация (asyncpg в requirements), **старт на PG невозможен — 6 блокеров Б1-Б6** (PRAGMA/ALTER, rowid-SSE, sqlite-backup API, lock-путь, каскады — MASTER B.7)
- БД: 128 таблиц реляционных; JSONB-аналоги только для динамики (условия правил, payloads, readiness) — запрет «всё в JSON» соблюдён
- Права: —
- Автоматизация: —
- Тесты: —
- Недостаток: структурное отклонение от ТЗ зафиксировано владельцем как PILOT RESTRICTED (REQ-A008; противоречие №3) — статус CONFLICT, не скрытый
- Зависимости: REQ-127, REQ-107
- Критерии готовности: PG-старт без ручных правок

### REQ-087 / REQ-088 — Фоновые Jobs + Idempotency
- Требование: (087) тяжёлые операции вне HTTP; Job-модель с 6 статусами; (088) idempotency keys + уникальные ограничения — без дублей документов/закупок/issues.
- Источник: Ч.3 §15-18; каталог: 896-914
- Статус: IMPLEMENTED (оба)
- Frontend: статусы обработки документов с поллингом; `/jobs/{id}` поллинг
- API: 202+job_id для upload/analyze/risk-analysis (`documents.py`, `dashboard.py`, `rfqs.py:195,443`)
- Backend: `core/jobs.py` (HANDLERS, enqueue с idempotency_key, priority→очереди), воркер flock single-instance + heartbeat (`workers/runner.py`), зомби-ревайв; IdempotencyMiddleware (`core/idempotency.py`) — replay POST-ответов
- БД: jobs 290 (DOCUMENT_PROCESSING 224 OK, AI_ANALYSIS 12+1 FAILED, webhook.deliver 53); idempotency_keys 3
- Права: —
- Автоматизация: —
- Тесты: p0_integrity (идемпотентная приёмка), backup_selftest
- Недостаток: отдельного scheduler.lock нет (безопасно в single-process); rate-limit in-memory
- Зависимости: REQ-209
- Критерии готовности: повторная обработка не создаёт дублей

### REQ-107 / REQ-109 / REQ-110 — Масштабирование, эксплуатация, архитектурный фильтр
- Требование: (107) путь масштабирования (реплики, AI-воркеры, read replicas), очереди с приоритетами; (109) Docker/Compose, CI-CD 10 шагов, 9 метрик мониторинга, честные ошибки, health 6+ компонентов; (110) 4 вопроса перед каждой функцией (сущность/связи/событие/влияние на Truth).
- Источник: Ч.3 §64-70, §75-80; каталог: 1096-1134
- Статус: REQ-107 PARTIAL · REQ-109 PARTIAL · REQ-110 NOT VERIFIED
- Frontend: —
- API: `/health` (7 компонентов реальных), `/metrics` Prometheus in-process (`main.py:273-299`)
- Backend: очереди приоритетов 10/30/50/90 + ai-queue; single-process — горизонтальное масштабирование невозможно (in-memory rate-limit/SSE/lock — MASTER D.7); Docker-деплой не оформлен в контуре (Next standalone; supervisor); CI/CD отсутствует; алерты in-app
- БД: system_status heartbeat
- Права: admin.monitoring для /metrics в production
- Автоматизация: ежедневный maintenance-цикл (backup→retention→offsite→rotation)
- Тесты: e2e_p1_10 (backup/restore), health-проверки smoke
- Оценка по REQ: 110 — процессное правило; следов применения (task-шаблоны) не найдено → NOT VERIFIED
- Недостаток: production-эксплуатация (CI/CD, алерты, HA) — уровень C роадмапа
- Зависимости: REQ-084, REQ-T011
- Критерии готовности: 1 воркер → N воркеров без переписывания

### REQ-108 — Rate Limiting + Billing + Usage Metering
- Требование: лимиты (API/AI/uploads/processing/integrations); billing-сущности Organization/Plan/Subscription/Usage/Limit/Invoice; метрология (проекты/документы/страницы OCR/tokens/…); 3 тарифа.
- Источник: Ч.3 §71-74, каталог: 1106-1114
- Статус: PARTIAL
- Frontend: BillingDialog/PlanBadge/TrialBanner (`billing.tsx:504`), админ-тарифы
- API: `/billing/status|plans|subscribe`, `/tariffs`
- Backend: rate limit (login 10/мин, API 600/мин, in-memory, API-key в digest — P0); `core/billing.py` — TRIAL/PRO_MONTHLY/PRO_YEARLY/FREE, PLAN_LIMITS (users/projects/…/ai_runs_month=30), enforce_limit → LIMIT_REACHED, usage() on-the-fly (`billing.py:127-151`)
- БД: tariff_plans 0, usage_counters 0 (метрология вычисляемая, не накапливаемая)
- Права: —
- Автоматизация: effective_plan по времени (истёкший TRIAL → FREE)
- Тесты: —
- Недостаток: Invoice/Subscription-платежи отсутствуют; OCR-страницы/tokens в метрологии не агрегируются (cost в ai_runs есть); интеграционные лимиты нет
- Зависимости: REQ-166
- Критерии готовности: превышение лимита блокирует операцию с понятной ошибкой (для FREE — доказуемо)

### REQ-114 / REQ-115 — Единая реляционная модель + organization_id
- Требование: (114) связанный цифровой контур, провенанс каждой сущности, PG-истина, JSONB только для динамики; (115) organization_id на всех бизнес-сущностях с самого начала.
- Источник: Ч.4 §4.1-4.3; каталог: 1168-1186
- Статус: IMPLEMENTED (оба)
- Frontend: —
- API: —
- Backend: 128 моделей = 128 таблиц (лишних нет); UUIDPk/Timestamps/OrgMixin/SoftDelete (`db.py:80-105`); связи-цепочка реализованы (см. REQ-017)
- БД: 128 таблиц; org_id на всех бизнес-таблицах (GLOBAL_TABLES только справочники)
- Права: —
- Автоматизация: tenant_guard autofill
- Тесты: e2e_p1_8 (FK), tenant-тесты
- Недостаток: см. REQ-017 (заполненность связей процессом)
- Зависимости: REQ-035, REQ-116
- Критерии готовности: сирот нет (FK ON + санация 701)

### REQ-125 — AI/аудит/события/jobs-таблицы
- Требование: ai_agents/ai_prompts/ai_runs/ai_tool_calls/knowledge_entries; audit_logs (10 полей, actor 6 типов); events; jobs; «полностью восстановить: что AI решил, какой инструмент вызвал…».
- Источник: Ч.4 §4.45-4.51, каталог: 1278-1286
- Статус: IMPLEMENTED
- Frontend: AiTab, AuditTab
- API: `/ai/runs`, `/audit-logs`, `/security-logs`
- Backend: модели `app/models/ai.py` (11), `system.py` (workflows/rules/events/jobs/audit), `integrations.py` (notifications); ACTOR_TYPES ровно 6 ТЗ (`models/__init__.py:41`)
- БД: все таблицы живут (ai_runs 3, ai_tool_calls 18, knowledge 4, audit 32 585, events/jobs — тысячи)
- Права: —
- Автоматизация: —
- Тесты: —
- Недостаток: ai_runs — «AI Decision Trace» неполон: output_hash из ТЗ не пишется; 3 прогона на 19 задач (run создаётся на LLM-вызов, не на задачу — семантическое расхождение с «каждый run сохраняется» DoD §11.62)
- Зависимости: REQ-166, REQ-228
- Критерии готовности: по БД восстанавливается полная траектория AI-решения

### REQ-T009 / REQ-T011 — SIH-1 storage guard + G-1 live storage
- Требование: (T009) guard на всех опасных файловых операциях, fail-closed, отказ до удаления; (T011) разрешение live storage только через bootstrap.sh, fail-closed без него, наблюдаемость отказов.
- Источник: MR:288-348; аддендум:644-682
- Статус: IMPLEMENTED (оба)
- Frontend: —
- API: —
- Backend: `services/storage_guard.py` (178: TEST_STORAGE_ROOT-маркер, live_sentinels data/+offsite+/home/sync, live_mode_enabled строго "1" — 52-88, assert_write_path до разрушения); планировщик пишет REFUSED_NO_LIVE_PERMISSION в system_status (`scheduler.py:294-352`); G-1 wiring — единственная точка `bootstrap.sh:262-275` (export ДО exec uvicorn)
- БД: system_status['maintenance']
- Права: —
- Автоматизация: —
- Тесты: regression_storage_isolation 1107 (S1-S17), backup_selftest
- Доказательства: G1R §5 — post-start 8/8 (environ=1, маркер supervisor.log, REFUSED=0); живой PID 3445 подтверждён
- Недостаток: os.remove/rmtree вне защищённой поверхности — ограничение уровня ОС (MR:415+ честно зафиксировано)
- Зависимости: REQ-T012, REQ-T015 (вне сектора)
- Критерии готовности: обслуживание без разрешения — отказ наблюдаем, без ложного успеха

### REQ-T029 / REQ-T030 — P0-инварианты + fail-closed тестовая инфраструктура
- Требование: (T029) 4 контура: статус-гарды (валидация ДО setattr, allowed_statuses, ENDPOINT_ONLY), API-key fail-closed (expires/ACTIVE/tenant_filter/аудит source=API), контракт приёмки PO (assert_transition + идемпотентный атомарный инкремент), as-built машина; (T030) smoke fail-closed без MC_SMOKE_BASE; ISOLATED_BASE без fallback; двойные гарды изоляции; секреты не печатаются.
- Источник: P0:36-62,100,120 (аддендум:848-866)
- Статус: IMPLEMENTED (оба)
- Frontend: —
- API: —
- Backend: `_validate_status_value` — дефект A1 закрыт 15.10 (`crud.py:148-168`); API-key контракт (P0-1 F2); receive через машину (P0-3); AS_BUILT машина + ENDPOINT_ONLY (P0-4)
- БД: —
- Права: —
- Автоматизация: —
- Тесты: regression_p0_integrity 226/226; write_guards ALL; счётчики живой БД до/после — НЕИЗМЕНЕНЫ (RR:387)
- Доказательства: P0:147 «VERIFIED»; живая БД не пострадала
- Недостаток: —
- Зависимости: REQ-T017, REQ-T018 (вне сектора)
- Критерии готовности: негативные тесты всех 4 контуров — зелёные

---

## 7. Оценка 18 AI-агентов: работающий / зарегистрирован-но-не-exercised / заглушка

Маршрут: UI/API → job AI_ANALYSIS (queue=ai) → `handlers/ai_analysis.py:7-33` → `agents.run_agent` → runner (`runners.py`) → tools (`tools.py`) → Model Gateway (`gateway.py`) → provider → ai_runs/ai_tool_calls. Состояние по живой БД 17.10 (ro): ai_tasks 19, ai_runs 3, ai_tool_calls 18, jobs AI_ANALYSIS 13 (12 COMPLETED + 1 FAILED), ai_findings 9.

| Агент | Маршрут вызова | Живые следы | Вердикт |
|---|---|---|---|
| RFQ_ANALYZER | `rfqs.py:195-196` (POST /rfqs/{id}/analyze) | 6 задач COMPLETED, 4 findings MISSING_ITEM | **работающий** |
| DOCUMENT_ANALYZER | `rfqs.py:430-444` (extract) | 3 задачи, tool_calls get_document_tables ×15 | **работающий** (извлечение таблиц) |
| CONTRACT_AUDITOR | generic `/ai/analyze` (`dashboard.py:264+`) | 5 задач COMPLETED, finding CONTRACT_LINE_DEVIATION | **работающий**, но из процесса не встроен (ручные/тестовые вызовы) |
| AS_BUILT_AUDITOR | `projects.py:1004-1008` | 2 задачи, finding QUANTITY_MISMATCH | **работающий** (по кнопке as-built check) |
| RISK_ANALYST | `issues.py:332` (risk-analysis) | 2 задачи COMPLETED | **работающий** |
| DELIVERY_AUDITOR | job/seed-путь | 1 задача, ai_run mock, findings SHORTAGE+SUBSTITUTION | **работающий** (одиночный прогон) |
| ASSISTANT | `/assistant/chat` — идёт мимо runner'а через `assistant.py` + LLM-прокси | 2 ai_runs assistant.chat (openai/zai-glm), runner ASSISTANT — 0 задач | **частично**: LLM-ассистент жив, агентный runner не exercised |
| FINANCIAL_ANALYST | — (нет маршрута-триггера) | finding PRICE_DEVIATION CONFIRMED без ai_task | **след без задачи** (происхождение не подтверждено) |
| PROJECT_AUDITOR | `projects.py:991-992` (run-audit), PROJECT_AUDIT job | 1 job **FAILED**, 0 успешных задач | **попытка есть — упал**; требует разбора ошибки |
| DOCUMENT_CLASSIFIER | pipeline его НЕ вызывает (`document_service.py:174` — ключевые слова) | 0 | зарегистрирован-но-не-exercised |
| EQUIPMENT_MATCHER | нет триггера (матчинг — детерминированный сервис) | 0 | зарегистрирован-но-не-exercised |
| SUBSTITUTION_ANALYST | нет триггера (правило ссылается на нереализованный action — MASTER D.4) | 0 | зарегистрирован-но-не-exercised |
| SPECIFICATION_ANALYST | нет триггера (compare — детерминированный) | 0 | зарегистрирован-но-не-exercised |
| HANDOVER_AUDITOR | нет триггера (handover-check детерминированный) | 0 | зарегистрирован-но-не-exercised |
| CLARIFICATION_AGENT | нет триггера из уточнений | 0 | зарегистрирован-но-не-exercised |
| KNOWLEDGE_AGENT | — | 0 (knowledge_entries 4 — seed) | зарегистрирован-но-не-exercised |
| FORECAST_AGENT | — (forecast — канон) | 0 | зарегистрирован-но-не-exercised |
| ROOT_CAUSE_AGENT | — | 0 | зарегистрирован-но-не-exercised |

**Итог:** 6/18 агентов реально exercised живым маршрутом с записями в БД; 1/18 (ASSISTANT) exercised как LLM-функция мимо агентного runner; 1/18 (PROJECT_AUDITOR) — единственный запуск провалился; 10/18 — зарегистрированы, живых вызовов нет. Заглушек нет — все 18 имеют полных runner'ов (детерминированный анализ + LLM для формулировок). Провайдер по умолчанию mock (`config.py:45-50`); реальный LLM-прогон подтверждён (zai-glm через Next-прокси) — gateway/замена провайдера работают.

---
## 8. Топ-дефициты сектора (по убыванию влияния)

1. **AI-контур фактически не задействован процессом (P1).** 10 из 18 агентов — dead code без триггера; PROJECT_AUDITOR — единственный живой запуск FAILED; ai_runs=3, golden_cases=2, ai_feedback=0. «AI-платформа» из ТЗ (§17-18, §11) существует каркасом; до DoD §11.62 (17 пунктов) не дотягивают: schema-валидация вывода, evaluation/regression gate, degradation-режимы, governance-метрики. → wiring агентов в контуры + разбор падения PROJECT_AUDITOR + golden dataset.
2. **Сквозная связность SPEC→PO→DELIVERY в данных пуста (P1).** 0/1109 позиций PO и 1018/1019 позиций поставок без specification_item_id при полностью готовых механизмах (link-spec, supply-trace, lineage REQ-A048). Трассировка REQ-017/018/028 недоказуема на живых данных. → процессное принуждение/проверка при приёмке.
3. **Workflow Engine отклоняется от ТЗ-архитектуры (P1-P2).** Настраиваемость машинами (REQ-029), версионирование правил (REQ-187) и workflow (REQ-213), декларативные цепочки агентов (REQ-218) отсутствуют; workflow_instances/transitions — 0 строк, переходы живут в audit_logs. Функционально защищено (16 машин + P0-гарды), но «настройка без релиза» невозможна.
4. **OCR и классификация документов (P1).** Сканы/фото — NOT SUPPORTED; классификация — по ключевым словам; entity/relation detection нет (REQ-019/020/158). Входной контур ограничен цифровыми документами — зафиксировано REQ-A008, но для ТЗ-объёма это главный функциональный разрыв Document Intelligence.
5. **Денежный AI-бюджет не enforced (P2).** ai_monthly_budget_limit не проверяется (gateway); есть только счётчик-лимит FREE-тарифа. При подключении платного провайдера расходы неограничены (REQ-166/226/097).
6. **Уведомления вне интерфейса (P1 по MASTER).** Каналы EMAIL/TELEGRAM/WEBHOOK — модель без отправителей; входящие webhooks — InboxEvent без обработчика; APPROVAL_* — события эмитит только rule_engine; уведомления о разрешении проблем не шлются (REQ-153/206; MASTER D.8 №8,14).
7. **Multi-tenant чтения + API-key (P0-остаток).** tenant_guard защищает записи; чтения — дисциплина; API-key-запросы вне tenant-контекста (MASTER D.8 №2). Для ТЗ «строгая изоляция» (§22) — ключевой пробел до RLS/PG (REQ-035/085).
8. **HITL-контур не замкнут (P2).** ai_feedback=0; исполнение подтверждённых AI-действий реализовано только для CREATE_TASK; UI кнопку /assistant/action не вызывает (REQ-164/040). Принцип «человек решает» соблюдён, механика обратной связи не работает.
9. **Confidence-критичность и объяснимость правил (P2).** Стоимостная критичность не входит в HUMAN REVIEW-решение (REQ-024); Rule Simulator без UI, Given/When/Then-наборов нет, версий правил нет (REQ-212/187).
10. **Финансовый ввод и уведомление-обратная связь в UI (P2-P3).** Финансы — read-only (нет ввода бюджетов/затрат — REQ-152), tasks без действий (REQ-151), мёртвый err-контракт Финансов, справка обещает несуществующий export.run.

## 9. Что НЕ может быть проверено статически (для владельца)

- **Качество AI на реальных данных**: точность извлечения/matching, калибровка confidence, поведение LLM-провайдеров — требуют golden dataset ≥ 100 кейсов и прогонов (REQ-100/227). Сейчас это невозможно: golden_cases=2.
- **«AI не обходит workflow» под нагрузкой**: соблюдение доказано конструкцией (READ-only tools), но негативные AI-тесты по 6 запретам REQ-207 не существуют как набор.
- **Поведение при реальном провайдере**: fallback, ретраи, schema-валидация ответов, стоимость — exercised только с mock (2 прогона zai-glm).
- **Tenant Isolation Test §13.91 end-to-end** с API-key-путём и параллельной нагрузкой — статически видны дыры, но полный тест требует запусков.
- **Процессные REQ**: REQ-A014 (развитие AI по метрикам), REQ-110 (4 вопроса к функциям), REQ-A016 (Feature Gate), REQ-T013/T014 (TDD-дисциплина) — соблюдение проверяется только по записям задач/трейсам, которых у аудита нет.
- **UX-глубина (REQ-144/154)**: accessibility, mobile-поведение сложных таблиц, hotkeys, рендер PDF/подсветка evidence — требуют живого прохода браузером.
- **SLA/эскалации в реальном времени**: доказываются только многодневным прогоном планировщика.
- **Производительность/масштабирование** (REQ-107): single-process пилота не даёт данных о поведении под нагрузкой; PG/HA — не существуют.

## 10. Сверка фактов живой БД (17.10.2026, sqlite ro) — первоисточники статусов

| Факт | Значение | Использовано в |
|---|---|---|
| ai_runs / ai_tasks / ai_tool_calls / ai_findings | 3 / 19 / 18 / 9 | раздел 7, REQ-022/125/166 |
| Задачи по агентам | RFQ_ANALYZER 6, CONTRACT_AUDITOR 5, DOCUMENT_ANALYZER 3, AS_BUILT_AUDITOR 2, RISK_ANALYST 2, DELIVERY_AUDITOR 1 | раздел 7 |
| Jobs AI_ANALYSIS | 12 COMPLETED + 1 FAILED (PROJECT_AUDITOR) | раздел 7, дефицит 1 |
| assistant.chat через LLM | 2 ai_runs (openai/zai-glm) | REQ-040, REQ-222 |
| business_rules / rule_executions | 21 (20 ACTIVE + 1 DRY_RUN) / 170 615 | REQ-025/187/212 |
| golden_cases / ai_prompts(+versions) / knowledge | 2 / 4(+4) / 4 | REQ-227/163 |
| documents/versions/pages/chunks/evidence | 227 / 227 / 241 / 228 / 231 (все DIRECT) | REQ-086/121 |
| workflow_instances / workflow_transitions | 0 / 0 | REQ-029/124 (отклонение) |
| project_truth_snapshots / resolutions | 0 / 0 | REQ-126 (не exercised) |
| events / outbox | 19 604 / 19 621 (100% PROCESSED) | REQ-037/095/206/209 |
| audit_logs | 32 585 (USER 32 318, SYSTEM 267) | REQ-033/096 |
| approval_requests | 497 (quote 403 PENDING / 86 APPROVED) | REQ-205/196 |
| notifications | 898; каналы 0 записей | REQ-153 |
| feature flags | automated_actions=0, ai_assistant=1, ai_quote_builder=1, handover_audit=1, email_connector=0 | REQ-032/A013 |
| orgs/users/roles/permissions | 8 / 16 / 13 / 108 | REQ-034/035 |
| projects (статусы) | 1397: PLANNING 1253, COMPLETED 114, ACTIVE 27 | REQ-202 |
| COMPLETED с открытым shortage | 56 (при closure_override_records 57) | REQ-202 (override-механика) |
| handover_checks | 370 COMPLETED | REQ-012 |
| SPEC-связность | po_items 0/1109, delivery_items 1018/1019 NULL | REQ-017/018, дефицит 2 |
| issues | 1377 (NEW 930, RESOLVED 445) | REQ-026 |
| contract_versions / tariff_plans / usage_counters / integration_events / webhooks | 0 / 0 / 0 / 0 / 0 | REQ-120/108/153 |

*Документ составлен субагентом Task ID 2-a3, 2026-10-17. Изменений кода/конфигов/БД не производилось; тесты и процессы не запускались; GET /health не вызывался (факт HEALTHY 7/7 взят из 00_CONTEXT/02_backend_architecture без повторной проверки).*
