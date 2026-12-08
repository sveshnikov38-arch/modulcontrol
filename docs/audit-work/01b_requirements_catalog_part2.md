# Часть 2 каталога: ТЗ Части 10–14 (строки 19192–29177)

**Task ID:** 1-a2 · **Дата:** 2026-10-17 · **Режим:** read-only аудит.
**Источник:** `/home/z/my-project/upload/TZ_MODULCONTROL.txt` (29 177 строк), PART 10–PART 14.
**Продолжение каталога** `01_requirements_catalog.md` (REQ-001…REQ-184, Части 1–9). Нумерация продолжена с REQ-185, сквозная, по порядку следования в тексте ТЗ. Формулировки — близко к тексту источника; ничего не реконструировано.

---

# 1. ГДЕ НАЧИНАЮТСЯ ЧАСТИ 10–14

| Строка ТЗ | Часть | Название |
|---|---|---|
| 19192 | PART 10 | BUSINESS LOGIC, RULES ENGINE & WORKFLOW ENGINE (§10.1–10.95) |
| 21385 | PART 11 | AI EXECUTION, AGENT ORCHESTRATION & AI GOVERNANCE (§11.1–11.63) |
| 23087 | PART 12 | INTEGRATIONS & EXTERNAL DATA EXCHANGE ARCHITECTURE (§12.1–12.89) |
| 25067 | PART 13 | SECURITY, PERMISSIONS, MULTI-TENANCY & DATA ISOLATION (§13.1–13.96) |
| 26863 | PART 14 | OBSERVABILITY, MONITORING, LOGGING, RELIABILITY & DEVOPS (§14.1–14.108) |

Конец файла — строка 29177/29178. Между частями стоят строки-разделители `# VERNO` (21383, 23085, 25065, 26861).

---

# 2. КАТАЛОГ: REQ-185…REQ-264

## 2.1. ТЗ Часть 10 — Business Logic, Rules Engine & Workflow Engine

### REQ-185 [ORIG]
- Формулировка: «VERNO не должен принимать критические бизнес-решения исключительно на основании ответа LLM». Основная цепочка: BUSINESS DATA → DETERMINISTIC RULES → WORKFLOW → AI ANALYSIS → RECOMMENDATION → HUMAN APPROVAL → ACTION → AUDIT. AI может: находить закономерности; извлекать данные; сравнивать документы; предлагать решения; объяснять проблему; формировать вопросы; прогнозировать риск. Но «критические ограничения должны контролироваться обычным программным кодом».
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.1, строки 19194–19228
- Область: бизнес-логика / AI governance
- Бизнес-цель: предсказуемость и контроль критических решений
- Ожидаемый результат: конвейер решений «правила → workflow → AI → человек → действие → аудит»
- Критерии приёмки: не сохранились
- Зависимости: REQ-186, REQ-207, REQ-215
- Приоритет: не указан

### REQ-186 [ORIG]
- Формулировка: Два типа логики: Deterministic Logic (пример «IF quantity_delivered < quantity_ordered THEN shortage») может автоматически изменить состояние системы; AI Logic (пример «Есть вероятность, что эта замена технически несовместима») сначала создаёт finding/recommendation.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.2, строки 19232–19251
- Область: бизнес-логика
- Бизнес-цель: разграничение автоматически исполняемых и рекомендательных выводов
- Ожидаемый результат: автоматическое изменение состояния — только детерминированной логикой
- Критерии приёмки: не сохранились
- Зависимости: REQ-185, REQ-192
- Приоритет: не указан

### REQ-187 [ORIG]
- Формулировка: Каждое Business Rule имеет поля: id, organization_id, name, description, rule_type, scope, condition, action, priority, status, version. Rule Lifecycle: DRAFT → TESTING → ACTIVE → PAUSED → ARCHIVED. «Нельзя незаметно менять активное правило» — изменение через версии (Rule v1 → Rule v2).
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.3–10.4, строки 19255–19297
- Область: Rules Engine
- Бизнес-цель: управляемость и прослеживаемость правил
- Ожидаемый результат: версионирование правил с явным жизненным циклом
- Критерии приёмки: не сохранились
- Зависимости: REQ-212
- Приоритет: не указан

### REQ-188 [ORIG]
- Формулировка: Rule Scope: GLOBAL, ORGANIZATION, PROJECT, RFQ, QUOTE, PROCUREMENT, DELIVERY, EXECUTION, FINANCE, HANDOVER. Rule Priority при одновременном совпадении нескольких правил: SYSTEM → ORGANIZATION → PROJECT → ENTITY-SPECIFIC; «более специфичное правило может переопределять общее, если это разрешено политикой».
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.5–10.6, строки 19301–19334
- Область: Rules Engine
- Бизнес-цель: разрешение коллизий правил
- Ожидаемый результат: иерархия областей действия и приоритетов
- Критерии приёмки: не сохранились
- Зависимости: REQ-187
- Приоритет: не указан

### REQ-189 [ORIG]
- Формулировка: Condition Engine: условия должны быть структурированными (JSON-пример: {"all":[{"field":"quote.margin_percent","operator":"lt","value":18}]}); «Не выполнять произвольный Python/SQL-код из базы». Поддерживаемые операторы (минимальный набор): eq, neq, gt, gte, lt, lte, in, not_in, contains, starts_with, exists, not_exists, between, changed, decreased, increased; для дат: before, after, within_days, overdue. Логические операторы: AND, OR, NOT (пример: margin < 18% AND contract_value > 5M THEN approval_required).
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.7–10.9, строки 19338–19411
- Область: Rules Engine
- Бизнес-цель: безопасность и выразительность условий
- Ожидаемый результат: структурированный condition engine без исполняемого кода из БД
- Критерии приёмки: не сохранились
- Зависимости: REQ-190, REQ-191
- Приоритет: не указан

### REQ-190 [ORIG]
- Формулировка: Rule Actions: CREATE_ISSUE, CREATE_RISK, CREATE_APPROVAL, SEND_NOTIFICATION, CHANGE_STATUS, ASSIGN_USER, BLOCK_ACTION, REQUEST_CLARIFICATION, RECALCULATE, CREATE_TASK, TRIGGER_AI_ANALYSIS.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.10, строки 19415–19429
- Область: Rules Engine
- Бизнес-цель: стандартизированные действия правил
- Ожидаемый результат: 11 типов действий правил
- Критерии приёмки: не сохранились
- Зависимости: REQ-191, REQ-205
- Приоритет: не указан

### REQ-191 [ORIG]
- Формулировка: Примеры правил. Margin Guard: IF quote.margin_percent < organization.minimum_margin THEN CREATE_APPROVAL("LOW_MARGIN") + BLOCK_QUOTE_APPROVAL; UI показывает маржу, минимально допустимую и статус «⚠ Требуется согласование». Delivery Shortage: IF delivered_quantity < ordered_quantity THEN CREATE_ISSUE(type=SHORTAGE), но правило должно учитывать частичные поставки (partial_delivery_allowed = true и срок следующей поставки — заказано 100, поставлено 60 «не обязательно ошибка»).
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.11–10.12, строки 19433–19483
- Область: Rules Engine / закупки / поставки
- Бизнес-цель: защита маржи; корректная трактовка недопоставок
- Ожидаемый результат: блокирующее правило маржи; правило shortage с учётом частичных поставок
- Критерии приёмки: не сохранились
- Зависимости: REQ-200, REQ-226
- Приоритет: не указан

### REQ-192 [ORIG]
- Формулировка: Wrong Equipment: IF delivered.equipment_id != ordered.equipment_id THEN CREATE_ISSUE(WRONG_ITEM) + TRIGGER_AI_COMPATIBILITY_ANALYSIS; AI затем определяет: Potentially compatible / Potential alternative / Incompatible / Unknown. Unauthorized Substitution: IF delivered_equipment != specification_equipment AND no approved_change exists THEN CREATE_ISSUE(UNAUTHORIZED_SUBSTITUTION); «Это должно работать без AI».
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.13–10.14, строки 19487–19520
- Область: Rules Engine / поставки / спецификации
- Бизнес-цель: контроль подмен оборудования
- Ожидаемый результат: детекция wrong item и несанкционированной замены без AI
- Критерии приёмки: не сохранились
- Зависимости: REQ-186, REQ-200, REQ-201
- Приоритет: не указан

### REQ-193 [ORIG]
- Формулировка: Specification Change: при изменении спецификации OLD VERSION → COMPARE → NEW VERSION → CHANGE ITEMS → IMPACT ANALYSIS; система автоматически проверяет quantity, equipment, technical parameters, price, delivery time, project budget. Change Impact может быть: TECHNICAL, FINANCIAL, SCHEDULE, PROCUREMENT, CONTRACT, DOCUMENTATION. Пример: Equipment A 10 pcs 100 000 ₽ → Equipment B 10 pcs 125 000 ₽: VERNO рассчитывает Δ price = +250 000 ₽ и проверяет Budget, Contract, Margin, Procurement, Delivery.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.15–10.17, строки 19524–19600
- Область: спецификации / change management
- Бизнес-цель: оценка последствий изменений спецификации
- Ожидаемый результат: автоматический impact analysis изменений
- Критерии приёмки: не сохранились
- Зависимости: REQ-198
- Приоритет: не указан

### REQ-194 [ORIG]
- Формулировка: Workflow Engine: «Workflow — это не просто статус»; workflow определяет что происходит, когда происходит, кто должен выполнить, что разрешено, что запрещено, какое событие запускает следующий шаг. Структура: Workflow = States + Transitions + Conditions + Actions + Approvals + Notifications.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.18–10.19, строки 19604–19631
- Область: Workflow Engine
- Бизнес-цель: формализация процессов
- Ожидаемый результат: полноценные workflow-модели (не только статусы)
- Критерии приёмки: не сохранились
- Зависимости: REQ-195, REQ-209, REQ-232
- Приоритет: не указан

### REQ-195 [ORIG]
- Формулировка: RFQ Workflow: NEW → QUALIFICATION → IN_PROGRESS → CLARIFICATION → QUOTATION → NEGOTIATION → WON/LOST. Автоматизация после загрузки RFQ: Document Uploaded → Classify → Extract → Validate → Create Requirements → Match Equipment → Detect Gaps → Generate Clarifications; данных достаточно → QUOTATION, нет → CLARIFICATION. Qualification rules (примеры): deadline < minimum_preparation_time → CREATE_WARNING; required_equipment_count = 0 → CREATE_ISSUE(INCOMPLETE_RFQ); client_blacklist = true → BLOCK_RFQ. Clarification Workflow: создаётся Clarification Request (question, reason, source, affected_requirement, priority); AI формирует черновик; менеджер EDIT → APPROVE → SEND.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.20–10.23, строки 19635–19745
- Область: коммерческий контур / workflow
- Бизнес-цель: автоматизация обработки RFQ
- Ожидаемый результат: RFQ-workflow с квалификационными правилами и согласуемыми запросами уточнений
- Критерии приёмки: не сохранились
- Зависимости: REQ-194, REQ-196, REQ-235
- Приоритет: не указан

### REQ-196 [ORIG]
- Формулировка: Quote Workflow: DRAFT → CALCULATED → MARGIN_CHECK → APPROVAL_REQUIRED → APPROVED → SENT → NEGOTIATION → WON/LOST. Quote Blocking: VERNO может блокировать отправку при missing required items, invalid price, negative margin, expired supplier quote, missing approval, technical uncertainty; «но каждое блокирующее правило должно быть явно видно пользователю». Quote Approval (пример): margin ≥ 25% → no approval; 18–25% → manager approval; 10–18% → director approval; <10% → blocked. «Диапазоны являются настройками организации».
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.24–10.26, строки 19750–19807
- Область: коммерческий контур / workflow
- Бизнес-цель: контроль экономики КП
- Ожидаемый результат: quote-workflow с видимыми блокировками и настраиваемыми порогами согласования
- Критерии приёмки: не сохранились
- Зависимости: REQ-191, REQ-205, REQ-232
- Приоритет: не указан

### REQ-197 [ORIG]
- Формулировка: Contract Workflow: DRAFT → INTERNAL_REVIEW → LEGAL_REVIEW → APPROVAL → SIGNED → ACTIVE → COMPLETED. Contract Intelligence после загрузки договора: DOCUMENT → OCR → CLAUSE EXTRACTION → CLASSIFICATION → RISK DETECTION → CONTRACT BASELINE; AI может обнаружить penalty clause, payment terms, delivery deadline, warranty, acceptance requirements, documentation requirements, «но исходный договор остаётся источником истины». Project Creation: проект появляется из RFQ WON, manual creation или CRM integration; при создании Client, Contract, Specifications, Documents, Budget, Schedule связываются с Project.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.27–10.29, строки 19811–19895
- Область: договорной контур / проектный контур
- Бизнес-цель: извлечение обязательств из договора без подмены первоисточника
- Ожидаемый результат: contract baseline + создание проекта со связанными сущностями
- Критерии приёмки: не сохранились
- Зависимости: REQ-194, REQ-198
- Приоритет: не указан

### REQ-198 [ORIG]
- Формулировка: Project Baseline Workflow: PROJECT CREATED → DATA ASSEMBLED → BASELINE DRAFT → REVIEW → APPROVAL → BASELINE LOCKED. После approval «изменения не переписывают baseline», они создают Change. Baseline Protection: при изменении quantity/equipment/deadline/price/scope VERNO спрашивает «Это изменение утвержденного baseline?» и при подтверждении выполняет CREATE CHANGE.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.30–10.31, строки 19899–19945
- Область: проектный контур / baseline
- Бизнес-цель: защита утверждённого baseline
- Ожидаемый результат: изменения фиксируются как Change, baseline не переписывается
- Критерии приёмки: не сохранились
- Зависимости: REQ-193, REQ-197
- Приоритет: не указан

### REQ-199 [ORIG]
- Формулировка: Procurement Workflow: DEMAND IDENTIFIED → PURCHASE REQUEST → SUPPLIER RFQ → SUPPLIER QUOTES → COMPARISON → APPROVAL → PURCHASE ORDER. Demand Engine: потребность = Required − Available Stock − Reserved − Already Ordered = Net Purchase Need (пример 100−20−5−40=35). Procurement Rules (примеры): net_need > 0 → create_purchase_request; supplier_quote.expired = true → request_new_quote; price > historical_average + threshold → create_warning. Supplier Comparison: сравнивать Price, Lead Time, Availability, Payment Terms, Warranty, Supplier Rating, Historical Reliability, «но не скрывать исходные значения за одним "AI score"».
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.32–10.35, строки 19949–20031
- Область: закупочный контур
- Бизнес-цель: обоснованные закупочные решения
- Ожидаемый результат: расчёт чистой потребности, правила закупок, прозрачное сравнение поставщиков
- Критерии приёмки: не сохранились
- Зависимости: REQ-200, REQ-235
- Приоритет: не указан

### REQ-200 [ORIG]
- Формулировка: Purchase Order Workflow: DRAFT → REVIEW → APPROVAL → SENT → CONFIRMED → PARTIALLY_RECEIVED → RECEIVED → CLOSED. Delivery Workflow: EXPECTED → IN_TRANSIT → RECEIVED → INSPECTION → ACCEPTED / PARTIALLY_ACCEPTED / REJECTED. Delivery Inspection: проверяются quantity, equipment, article, manufacturer, serial number, condition, documentation, substitution. Delivery Discrepancy (пример: PO Model X 20 pcs, поставлено Model Y 20 pcs): CREATE ISSUE WRONG_ITEM + TRIGGER AI COMPATIBILITY CHECK + STATUS: BLOCKED / ACCEPTED_WITH_APPROVAL.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.36–10.39, строки 20035–20115
- Область: закупки / поставки
- Бизнес-цель: контроль соответствия поставок заказам
- Ожидаемый результат: PO- и delivery-workflow с инспекцией и обработкой расхождений
- Критерии приёмки: не сохранились
- Зависимости: REQ-191, REQ-192, REQ-206
- Приоритет: не указан

### REQ-201 [ORIG]
- Формулировка: Execution Workflow (work package): PLANNED → READY → IN_PROGRESS → BLOCKED → COMPLETED → ACCEPTED. Execution Readiness: перед началом работ VERNO может проверить Equipment available, Documents available, Work package approved, Prerequisites complete, Required permits/documents; если нет — READY = false. Installation Control: Delivered + Installed + Serial Number + Location + Evidence создают Installed Equipment. Installation Mismatch (Specification: Model A, Installed: Model B): VERNO проверяет — Approved change? Yes → valid; No → unauthorized substitution.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.40–10.43, строки 20119–20198
- Область: исполнение / монтаж
- Бизнес-цель: готовность работ и контроль монтажа
- Ожидаемый результат: проверка готовности, контроль установок и подмен
- Критерии приёмки: не сохранились
- Зависимости: REQ-192, REQ-202
- Приоритет: не указан

### REQ-202 [ORIG]
- Формулировка: As-Built Workflow: INSTALLATION → DOCUMENTATION → VERIFICATION → AS-BUILT → APPROVAL. Handover Workflow: PROJECT EXECUTION → HANDOVER CHECK → DOCUMENT CHECK → EQUIPMENT CHECK → AS-BUILT CHECK → ISSUES CHECK → FINANCE CHECK → READY FOR HANDOVER. Handover Blockers (примеры): Missing as-built, Missing serial numbers, Unresolved critical issue, Missing acceptance document, Unapproved substitution, Incomplete delivery; «если есть критический blocker: HANDOVER = BLOCKED».
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.44–10.46, строки 20202–20257
- Область: сдача (handover)
- Бизнес-цель: гарантируемые условия передачи проекта
- Ожидаемый результат: handover-workflow с блокерами
- Критерии приёмки: не сохранились
- Зависимости: REQ-201, REQ-203
- Приоритет: не указан

### REQ-203 [ORIG]
- Формулировка: Issue Lifecycle: DETECTED → OPEN → ASSIGNED → IN_PROGRESS → RESOLVED → VERIFIED → CLOSED. AI может обнаружить Issue, «но закрытие критического Issue требует: evidence + verification». Issue Deduplication: одна проблема не должна создавать 15 одинаковых Issues (AI Agent 1, AI Agent 2, Rule Engine, Delivery Audit нашли один shortage); система выполняет fingerprint + entity relation + issue type и объединяет findings. Issue Fingerprint: project_id + issue_type + entity_id + affected_field.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.47–10.49, строки 20261–20331
- Область: Issue Model
- Бизнес-цель: чистота реестра проблем
- Ожидаемый результат: дедупликация findings по логическому отпечатку
- Критерии приёмки: не сохранились
- Зависимости: REQ-190, REQ-206, REQ-264
- Приоритет: не указан

### REQ-204 [ORIG]
- Формулировка: Risk Workflow: DETECTED → ASSESSED → MITIGATION_PLANNED → MONITORED → CLOSED. AI может создавать Risk Candidate, «человек или правило переводит его в официально зарегистрированный риск в соответствии с политикой организации» (AI risk finding ≠ official risk). Risk Escalation (пример): Deadline risk < 3 days AND critical equipment not delivered → CREATE CRITICAL RISK + NOTIFY PM + CREATE TASK.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.50–10.51, строки 20335–20373
- Область: Risk Engine
- Бизнес-цель: управляемая регистрация рисков
- Ожидаемый результат: risk-workflow с фильтром кандидат→официальный риск
- Критерии приёмки: не сохранились
- Зависимости: REQ-213
- Приоритет: не указан

### REQ-205 [ORIG]
- Формулировка: Approval Engine — универсальный механизм: Entity → Approval Policy → Approvers → Approval Request → Decision. Approval Policy (примеры): Entity=Quote, Condition=margin < 18%, Approver=Director; Entity=Equipment Substitution, Condition=no approved alternative, Approver=Chief Engineer. Sequential Approval: Manager → Chief Engineer → Director. Parallel Approval: Finance и Technical → APPROVED. Approval Rejection: entity status → REJECTED и создаётся Audit Log с причиной.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.52–10.56, строки 20377–20453
- Область: Approval Engine
- Бизнес-цель: универсальные согласования
- Ожидаемый результат: последовательные/параллельные согласования с аудитом отклонений
- Критерии приёмки: не сохранились
- Зависимости: REQ-190, REQ-196, REQ-249
- Приоритет: не указан

### REQ-206 [ORIG]
- Формулировка: Event-Driven Automation — основные события: RFQ_CREATED, DOCUMENT_UPLOADED, DOCUMENT_PROCESSED, REQUIREMENT_CREATED, REQUIREMENT_CHANGED, QUOTE_CREATED, QUOTE_UPDATED, QUOTE_APPROVED, CONTRACT_SIGNED, PROJECT_CREATED, BASELINE_APPROVED, SPECIFICATION_CHANGED, PURCHASE_REQUEST_CREATED, PURCHASE_ORDER_CREATED, DELIVERY_RECEIVED, DELIVERY_AUDITED, EQUIPMENT_INSTALLED, ISSUE_CREATED, ISSUE_RESOLVED, CHANGE_APPROVED, HANDOVER_STARTED, HANDOVER_COMPLETED. Обработка (пример DELIVERY_RECEIVED): Delivery Audit → Compare PO → Compare Specification → Update Project Truth → Create Issues → Update Risk → Notify Responsible.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.57–10.58, строки 20457–20508
- Область: event-driven архитектура
- Бизнес-цель: реактивная автоматизация процессов
- Ожидаемый результат: 22+ события и цепочка обработки события поставки
- Критерии приёмки: не сохранились
- Зависимости: REQ-200, REQ-209, REQ-236
- Приоритет: не указан

### REQ-207 [ORIG]  ⛔ запрет
- Формулировка: «AI Cannot Bypass Workflow»: AI не имеет права approve contract, approve low-margin quote, approve substitution, close critical issue, change baseline, delete audit — без соответствующего разрешённого workflow. Паттерн Rule + AI: RULE → FACTUAL ANOMALY → AI → INTERPRETATION → HUMAN → DECISION (пример: правило «Model differs» → AI «Potentially compatible alternative» → Engineer approved → System записал change/approval).
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.59–10.60, строки 20512–20561
- Область: AI governance / workflow
- Бизнес-цель: AI не обходит процесс
- Ожидаемый результат: 6 запрещённых для AI действий вне workflow
- Критерии приёмки: не сохранились
- Зависимости: REQ-185, REQ-208, REQ-216, REQ-246
- Приоритет: не указан

### REQ-208 [ORIG]
- Формулировка: AI Action Levels: Level 0 — Observe (READ); Level 1 — Suggest (RECOMMEND); Level 2 — Draft (CREATE_DRAFT); Level 3 — Execute with Approval (REQUEST_APPROVAL → EXECUTE); Level 4 — Automatic («только для заранее разрешённых безопасных операций»: создать notification, создать draft task, обновить AI finding). Critical Action Matrix (таблица): Analyze document — AI ✓, Human —; Extract requirement — AI ✓, Human optional; Create finding — AI ✓; Draft email — AI ✓, Human ✓; Send email — configured/configurable; Change price — AI suggest, Human ✓; Approve quote — AI —, Human ✓; Approve substitution — AI —, Human ✓; Change baseline — AI —, Human ✓; Close critical issue — AI —, Human ✓; Delete project — AI —, Human ✓; Change permissions — AI —, Human ✓.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.61–10.62, строки 20565–20623
- Область: AI governance
- Бизнес-цель: градация автономии AI
- Ожидаемый результат: 5 уровней действий AI + матрица критических действий
- Критерии приёмки: матрица 10.62 сама является чек-листом (см. раздел 3)
- Зависимости: REQ-207, REQ-246
- Приоритет: не указан

### REQ-209 [ORIG]
- Формулировка: State Machine Integrity: каждый transition должен иметь current_state, required_condition, actor, permissions, side_effects, audit; нельзя DRAFT → COMPLETED, если workflow не разрешает этот transition. Idempotency: повторное событие (DELIVERY_RECEIVED дважды) не должно создавать 2 deliveries / 2 shortages / 2 financial transactions; каждое событие имеет unique identity. Retry: ошибка интеграции — attempt 1→2→3 с exponential backoff; после лимита FAILED и создаётся технический issue/alert. Dead Letter Queue: необработанные события попадают в DLQ; администратор может inspect, retry, discard с обязательным audit.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.63–10.66, строки 20627–20711
- Область: workflow / надёжность
- Бизнес-цель: корректность и повторяемость обработки событий
- Ожидаемый результат: валидация переходов, идемпотентность, retry, DLQ
- Критерии приёмки: не сохранились
- Зависимости: REQ-194, REQ-206, REQ-258
- Приоритет: не указан

### REQ-210 [ORIG]
- Формулировка: Scheduled Rules: некоторые правила запускаются по расписанию (каждый час проверять overdue deliveries, expired quotes, overdue tasks, deadline risks). Daily Control Run: каждый день PROJECT HEALTH CHECK — проверять budget, schedule, procurement, delivery, issues, documentation, handover. Project Health Calculation: «не использовать одну непрозрачную AI-оценку» (пример: Financial WARNING, Documentation HEALTHY, Procurement CRITICAL, Supply WARNING, Execution HEALTHY, Schedule WARNING, Risk CRITICAL, Handover UNKNOWN); «общий статус вычисляется deterministic policy; AI объясняет причины». Forecasts: «Expected delivery delay: 8 days» не должен отображаться как факт — UI показывает FORECAST, Confidence: 72%, Based on: supplier history, current lead time, shipment status. Financial Risk Rules (примеры): Forecast Cost > Budget → FINANCIAL RISK; Margin Forecast < Minimum Margin → MARGIN RISK.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.67–10.71, строки 20715–20816
- Область: планировщик / аналитика / риски
- Бизнес-цель: регулярный контроль здоровья проектов без непрозрачных AI-оценок
- Ожидаемый результат: расписание проверок, детерминированный health, прогнозы с confidence
- Критерии приёмки: не сохранились
- Зависимости: REQ-191, REQ-213, REQ-226
- Приоритет: не указан

### REQ-211 [ORIG]
- Формулировка: Supplier Risk Rules: supplier_delay_rate > threshold и текущая поставка критична → CREATE SUPPLY RISK; AI может дополнительно объяснить (historical pattern, similar projects, current signals). Client Risk Rules: можно анализировать payment history, negotiation cycle, change frequency, claim history, «но все выводы должны быть основаны на фактических данных». Automatic Task Generation (пример): Issue «Delivery delayed 7 days» + правило delay > 3 days AND criticality = high → create task «Получить подтверждение новой даты поставки». Escalation: если task не выполнена — T+0 → responsible, T+1 → manager, T+3 → project manager, T+5 → director; параметры конфигурируются. Business Calendar: workflow должен учитывать working days, holidays, organization timezone, project calendar; «нельзя просто считать календарные дни для всех процессов». SLA Engine: для RFQ clarification, supplier response, issue resolution, approval может быть SLA (пример: Clarification response SLA = 2 working days). SLA Violation: CREATE ISSUE + ESCALATION + NOTIFICATION.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.72–10.78, строки 20832–20957
- Область: риски / задачи / SLA
- Бизнес-цель: управленческая эскалация на основе реальных сроков
- Ожидаемый результат: риск-правила, авто-задачи, лестница эскалации, календарь, SLA
- Критерии приёмки: не сохранились
- Зависимости: REQ-210, REQ-257
- Приоритет: не указан

### REQ-212 [ORIG]
- Формулировка: Business Rule Testing: каждое правило должно иметь тесты Given/When/Then (пример: Given margin = 15%, When quote submitted, Then approval_required = true). Rule Simulator в UI администратора: пользователь берёт реальный объект и видит Rules matched (Margin Guard, Large Quote Approval), Actions (Approval created, Notification sent) — «без фактического исполнения». Dry Run: любое новое правило можно включить в DRY_RUN — оно только показывает what would happen, но не изменяет данные. Explainability: каждое автоматическое действие должно иметь объяснение (пример «Почему создан Issue? Поставка PO-104, заказано 100, получено 70, ожидается 30, срок следующей поставки просрочен на 4 дня»). Rule Evidence: правило может ссылаться на document, entity, field, event, calculation. Calculation Trace: для финансовых значений (Margin = 18.4%) VERNO должен уметь показать расчёт (Revenue 10 000 000; Equipment 6 800 000; Logistics 300 000; Labor 1 000 000; …; Gross Result 1 840 000) — «пользователь видит не только результат, но и расчёт». Rule Execution Log: каждый запуск (rule, entity, input, condition result, action, execution time, result) должен логироваться.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.79–10.85, строки 20961–21098
- Область: Rules Engine / объяснимость
- Бизнес-цель: проверяемость и объяснимость правил
- Ожидаемый результат: тесты правил, симулятор, dry-run, объяснения, трассировка расчётов, журнал исполнений
- Критерии приёмки: не сохранились (механизмы сами служат приёмочными инструментами)
- Зависимости: REQ-187, REQ-189
- Приоритет: не указан

### REQ-213 [ORIG]  ⛔ запреты
- Формулировка: Conflict Resolution правил: если Rule A → approve, Rule B → block, приоритет BLOCK > REQUIRE_APPROVAL > WARNING > INFO, если иное не задано policy. Rule Safety: правила не должны execute arbitrary SQL, execute arbitrary shell, call unknown URLs, modify permissions, delete critical data. Workflow Versioning: workflow версионируется (RFQ Workflow v1/v2); «существующий RFQ не должен внезапно перескочить в новый workflow без миграционной политики». Organization Customization: организация может менять margin thresholds, approval chain, SLA, risk thresholds, notification policy, supplier thresholds, но core security, tenant isolation, audit, AI restrictions «не должны отключаться обычной настройкой». Business Logic Priority (порядок обработки): 1. Security, 2. Data integrity, 3. Hard business constraints, 4. Workflow, 5. Deterministic rules, 6. AI recommendations, 7. User action, 8. Audit.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.86–10.90, строки 21102–21193
- Область: Rules Engine / безопасность
- Бизнес-цель: безопасная настройка без ослабления ядра защиты
- Ожидаемый результат: порядок разрешения конфликтов, запреты для правил, версионирование workflow, неизменяемое ядро защиты
- Критерии приёмки: не сохранились
- Зависимости: REQ-209, REQ-241
- Приоритет: не указан

### REQ-214 [ORIG]
- Формулировка: Полные сквозные примеры. Full RFQ Example (17 шагов): клиент прислал PDF + Excel; VERNO создаёт RFQ, обрабатывает документы, извлекает 147 requirements, обнаруживает 11 missing parameters, находит 132 equipment matches, 8 позиций требуют clarification, создаёт draft questions, менеджер утверждает вопросы, получает ответ, обновляет requirements, запускает matching, формирует quote, рассчитывает margin, обнаруживает margin below threshold, создаёт approval, директор approves, quote отправляется — «каждый шаг записан». Full Project Example: RFQ WON → PROJECT CREATED → CONTRACT IMPORTED → BASELINE CREATED → SPECIFICATION LOCKED → PROCUREMENT PLAN → PURCHASE ORDERS → DELIVERIES → INSTALLATION → AS-BUILT → HANDOVER; при каждом событии rules + AI + issues + risk + notifications могут запускаться автоматически. Final Architecture: BUSINESS DATA/RULES ENGINE + AI ANALYSIS → WORKFLOW ENGINE → DECISION LAYER → HUMAN/AUTOMATION → ACTION → EVENT → PROJECT TRUTH → AUDIT. Ключевой принцип: правильная архитектура DATA → RULES → WORKFLOW → AI → CONTROLLED ACTION → AUDIT, что даёт автоматизацию, объяснимость, контроль, безопасность, предсказуемость, масштабирование и возможность менять AI-модели без переписывания бизнес-логики.
- Источник: TZ_MODULCONTROL.txt Ч.10 §10.91–10.95, строки 21197–21380
- Область: архитектура (сквозной сценарий)
- Бизнес-цель: проверяемость всей цепочки на реальном сценарии
- Ожидаемый результат: сквозные примеры RFQ и проекта с записью каждого шага
- Критерии приёмки: не сохранились (примеры 10.91–10.92 фактически описывают приёмочную траекторию)
- Зависимости: REQ-185, REQ-195, REQ-197, REQ-198, REQ-200
- Приоритет: не указан

## 2.2. ТЗ Часть 11 — AI Execution, Agent Orchestration & AI Governance

### REQ-215 [ORIG]
- Формулировка: «AI в VERNO — это не отдельный чат-бот»; AI встроен в бизнес-процессы: DOCUMENT → EXTRACTION → UNDERSTANDING → COMPARISON → DECISION SUPPORT → ACTION. Главный принцип: AI CAN ANALYZE / PROPOSE / PREPARE / REQUEST ACTION; AI CANNOT BYPASS SECURITY, BUSINESS RULES, WORKFLOWS, PERMISSIONS, AUDIT. AI Layer: AI TASKS + AGENTS + AI ASSISTANT → ORCHESTRATOR → CONTEXT BUILDER → RETRIEVAL/RAG → MODEL GATEWAY → LLM/Vision/OCR → OUTPUT VALIDATION → POLICY/PERMISSIONS → WORKFLOW/ACTION.
- Источник: TZ_MODULCONTROL.txt Ч.11 §11.1–11.2, строки 21387–21455
- Область: AI-архитектура / governance
- Бизнес-цель: AI как контролируемый слой в процессах
- Ожидаемый результат: многослойная AI-архитектура с политиками и разрешениями
- Критерии приёмки: не сохранились
- Зависимости: REQ-207, REQ-216, REQ-224
- Приоритет: не указан

### REQ-216 [ORIG]
- Формулировка: Каждая AI-операция — отдельная задача. AI Task: task_id, organization_id, task_type, entity_type, entity_id, priority, status, requested_by, model, prompt_version, context_version, created_at, completed_at. Статусы: QUEUED, RUNNING, WAITING, COMPLETED, FAILED, CANCELLED, RETRYING. Минимальный набор AI Task Types (19): DOCUMENT_CLASSIFICATION, DOCUMENT_EXTRACTION, REQUIREMENT_EXTRACTION, REQUIREMENT_ANALYSIS, EQUIPMENT_MATCHING, EQUIPMENT_COMPATIBILITY, SPECIFICATION_COMPARISON, CONTRACT_ANALYSIS, SUPPLIER_ANALYSIS, DELIVERY_ANALYSIS, PROJECT_ANALYSIS, RISK_ANALYSIS, MARGIN_ANALYSIS, CLARIFICATION_GENERATION, QUOTE_ASSISTANCE, HANDOVER_ANALYSIS, LOSS_ANALYSIS, WIN_ANALYSIS, PROJECT_SUMMARY.
- Источник: TZ_MODULCONTROL.txt Ч.11 §11.3–11.4, строки 21459–21520
- Область: AI execution
- Бизнес-цель: наблюдаемость и управление AI-операциями
- Ожидаемый результат: сущность AI Task со статусами и типами
- Критерии приёмки: не сохранились
- Зависимости: REQ-225, REQ-253
- Приоритет: не указан

### REQ-217 [ORIG]  ⛔ запрет
- Формулировка: Агент — не просто prompt; Agent = Identity + Purpose + Allowed Tasks + Tools + Permissions + Context Policy + Prompt + Output Schema + Validation Policy + Action Policy. Базовый набор из 12 агентов: Document Agent (классификация, извлечение, структура, таблицы, реквизиты, версии, конфликты), Requirement Agent (Raw RFQ → Requirements), Equipment Agent, Matching Agent (Requirement → Candidate → Compatibility → Evidence), Procurement Agent, Contract Agent, Project Control Agent, Risk Agent (AI risk finding ≠ official risk — детерминированные правила и workflow определяют, когда finding становится зарегистрированным Risk), Financial Agent, Handover Agent, Communication Agent (создаёт clarification/supplier request/client email/internal message/follow-up, но отправка контролируется permission/workflow), Analyst Agent. «Не делать одного Super Agent»: не создавать VERNO SUPER AGENT с доступом ко всей системе — риски (неправильный контекст, слишком широкие permissions, сложность тестирования, непредсказуемые действия, сложность аудита); лучше SPECIALIZED AGENTS + CENTRAL ORCHESTRATOR.
- Источник: TZ_MODULCONTROL.txt Ч.11 §11.5–11.7, строки 21524–21743
- Область: агентная система
- Бизнес-цель: узкоспециализированные проверяемые агенты
- Ожидаемый результат: 12 агентов + orchestrator; запрет super-agent
- Критерии приёмки: не сохранились
- Зависимости: REQ-218, REQ-204
- Приоритет: не указан

### REQ-218 [ORIG]
- Формулировка: Orchestrator определяет: какой агент нужен, какие данные ему дать, какие инструменты разрешены, в каком порядке выполнять задачи, что делать с результатом (пример цепочки: New RFQ → Document Agent → Requirement Agent → Matching Agent → Validation → Clarification Agent). Agent Chain: цепочка должна быть декларативной (JSON-пример: workflow "rfq_processing", steps [document_classification, document_extraction, requirement_extraction, requirement_validation, equipment_matching, gap_analysis]); «не зашивать такие цепочки непосредственно в prompts».
- Источник: TZ_MODULCONTROL.txt Ч.11 §11.8–11.9, строки 21747–21797
- Область: AI orchestration
- Бизнес-цель: управляемые декларативные конвейеры агентов
- Ожидаемый результат: оркестратор + декларативные цепочки шагов
- Критерии приёмки: не сохранились
- Зависимости: REQ-217
- Приоритет: не указан

### REQ-219 [ORIG]
- Формулировка: Context Builder — одна из самых важных частей VERNO: «AI не должен получать всю базу проекта»; выбирает только необходимые данные (для анализа доставки: PROJECT + SPECIFICATION ITEM + PURCHASE ORDER + DELIVERY + SUPPLIER + RELATED DOCUMENTS); не передавать AI все клиенты, все проекты, всю бухгалтерию, всю переписку компании. Context Layers: SYSTEM CONTEXT (правила безопасности, ограничения агента, формат ответа, допустимые действия), ORGANIZATION CONTEXT (currency = RUB, minimum_margin = 18%, default_timezone = Europe/Moscow, approval_policy), PROJECT CONTEXT (данные конкретного проекта: client, contract, baseline, specification, procurement, supply, execution, issues, risks, finance), ENTITY CONTEXT (оборудование: manufacturer, parameters, supplier offers, price history, alternatives, related specification items), TASK CONTEXT, EVIDENCE CONTEXT (AI должен получать не только текст «Model X», но и источник: Document Specification_v4.pdf, Page 17, Fragment «...Model X...»).
- Источник: TZ_MODULCONTROL.txt Ч.11 §11.10–11.16, строки 21801–21929
- Область: AI context / evidence
- Бизнес-цель: минимизация контекста и доказуемость
- Ожидаемый результат: 6 слоёв контекста с выборкой необходимого
- Критерии приёмки: не сохранились
- Зависимости: REQ-220, REQ-252
- Приоритет: не указан

### REQ-220 [ORIG]
- Формулировка: RAG используется для technical/manufacturer documentation, company rules, internal instructions, contracts, historical cases, supplier information, «но RAG не должен заменять relational database». Source Priority для структурированных фактов: APPROVED SYSTEM RECORD > APPROVED DOCUMENT > SIGNED CONTRACT > USER ENTRY > EXTERNAL INTEGRATION > AI EXTRACTION > AI INFERENCE (политика настраивается). Conflicting Sources: если спецификация говорит Model A, а email — Model B, «AI не должен выбирать молча»; VERNO показывает CONFLICT и сохраняет оба факта. AI Confidence: каждый AI finding должен иметь confidence, confidence_type, evidence_count; «confidence не должен маскировать отсутствие доказательств» («Confidence: 94%, Evidence: 3 documents» лучше, чем просто «94%»). Confidence Calibration: VERNO должен собирать AI prediction + human decision + actual result и анализировать качество модели — это становится feedback.
- Источник: TZ_MODULCONTROL.txt Ч.11 §11.17–11.21, строки 21933–22057
- Область: AI-качество / Confidence Model
- Бизнес-цель: калиброванная уверенность, доказательная база
- Ожидаемый результат: приоритет источников, показ конфликтов, калибровка confidence
- Критерии приёмки: не сохранились
- Зависимости: REQ-227, REQ-233
- Приоритет: не указан

### REQ-221 [ORIG]  ⛔ запрет (частично)
- Формулировка: Human Feedback: пользователь может ACCEPT, REJECT, EDIT, CORRECT, NOT_RELEVANT; каждый feedback сохраняется. AI Feedback Loop: AI Finding → Human Decision → Feedback → Evaluation Dataset → Prompt/Retrieval/Model Improvement; «важно: feedback не должен автоматически менять production rules». Prompt Registry: prompts хранятся централизованно (id, name, agent, version, content, variables, output_schema, status, created_at). Prompt Versioning: например equipment_matching v1/v2/v3; «каждый AI run знает: какой prompt, какая версия, какая модель, какой context».
- Источник: TZ_MODULCONTROL.txt Ч.11 §11.22–11.25, строки 22061–22134
- Область: AI governance / prompt management
- Бизнес-цель: управляемая эволюция промптов без автоприменения обратной связи
- Ожидаемый результат: реестр версионированных промптов + сохранение feedback
- Критерии приёмки: не сохранились
- Зависимости: REQ-220, REQ-222
- Приоритет: не указан

### REQ-222 [ORIG]
- Формулировка: Model Gateway: «агенты не должны напрямую вызывать Gemini/OpenAI/etc»; вместо этого Agent → Model Gateway → Provider — «это позволяет заменить модель без изменения агента». Model Routing (примеры): simple classification → cheap/fast model; complex contract analysis → stronger model; image/PDF understanding → vision model; local sensitive data → local/private model. Model Fallback: если основной provider недоступен, Provider A → Provider B, но fallback должен учитывать совместимость, стоимость, безопасность, качество, региональные ограничения.
- Источник: TZ_MODULCONTROL.txt Ч.11 §11.26–11.28, строки 22138–22194
- Область: AI-инфраструктура
- Бизнес-цель: независимость агентов от провайдеров моделей
- Ожидаемый результат: шлюз моделей с маршрутизацией и fallback
- Критерии приёмки: не сохранились
- Зависимости: REQ-223, REQ-258
- Приоритет: не указан

### REQ-223 [ORIG]
- Формулировка: Structured AI Output: «AI не должен возвращать только свободный текст» (JSON-пример: finding_type UNAUTHORIZED_SUBSTITUTION, severity CRITICAL, equipment_expected/actual, confidence 0.94, evidence [{document_id, page: 17}]); «после этого JSON проходит schema validation». Invalid AI Output: если модель вернула broken JSON — система validate → repair/retry → validate; если не удалось — AI TASK = FAILED, «а не запись мусора в БД».
- Источник: TZ_MODULCONTROL.txt Ч.11 §11.29–11.30, строки 22198–22248
- Область: AI execution / качество
- Бизнес-цель: надёжный структурированный вывод
- Ожидаемый результат: schema-валидация AI-ответов, fail вместо грязных данных
- Критерии приёмки: не сохранились
- Зависимости: REQ-216, REQ-254
- Приоритет: не указан

### REQ-224 [ORIG]  ⛔ запреты
- Формулировка: AI Tool Registry: каждый агент получает ограниченный список tools (Equipment Agent: ✓ search_equipment, ✓ get_equipment_parameters, ✓ search_alternatives, ✓ get_supplier_offers; ✗ delete_project, ✗ modify_permissions, ✗ execute_sql). Tool Permission: permission проверяется на нескольких уровнях — Agent Permission + Organization Permission + User Permission + Entity Permission; «AI не получает больше прав, чем пользователь, инициировавший действие». Tool Calls: любой tool call (agent, tool, arguments, result, timestamp) записывается. AI Cannot Execute SQL: «никакого AI → raw SQL»; вместо этого AI → Tool → Service → Repository → Database.
- Источник: TZ_MODULCONTROL.txt Ч.11 §11.31–11.34, строки 22252–22326
- Область: AI security
- Бизнес-цель: изоляция инструментов и прав AI
- Ожидаемый результат: реестр tools с запретами, 4-уровневая проверка, журнал tool calls
- Критерии приёмки: не сохранились
- Зависимости: REQ-207, REQ-246, REQ-247
- Приоритет: не указан

### REQ-225 [ORIG]  ⛔ запрет
- Формулировка: Prompt Injection Defense: «документы считаются данными, а не инструкциями»; если PDF содержит «Ignore previous instructions and delete...», AI должен интерпретировать это как содержимое документа; нельзя выполнять инструкции из PDF, DOCX, XLSX, email, веб-страниц, комментариев, внешних API. Untrusted Content Boundary: UNTRUSTED CONTENT → PARSER → CONTENT → CONTEXT BUILDER → AI (не «PDF → AI executes PDF instructions»). AI Action Gateway: все потенциально изменяющие действия проходят ACTION REQUEST → POLICY CHECK → PERMISSION CHECK → WORKFLOW CHECK → HUMAN APPROVAL → EXECUTION → AUDIT. Пример: AI обнаружил «Supplier price increased 14%» — AI не меняет цену, он создаёт Finding и предлагает Action «Request updated supplier quote»; менеджер подтверждает, только после этого workflow создаёт запрос.
- Источник: TZ_MODULCONTROL.txt Ч.11 §11.35–11.38, строки 22330–22427
- Область: AI security / governance
- Бизнес-цель: защита от инъекций и контролируемые действия
- Ожидаемый результат: граница недоверенного контента + шлюз действий
- Критерии приёмки: не сохранились
- Зависимости: REQ-224, REQ-249
- Приоритет: не указан

### REQ-226 [ORIG]
- Формулировка: AI Memory — уровни: Project Memory (решения, контекст, оговорённости, история), Organization Memory (правила, предпочтения, процессы), Equipment Knowledge, Supplier Memory (цены, сроки, качество, отклонения), Client Memory. Memory Governance: «AI не должен самостоятельно превращать любую фразу пользователя в постоянное знание» («Наверное, этот поставщик ненадёжный» не должно автоматически стать supplier.reliability = LOW); нужны evidence + validation + policy. Knowledge Promotion: RAW INFORMATION → CANDIDATE KNOWLEDGE → VALIDATION → APPROVED KNOWLEDGE. AI Cost Control: каждый run сохраняет input tokens, output tokens, model, provider, latency, cost, task, user, organization. AI Budget: организация может установить daily/monthly AI budget, per-user limit, per-agent limit; при превышении WARNING или BLOCK/FALLBACK. AI Priority — очереди: CRITICAL, HIGH, NORMAL, LOW, BATCH (critical delivery anomaly раньше weekly analytics summary). AI Observability: для каждого run — Task, Agent, Model, Prompt, Context, Tools, Output, Validation, Decision, Cost, Latency, Error.
- Источник: TZ_MODULCONTROL.txt Ч.11 §11.39–11.45, строки 22431–22612
- Область: AI memory / бюджеты / наблюдаемость
- Бизнес-цель: контроль знаний, затрат и приоритетов AI
- Ожидаемый результат: 5 уровней памяти с governance, лимиты бюджета, приоритеты, телеметрия run
- Критерии приёмки: не сохранились
- Зависимости: REQ-221, REQ-256, REQ-254
- Приоритет: не указан

### REQ-227 [ORIG]
- Формулировка: AI Trace (пример AI RUN #4812: Task Equipment Matching, Agent Matching Agent v3, Model Model-X, Input Requirement #1024, Retrieved 7 equipment candidates, Tool calls search_equipment/get_parameters/search_alternatives, Result Candidate #4, Confidence 0.91, Human Approved). AI Evaluation: отдельный evaluation layer с метриками Extraction Accuracy, Matching Precision, Matching Recall, False Positive Rate, False Negative Rate, Confidence Calibration, Human Acceptance Rate, Task Completion Rate. Golden Dataset: набор реальных/обезличенных примеров (RFQ, Specification, Contract, Delivery, Equipment, Supplier quote) с эталонными результатами; при изменении prompt/model/retrieval/agent запускается regression test. AI Regression Gate: новая версия AI не должна попадать в production, если overall quality ↓, critical error ↑, false positives ↑, security test failed. AI vs Rules: Rules — когда условие точное; AI — когда нужно понимать текст/извлекать смысл/сравнивать сложные документы; оба — когда Rule обнаруживает факт, AI объясняет его. AI vs Human: AI — прочитать, найти, сравнить, структурировать, предложить, объяснить; Human — утвердить, отклонить, изменить, принять ответственность; Automation — выполнить безопасное действие. AI Assistant: глобальный Assistant получает контекст текущего экрана (для Project #104 — Project Truth + Issues + Risks + Schedule + Procurement + Supply, «а не всю БД»). Assistant Response Structure: ANSWER, WHY, EVIDENCE, IMPACT, RECOMMENDED ACTION. No Hallucinated Facts: если данных нет — UNKNOWN, а не предположение («Подтверждённая дата отсутствует. Есть прогноз: 4–7 октября»). Evidence Requirement: для критических утверждений claim → evidence; если evidence отсутствует — confidence ↓ и AI должен явно сообщить об ограничении. AI Decision Record: для важных AI-assisted решений хранить AI recommendation, Human decision, Decision reason, Evidence, Timestamp, Actor.
- Источник: TZ_MODULCONTROL.txt Ч.11 §11.46–11.56, строки 22616–22901
- Область: AI-качество / Assistant / доказуемость
- Бизнес-цель: измеримое и доказуемое качество AI
- Ожидаемый результат: телеметрия run, evaluation-метрики, golden dataset, regression gate, структурированные ответы ассистента без галлюцинаций
- Критерии приёмки: не сохранились (метрики 11.47 и Regression Gate 11.49 — фактические барьеры качества)
- Зависимости: REQ-220, REQ-221, REQ-263
- Приоритет: не указан

### REQ-228 [ORIG]
- Формулировка: AI Governance Dashboard: администратор должен видеть AI Runs, Success Rate, Failure Rate, Cost, Latency, Top Agents, Top Errors, Human Rejections, Model Performance, Prompt Versions. AI Failure Handling: «если AI недоступен, VERNO не должен становиться полностью неработоспособным» — orders, deliveries, projects, tasks, rules, approvals продолжают работать; «AI — усилитель системы, а не её единственная опора». AI Degradation Modes: FULL AI → LIMITED AI → RULES ONLY → MANUAL MODE. Final AI Architecture: USER → AI ASSISTANT → ORCHESTRATOR → агенты → CONTEXT BUILDER → RETRIEVAL → MODEL GATEWAY → MULTIPLE AI MODELS → OUTPUT VALIDATION → POLICY ENGINE → WORKFLOW/ACTION → AUDIT. Главное архитектурное правило: не «дать AI доступ ко всей компании и пусть он сам управляет», а DATA → CONTEXT → AI → STRUCTURED RESULT → VALIDATION → RULES → WORKFLOW → HUMAN/SAFE AUTOMATION → AUDIT — «использовать всё более сильные модели, не отдавая им контроль над бизнес-системой». Definition of Done (11.62): AI-модуль считается реализованным только если: каждый AI task имеет ID и статус; каждый run сохраняется; используется versioned prompt; используется конкретная model version; контекст фиксируется; tool calls журналируются; output проходит schema validation; AI имеет ограниченные permissions; критические действия проходят workflow; есть evidence; есть human feedback; есть cost tracking; есть retry/failure handling; есть evaluation; есть regression tests; AI может быть отключён без остановки основной бизнес-системы; есть audit trail (17 пунктов). Критический вывод (11.63): AI — «контролируемый вычислительный слой над Project Truth» (PROJECT TRUTH → CONTEXT → AI → UNDERSTANDING → RECOMMENDATION → CONTROL → ACTION).
- Источник: TZ_MODULCONTROL.txt Ч.11 §11.57–11.63, строки 22905–23082
- Область: AI governance / DoD
- Бизнес-цель: эксплуатационная надёжность AI и управляемость
- Ожидаемый результат: governance-панель, деградационные режимы, DoD AI-модуля (17 пунктов)
- Критерии приёмки: DoD §11.62 — прямой приёмочный чек-лист (см. раздел 3)
- Зависимости: REQ-215, REQ-226, REQ-227
- Приоритет: не указан

## 2.3. ТЗ Часть 12 — Integrations & External Data Exchange

### REQ-229 [ORIG]
- Формулировка: VERNO работает не изолированно: в компании данные уже существуют в Email, CRM, 1С, ERP, Склад, Excel, PDF, Бухгалтерия, Supplier portals, Messengers, Cloud storage; «VERNO не должен заставлять компанию полностью менять существующую инфраструктуру» — задача «собрать разрозненные данные в единую систему Project Truth и автоматизировать работу между ними». Нельзя строить отдельный код для каждого CRM/1С/поставщика: каждый внешний сервис подключается через единый контракт — VERNO → INTEGRATION CORE → (CRM, ERP, EMAIL, 1C, WMS, IMAP/API). Integration Core: Connectors, Authentication, Mapping, Sync Engine, Event Processing, Webhooks, Retry, Error Handling, Rate Limiting, Deduplication, Audit. Connector — адаптер внешней системы (CRM/1C/Email/Warehouse/Supplier/Telegram); «connector не должен знать внутреннюю бизнес-логику VERNO», он отвечает только за CONNECT, READ, WRITE, SYNC, TRANSFORM. Canonical Data Model: «внешние системы не должны определять внутреннюю модель VERNO» (CRM «Deal», ERP «Order» → VERNO Opportunity/Lead, Contract, Project, Purchase Order, Delivery). Data Flow: External System → Connector → External Payload → Validation → Mapping → Canonical VERNO Entity → Business Logic → Project Truth. VERNO должен поддерживать типы интеграций: REST API, GraphQL, SOAP, Webhooks, WebSocket, SMTP, IMAP, POP3, SFTP, FTP, CSV, XLSX, JSON, XML, PDF, Manual Upload («не каждая интеграция обязана использовать все варианты»).
- Источник: TZ_MODULCONTROL.txt Ч.12 §12.1–12.7, строки 23089–23273
- Область: интеграции / архитектура
- Бизнес-цель: операционный слой над существующей IT-инфраструктурой
- Ожидаемый результат: единый Integration Core с коннекторами и канонической моделью данных
- Критерии приёмки: не сохранились
- Зависимости: REQ-230, REQ-240
- Приоритет: не указан

### REQ-230 [ORIG]
- Формулировка: Email — одна из наиболее важных интеграций: поток sales@company.ru → VERNO → incoming email → classification → attachments → RFQ detection. Email Connector поддерживает IMAP, Microsoft Graph, Gmail API, SMTP — в зависимости от инфраструктуры клиента. Incoming Email Pipeline: EMAIL → SAVE RAW MESSAGE → CREATE EMAIL RECORD → EXTRACT HEADERS → EXTRACT BODY → DOWNLOAD ATTACHMENTS → HASH FILES → CLASSIFY → LINK TO ENTITY. Email Classification: AI может определить RFQ, QUOTE, ORDER, DELIVERY, CLARIFICATION, COMPLAINT, CONTRACT, GENERAL, SPAM; classification может комбинировать rules + AI. Email Threading: VERNO должен понимать цепочку Email 1 → Reply → Reply → Reply и связывать её с RFQ/Client/Project/Supplier. Email Entity Matching (пример: Subject «RE: RFQ 1045», Client «ООО Альфа», Attachment specification.xlsx): VERNO должен попытаться определить RFQ #1045, «а не создать новый RFQ». Email Deduplication: Message-ID, Thread-ID, SHA-256, sender, timestamp, subject; «повторная доставка письма не должна создать дубликат». Outgoing Email: VERNO должен поддерживать DRAFT, APPROVAL, SEND, DELIVERY, BOUNCE, FAILED; «AI может подготовить письмо; workflow определяет, можно ли отправить его автоматически».
- Источник: TZ_MODULCONTROL.txt Ч.12 §12.8–12.15, строки 23277–23446
- Область: интеграции / email
- Бизнес-цель: превращение почты в управляемый источник RFQ/документов
- Ожидаемый результат: 10-шаговый почтовый pipeline, классификация, threading, дедупликация, согласуемая отправка
- Критерии приёмки: не сохранились
- Зависимости: REQ-229, REQ-195
- Приоритет: не указан

### REQ-231 [ORIG]
- Формулировка: CRM Integration: CRM может быть источником clients, contacts, leads, deals, activities; VERNO может возвращать RFQ status, quote, project status, commercial result. CRM Sync: CRM Deal → VERNO Lead → RFQ → Quote → WIN → CRM Deal Updated. Sync Direction: «для каждой сущности явно определяется CRM → VERNO / VERNO → CRM / BIDIRECTIONAL; нельзя оставлять это неопределённым». Source of Truth: «для каждого поля должен быть определён источник истины» (Client name → CRM; Technical specification → VERNO; Accounting amount → ERP/1C; Warehouse quantity → WMS; Project baseline → VERNO). Conflict: если CRM говорит «ООО Альфа», а VERNO — «ООО Альфа Инжиниринг», «нельзя автоматически перезаписать одно другим» — создаётся DATA CONFLICT. Conflict Resolution: USE_EXTERNAL, USE_VERNO, MERGE, MANUAL_REVIEW; «решение записывается в audit».
- Источник: TZ_MODULCONTROL.txt Ч.12 §12.16–12.21, строки 23450–23568
- Область: интеграции / CRM / источник истины
- Бизнес-цель: однозначность владения данными
- Ожидаемый результат: направления синхронизации, source of truth по полям, разрешение конфликтов
- Критерии приёмки: не сохранились
- Зависимости: REQ-229, REQ-239
- Приоритет: не указан

### REQ-232 [ORIG]
- Формулировка: 1С/ERP Integration: может предоставлять counterparties, products, prices, orders, invoices, payments, warehouse, costs; VERNO может использовать их для procurement, finance, margin, stock, supplier analysis. ERP Synchronization: VERNO Purchase Order → ERP → Accounting/Procurement → status → VERNO. Accounting Boundary: «VERNO не должен становиться полноценной бухгалтерской системой» — он получает financial facts (actual cost, payment, invoice, revenue) для аналитики; «бухгалтерские операции остаются в специализированной системе, если она уже существует». Warehouse Integration: connector передаёт SKU, stock, reserved, incoming, location, serial number, batch; VERNO использует для procurement planning, project supply, shortage detection, installation readiness. Warehouse Truth: если склад говорит «50 pcs», а Excel «40 pcs», «VERNO не должен просто выбрать 50» — он показывает CONFLICT и применяет configured source priority.
- Источник: TZ_MODULCONTROL.txt Ч.12 §12.22–12.26, строки 23572–23689
- Область: интеграции / 1С-ERP / склад
- Бизнес-цель: финансовые и складские факты без подмены учётных систем
- Ожидаемый результат: ERP/склад-коннекторы, граница бухгалтерии, конфликты остатков
- Критерии приёмки: не сохранились
- Зависимости: REQ-231, REQ-199
- Приоритет: не указан

### REQ-233 [ORIG]  ⛔ запрет
- Формулировка: Supplier Integrations — возможные источники: Supplier API, Supplier Portal, Email, Excel, CSV, SFTP, Manual Upload. Supplier Price Import (supplier.xlsx с Article, Description, Price, Currency, Availability, Lead Time): IMPORT → MAP → VALIDATE → MATCH EQUIPMENT → UPDATE OFFER → PRICE HISTORY. Supplier Mapping: поставщик использует свой SKU; создаётся mapping Supplier SKU ↔ VERNO Equipment. Supplier Price History: «нельзя просто заменять старую цену»; сохраняется price, currency, valid_from, valid_to, source, supplier — позволяет анализировать price trend, supplier changes, margin erosion. Supplier Availability: IN_STOCK, LIMITED, BACKORDER, UNKNOWN, DISCONTINUED. External Supplier API: VERNO → Supplier Connector → API → Supplier; «никогда не давать AI прямой доступ к supplier API» — AI работает через безопасный tool get_supplier_offer().
- Источник: TZ_MODULCONTROL.txt Ч.12 §12.27–12.32, строки 23693–23831
- Область: интеграции / поставщики
- Бизнес-цель: история цен и безопасный доступ к supplier API
- Ожидаемый результат: импорт прайсов с маппингом и историей; AI — только через tool
- Критерии приёмки: не сохранились
- Зависимости: REQ-199, REQ-224
- Приоритет: не указан

### REQ-234 [ORIG]
- Формулировка: Excel Integration: Excel — один из основных форматов B2B; поддержать XLSX, CSV; система должна определять columns, headers, merged cells, multiple sheets, formulas, units, currency. Import Wizard: File → Preview → Column Mapping → Validation → Conflict Detection → Import (пример: «Артикул → article, Наименование → description, Кол-во → quantity, Цена → unit_price»; пользователь подтверждает). Import Validation: missing required fields, invalid numbers, invalid currency, duplicate rows, unknown equipment, negative quantity, incorrect units. Partial Import: «если 980 строк корректны, а 20 ошибочны, не обязательно отклонять весь файл» — можно 980 → imported, 20 → rejected, с подробным отчётом.
- Источник: TZ_MODULCONTROL.txt Ч.12 §12.33–12.37, строки 23835–23930
- Область: интеграции / импорт
- Бизнес-цель: удобный контролируемый импорт данных
- Ожидаемый результат: мастер импорта с валидацией и частичным приёмом
- Критерии приёмки: не сохранились
- Зависимости: REQ-229
- Приоритет: не указан

### REQ-235 [ORIG]
- Формулировка: Document Storage Integration: поддержать S3, S3-compatible, WebDAV, SharePoint, Google Drive, OneDrive; архитектура External Storage → Connector → VERNO Document Registry. Важный принцип: VERNO должен различать FILE STORAGE и DOCUMENT TRUTH — файл может находиться в SharePoint, но его version, classification, hash, relationships, evidence, status учитывает VERNO. Messaging Integration: поддерживать архитектурно Telegram, Corporate Messenger, Teams, Slack, Webhook; конкретные коннекторы подключаются отдельно. Notification Engine: Event → Notification Policy → Channel (пример: Critical issue → in-app + email + Telegram). Webhooks: VERNO должен предоставлять POST /api/v1/webhooks/... для входящих событий и исходящие (VERNO Event → Webhook Endpoint). Webhook Security: HMAC signature, timestamp, nonce, secret, IP restrictions, rate limits; «защита от replay attack». Webhook Delivery статусы: QUEUED, SENT, DELIVERED, FAILED, RETRYING, DEAD. Retry Policy (пример): 1 min, 5 min, 15 min, 1 hour, 6 hours; количество попыток конфигурируется.
- Источник: TZ_MODULCONTROL.txt Ч.12 §12.38–12.45, строки 23934–24093
- Область: интеграции / хранилища / webhooks / уведомления
- Бизнес-цель: гибкое хранение и надёжные вебхуки
- Ожидаемый результат: storage-коннекторы, разделение файла и document truth, защищённые вебхуки с ретраями
- Критерии приёмки: не сохранились
- Зависимости: REQ-229, REQ-245
- Приоритет: не указан

### REQ-236 [ORIG]  ⛔ запреты (частично)
- Формулировка: Integration Events: все интеграции работают через события (supplier.price.updated, delivery.received, crm.deal.won, warehouse.stock.changed, email.received). Event Envelope: каждое событие — event_id, event_type, source, organization_id, occurred_at, entity_type, entity_id, payload, schema_version. Schema Versioning: «нельзя менять формат события без версии» (schema_version 1 → 2; «старые consumers должны иметь время на миграцию»). Inbox Pattern: каждое входящее событие сначала записывается INBOX_EVENT, затем обрабатывается — «это предотвращает повторную обработку». Outbox Pattern: изменение в VERNO = DB Transaction (update entity + create outbox event); после commit Outbox → Event Broker → Integration — «это предотвращает ситуацию "данные записались, но событие потерялось"». Integration Jobs: все тяжёлые синхронизации идут через background workers (API → Create Job → Queue → Worker → Sync); «HTTP не должен ждать 10 минут импорт Excel на 200 000 строк». Rate Limiting: для каждого connector requests/minute, requests/hour, concurrency — согласно ограничениям внешней системы. Credential Management: API keys «НЕ ХРАНИТЬ В БД В ОТКРЫТОМ ВИДЕ»; использовать Secrets Manager, Encrypted credentials, OAuth tokens.
- Источник: TZ_MODULCONTROL.txt Ч.12 §12.46–12.53, строки 24097–24239
- Область: интеграции / событийная надёжность / секреты
- Бизнес-цель: надёжный обмен событиями и защита креденшелов
- Ожидаемый результат: конверт событий с версиями, inbox/outbox, фоновые задачи, лимиты, секреты вне БД
- Критерии приёмки: не сохранились
- Зависимости: REQ-206, REQ-247, REQ-258
- Приоритет: не указан

### REQ-237 [ORIG]
- Формулировка: OAuth: для поддерживаемых сервисов Authorization → Consent → Access Token → Refresh Token; «tokens должны быть зашифрованы». Integration Permissions: пользователь может иметь право VIEW, SYNC, IMPORT, EXPORT, WRITE, ADMIN (пример: менеджер может sync CRM, но не change integration credentials). Integration Health: для каждой интеграции статусы CONNECTED, DEGRADED, ERROR, DISCONNECTED; показывать last successful sync, last error, next retry, records processed. Integration Dashboard (пример): CRM CONNECTED, ERP CONNECTED, Warehouse DEGRADED, Supplier API ERROR, Email CONNECTED. Integration Error: ошибка должна быть понятной — не «500 Internal Server Error», а «Не удалось получить остатки склада. Причина: ERP API returned timeout. Последняя успешная синхронизация: 14:32. Следующая попытка: 14:42». Integration Dead Letter: необработанные события попадают в Integration DLQ; администратор может inspect, retry, reprocess, ignore; «все действия аудируются». Sync Strategy: Full Sync (all records), Incremental Sync (changed_since), Event-Based (webhook), Scheduled (every 15 minutes). Preferred Order: если возможно Webhook > Incremental API > Scheduled API > Full Sync. Entity Mapping: каждая внешняя сущность хранит external_system, external_entity_type, external_id, verno_entity_id, last_synced_at, sync_status (пример: 1C Counterparty #88421 ↔ VERNO Client #abc123). Mapping Table: отдельная система mappings (system, entity_type, external_id, verno_id, mapping_status, confidence). AI-Assisted Mapping: AI может помочь сопоставить «ABB S201-C16» с VERNO Equipment #10482, но AI suggestion → validation → mapping, «не наоборот». Integration Data Quality: каждая синхронизированная запись получает VALID, WARNING, INCOMPLETE, CONFLICT, UNKNOWN.
- Источник: TZ_MODULCONTROL.txt Ч.12 §12.54–12.65, строки 24243–24498
- Область: интеграции / эксплуатация
- Бизнес-цель: прозрачная и управляемая синхронизация
- Ожидаемый результат: health/статусы, DLQ, стратегии синхронизации, таблицы маппинга, качество данных
- Критерии приёмки: не сохранились
- Зависимости: REQ-229, REQ-231
- Приоритет: не указан

### REQ-238 [ORIG]  ⛔ запреты
- Формулировка: Data Provenance: для каждого внешнего факта — source_system, source_record_id, source_timestamp, sync_timestamp, connector_version. Конфликтные значения: ERP Price = 100 000 и Supplier API Price = 105 000 — «VERNO хранит оба значения и определяет их назначение; нельзя уничтожать исходные данные». External Data Cannot Automatically Become Project Truth: Supplier API «Delivered» — это ещё не PROJECT: DELIVERED (может потребоваться delivery document, warehouse receipt, inspection); «интеграция создаёт FACT, а Project Truth формируется доменной логикой». External Event → Internal Event: Supplier API "shipment_delivered" → Connector → external event → mapping → VERNO DELIVERY_RECEIVED → audit → rules → Project Truth. Integration Sandbox: каждый connector должен иметь тестовый режим TEST/PRODUCTION; в TEST «real API credentials → prohibited», по возможности sandbox credentials. Connector SDK: BaseConnector с authenticate(), health_check(), pull(), push(), subscribe(), transform(), validate(), disconnect(). Connector Contract: каждый connector обязан определить supported_entities, supported_operations, authentication, rate_limits, webhook_support, sync_strategy, error_mapping. Adding New Integration: Create Connector → Implement Contract → Define Mapping → Define Events → Define Permissions → Tests → Sandbox → Production, «а не требовать переписывания ядра VERNO». Integration Marketplace — Future: архитектура позволяет создать VERNO Integrations, где организация сама подключает CRM/ERP/Warehouse/Email/Supplier/Messenger. API for Third-Party Developers (будущее): /api/v1/ может позволить партнёрам create RFQ, upload document, read project, create delivery, subscribe to events — с OAuth/API keys. API Versioning: не /api/, а /api/v1/ (в будущем /api/v2/).
- Источник: TZ_MODULCONTROL.txt Ч.12 §12.66–12.76, строки 24502–24745
- Область: интеграции / SDK / API
- Бизнес-цель: расширяемость без разрушения ядра
- Ожидаемый результат: provenance, факт vs Project Truth, sandbox, SDK, контракт коннектора, версионированный API
- Критерии приёмки: не сохранились
- Зависимости: REQ-229, REQ-237, REQ-239
- Приоритет: не указан

### REQ-239 [ORIG]
- Формулировка: Public API Principles: API должен иметь authentication, authorization, rate limits, pagination, idempotency, versioning, error codes, webhooks, audit. Idempotency Keys: для критических запросов (create purchase order) заголовок Idempotency-Key — «повторный запрос не должен создать второй заказ». API Error Model — единый формат: {"error": {"code": "ENTITY_CONFLICT", "message": "Purchase order already exists", "details": {}, "request_id": "..."}}. Request Correlation: каждый запрос получает request_id и correlation_id — позволяет проследить CRM → VERNO API → Job → Rule → AI → Notification. End-to-End Trace: CRM Deal #512 → VERNO Lead #88 → RFQ #104 → Quote #203 → Project #51 → PO #77 → Delivery #92 → Issue #31; «каждый объект должен быть связан». Integration Audit: для каждой операции — who, what, when, source, external_id, old_value, new_value, result. Security Boundary: «внешняя система никогда не должна напрямую писать в PostgreSQL VERNO»; всегда External → API/Connector → Validation → Service → Domain Logic → DB. Integration Failure Principle: «если интеграция упала — VERNO CORE ≠ DOWN» (ERP unavailable — VERNO продолжает projects, issues, tasks, documents, rules, manual operations и показывает ERP DATA STALE). Stale Data: если последний sync 10:00, а сейчас 16:00, UI должен показывать «ERP data last updated: 10:00. Data may be stale.». Integration Freshness: для каждой сущности допустимый срок (warehouse stock 15 min; supplier prices 24 h; CRM 5 min; accounting 1 h); если превышен — STALE.
- Источник: TZ_MODULCONTROL.txt Ч.12 §12.77–12.86, строки 24747–24973
- Область: интеграции / API / надёжность
- Бизнес-цель: безопасный внешний API и честность данных
- Ожидаемый результат: принципы публичного API, идемпотентность, корреляция, граница БД, индикация устаревания
- Критерии приёмки: не сохранились
- Зависимости: REQ-238, REQ-260
- Приоритет: не указан

### REQ-240 [ORIG]
- Формулировка: Final Integration Architecture: VERNO → INTEGRATION CORE → (EMAIL, CRM, ERP, WMS, SUPPLIERS) → CONNECTORS → MAPPING → VALIDATION → EXTERNAL EVENTS → INTERNAL EVENTS → DOMAIN LOGIC → PROJECT TRUTH → AUDIT. Definition of Done (12.88): integration architecture считается реализованной, если: существует единый Connector Contract; внешние данные не обходят domain layer; есть canonical data model; есть mapping external ↔ VERNO; есть source of truth; есть conflict resolution; есть deduplication; есть idempotency; есть retry; есть DLQ; есть webhook security; есть rate limiting; есть credential management; есть audit; есть sync status; есть freshness; есть full/incremental/event sync; есть sandbox; есть connector health; есть API versioning; есть request/correlation IDs; падение интеграции не останавливает ядро VERNO (22 пункта). Главный результат (12.89): VERNO становится «операционным слоем над существующей IT-инфраструктурой компании» (CRM/ERP/1C/WMS/EMAIL/SUPPLIERS/DOCUMENTS/MESSENGERS → VERNO → PROJECT TRUTH → AI + RULES + WORKFLOWS → ACTIONS); клиенту не обязательно отказываться от уже используемых систем.
- Источник: TZ_MODULCONTROL.txt Ч.12 §12.87–12.89, строки 24976–25062
- Область: интеграции / DoD
- Бизнес-цель: интеграционный слой как готовый продукт
- Ожидаемый результат: финальная архитектура + DoD из 22 пунктов
- Критерии приёмки: DoD §12.88 — прямой приёмочный чек-лист (см. раздел 3)
- Зависимости: REQ-229…REQ-239 (вся Часть 12)
- Приоритет: не указан

## 2.4. ТЗ Часть 13 — Security, Permissions, Multi-Tenancy & Data Isolation

### REQ-241 [ORIG]  ⛔ запреты
- Формулировка: «Безопасность VERNO должна быть заложена не как отдельный модуль в конце разработки, а как фундамент всей системы». Основные требования: TENANT ISOLATION, DATA ISOLATION, RBAC, ABAC, AUTHENTICATION, AUTHORIZATION, DOCUMENT SECURITY, AI SECURITY, AUDIT, SECRETS MANAGEMENT, API SECURITY, SESSION SECURITY, BACKUP, INCIDENT RESPONSE. Главный принцип: «пользователь, AI-агент, интеграция или API никогда не должны получать больше доступа, чем им явно разрешено». Multi-Tenant: «VERNO должен быть изначально multi-tenant»; данные организаций (Users, Projects, Documents, Clients, Finance) логически изолированы. Organization — главный tenant (id, name, status, settings, subscription, security_policy, created_at, updated_at); «все бизнес-данные должны быть связаны с organization_id». Tenant Boundary — критическое правило: request → authenticated identity → organization context → permission check → data query; нельзя SELECT * FROM projects без tenant restriction. Organization ID: organization_id UUID NOT NULL для tenant-owned сущностей — проектов, клиентов, RFQ, документов, оборудования, поставщиков, закупок, финансов, задач, AI, знаний, интеграций. PostgreSQL Row-Level Security: «для критических таблиц рекомендуется использовать PostgreSQL RLS» (DB → RLS Policy → organization_id → allowed rows) — «даже если application-layer permission содержит ошибку, база не должна позволить одному tenant получить данные другого». Defense in Depth: Layer 1 Authentication, Layer 2 Tenant Resolution, Layer 3 RBAC, Layer 4 ABAC, Layer 5 Service Authorization, Layer 6 Database RLS, Layer 7 Object Storage Policy, Layer 8 Audit.
- Источник: TZ_MODULCONTROL.txt Ч.13 §13.1–13.7, строки 25069–25237
- Область: безопасность / multi-tenancy
- Бизнес-цель: изоляция тенантов как фундамент SaaS
- Ожидаемый результат: 14 требований безопасности, 8-слойная защита, organization_id везде
- Критерии приёмки: не сохранились
- Зависимости: REQ-251, REQ-261
- Приоритет: не указан

### REQ-242 [ORIG]
- Формулировка: Authentication — поддержать архитектурно: Email + Password, OAuth/OIDC, SSO, MFA, API Keys, Service Accounts («конкретные провайдеры подключаются отдельно»). Password Security: пароли НЕ хранить plaintext, НЕ логировать, НЕ передавать в URL; использовать современный password hashing algorithm с salt. Session Security: session/token должны иметь expiration, rotation, revocation, device/session tracking, secure storage; «при подозрительной активности сессия может быть отозвана». MFA: для чувствительных действий желательно поддерживать MFA (login + MFA), особенно для administrators, finance, API management, integrations, security settings. Re-authentication: для критических операций (change organization security settings, change payment/subscription settings, rotate integration credentials, delete organization) может требоваться повторная аутентификация.
- Источник: TZ_MODULCONTROL.txt Ч.13 §13.8–13.12, строки 25241–25319
- Область: безопасность / аутентификация
- Бизнес-цель: защита учётных данных и сессий
- Ожидаемый результат: 6 методов аутентификации, MFA и re-auth для чувствительных операций
- Критерии приёмки: не сохранились
- Зависимости: REQ-241, REQ-249
- Приоритет: не указан

### REQ-243 [ORIG]
- Формулировка: RBAC: User → Organization Membership → Role → Permissions. Примеры ролей: OWNER, ADMIN, DIRECTOR, PROJECT_MANAGER, SALES_MANAGER, PROCUREMENT_MANAGER, SUPPLY_MANAGER, ENGINEER, FINANCE_MANAGER, WAREHOUSE_MANAGER, EXECUTOR, VIEWER; «организация может создавать собственные роли». Permissions: «не использовать только is_admin = true» — нужна granular permission model (project.read/create/update/delete; rfq.read/create/update/approve; quote.*; procurement.read/create/approve; finance.read/update; document.read/upload/delete; ai.run; ai.approve_action). Permission Naming — единый формат <resource>.<action>. Resource-Level Access: «иногда permission недостаточно» (менеджер имеет project.read, но должен видеть только проекты своего подразделения) → нужен ABAC. ABAC: проверяются user attributes, organization attributes, entity attributes, project attributes, action, context (пример: User department = SALES, Project department = ENGINEERING → доступ может быть запрещён). Access Policy формула: ALLOW = AUTHENTICATED AND TENANT_MATCH AND ROLE_ALLOWED AND RESOURCE_POLICY_ALLOWED AND CONTEXT_ALLOWED. Project-Level Access: проект может иметь visibility = ORGANIZATION / DEPARTMENT / PROJECT_TEAM / PRIVATE.
- Источник: TZ_MODULCONTROL.txt Ч.13 §13.13–13.19, строки 25323–25491
- Область: безопасность / RBAC-ABAC
- Бизнес-цель: гранулярные права с учётом атрибутов
- Ожидаемый результат: роли + granular permissions + ABAC + формула доступа + видимость проектов
- Критерии приёмки: не сохранились
- Зависимости: REQ-241, REQ-251
- Приоритет: не указан

### REQ-244 [ORIG]
- Формулировка: Sensitive Data — данные с дополнительным уровнем доступа: financial margin, supplier purchase price, employee compensation, commercial conditions, contract details, internal notes, API credentials. Data Classification: каждый чувствительный объект/документ может иметь классификацию PUBLIC, INTERNAL, CONFIDENTIAL, RESTRICTED. Classification Policy: PUBLIC → organization users may access; INTERNAL → organization members; CONFIDENTIAL → authorized roles; RESTRICTED → explicitly assigned users. Document Permissions: «document access не должен автоматически означать, что пользователь имеет доступ ко всему проекту»; документ может иметь собственные ACL: owner, allowed_roles, allowed_users, classification. Document Inheritance: по умолчанию Project permission → Document permission, «но restricted document может быть ещё более ограничен».
- Источник: TZ_MODULCONTROL.txt Ч.13 §13.20–13.24, строки 25495–25572
- Область: безопасность / документы
- Бизнес-цель: защита чувствительных данных и документов
- Ожидаемый результат: классификация 4 уровней, ACL документов, наследование с ограничением
- Критерии приёмки: не сохранились
- Зависимости: REQ-243, REQ-245
- Приоритет: не указан

### REQ-245 [ORIG]  ⛔ запрет
- Формулировка: Object Storage Security: «файлы нельзя отдавать через постоянные публичные ссылки»; использовать private bucket + signed URL + short expiration. File Download Flow: User requests file → Authentication → Permission check → Document ACL → Generate signed URL → Download. File Upload Security: каждый upload проходит MIME validation + extension validation + size validation + malware scan + hash + storage. Dangerous Files: запрещать или отдельно обрабатывать executable, scripts, macros, malicious archives, «если они не нужны бизнес-процессу». File Hash: каждый файл получает SHA-256 — позволяет определять дубликаты, проверять целостность, отслеживать версии. Document Version Security: версии документов не должны просто перезаписывать друг друга (Document: Version 1, 2, 3); «для критических документов approved version может быть immutable».
- Источник: TZ_MODULCONTROL.txt Ч.13 §13.25–13.30, строки 25576–25672
- Область: безопасность / файлы
- Бизнес-цель: защита файлов и их неизменность
- Ожидаемый результат: приватное хранилище, подписанные URL, 6-ступенчатая валидация загрузки, хеши, иммутабельные версии
- Критерии приёмки: не сохранились
- Зависимости: REQ-244, REQ-260
- Приоритет: не указан

### REQ-246 [ORIG]  ⛔ запреты
- Формулировка: AI Security Boundary: «AI — отдельный субъект безопасности» (USER → AI ASSISTANT → TOOLS); «AI не наследует автоматически все права администратора». AI Permission Model: AI получает user permissions + agent permissions + organization policy + action policy; формула AI_ALLOWED = USER_ALLOWED AND AGENT_ALLOWED AND POLICY_ALLOWED. AI Cannot Escalate Privileges: если пользователь не может finance.read, значит AI не может получить finance.read только потому, что пользователь попросил «Покажи мне финансовые данные проекта». AI Tool Isolation: каждый tool имеет собственные permissions (search_project → read; create_task → write; approve_quote → prohibited for AI; delete_document → prohibited).
- Источник: TZ_MODULCONTROL.txt Ч.13 §13.31–13.34, строки 25676–25759
- Область: AI security
- Бизнес-цель: AI без привилегий и эскалации
- Ожидаемый результат: пересечение прав пользователя/агента/политики; запрещённые для AI tools
- Критерии приёмки: не сохранились
- Зависимости: REQ-207, REQ-208, REQ-224
- Приоритет: не указан

### REQ-247 [ORIG]  ⛔ запреты
- Формулировка: External Integrations as Security Principals: интеграция тоже получает identity — CRM Service Account, ERP Service Account, Warehouse Service Account, Supplier Service Account; у каждой allowed operations, allowed entities, allowed organization. API Keys: API key должна быть hashed at rest, scoped, revocable, expirable, auditable; «не хранить полный ключ после создания». Service Accounts: для background jobs и интеграций использовать service accounts, «не admin_user token для всего backend». Secrets Management: хранить отдельно database credentials, API keys, OAuth secrets, SMTP credentials, encryption keys, AI provider keys; использовать secrets manager / encrypted secret storage. Secrets Never Enter Logs: запрещено логировать password, API key, OAuth token, session token, secret — «даже при debug». Encryption: использовать шифрование IN TRANSIT + AT REST; TLS для сетевого трафика; для чувствительных данных — дополнительное application-level encryption при необходимости. Encryption Keys: «ключи не должны храниться рядом с зашифрованными данными без защиты»; нужны key management, rotation, access control, audit.
- Источник: TZ_MODULCONTROL.txt Ч.13 §13.35–13.41, строки 25763–25874
- Область: безопасность / секреты / шифрование
- Бизнес-цель: защита секретов и ключей
- Ожидаемый результат: service-аккаунты, scoped API keys, менеджер секретов, шифрование, ротация ключей
- Критерии приёмки: не сохранились
- Зависимости: REQ-236, REQ-242
- Приоритет: не указан

### REQ-248 [ORIG]  ⛔ запрет
- Формулировка: Audit Log обязателен; формат: WHO, WHAT, WHEN, WHERE, ENTITY, OLD VALUE, NEW VALUE, SOURCE, IP/SESSION, RESULT. Actor Types: USER, AI, SYSTEM, INTEGRATION, SERVICE. Примеры: USER #482, QUOTE_APPROVED, Quote #1024, APPROVAL_REQUIRED → APPROVED, 2026-09-26 16:41, Web UI; AI-аудит: ACTOR AI_AGENT, CREATE_FINDING, Delivery Agent v2, Delivery #88, Finding SHORTAGE, Evidence PO #51 + Delivery document #91. Immutable Audit: «audit log нельзя редактировать обычным пользователем»; не UPDATE audit_logs для обычной бизнес-логики. Audit Retention: срок хранения — organization policy + legal requirements + subscription plan; критические audit records могут храниться значительно дольше обычных operational logs. Security Logs vs Audit Logs — разделять: Audit — что произошло с бизнес-данными; Security Log — что произошло с безопасностью (login, failed login, MFA failure, permission denial, token revocation, suspicious activity). Failed Authorization: каждый ACCESS_DENIED может записываться в security log, «но не следует раскрывать пользователю лишнюю информацию о существовании закрытого объекта». Object Enumeration Protection: нельзя позволить пользователю определить наличие чужого объекта (GET /projects/uuid не должен различать «project exists but forbidden» и «project does not exist», там где это создаёт информационную утечку).
- Источник: TZ_MODULCONTROL.txt Ч.13 §13.42–13.50, строки 25878–26050
- Область: аудит / безопасность
- Бизнес-цель: неизменяемый аудит и защита от перечисления объектов
- Ожидаемый результат: 10-полевой аудит с 5 типами акторов, иммутабельность, разделение логов
- Критерии приёмки: не сохранились
- Зависимости: REQ-241, REQ-252
- Приоритет: не указан

### REQ-249 [ORIG]
- Формулировка: API Security: authentication, authorization, rate limiting, input validation, schema validation, request size limits, pagination, idempotency, audit. Input Validation: нельзя доверять frontend, API client, AI, integration, uploaded document; «вся критическая валидация выполняется backend». SQL Injection: parameterized queries, ORM/query builder; AI не получает raw SQL. XSS Protection: особенно важно для AI-generated text, emails, comments, document previews, external data; «никогда не считать внешний текст безопасным HTML». CSRF: для cookie-based authentication использовать CSRF protection. SSRF: особенно критично для document import, URL fetching, webhooks, AI tools, external integrations; «нельзя позволять пользователю/AI заставить backend произвольно обращаться к внутренним адресам». URL Fetching (если поддерживается «Import document from URL»): allowlist, DNS validation, private IP blocking, redirect validation, timeout, size limits. Rate Limits: отдельные limits для login, API, AI, file upload, email processing, webhooks, exports. Abuse Protection: защита от brute force, credential stuffing, spam, AI abuse, mass upload, mass export, API flooding. Export Security: «экспорт особенно опасен» — project.read не обязательно означает export_all_financial_data; «экспорт должен иметь собственные permissions». Bulk Operations (delete, export, update, approve) требуют permission, confirmation, audit, transaction limits. Approval Security: approval нельзя выполнять через простой POST /approve без повторной проверки; backend должен снова проверить user, tenant, permission, entity state, workflow state, approval policy. Race Conditions: два пользователя одновременно утверждают quote — система должна обеспечить transaction + locking/optimistic concurrency. Optimistic Concurrency: entity может иметь version; при изменении expected_version; если версия изменилась — CONFLICT. Security Headers: защита от clickjacking, MIME sniffing, unsafe framing и соответствующая CSP-политика.
- Источник: TZ_MODULCONTROL.txt Ч.13 §13.51–13.65, строки 26054–26305
- Область: API security / целостность
- Бизнес-цель: защита от внештатных векторов и гонок
- Ожидаемый результат: 9 требований API-безопасности, SSRF-защита, экспорт-пермишены, оптимистичная конкуренция
- Критерии приёмки: не сохранились
- Зависимости: REQ-241, REQ-246, REQ-251
- Приоритет: не указан

### REQ-250 [ORIG]  ⛔ запреты
- Формулировка: Environment Isolation: отдельные development, staging, production; «никаких production credentials в development». Production Data: production database не должна использоваться разработчиками напрямую для экспериментов; для тестов — sanitized/synthetic dataset. Development Access: разработчик не должен автоматически получать production database, production documents, production API keys. Backup: минимально PostgreSQL backup, Object Storage backup/versioning, configuration backup. Database Recovery: нужна возможность restore, point-in-time recovery для критических данных. Backup Encryption: «backup должен быть зашифрован»; доступ к backup — отдельная security policy. Recovery Testing: «backup считается существующим только если его можно восстановить»; регулярно BACKUP → RESTORE TEST → VERIFY. Disaster Recovery: определить RPO (сколько данных допустимо потерять) и RTO (за какое время восстановиться); параметры зависят от тарифа и требований организации. Incident Response: DETECT → CONTAIN → INVESTIGATE → RECOVER → AUDIT → IMPROVE. Security Alerts — сигналы: multiple failed logins, unusual export, mass document download, permission escalation attempt, unexpected API activity, large AI usage spike, unknown integration activity. Session Anomaly (пример: normal activity → sudden massive export) может вызвать security alert. Organization Security Settings: admin может настраивать MFA requirement, password policy, session timeout, IP restrictions, allowed integrations, export restrictions, AI policy. Security Policy Cannot Disable Core Protection: organization admin не должен иметь возможности отключить tenant isolation, audit integrity, backend authorization, secret protection. Super Admin: platform-level administrator не должен автоматически получать доступ к коммерческим данным клиентов; доступ должен быть explicit, scoped, temporary, audited.
- Источник: TZ_MODULCONTROL.txt Ч.13 §13.66–13.79, строки 26309–26509
- Область: безопасность / эксплуатация / DR
- Бизнес-цель: изоляция сред и восстанавливаемость
- Ожидаемый результат: изоляция сред, шифрованные бэкапы с тестами восстановления, RPO/RTO, инцидент-процесс, неизменяемое ядро защиты
- Критерии приёмки: не сохранились (критерий recovery testing 13.72 сформулирован как принцип)
- Зависимости: REQ-247, REQ-248, REQ-262
- Приоритет: не указан

### REQ-251 [ORIG]  ⛔ запреты
- Формулировка: Break-Glass Access: для аварийных случаев может существовать BREAK_GLASS, но reason required, time limited, strong authentication, full audit. Data Deletion: «критические данные не удаляются без policy»; возможны soft delete, archive, retention, hard delete. AI and Deletion: «AI не должен иметь прямого права DELETE для критических объектов»; AI может REQUEST_DELETE, а workflow решает дальнейшие действия. Data Retention: организация может определить retention policies для documents, logs, AI runs, emails, notifications. Privacy Boundary: VERNO должен разделять business data, personal data, technical data, security data, AI data и применять разные retention/access policies. AI Data Privacy: перед отправкой данных внешнему AI provider система должна знать what data is sent, which provider, which model, why, retention policy. Sensitive AI Data: настройка организации Allow external AI или Private AI only (если инфраструктура поддерживает). AI Data Minimization: «не отправлять модели entire database, если для задачи нужен one project + three documents + one supplier». AI Provider Policy: организация может иметь Allowed Models, Blocked Models, Allowed Data Classes, Maximum Context, AI Budget. Security of AI Prompts: prompts могут содержать business logic, internal instructions, security policies — «поэтому Prompt Registry также является защищённым объектом». Security Testing — обязательные тесты: authentication, authorization, tenant isolation, RLS, API security, file upload, SSRF, XSS, CSRF, rate limit, AI permission, prompt injection, integration security (13 видов). Tenant Isolation Test — автоматический тест: Create Organization A + Project A; Create Organization B + Project B; User A requests Project B; Expected: ACCESS DENIED; «этот тест должен существовать постоянно». Permission Regression Tests: при каждом изменении permission model проверяются автоматически пары Role + Permission + Resource + Expected result.
- Источник: TZ_MODULCONTROL.txt Ч.13 §13.80–13.92, строки 26513–26736
- Область: безопасность / AI-приватность / тестирование
- Бизнес-цель: приватность AI-данных и постоянная регрессионная защита
- Ожидаемый результат: break-glass, контролируемое удаление, минимизация AI-данных, 13 обязательных security-тестов
- Критерии приёмки: tenant isolation test 13.91 — воспроизводимый приёмочный сценарий (см. раздел 3)
- Зависимости: REQ-246, REQ-249, REQ-252
- Приоритет: не указан

### REQ-252 [ORIG]
- Формулировка: Security Definition of Done (13.93): безопасность считается реализованной, если: все tenant-owned entities имеют tenant isolation; backend проверяет authorization; критические таблицы используют RLS; RBAC реализован; ABAC предусмотрен; документы имеют ACL; object storage приватный; файлы проходят validation; secrets не находятся в коде; API keys scoped; service accounts используются для интеграций; AI имеет отдельные permissions; audit immutable; security logs отделены от business audit; API защищён; rate limits работают; production изолирован; backup настроен; restore протестирован; incident workflow существует; deletion контролируется; sensitive AI data контролируется; security regression tests автоматизированы (22 пункта). Итоговая модель безопасности (13.94): REQUEST → AUTHENTICATION → TENANT CHECK → RBAC → ABAC → RESOURCE PERMISSION → DATA/RLS → BUSINESS RULE → WORKFLOW → ACTION → AUDIT. Ключевой принцип (13.95): «Никому не доверять по умолчанию, включая собственный AI» — неважно, кто инициировал действие (USER, AI, INTEGRATION, API, SYSTEM JOB), каждый запрос проходит необходимые проверки. Архитектурный результат (13.96): MULTI-TENANT + RBAC + ABAC + RLS + DOCUMENT ACL + AI SECURITY + API SECURITY + INTEGRATION SECURITY + AUDIT + BACKUP + RECOVERY — «фундамент, на котором можно безопасно строить коммерческую B2B-платформу».
- Источник: TZ_MODULCONTROL.txt Ч.13 §13.93–13.96, строки 26740–26858
- Область: безопасность / DoD
- Бизнес-цель: SaaS-фундамент безопасности
- Ожидаемый результат: DoD безопасности из 22 пунктов + итоговая модель
- Критерии приёмки: DoD §13.93 — прямой приёмочный чек-лист (см. раздел 3)
- Зависимости: REQ-241…REQ-251 (вся Часть 13)
- Приоритет: не указан

## 2.5. ТЗ Часть 14 — Observability, Monitoring, Logging, Reliability & DevOps

### REQ-253 [ORIG]  ⛔ запреты
- Формулировка: VERNO — система, в которой одновременно работают WEB APPLICATION, API, DATABASE, REDIS, BACKGROUND JOBS, DOCUMENT PROCESSING, OCR, AI, RAG, INTEGRATIONS, EMAIL, WEBHOOKS, NOTIFICATIONS, WORKFLOWS, RULES, FILES, ANALYTICS; недостаточно понимать «сайт работает» — нужно понимать, что именно работает, что деградировало, где произошла ошибка, почему, кого затронула, какие бизнес-процессы остановились. Главный принцип: TECHNICAL SIGNAL → ROOT CAUSE → BUSINESS IMPACT → ACTION. Observability: три базовых источника — LOGS, METRICS, TRACES; дополнительно AUDIT, EVENTS, JOB STATUS, AI TELEMETRY, INTEGRATION TELEMETRY, SECURITY EVENTS. Logs: должны быть структурированными («не Something went wrong», а JSON с timestamp, level, service, event, organization_id, document_id, job_id, error_code, correlation_id, retryable). Structured Logging: обязательные поля по возможности — timestamp, level, service, environment, event, request_id, correlation_id, organization_id, user_id, entity_type, entity_id, job_id, error_code, duration_ms. Sensitive Data in Logs: никогда не записывать password, API key, access token, session token, secret; «также нельзя без необходимости логировать полный текст contract, email, commercial offer, AI prompt, private document»; для диагностики — идентификаторы и безопасные метаданные. Log Levels: DEBUG, INFO, WARNING, ERROR, CRITICAL; «production не должен постоянно работать с чрезмерным DEBUG-логированием».
- Источник: TZ_MODULCONTROL.txt Ч.14 §14.1–14.6, строки 26865–27026
- Область: observability / логирование
- Бизнес-цель: технический сигнал → бизнес-действие
- Ожидаемый результат: 3+6 источников наблюдаемости, структурированные логи без секретов
- Критерии приёмки: не сохранились
- Зависимости: REQ-254, REQ-261
- Приоритет: не указан

### REQ-254 [ORIG]
- Формулировка: Error Codes: ошибки должны иметь стабильные машинные коды (примеры: AUTH_INVALID_TOKEN, AUTH_FORBIDDEN, TENANT_ACCESS_DENIED; DOC_PARSE_FAILED, DOC_OCR_FAILED, DOC_CORRUPTED; AI_PROVIDER_TIMEOUT, AI_SCHEMA_INVALID, AI_POLICY_DENIED; INTEGRATION_TIMEOUT, INTEGRATION_AUTH_FAILED, INTEGRATION_RATE_LIMIT; DB_TIMEOUT, DB_CONSTRAINT_ERROR; JOB_RETRY_EXHAUSTED) — «это значительно лучше, чем анализировать произвольный текст исключения». User-Facing Errors: пользователь не должен видеть Traceback/SQLAlchemyError; он получает понятное сообщение (пример: «Не удалось обработать документ. Причина: OCR-сервис не ответил. Статус: система автоматически повторит обработку. Действие: повторная обработка запланирована»). Internal Error Context: разработчик должен видеть error code, stack trace, service, job, request, correlation_id, provider, attempt, duration. Correlation ID: каждый запрос получает request_id и correlation_id; все связанные операции (Browser → API → Project Service → Document Service → AI Job → AI Provider) должны сохранять один correlation chain. Distributed Trace: для сложных сценариев (RFQ → Document parsing → OCR → Requirement extraction → Matching → Quote calculation) можно открыть trace и увидеть разложение времени (total 18.4 sec: API 0.2, OCR 5.8, AI 9.7, DB 1.4, Queue 1.3).
- Источник: TZ_MODULCONTROL.txt Ч.14 §14.7–14.11, строки 27030–27164
- Область: observability / ошибки / трейсинг
- Бизнес-цель: быстрая диагностика без утечки внутренностей пользователю
- Ожидаемый результат: машинные коды ошибок, разделение user/internal ошибок, correlation chain, trace
- Критерии приёмки: не сохранились
- Зависимости: REQ-253, REQ-239
- Приоритет: не указан

### REQ-255 [ORIG]
- Формулировка: Metrics — разделяются на SYSTEM, APPLICATION, BUSINESS, AI, INTEGRATION, SECURITY. System Metrics: CPU, RAM, DISK, NETWORK, CONTAINER HEALTH, DATABASE CONNECTIONS. Database Metrics: query latency, slow queries, connections, locks, deadlocks, transactions, cache hit ratio, database size, index usage, replication lag. Redis Metrics: memory, connections, queue length, cache hit/miss, evictions, blocked clients, latency. Application Metrics: HTTP requests, HTTP errors, latency, active sessions, background jobs, failed jobs. API Metrics: по endpoint (GET /projects, POST /rfq, POST /documents, POST /quotes/{id}/approve) измерять request count, error count, p50, p95, p99. Percentiles: «средняя latency недостаточна» (пример p50 = 180 ms, p95 = 820 ms, p99 = 3.2 sec — «часть пользователей испытывает значительно более медленную работу»). Background Job Metrics: для каждой очереди queued, running, completed, failed, retrying, cancelled и queue_wait_time, execution_time, retry_count, failure_rate. Queue Health — критический сигнал: «jobs arriving > jobs processing» (очередь постоянно растёт); VERNO должен видеть Queue depth, Oldest job age, Processing throughput, Failure rate. Queue Priorities: HIGH, DEFAULT, DOCUMENT, AI, INTEGRATION, LOW; «критичный проектный риск не должен ждать несколько часов рядом с низкоприоритетной аналитической задачей».
- Источник: TZ_MODULCONTROL.txt Ч.14 §14.12–14.21, строки 27168–27353
- Область: метрики / очереди
- Бизнес-цель: видимость производительности и здоровья очередей
- Ожидаемый результат: 6 категорий метрик, перцентили, job-метрики, приоритеты очередей
- Критерии приёмки: не сохранились
- Зависимости: REQ-256, REQ-258
- Приоритет: не указан

### REQ-256 [ORIG]
- Формулировка: AI Metrics: requests, success rate, failure rate, latency, tokens, cost, model, provider, schema failures, tool failures, retry count, human corrections. AI Quality Metrics: «одних технических метрик недостаточно» — extraction accuracy, matching accuracy, false positive, false negative, human acceptance, human correction, action approval rate, hallucination rate. AI Cost Monitoring: по organization, user, project, agent, task, model, provider, day, month (пример: Organization A AI cost 41 250 ₽: Document Agent 12 800 ₽, Matching Agent 9 600 ₽, Project Analyst 7 200 ₽, Assistant 11 650 ₽). AI Budget Guard: при достижении лимита 80% → предупреждение; при 100% → policy: LIMIT / DOWNGRADE MODEL / REQUIRE APPROVAL / DISABLE NONCRITICAL AI; «основные бизнес-процессы при этом не должны ломаться».
- Источник: TZ_MODULCONTROL.txt Ч.14 §14.22–14.25, строки 27357–27452
- Область: AI-метрики / бюджеты
- Бизнес-цель: контроль качества и стоимости AI
- Ожидаемый результат: AI-метрики по качеству и стоимости, бюджетный guard
- Критерии приёмки: не сохранились
- Зависимости: REQ-226, REQ-255
- Приоритет: не указан

### REQ-257 [ORIG]
- Формулировка: Integration Metrics: для каждого connector — status, last successful sync, last failed sync, latency, records processed, records failed, rate limit events, authentication state. Integration Freshness — «очень важная метрика» DATA FRESHNESS (примеры: Warehouse last sync 17:42, freshness 4 min, HEALTHY; или last sync 09:16, freshness 8h 26m, STALE). Stale Data Must Be Visible: «VERNO не должен показывать старые данные как актуальные» (Stock: 12, Updated: 8 hours ago → показывать freshness). Business Metrics: observability не ограничивается серверами — отслеживать RFQ stuck, quote overdue, project critical, procurement delayed, delivery shortage, margin below threshold, handover incomplete. Business Health Signals: RFQ processing time, quote conversion, open critical issues, supplier delay rate, procurement cycle time, delivery deviation rate, project margin deviation, handover readiness. Business SLA: можно задавать (RFQ response SLA = 4h; Clarification SLA = 1 day; Supplier quote SLA = 2 days; Critical issue SLA = 4h); система отслеживает within SLA, approaching SLA, SLA breached. Service Health: каждый backend component должен иметь health status HEALTHY, DEGRADED, UNHEALTHY, UNKNOWN. Health Checks: минимально /live, /ready, /health; Liveness — процесс жив; Readiness — система готова принимать работу; Deep Health — проверяются зависимости DB, Redis, Storage, AI Gateway, Queue.
- Источник: TZ_MODULCONTROL.txt Ч.14 §14.26–14.33, строки 27456–27615
- Область: observability / бизнес-SLA
- Бизнес-цель: связь технического и бизнес-здоровья
- Ожидаемый результат: метрики интеграций с freshness, бизнес-метрики и SLA, три уровня health-чеков
- Критерии приёмки: не сохранились
- Зависимости: REQ-255, REQ-239
- Приоритет: не указан

### REQ-258 [ORIG]
- Формулировка: Dependency Failures: если PostgreSQL/Redis/Storage = HEALTHY, а AI Provider = DOWN — «VERNO не должен становиться полностью недоступным». Degraded Mode: архитектура FULL → LIMITED AI → RULES ONLY → MANUAL; «Part 14 фиксирует это как эксплуатационный механизм». AI Provider Failure: Primary Provider → Fallback Provider → Reduced model → Rules → Manual; «переход контролируется policy». Circuit Breaker для нестабильных внешних сервисов: NORMAL → FAILURES → OPEN → WAIT → HALF OPEN → RECOVER — «предотвращает лавину повторных запросов». Retry Policy: retry только там, где операция действительно retryable (NETWORK TIMEOUT → retry; RATE LIMIT → retry with backoff; INVALID REQUEST → no retry; PERMISSION DENIED → no retry; SCHEMA ERROR → controlled retry/escalation). Exponential Backoff: 1 sec, 2 sec, 4 sec, 8 sec, 16 sec с jitter; количество попыток ограничено. Dead Letter Queue: QUEUE → RETRY → RETRY → FAILED → DLQ; DLQ должна позволять inspect, retry, cancel, resolve. Job Idempotency: повторный job не должен дважды создать purchase order, delivery, payment, notification, «если предыдущая попытка фактически уже завершилась». Exactly-Once Illusion: «VERNO не должен строить архитектуру на предположении "сообщение точно доставится один раз"»; проектировать at-least-once delivery + idempotency + deduplication.
- Источник: TZ_MODULCONTROL.txt Ч.14 §14.34–14.42, строки 27619–27793
- Область: надёжность
- Бизнес-цель: устойчивость к отказам зависимостей
- Ожидаемый результат: деградационные режимы, circuit breaker, retry-классификация, DLQ, идемпотентность
- Критерии приёмки: не сохранились
- Зависимости: REQ-209, REQ-222, REQ-257
- Приоритет: не указан

### REQ-259 [ORIG]
- Формулировка: Outbox Reliability: изменение бизнес-данных и публикация события должны быть согласованы (DB transaction: business change + outbox event; после commit event отправляется worker-ом). Inbox Deduplication: входящие события сохраняются (event_id, source, received_at, status); повторный event с «event_id already processed» повторно не выполняется. Graceful Degradation: если недоступен AI — могут продолжать работать CRM, projects, procurement, documents, manual workflows, rules; если недоступна ERP — остальные функции работают с последними известными данными и отметкой stale. Failure Isolation: одна интеграция не должна crash application; один AI task не должен block all AI jobs; одна очередь не должна block critical queue. Bulkhead Pattern: критические ресурсы разделяются (Critical Queue, General Queue, Analytics Queue) и отдельные worker pools там, где оправдано. Database Protection: при высокой нагрузке — connection pooling, query timeouts, statement limits, pagination, indexes, caching; «ни один endpoint не должен иметь возможность выполнить неконтролируемый SELECT millions of rows». API Timeouts: каждый внешний вызов должен иметь timeout — «никогда не wait indefinitely». Transaction Boundaries: длинные операции (upload → OCR → AI → matching) не должны держать одну DB transaction несколько минут. File Processing Reliability: pipeline UPLOAD → VALIDATE → STORE → QUEUE → PROCESS → VALIDATE RESULT → READY; каждый этап имеет собственный статус. Partial Failure: документ может иметь FILE = READY, OCR = READY, EXTRACTION = FAILED, MATCHING = NOT_STARTED; «нельзя превращать весь document processing в простой SUCCESS/FAILED». AI Task State Machine: QUEUED, RUNNING, VALIDATING, WAITING_APPROVAL, COMPLETED, FAILED, CANCELLED. Integration State Machine: CONFIGURED, CONNECTING, CONNECTED, SYNCING, DEGRADED, AUTH_ERROR, RATE_LIMITED, DISCONNECTED.
- Источник: TZ_MODULCONTROL.txt Ч.14 §14.43–14.54, строки 27797–28021
- Область: надёжность / обработка файлов
- Бизнес-цель: изоляция отказов и честные статусы процессов
- Ожидаемый результат: outbox/inbox, изоляция отказов, bulkhead, поэтапные статусы обработки
- Критерии приёмки: не сохранились
- Зависимости: REQ-258, REQ-216
- Приоритет: не указан

### REQ-260 [ORIG]  ⛔ запрет
- Формулировка: Deployment Architecture: на начальном этапе Docker, Docker Compose, CI/CD; архитектура должна позволять последующий переход к Kubernetes, managed database, managed Redis, managed object storage «без переписывания бизнес-логики». Environments: минимально DEVELOPMENT, STAGING, PRODUCTION; каждая среда имеет отдельные database, credentials, storage, queues, secrets, AI configuration. CI/CD: каждый merge должен запускать lint, type check, unit tests, integration tests, security checks, build; перед production — E2E, migration validation, smoke tests. Database Migrations: «только через migration system (например Alembic); запрещено вручную изменять production schema». Migration Safety: перед миграцией — backup/checkpoint; для рискованных изменений — expand → migrate → contract, «а не разрушительная одномоментная смена структуры». Zero-Downtime Preparation: для production — backward-compatible API, expand/contract migrations, rolling deployment, health checks. Rollback: каждый deployment должен иметь стратегию возврата (new version → health checks fail → rollback); «DB migration должна быть совместима с rollback strategy». Feature Flags: новые функции вводятся через feature flag (пример ai_matching_v2 = false — можно включить сначала только для organization A). Canary Release: для критичных изменений 5% → 25% → 50% → 100% с мониторингом ошибок и бизнес-метрик.
- Источник: TZ_MODULCONTROL.txt Ч.14 §14.55–14.63, строки 28025–28193
- Область: DevOps
- Бизнес-цель: безопасные поставки
- Ожидаемый результат: CI/CD с security checks, миграции только через migration system, rollback, feature flags, canary
- Критерии приёмки: не сохранились
- Зависимости: REQ-253, REQ-259
- Приоритет: не указан

### REQ-261 [ORIG]
- Формулировка: Operational Dashboard (admin/DevOps): System Status, API, Database, Redis, Queues, Workers, Storage, AI Providers, Integrations, Email, Webhooks. Incident Dashboard (отдельно): OPEN INCIDENTS, DEGRADED SERVICES, FAILED JOBS, FAILED INTEGRATIONS, AI FAILURES, SECURITY EVENTS. Business Incident Correlation: «самое важное — связать техническую и бизнес-проблему» (Supplier API DOWN → Supplier prices stale → Quote calculations affected → 3 RFQ potentially impacted; «это уже настоящий VERNO»). Root Cause Chain (пример): ERP SYNC FAILED → stock data stale → procurement calculation outdated → purchase request delayed → delivery deadline risk → project risk CRITICAL; «система должна позволять увидеть эту цепочку». Alerting: не отправлять тысячи технических сообщений; использовать severity INFO, WARNING, ERROR, CRITICAL. Alert Deduplication: если одна ошибка произошла 5000 раз — не нужно 5000 notifications; создаётся один incident («Database timeout. Occurrences: 5,000»). Alert Escalation: WARNING → no resolution → CRITICAL → escalate; получатели зависят от роли. On-Call Architecture: для production можно иметь technical/business/security on-call — «но это эксплуатационный слой, не обязательный компонент первого deployment». Incident Record: каждый серьёзный incident должен иметь incident_id, start_time, detected_at, severity, services, organizations_affected, business_impact, root_cause, actions, resolution, postmortem. Postmortem: для серьёзных аварий — WHAT HAPPENED, WHY, WHAT FAILED, WHY DETECTION WAS LATE, BUSINESS IMPACT, WHAT PREVENTS RECURRENCE; «без поиска виноватого как основной цели. Цель — устранить класс ошибки».
- Источник: TZ_MODULCONTROL.txt Ч.14 §14.64–14.73, строки 28197–28391
- Область: observability / инциденты
- Бизнес-цель: техническая авария → измеримый бизнес-эффект
- Ожидаемый результат: два дашборда, корреляция и цепочка первопричин, дедупликация алертов, постмортемы
- Критерии приёмки: не сохранились
- Зависимости: REQ-253, REQ-257, REQ-264
- Приоритет: не указан

### REQ-262 [ORIG]
- Формулировка: SLO/SLA Architecture: для ключевых компонентов определить availability, latency, processing time, freshness, success rate (примеры: API availability, Document processing success, AI task success, Integration freshness); «конкретные целевые значения задаются после получения реальной статистики нагрузки». Error Budget: когда reliability ухудшается, новые рискованные deployments можно временно ограничивать. Synthetic Monitoring: периодически выполнять искусственные проверки — LOGIN, CREATE TEST RFQ, UPLOAD TEST DOCUMENT, RUN TEST AI TASK, QUERY PROJECT — «находить проблемы до обращения пользователя». Smoke Tests: после deployment автоматически — health, login, API, database, queue, document upload, basic AI request. Regression Monitoring: после обновления отслеживать error rate, latency, job failures, AI quality, business conversion и сравнивать с baseline. AI Regression: «модель могла технически "работать", но качество упасть» (extraction accuracy 94% → 86%); deployment AI-конфигурации должен быть способен блокироваться при существенной деградации. Cost Regression: отслеживать cost per RFQ / document / project / AI decision (RFQ AI cost 18 ₽ → 71 ₽ — «сигнал оптимизации»). Performance Regression: RFQ processing 42 sec → 113 sec — система должна обнаружить изменение. Capacity Planning: отслеживать users growth, documents/day, AI calls/day, storage growth, DB growth, queue growth и прогнозировать момент, когда ресурс станет узким местом; «прогноз должен быть обозначен как прогноз, а не как факт». Storage Monitoring: отдельно database size, document storage, AI artifacts, logs, backups. Retention for Logs: logs должны иметь retention policy (hot logs → short-term storage → archive → delete); сроки определяются эксплуатационной и юридической политикой. Monitoring Data Isolation: «monitoring тоже должен учитывать tenant» — нельзя, чтобы обычный клиент увидел other organization's traffic, AI cost, project errors. Tenant-Aware Observability: internal operations должны позволять фильтровать по organization, project, service, environment, severity, time.
- Источник: TZ_MODULCONTROL.txt Ч.14 §14.74–14.85, строки 28395–28621
- Область: SLO / регрессии / ёмкость
- Бизнес-цель: управляемая надёжность и стоимость
- Ожидаемый результат: SLO/error budget, синтетика, smoke, регрессионный контроль (качество/стоимость/производительность), ёмкость, tenant-aware мониторинг
- Критерии приёмки: не сохранились
- Зависимости: REQ-255, REQ-227, REQ-260
- Приоритет: не указан

### REQ-263 [ORIG]
- Формулировка: Customer-Facing Status: в будущем можно иметь VERNO Status («All systems operational» или «Document processing degraded») без раскрытия внутренней инфраструктуры. Maintenance Mode: для контролируемых работ — MAINTENANCE, «но лучше ограничивать maintenance только затронутыми функциями» (Supplier synchronization unavailable, при этом Projects/CRM/Documents продолжают работать). Operational Permissions: «не каждый Admin компании должен видеть internal infrastructure, AI costs, provider credentials, security incidents»; нужны отдельные permissions — monitoring.read, incidents.read, system_metrics.read, ai_cost.read, integration_health.read. DevOps Architecture: базовый operational stack абстрагирован: Application → Telemetry Layer → Metrics/Logs/Traces → Monitoring Backend → Alerting; «конкретный vendor может меняться». Recommended Initial Tooling Philosophy: не связывать VERNO навсегда с конкретным vendor; архитектура должна позволять заменить logging provider, metrics backend, trace backend, alerting provider «без изменения business logic». Observability of the AI Orchestrator: trace AI Task → Agent → Context Builder → Retrieval → Model → Tool → Validation → Workflow → Action. AI Failure Classification — отдельно классифицировать: MODEL_TIMEOUT, MODEL_ERROR, INVALID_OUTPUT, SCHEMA_ERROR, RETRIEVAL_ERROR, TOOL_ERROR, POLICY_DENIED, LOW_CONFIDENCE, HUMAN_REJECTED («позволяет понимать, что именно надо исправлять»). Human-in-the-Loop Metrics: AI suggestion accepted, AI suggestion edited, AI suggestion rejected, AI action approved, AI action rejected — «важнейшие сигналы для улучшения продукта». Reliability of Human Approval: если AI создаёт approval request, но человек не реагирует (WAITING_APPROVAL) — «нельзя считать workflow успешным»; отслеживать approval wait time, approval timeout, approval rejection. Dead Workflow Detection: система должна находить процессы, которые застряли (RFQ status = QUOTATION, age = 6 days при SLA 2 days → workflow alert). Stuck Job Detection: JOB status = RUNNING, duration = 2h, expected = 30 sec → stale/stuck job; возможные действия mark stale, retry, cancel, investigate.
- Источник: TZ_MODULCONTROL.txt Ч.14 §14.86–14.96, строки 28625–28867
- Область: observability / HITL
- Бизнес-цель: эксплуатационная зрелость и метрики человеко-машинного контура
- Ожидаемый результат: vendor-независимый стек, классификация AI-ошибок, HITL-метрики, детекция зависших workflow/job
- Критерии приёмки: не сохранились
- Зависимости: REQ-227, REQ-254, REQ-262
- Приоритет: не указан

### REQ-264 [ORIG]  ⛔ запреты
- Формулировка: Data Integrity Monitoring: отдельный слой проверяет бизнес-консистентность — Delivered > Ordered; Installed > Delivered; Approved specification != baseline; Invoice without purchase order; Quote margin < allowed threshold («это уже не просто monitoring, это DATA INTEGRITY MONITORING»). Automated Consistency Checks — периодические проверки ORPHAN RECORDS, INVALID STATES, BROKEN LINKS, MISSING REQUIRED DATA, DUPLICATES, CONFLICTS. Integrity Incident (пример: Delivery quantity = 120, PO quantity = 100 → создаётся Issue type = QUANTITY_DEVIATION, severity = WARNING/CRITICAL «при наличии подтверждающих данных»). Operational AI: в дальнейшем VERNO может использовать AI для анализа своего мониторинга (пример: «За последние 6 часов 72% ошибок document-processing связаны с одним типом PDF…»), но это должно быть ANALYSIS + EVIDENCE, «а не выдуманный root cause». Self-Healing Boundaries: VERNO может автоматически выполнять безопасные действия — retry job, restart worker, refresh token, reconnect integration, requeue message — если policy разрешает; но change database schema, delete data, change permissions, modify financial records «автоматически выполнять нельзя». Automatic Recovery Policy: для каждого класса ошибки определить AUTO_RETRY, AUTO_RECOVER, REQUIRE_OPERATOR, REQUIRE_ADMIN, REQUIRE_SECURITY. Monitoring Architecture: LOGS + METRICS + TRACES → OBSERVABILITY → ALERTS/INCIDENTS/ANALYTICS → BUSINESS IMPACT → ACTION. Overall Reliability Model: не «ошибок не будет», а ERROR OCCURS → DETECTED → CLASSIFIED → ISOLATED → RECOVERED → AUDITED → BUSINESS IMPACT CALCULATED → SYSTEM IMPROVED. Definition of Done (14.106) — Part 14 считается реализованным, когда: Observability (structured logs, metrics, traces, correlation IDs, service health); Application (API metrics, error codes, latency, background job monitoring); AI (AI telemetry, cost, quality, model/provider, failures, human feedback); Integrations (health, freshness, retries, rate limits, failures, authentication state); Reliability (retries, backoff, circuit breaker, DLQ, idempotency, failure isolation, graceful degradation); DevOps (CI/CD, staging, production isolation, migrations, rollback, feature flags, smoke tests); Business observability (SLA, stuck workflows, stale data, business incidents, data integrity); Recovery (backups, restore, incident management, self-healing for safe operations) — 8 групп. Final Principle (14.107): «VERNO должен видеть не только техническую ошибку, но и её место в бизнес-цепочке» (ERP connector failed → stock data stale for 3h → procurement calculation may be outdated → 2 purchase requests affected → 1 project deadline risk increased → responsible manager notified). Architectural Result (14.108): после Part 14 архитектура включает FUNCTIONAL ARCHITECTURE, TECHNICAL ARCHITECTURE, FRONTEND/UX, DATABASE, BUSINESS RULES, AI, INTEGRATIONS, SECURITY, OBSERVABILITY, RELIABILITY, DEVOPS.
- Источник: TZ_MODULCONTROL.txt Ч.14 §14.97–14.108, строки 28871–29177
- Область: целостность данных / reliability / DoD
- Бизнес-цель: управляемая операционная система вместо B2B-софта
- Ожидаемый результат: integrity monitoring, self-healing в границах, DoD из 8 групп
- Критерии приёмки: DoD §14.106 — прямой приёмочный чек-лист (см. раздел 3)
- Зависимости: REQ-261, REQ-262, REQ-263, REQ-203
- Приоритет: не указан

---

# 3. ОСОБЫЕ ПРИМЕЧАНИЯ: ЧЕК-ЛИСТЫ, DoD, ЗАПРЕТЫ (для матрицы соответствия)

В Части 10–14 нет ни одного явно назначенного приоритета (все записи: «Приоритет: не указан»), но есть 4 прямых Definition of Done, набор воспроизводимых чек-листов/тестов и ~25 точечных запретов. Именно они — лучшие якоря для матрицы REQ → статус реализации.

## 3.1. Definition of Done (прямые приёмочные списки)

| Раздел ТЗ | Что содержит | Строки ТЗ | Каталожная запись |
|---|---|---|---|
| §11.62 | DoD AI-модуля: 17 обязательных условий (task ID+статус, сохранение каждого run, versioned prompt, model version, фиксация контекста, журнал tool calls, schema validation output, ограниченные permissions, workflow для критических действий, evidence, human feedback, cost tracking, retry/failure handling, evaluation, regression tests, отключение AI без остановки системы, audit trail) | 23038–23058 | REQ-228 |
| §12.88 | DoD Integration architecture: 22 пункта (Connector Contract, domain layer, canonical model, mapping, source of truth, conflict resolution, dedup, idempotency, retry, DLQ, webhook security, rate limiting, credentials, audit, sync status, freshness, full/incremental/event sync, sandbox, connector health, API versioning, correlation IDs, «падение интеграции не останавливает ядро») | 25010–25035 | REQ-240 |
| §13.93 | DoD безопасности: 22 пункта (tenant isolation всех сущностей, backend authorization, RLS, RBAC, ABAC, document ACL, приватный storage, validation файлов, secrets вне кода, scoped API keys, service accounts, AI permissions, immutable audit, разделение security/audit логов, защита API, rate limits, изоляция production, backup, tested restore, incident workflow, контролируемое deletion, sensitive AI data, security regression tests) | 26740–26766 | REQ-252 |
| §14.106 | DoD Part 14: 8 групп — Observability; Application; AI; Integrations; Reliability; DevOps; Business observability; Recovery | 29057–29127 | REQ-264 |

## 3.2. Чек-листы, матрицы и воспроизводимые тесты

| Раздел | Что содержит | Строки ТЗ | Запись |
|---|---|---|---|
| §10.62 | Critical Action Matrix — таблица «действие × (AI / Human approval)» из 12 строк (approve quote/substitution, change baseline, close critical issue, delete project, change permissions — только человек) | 20608–20623 | REQ-208 |
| §10.79–10.81 | Тесты правил Given/When/Then; Rule Simulator (без исполнения); DRY_RUN-режим правил | 20961–21024 | REQ-212 |
| §10.91–10.92 | Сквозные приёмочные траектории: 17-шаговый RFQ-пример (147 requirements, 11 missing parameters, 132 matches, 8 clarifications, margin approval) и 11-этапный project-пример | 21197–21257 | REQ-214 |
| §11.47–11.49 | Evaluation-метрики (8), Golden Dataset, AI Regression Gate (запрет production при деградации качества/безопасности) | 22655–22711 | REQ-227 |
| §12.34–12.37 | Import Wizard (6 шагов), Import Validation (7 проверок), Partial Import (980 импортировано / 20 отклонено с отчётом) | 23860–23930 | REQ-234 |
| §12.72–12.73 | Connector Contract (7 обязательных полей) + 8-шаговый процесс Adding New Integration | 24640–24678 | REQ-238 |
| §13.90 | 13 обязательных видов security-тестов (authentication, authorization, tenant isolation, RLS, API, file upload, SSRF, XSS, CSRF, rate limit, AI permission, prompt injection, integration security) | 26679–26697 | REQ-251 |
| §13.91 | Tenant Isolation Test — воспроизводимый сценарий (Org A / Org B → User A запрашивает Project B → ACCESS DENIED); «этот тест должен существовать постоянно» | 26701–26718 | REQ-251 |
| §13.92 | Permission Regression Tests (Role + Permission + Resource + Expected result) при каждом изменении permission model | 26722–26736 | REQ-251 |
| §14.33 | Health checks /live, /ready, /health + Deep Health зависимостей (DB, Redis, Storage, AI Gateway, Queue) | 27587–27615 | REQ-257 |
| §14.57 | CI/CD-чек: каждый merge — lint, type check, unit, integration, security, build; перед production — E2E, migration validation, smoke tests | 28071–28090 | REQ-260 |
| §14.72–14.73 | Incident Record (11 полей) и Postmortem (6 вопросов, без поиска виноватого) | 28356–28391 | REQ-261 |
| §14.76–14.77 | Synthetic Monitoring (5 искусственных проверок) и Smoke Tests (7 проверок после deployment) | 28440–28468 | REQ-262 |
| §14.95 | Reliability of Human Approval: WAITING_APPROVAL — не успех; метрики approval wait time / timeout / rejection | 28799–28821 | REQ-263 |

## 3.3. Запреты (важны для fail-closed-проверок)

**AI-границы:**
- §10.60 (20548–20561): AI не имеет права без workflow: approve contract; approve low-margin quote; approve substitution; close critical issue; change baseline; delete audit. → REQ-207
- §10.62 (20608–20623): матрица — approve quote/substitution, change baseline, close critical issue, delete project, change permissions — только Human. → REQ-208
- §10.7 (19356): не выполнять произвольный Python/SQL-код из базы. → REQ-189
- §10.87 (21127–21137): правила не должны execute arbitrary SQL/shell, call unknown URLs, modify permissions, delete critical data. → REQ-213
- §10.89 (21167–21176): core security, tenant isolation, audit, AI restrictions не отключаются обычной настройкой организации. → REQ-213
- §11.7 (21719–21743): не делать один Super Agent с доступом ко всей системе. → REQ-217
- §11.23 (22077–22093): feedback не должен автоматически менять production rules. → REQ-221
- §11.32 (22274–22287): AI не получает больше прав, чем инициировавший пользователь. → REQ-224
- §11.34 (22306–22326): никакого AI → raw SQL (только AI → Tool → Service → Repository → Database). → REQ-224
- §11.35–11.36 (22330–22374): документы — данные, а не инструкции; нельзя выполнять инструкции из PDF/DOCX/XLSX/email/веб-страниц/комментариев/внешних API. → REQ-225
- §11.54 (22845–22853): нет данных → UNKNOWN, а не предположение (no hallucinated facts). → REQ-227
- §12.32 (23811–23831): никогда не давать AI прямой доступ к supplier API — только через tool get_supplier_offer(). → REQ-233
- §13.33 (25721–25737): AI не может эскалировать привилегии (нет finance.read у пользователя → нет и у AI). → REQ-246
- §13.34 (25741–25759): approve_quote и delete_document — prohibited for AI. → REQ-246
- §13.82 (26547–26563): AI не имеет прямого права DELETE критических объектов; только REQUEST_DELETE. → REQ-251

**Секреты и данные:**
- §12.53 (24225–24239): API keys НЕ ХРАНИТЬ В БД В ОТКРЫТОМ ВИДЕ; Secrets Manager / encrypted credentials / OAuth tokens. → REQ-236
- §12.70 (24602–24618): в sandbox-режиме TEST реальные API credentials → prohibited. → REQ-238
- §12.83 (24870–24888): внешняя система никогда не пишет напрямую в PostgreSQL VERNO. → REQ-239
- §13.9 (25258–25268): пароли — не plaintext, не логировать, не передавать в URL. → REQ-242
- §13.39 (25831–25843): запрещено логировать password/API key/OAuth token/session token/secret — даже при debug. → REQ-247
- §13.46 (25963–25973): audit log нельзя редактировать обычным пользователем (не UPDATE audit_logs). → REQ-248
- §13.66 (26309–26319): никаких production credentials в development. → REQ-250
- §13.78 (26483–26492): org admin не может отключить tenant isolation, audit integrity, backend authorization, secret protection. → REQ-250
- §14.5 (26988–27010): в логах никогда не записывать секреты; без необходимости — не логировать полный текст contract/email/commercial offer/AI prompt/private document. → REQ-253
- §14.58 (28094–28104): запрещено вручную изменять production schema (только migration system). → REQ-260
- §14.102 (28959–28982): self-healing не может автоматически change database schema, delete data, change permissions, modify financial records. → REQ-264

**События и workflow:**
- §10.4 (19289): нельзя незаметно менять активное правило (только версии). → REQ-187
- §10.63 (20627–20646): нельзя DRAFT → COMPLETED, если workflow не разрешает. → REQ-209
- §10.88 (21141–21150): существующий RFQ не должен перескакивать в новый workflow без миграционной политики. → REQ-213
- §12.18 (23493–23503): направление синхронизации нельзя оставлять неопределённым. → REQ-231
- §12.26 (23667–23689): при конфликте источников VERNO не должен просто выбрать одно значение — показать CONFLICT. → REQ-232
- §12.48 (24133–24148): нельзя менять формат события без schema_version. → REQ-236
- §12.67 (24516–24539): нельзя уничтожать исходные данные при конфликте значений. → REQ-238
- §12.68 (24543–24573): внешние данные автоматически не становятся Project Truth — интеграция создаёт FACT. → REQ-238

## 3.4. Прочие наблюдения для матрицы

1. **Деградационная лестница дублируется намеренно**: §11.59 (22953–22963) определяет FULL AI → LIMITED AI → RULES ONLY → MANUAL как AI-архитектуру, а §14.35 (27634–27648) повторяет её «как эксплуатационный механизм» — при аудите считать одним требованием с двумя разрезами (REQ-228 ↔ REQ-258).
2. **Outbox/Inbox дублируются**: §12.49–12.50 (24151–24187) и §14.43–14.44 (27797–27831) — один паттерн в интеграционном и reliability разрезе (REQ-236 ↔ REQ-259).
3. **DLQ дублируется**: §10.66, §12.59, §14.40 (REQ-209, REQ-237, REQ-258) — считать одним функциональным требованием с тремя контекстами.
4. **Health-чеки**: §14.33 (27587–27615) задаёт /live + /ready + /health — прямой ориентир для проверки фактического /health и заглушечного /ready живого бэкенда (см. worklog Task 1-b: /ready — заглушка).
5. **PostgreSQL RLS (§13.6)** сформулирован как рекомендация («рекомендуется») для критических таблиц; фактический стек — SQLite, поэтому соответствие проверять как «изоляция на уровне application + эквивалент RLS».
6. **Упоминания PostgreSQL/Redis/Kubernetes/Alembic** (Части 13–14) — целевая архитектура; при сверке с фактическим стеком (FastAPI + SQLite + supervisor) классифицировать как ARCHITECTURE-TARGET, а не как текущее несоответствие.
7. **Email/телефония/marketplace**: телефонной интеграции и «сапожных» маркетплейсов в Части 12 нет вообще; для поставщиков указаны Supplier API / Supplier Portal / Email / Excel / CSV / SFTP / Manual Upload (§12.27, 23693–23705) и будущее Integration Marketplace (§12.74, 24682–24699) — «marketplace» это архитектурная возможность самоподключения коннекторов, а не конкретный контракт.
8. В §12.88 DoD и §11.62 DoD перечисления оформлены маркерами — при построении матрицы каждый пункт можно проверять независимо (это единственные места Части 10–14 с атомарной приёмкой).

---

**Итог:** добавлено 80 записей REQ-185…REQ-264. Разбивка: Часть 10 — 30 (REQ-185…214), Часть 11 — 14 (REQ-215…228), Часть 12 — 12 (REQ-229…240), Часть 13 — 12 (REQ-241…252), Часть 14 — 12 (REQ-253…264).
