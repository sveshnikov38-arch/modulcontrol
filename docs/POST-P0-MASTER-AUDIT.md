# POST-P0 MASTER AUDIT — MODULCONTROL

Дата аудита: 2026-10-07. Режим: **AUDIT ONLY** (ни одного изменения кода/данных/миграций/UI; только чтение кода, БД, логов, read-only API-пробы, запуск двух существующих тест-скриптов).

Метод: 7 независимых аудиторских проходов (workflow/pre-sale/post-sale/AI&Truth/ops&security/infra&testing/UI) + live-трассировка проекта PRJ-2025-0031 через API. Каждый статус подтверждён либо реальным поведением (код-путь + данные), либо реальным отсутствием.

Статусы: VERIFIED / IMPLEMENTED / PARTIAL / MISSING / CONFLICT / NOT VERIFIED / TECHNICAL DEBT. Проценты не используются.

---

## A. EXECUTIVE SUMMARY

**Что MODULCONTROL есть на самом деле после P0:**

Это система с **реальным детерминированным ядром контроля поставки** и **прототипным интеллектуальным слоем**.

1. **Ядро, которое работает по-настоящему** (код-путь + живые данные + smoke 230/230 PASSED, e2e P0-7 ALL PASSED — оба прогона выполнены в ходе аудита):
   - Pre-sale фрагмент: документ → требования → матчинг → КП → расчёт маржи → Margin Guard → override-процедура → pre-send checklist.
   - Post-sale ядро: договор/проект → baseline → спецификация → потребность (Demand Engine) → закупка → заказ → поставка → Delivery Audit → Issues → Project Truth → ворота закрытия (+override).
   - Workflow Integrity: generic PATCH guard реально работает на 12 сущностях; lead-конверсия — единственная реализация; CR IMPLEMENTED только через Apply.
   - RBAC на backend (live 403-пробы), tenant-guard на записи, audit-след, outbox-паттерн (в проектировании).

2. **Где система — прототип**:
   - Project Truth не умеет CONFLICT: противоречие «документ A=10 / документ B=14» молча схлопывается в одно число (реальный кейс: договор 4 шт vs спека 5 шт → Truth показывает 5). Source Priority как механизм отсутствует.
   - AI-слой в основном декоративен: 3 из 18 агентов ни разу не запускались (CLARIFICATION_AGENT, EQUIPMENT_MATCHER, DOCUMENT_CLASSIFIER), эмбеддинги — mock-хеш, промпт/модел-реестры кодом не читаются, «AI» в 855 audit-строках — это детерминированные правила с неверной меткой.
   - Финансовый контур не питается цепочкой: PO→Cost, приёмка→Cost, акт→Revenue — проводок нет, всё вручную; маржа/health/ворота закрытия смешивают PLANNED-выручку с фактическими затратами.
   - Уточнения (clarification) разомкнуты в главном месте: ответ клиента не возвращается в требования, UNKNOWN остаётся снимком навсегда.
   - Этап можно принять без материала (COMPLETED/ACCEPTED без проверок поставки/монтажа).

3. **Два подтверждённых живых дефекта, блокирующих эксплуатацию уже сегодня**:
   - **Outbox-конвейер остановлен**: воркер циклично падает `TENANT_GUARD: cross-tenant write blocked on outbox_events` (утечка org-контекста ContextVar) → backlog событий 800+ и растёт, уведомления/правила/вебхуки не доставляются.
   - **place-order обходит state machine** закупки: PR DRAFT→ORDERED и PO сразу SENT, минуя REVIEW/APPROVAL и право `procurement.approve` (БД: 615 ORDERED, 0 APPROVED) — абсолютная формулировка P0-8 не держится.

4. **Production readiness: НЕ ГОТОВ** — дефолтный jwt-secret (из него же выведен Fernet-ключ всех секретов), CORS `*`, seed демо-данных при старте, Alembic не внедрён, бэкап без расписания (1 копия от 05.10 при БД 109MB), лог 4.1 GB без ротации, restore/DR отсутствуют.

**Главный вопрос аудита** (ответ в разделе L): как единый operational control layer завтра реально работает детерминированное ядро «спецификация→потребность→поставка→аудит→ворота»; интеллектуальный слой (Truth-конфликты, AI, источники, финансы из цепочки) — прототип; эксплуатация блокирована дефектом доставки событий и секретами.

---

## B. FULL GAP MATRIX

Легенда рисков: H — высокий, M — средний, L — низкий. Приоритеты: P1/P2/P3/TECH DEBT.

### B.1. Целевая цепочка ДО продажи

| Area | Requirement | Status | Evidence | Risk | Priority |
|---|---|---|---|---|---|
| Pre-sale | CLIENT→LEAD связь | PARTIAL | leads.client_id опционален, 16/61 — вручную | M | P3 |
| Pre-sale | LEAD→RFQ связь | CONFLICT | rfq_import не принимает lead_id (rfq_import.py:153); 2/97 RFQ с lead_id | M | P2 |
| Pre-sale | LEAD→WON = конверсия (единая) | VERIFIED | lead_conversion_service.py:19-57; оба пути (transition+PATCH) ведут в неё; smoke 705-731 | L | — |
| Documents | PDF/XLSX/DOCX/CSV/EML/TXT | VERIFIED | document_service.py:82-146; версии+страницы в БД | L | — |
| Documents | OCR сканов | MISSING | только текстовый слой; скан → EMPTY, но ocr_status="READY" (documents.py:50) — статус лжёт | H | P2 |
| Documents | Классификация | PARTIAL | эвристика работает (confidence 0.05-0.6 в demo); DOCUMENT_CLASSIFIER агент — 0 запусков; review-очереди нет | M | P2 |
| Documents | Извлечение позиций | VERIFIED | rule-based парсер; реальный ai_task c4bf954c: requirements_created=2 | L | — |
| Documents | Версии документов (v2+) | MISSING | единственная точка v1 (document_service.py:58); эндпоинта новой версии нет | M | P2 |
| Documents | Lineage doc→ver→page→fragment | PARTIAL | у требований source_document/version/page/fragment есть; offsets пусты (157/157 evidence text_start=NULL) | M | P2 |
| Documents | RAG/эмбеддинги | TECHNICAL DEBT | mock-эмбеддинг = хеш-мешок (gateway.py:88-97); вызов мимо gateway (workers/documents.py:74) | M | P3 |
| Requirements | Структурное хранение | VERIFIED | commercial.py:100-121; 6 demo-требований с артикулами/количествами | L | — |
| Requirements | Обязательные/желательные + priority | MISSING | полей нет ни в модели, ни в extractor | M | P2 |
| Requirements | Статусы missing/conflict/UNKNOWN/confirmed | CONFLICT | реальный словарь UNKNOWN→EXTRACTED→MATCHED; APPROVED ставит только seed; CONFIRMED/MISSING/CONFLICT не существуют; requirement_parameters — 0 строк | M | P2 |
| Requirements | Редактирование требования | MISSING | Requirement нет в RESOURCE_SPECS — исправить вручную нечем; любое ручное изменение убило бы lineage | M | P2 |
| Requirements | Доказательство происхождения | PARTIAL | doc/version/page/fragment в БД есть (сид); авто-обоснование выбора матча не сохраняется | M | P2 |
| Requirements | Req→Equipment | VERIFIED | matched_equipment_id; MANUAL_MATCH audit ×7 | L | — |
| Requirements | Req→Quote | PARTIAL | quote_items.requirement_id: 25/493, все сид/тесты; авто-пути «требования→позиции КП» нет | H | P1/P2 |
| Clarification | Детекция недостатка данных | VERIFIED | RFQ_ANALYZER gap-детекция; реальные findings (6 позиций) | L | — |
| Clarification | Генерация вопросов агентом | NOT VERIFIED | CLARIFICATION_AGENT — 0 запусков за всю жизнь системы; вопросы создаются вручную | M | P2 |
| Clarification | HITL-цикл draft→approve→send | VERIFIED | SEND без APPROVED запрещён (rfqs.py:325); реальная запись SENT→ANSWERED | L | — |
| Clarification | Ответ → обновление требования | MISSING | ANSWER меняет только статус clarification; UNKNOWN→CONFIRMED не происходит; ре-анализ не запускается — петля разомкнута ровно здесь | H | P1 |
| Matching | Движок + reasons + confidence | VERIFIED | domain/matching.py:54-150; объяснения формируются; confidence уровни | L | — |
| Matching | Персистентность вердиктов | PARTIAL | reasons живут только в HTTP-ответе; пост-фактум «почему этот вариант» доказать нельзя | M | P2 |
| Matching | Аналоги с human-approve | PARTIAL | approve-gate есть; ручной матч не проверяет статус аналога; SUBSTITUTION_ANALYST — 0 pre-sale запусков | M | P2 |
| Quote | Расчёт маржи (backend) | VERIFIED | _recalculate + domain/finance.py:64; реальные 14.95%→24.32% | L | — |
| Quote | Margin Guard (P0-2) | VERIFIED | единая точка; BLOCKED-записи; override не стирает нарушение | L | — |
| Quote | Override-процедура | VERIFIED | 7 шагов, причина+financial_impact, двойной аудит — лучшая часть системы | L | — |
| Quote | Pre-send checklist (P0-3) | IMPLEMENTED | ворота на всех 3 путях SENT; 252 записи в smoke-org; в demo не exercised | L | — |
| Quote | Версии + diff | PARTIAL | версии/diff есть; SUPERSEDED/CALCULATED — мёртвые статусы; новая версия не помечает старую | M | P2 |
| Quote | Поля позиции (lead time) | PARTIAL | lead time в позиции КП отсутствует, supplier_offers не подтягиваются | M | P3 |
| Quote | Approval ↔ версия | CONFLICT | согласование не привязано к версии; правка контента после APPROVED не гасит PENDING и не инвалидирует; реальный кейс: APPROVED КП с висящими PENDING | H | P1 |
| Quote | Двойной механизм согласований | CONFLICT | rule-engine и _create_quote_approval создают approvals с разными payload — уже рассинхронизировались | M | P2 |

### B.2. Целевая цепочка ПОСЛЕ продажи

| Area | Requirement | Status | Evidence | Risk | Priority |
|---|---|---|---|---|---|
| Post-sale | QUOTE→CONTRACT→PROJECT | IMPLEMENTED | /contracts/from-quote: наследование client/value/quote_id; 54 договора с quote_id | L | — |
| Baseline | Immutable + versioning | VERIFIED | единственные записи — create/approve; PATCH-пути нет; baseline.apply не трогает | L | — |
| Baseline | Состав: цены/даты/маржа | PARTIAL | количества есть; unit_price/дедлайны/маржа в baseline не фиксируются → ценовые CR не с чем сравнивать | H | P1/P2 |
| Baseline | Baseline vs Current в Truth | PARTIAL | truth_service.py:58-62 — baseline выбран и не используется; planned всегда 0 (live: totals.planned=0) | H | P1 |
| Baseline | Baseline vs Proposed change | VERIFIED | change_impact_service.py:360-392 | L | — |
| Change | Цикл DRAFT→…→IMPLEMENTED | PARTIAL | статусы ANALYSIS/APPROVAL_REQUIRED недостижимы (approve срезает цикл) | M | P2 |
| Change | Impact-анализ всех измерений | VERIFIED | 165 runs, 1183 findings: technical/procurement/supply/cost/margin/schedule/work/risk/revenue(UNKNOWN честно) | L | — |
| Change | Analyze не мутирует | VERIFIED | повторный анализ без дублей issues (fingerprint) | L | — |
| Change | Apply → новая версия спеки | VERIFIED | v1 (10) immutable, v2 (14), current_version_id переключён; e2e ALL PASSED (прогон в ходе аудита) | L | — |
| Change | Apply → Demand/Truth refresh | VERIFIED | движки считают от current_version_id; GAP 0→4 в e2e | L | — |
| Change | Projected ≠ Actual (P0-7) | VERIFIED | apply не трогает costs/baseline/PO; Δ живут в impact_runs.totals | L | — |
| Change | Post-apply гигиена сигналов | PARTIAL | 20 CHANGE_IMPACT issues остались NEW после apply | M | P2 |
| Demand | Бакеты + серверная формула GAP | VERIFIED | domain/demand.py:64-68; live: gap=0 при covered, источники drill-down | L | — |
| Demand | Запрет двойного счёта | VERIFIED | единица EXPECTED→RECEIVED_PENDING→RECEIVED; забракованное вне покрытия; smoke Cases 1-7 | L | — |
| Demand | Кросс-проектная изоляция | VERIFIED | все выборки по project_id+org | L | — |
| Demand | Согласованность Spec/PO/Delivery/Truth | VERIFIED | PRJ-2025-0031: 520=500+20, accepted/rejected сходятся, issues связаны | L | — |
| Demand | Spec→PR трассировка | PARTIAL | procurement_request_items.specification_item_id: 648/648 NULL | M | P2 |
| Delivery Audit | 8 типов отклонений | VERIFIED | shortage/quantity/wrong_item/substitution/overdelivery/late/price/UNKNOWN; честный UNKNOWN | L | — |
| Delivery Audit | Lifecycle + dedup + evidence | VERIFIED | 652 аудита, 403 shortage-записи, fingerprint, авто-RESOLVE LATE | L | — |
| Delivery Audit | Сверка с накладной-документом | PARTIAL | document_status всегда "OK" — чек пустой | M | P3 |
| Delivery Audit | Поставки без проекта | CONFLICT | 8 поставок без project_id/PO → Issues с project_id=NULL вне контроля/ворот | M | P2 |
| Execution | Work packages state machine | VERIFIED | endpoint-only, 409 на PATCH | L | — |
| Execution | Readiness gates | PARTIAL | только delivered>0; readiness-JSON никогда не вычисляется | M | P2 |
| Execution | Приёмка этапа без материала | CONFLICT | COMPLETED/ACCEPTED не проверяют ни installed, ни delivered; installed-equipment создаётся generic CRUD без валидации (можно «смонтировать» непоставленное) | H | P1 |
| Execution | As-built контроль | PARTIAL | сверка по слабому ключу part_number/description; «корректировка approved» — заглушка | M | P2 |
| Closure | Handover scores + ворота + override | VERIFIED | 256 handover_checks; блокеры с override-журналом (P0-4) | L | — |
| Health | HANDOVER-статус | CONFLICT | live: "NOT_HEALTHY" — баг replace-цепочки truth_service.py:239; не поднимает overall, мусорит кэш | M | P1 |
| Finance | Planned/Committed/Actual статусы | PARTIAL | статусы есть; Committed операционно пуст (PO→Cost проводок нет) | H | P1 |
| Finance | Авто-проводки из цепочки | MISSING | PO→Cost, приёмка→Cost, акт→Revenue — 0 кода; весь факт-слой посажен seed'ом | H | P1 |
| Finance | Projected ≠ Actual | VERIFIED | CR-impact отдельно от costs | L | — |
| Finance | Смешение PLANNED с фактом | CONFLICT | finance_api.py:147-148 и truth_service.py:125: маржа = (PLANNED+ACTUAL revenue) − (COMMITTED+ACTUAL cost) → health/ворота закрытия на смешанной семантике | H | P1 |
| Finance | projects.actual_* второй источник | TECHNICAL DEBT | поля не пересчитываются, но читаются rule_engine/analytics — расходятся | M | P2 |

### B.3. TRUTH / AI / ЗНАНИЯ

| Area | Requirement | Status | Evidence | Risk | Priority |
|---|---|---|---|---|---|
| Truth | Единый источник (вычисляемый) | IMPLEMENTED | build_project_truth; live-проверка | L | — |
| Truth | Lineage по строкам | IMPLEMENTED | live: SPECIFICATION→PO-2025-0192→DLV-2025-0031→SN-… | L | — |
| Truth | Измерения planned/changed/unknown | TECHNICAL DEBT | всегда 0 (мертвые поля); snapshot-таблица 0 строк | M | P2 |
| Truth | CONFLICT-измерение (A=10/B=14) | MISSING | ключевой тест ПРОВАЛЕН: договор 4 vs спека 5 → молча 5; 0 конфликтных строк во всей БД; ни один путь их не производит | H | P1 |
| Source Priority | Ранг 7 источников в коде | MISSING | 0 совпадений grep; есть лишь неявные фильтры статусов; user-confirmed vs AI разрешается молча | H | P1 |
| Evidence | Модель + запись | IMPLEMENTED | 157 строк: doc+version+page+quoted_text | L | — |
| Evidence | Полнота (confidence, offsets) | PARTIAL | confidence в evidence нет; 7/9 ai_findings без evidence; матчинг/КП/Truth не пишут evidence вовсе | H | P1/P2 |
| AI Gateway | Единая точка | IMPLEMENTED | политики, fallback, ai_runs (tokens/latency/cost) | L | — |
| AI Governance | Реестры (prompt/model) | PARTIAL | таблицы есть, код их не читает; промпты захардкожены | M | P2 |
| AI Governance | Валидация structured outputs | PARTIAL | isinstance(dict) вместо схем; SCHEMA_ERROR не ставится никогда | M | P2 |
| AI Governance | Телеметрия runs | PARTIAL | output_hash/failure_type/FAILED никогда не заполняются | M | P2 |
| AI Governance | Evaluation/golden | IMPLEMENTED | 2 golden-кейса, per-check скоринг; история прогонов не сохраняется, регресс-гейта нет | M | P3 |
| AI Governance | Метка source="AI" | CONFLICT | 855 audit-строк source='AI', реально AI-происхождение — 1 | M | P2 |
| AI Safety | Инструменты только READ | VERIFIED | 11/11 tools READ; write-инструментов не существует; findings→Issue только через human CONFIRMED; assistant/action требует права | L | — |
| AI Safety | Автономные записи | PARTIAL | авто-MATCHED требований (confidence 0.85-0.9) — единственная автономная смена бизнес-статуса без human-gate | M | P2 |
| Knowledge | RAW→CANDIDATE→APPROVED | PARTIAL | RAW не используется; CANDIDATE — 0 созданных; approve-эндпоинта нет; generic CRUD пишет APPROVED напрямую | M | P2 |
| Knowledge | Неутверждённое ≠ истина | PARTIAL | прямого пути нет, но: search_knowledge отдаёт AI CANDIDATE; матching/КП знания вообще не читают — ценность нулевая | M | P2/P3 |

### B.4. ISSUES / CONTROL / HEALTH

| Area | Requirement | Status | Evidence | Risk | Priority |
|---|---|---|---|---|---|
| Issues | Fingerprint/dedup/occurrence/refresh/resolve/reopen | VERIFIED | 0 дублей открытых; occurrence до 148; auto-resolve пишет SYSTEM | L | — |
| Issues | Ручной dedup vs RESOLVED | CONFLICT | issues.py:117-121: повторное ручное создание возвращает RESOLVED-запись → активная проблема без активного Issue (нарушение инварианта P0-5) | M | P1 |
| Issues | USER vs SYSTEM | VERIFIED | source_type распределение; USER не авто-закрывается | L | — |
| Issues | Эскалация по возрасту/occurrence | PARTIAL | эскалация есть у правил/задач; у Issue — нет (148 повторов NEW — никто не уведомлён) | M | P2 |
| Issues | Evidence-связь | PARTIAL | таблица evidence к issues не привязана; 47% без financial_impact | M | P2 |
| Control Center | SIGNAL→CAUSE→EVIDENCE→IMPACT | PARTIAL | для авто-проблем — полный снимок (live 10 примеров); USER-проблемы — пустые | M | P2 |
| Control Center | ACTION как сущность | MISSING | только свободный текст resolution при закрытии; нет связанных задач/действий | M | P2 |
| Health | 8 измерений status+reason | PARTIAL | 7/8 считаются на живых данных; MARGIN внутри FINANCIAL; evidence/impact/action на измерение отсутствуют | M | P2 |
| Health | HANDOVER-вычисление | CONFLICT | "NOT_HEALTHY" вне словаря статусов (live) | M | P1 |

### B.5. ИНТЕГРАЦИИ / ТЕНАНТЫ / БЕЗОПАСНОСТЬ / ЦЕЛОСТНОСТЬ

| Area | Requirement | Status | Evidence | Risk | Priority |
|---|---|---|---|---|---|
| Integrations | CRM Битрикс24/amoCRM, 1С, МойСклад | IMPLEMENTED | реальные HTTP-коннекторы, dedup external_ref, audit, freshness | L | — |
| Integrations | Планировщик синхронизаций | MISSING | все sync/IMAP — только вручную; freshness деградирует без оператора | M | P2 |
| Integrations | Inbox-обработка входящих | MISSING | inbox_events: 0 записей, процессора нет — outbox→inbox не завершён | M | P2 |
| Integrations | Source priority между системами | MISSING | конфликт CRM vs 1С не разрешается | M | P2 |
| Integrations | Webhooks исходящие | IMPLEMENTED | HMAC, retry-лестница → DEAD (25 delivered/9 dead) | L | — |
| Integrations | Webhooks входящие | PARTIAL | секрет в query-string (утечка в логи) | M | P2 |
| Multi-tenancy | org_id + фильтры + guard на записи | VERIFIED | 122 таблицы; before_flush guard; live-проверка | L | — |
| Multi-tenancy | Воркер/outbox tenant-контекст | CONFLICT | LIVE DEFECT: ContextVar не сбрасывается → cross-tenant write blocked → worker_cycle_error циклично; backlog 800+ растёт; уведомления/правила/вебхуки стоят | H | P1 |
| Multi-tenancy | Scheduler tenant-контекст | PARTIAL | deadline/approval-SLA задачи пишут во все org из одной сессии на «липком» контексте | M | P1 |
| Multi-tenancy | Файлы/AI/SSE изоляция | VERIFIED | org-ключи, HMAC+TTL URL, org-фильтры всех AI tools и SSE | L | — |
| Multi-tenancy | Утечка processing-status | PARTIAL | documents.py:58-59 берёт последний глобальный job — показывает чужой прогресс | L | P2 |
| RBAC | Backend enforcement | VERIFIED | ~110 прав, 12 ролей; live 403-пробы (issues/quotes/margin-override/api-keys) | L | — |
| RBAC | Object-level доступ | MISSING | проверки только до org; любой issue.update правит любую проблему org | M | P2 |
| Security | Пароли/MFA/headers/audit | VERIFIED | scrypt, TOTP+backup, CSP/nosniff/DENY, security_logs | L | — |
| Security | JWT-секрет | CONFLICT | дефолт "change-me-in-production-modulcontrol" захардкожен (config.py:25), .env нет; из него же Fernet-ключ всех credentials/MFA/webhook-секретов — шифрование декоративно | H | P1 |
| Security | Отзыв токенов | MISSING | logout no-op; access 12ч/refresh 30д; токен в query-параметрах | M | P1/P2 |
| Security | SSRF | MISSING | webhook URL и base_url коннекторов — любой host, включая внутренние адреса | H | P1 |
| Security | Rate limiting | PARTIAL | in-memory, ключ X-Forwarded-For спуфится | M | P2 |
| Security | Uploads | PARTIAL | allowlist+лимит есть; MIME по имени файла, контент не снифается, AV нет | M | P2 |
| Security | Demo-учётки при старте | CONFLICT | seed_demo_on_start=True по умолчанию + пароли в коде | H | P1 |
| Security | Prompt injection | PARTIAL | 3 из ~18 промптов помечают документы как данные | M | P2 |
| Integrity | Foreign keys | MISSING | PRAGMA foreign_keys=0 (замер); ondelete не работает | H | P1 |
| Integrity | Сироты после delete | CONFLICT | 701 осиротевшая specification_version; CR remap сломан (реальный кейс CR-00004) | H | P1 |
| Integrity | Идемпотентность | IMPLEMENTED | POST+header, unique-index, replay; PATCH не покрыт | L | — |
| Integrity | Гонки PATCH | PARTIAL | last-write-wins без версионности | M | P2 |
| Integrity | Outbox at-least-once дубли | PARTIAL | подписчики не идемпотентны → дубли уведомлений после краша | M | P2 |
| Integrity | Outbox→Inbox | MISSING | входящие события не обрабатываются | M | P2 |
| Integrity | Crash между commit и публикацией | VERIFIED (по дизайну) | событие коммитится атомарно с данными в outbox; доставится следующим циклом (сейчас — стоит из-за дефекта outbox) | — | — |

### B.6. ИНФРАСТРУКТУРА

| Area | Requirement | Status | Evidence | Risk | Priority |
|---|---|---|---|---|---|
| PG readiness | Alembic | CONFLICT | 1 ревизия от 03.10; в живой БД alembic_version НЕТ; схема ушла вперёд через PRAGMA-ALTER (migrations.py:22-46) | H | P1 (перед миграцией) |
| PG readiness | rowid-курсор SSE | CONFLICT | realtime.py:41-45 — SQL невалиден в PG | H | blocker |
| PG readiness | PRAGMA/ALTER в рантайме | CONFLICT | migrations.py:54,60 | H | blocker |
| PG readiness | Парсинг текста ошибки SQLite | CONFLICT | crud.py:234 "UNIQUE constraint" in str | M | blocker |
| PG readiness | Ручные каскады вместо FK | CONFLICT | crud.py:58 + хуки | M | blocker |
| PG readiness | Вектора на JSON+Python cosine | PARTIAL | search_service.py:24-68 — полный скан; pgvector-заготовка есть (types.py:10) | M | blocker |
| PG readiness | LIKE-поиск вместо FTS | PARTIAL | search_service.py:75-133 | M | blocker |
| Backup | Скрипт бэкапа | IMPLEMENTED | backup_db.sh (консистентный снапшот, ретенция 7) | L | — |
| Backup | Расписание/restore/PITR/offsite/DR | MISSING | crontab отсутствует; 1 копия от 05.10 при БД 109MB; restore-процедуры нет; storage не бэкапится | H | P1 |
| Performance | N+1 в горячих путях | TECHNICAL DEBT | truth (per-line Equipment), assistant (truth на проект в цикле), evidence drill-down | M | P2 |
| Performance | Полный скан нумерации | TECHNICAL DEBT | crud.py:108-125 — все номера org на каждой create | M | P2 |
| Performance | Serial AI-очередь | PARTIAL | воркер = 1 job за цикл; долгий AI блокирует документы | M | P2 |
| Performance | Ротация логов | MISSING | supervisor.log 4.1 GB | M | P1 |
| Observability | Логи/метрики/статусы джобов | VERIFIED | JSON+request_id, /metrics Prometheus с гейджами, IntegrationEvent last_error | L | — |
| Observability | Tracing | MISSING | OpenTelemetry/спанов нет | L | P3 |
| Observability | Outbox per-event ошибка | PARTIAL | last_error-поля у события нет; виден только worker_cycle_error | M | P1 |
| Production | Конфигурация/секреты | CONFLICT | дефолтный секрет, CORS *, seed_demo_on_start, environment=development, --reload | H | P1 |
| Production | Alembic на старте | CONFLICT | init_db = create_all + ручные ALTER | H | P1 |
| Production | Health checks | PARTIAL | /health проверяет только БД; queue/storage хардкод "OK" | M | P2 |
| Production | Deployment/rollback | MISSING | нет Dockerfile/CI/тегов/downgrade | M | P2 |
| Testing | Smoke suite | VERIFIED | 16 сценариев, 230/230 PASSED (прогон в ходе аудита), ассерты+негативы+изоляция SMOKE-org | L | — |
| Testing | E2E P0-7 apply-chain | VERIFIED | ALL CHECKS PASSED (прогон в ходе аудита) | L | — |
| Testing | Unit/integration-isolated/load/frontend/security suites | MISSING | pytest в requirements, но 0 тестов; фронтовых тестов нет | M | P2 |
| Testing | AI evaluation | IMPLEMENTED | golden_cases=2; наполняется вручную | M | P3 |

### B.7. UI/UX

| Area | Requirement | Status | Evidence | Risk | Priority |
|---|---|---|---|---|---|
| UI | Loading-состояния | PARTIAL | Skeleton почти везде; FinanceView — ничего; Analytics — зависший скелетон при вечной ошибке | L | P2 |
| UI | Empty-состояния | PARTIAL | паттерн соблюдается; компонента нет; «Проблем нет 🎉» — выброс | L | P2 |
| UI | Error-состояния + boundary | PARTIAL / boundary MISSING | ошибки списков глотаются молча (видит «пусто» вместо ошибки); error.tsx нет; мёртвый err-state в FinanceView | M | P2 |
| UI | Permissions в UI | IMPLEMENTED | центральный can() + VIEW_PERMISSIONS; 3 негейченные кнопки (ApprovalsTab, Findings feedback, «Принять») | M | P2 |
| UI | Mobile | PARTIAL | адаптивная оболочка; большинство таблиц без overflow-x-auto | M | P2 |
| UI | Keyboard/a11y | PARTIAL | Radix-диалоги ок; кликабельные Card без tabIndex; палитра без стрелок | L | P3 |
| UI | Deep links | PARTIAL | hash-роутинг сильный; табы changes/discussion не адресуемы (задокументировано в коде); карточки RFQ/КП/Issue не забукмаркить | M | P2 |
| UI | Notifications | IMPLEMENTED | поллинг+SSE, unread, prefs-диалог на backend | L | — |
| UI | Семантическая консистентность | CONFLICT | 5 конкретных: (1) пороги риска 15/16 и цвета расходятся в Контроле и в проекте; (2) типы проблем — 3 словаря («Неверная позиция»/«Другая позиция»/сырой код); (3) маржа: литерал 18% в 6 местах вместо backend-порога, сравнение то в %, то в абсолюте; (4) валюта PO теряется (fmtMoney без currency); (5) severity — 4 формы («Высокий/Высокая/Критичная/Критично») | M | P2 |

### B.8. WORKFLOW INTEGRITY (проверка P0-8 независимым аудитом)

| Entity | PATCH guarded | Create final blocked | Permissions | Gates | Verdict |
|---|---|---|---|---|---|
| RFQ | да | да | да | quote.approve на NEGOTIATION→WON | VERIFIED |
| LEAD | да | да | да | единая конверсия | VERIFIED |
| QUOTE | да (единая apply_quote_status_change) | да | да | Margin Guard + checklist + гашение PENDING | VERIFIED |
| CONTRACT | да | да | да | ворота завершения | VERIFIED |
| PROJECT | да | да | да | closure gate + override | VERIFIED |
| SPECIFICATION | 409 status_immutable | 422 | да | approve-эндпоинт | VERIFIED (косметика: spec.status при DRAFT-current) |
| CHANGE REQUEST | 409 | 422 | да | IMPLEMENTED только через Apply | VERIFIED |
| PROCUREMENT REQUEST | да | да | да | — | **PARTIAL** |
| PURCHASE ORDER | да | да | да | — | **CONFLICT** |
| DELIVERY | 409 ENDPOINT_ONLY | 422 | да | /receive вне машины | **PARTIAL** |
| WORK PACKAGE | 409 | 422 | да | readiness при IN_PROGRESS | VERIFIED |
| RISK / ISSUE | да | n/a | да | /assess, /resolve вне машины | VERIFIED (оговорки LOW) |

**Новые обходы, найденные аудитом (не покрывались P0-8):**
1. **HIGH — place-order** (procurement.py:104-160): PR DRAFT→ORDERED, PO сразу SENT, минуя IN_REVIEW/APPROVED/REVIEW/APPROVAL и право procurement.approve. БД: 615 ORDERED / 0 APPROVED; 73/73 PO в SENT без audit TRANSITION. Единственный используемый на практике путь закупок — вне state machine.
2. **MEDIUM — нестроковый status в generic PATCH** (crud.py:290-299): `{"status": 123}` / `{"status": null}` минует guard (isinstance str), для int запишется строкой — сущность выпадает из машины.
3. **LOW — /deliveries/{id}/receive** без assert_transition: EXPECTED→RECEIVED и из терминальных.
4. **LOW — /issues/{id}/resolve, /risks/{id}/assess** вне машины (issues.py:278,311).
5. **INFO** — reporting-поля (actual_start/end, progress_percent, loss_reason) свободно патчатся; акты/as-built/costs/revenues/tasks — статусы свободны (вне машин ТЗ).

**Вердикт по P0-8:** ядро механизма работает ровно как заявлено (все 12 сущностей, 409 WORKFLOW_TRANSITION_REQUIRED с полным payload, create-guard, единые сервисы переходов, approval флипает только quote через Guard). **Абсолютная формулировка «ни один путь не обходит» НЕ ДЕРЖИТСЯ** из-за place-order и дыры нестрокового status. known_conflicts=0 в smoke — правда в пределах его покрытия.

---

## C. CRITICAL CONFLICTS (10)

1. **place-order вне state machine закупки** — фактический операционный путь (615 PR) никогда не проходит утверждение; право procurement.approve мёртвое на практике.
2. **Outbox-конвейер остановлен** (live): утечка tenant-контекста в воркере → cross-tenant write blocked → все события demo-org не доставляются (head-of-line), backlog 800+ растёт, уведомления/правила/вебхуки/webhook-энкью молчат; сбой сам себя не сигнализирует в приложение.
3. **Project Truth без CONFLICT и без Source Priority** — противоречия источников молча схлопываются (реальный кейс 4 vs 5); «система не выбирает число сама» — главное требование концепции — не выполнено.
4. **Приёмка этапа без материала** — WP COMPLETED/ACCEPTED и создание installed-equipment без какой-либо валидации против поставки/спеки; handover-процент можно набрать «на бумаге».
5. **Финансы вне цепочки + смешанная семантика** — PO→Cost/акт→Revenue проводок нет; маржа/health/блокер закрытия считают PLANNED-выручку фактом.
6. **Approval не привязан к версии КП** — контент можно менять после утверждения без последствий; клиент может получить не то, что согласовал директор.
7. **Петля уточнений разомкнута** — ответ клиента никогда не превращает UNKNOWN в подтверждённое значение.
8. **HANDOVER "NOT_HEALTHY"** — статус вне словаря, не поднимает overall до CRITICAL, мусорит кэш health (live-подтверждено).
9. **Ручной dedup Issues возвращает RESOLVED** — активный риск может остаться без активной записи.
10. **FK выключены + удаления без каскада** — 701 осиротевшая версия спецификации, сломанный remap (CR-00004), «история» apply недостоверна (8 применённых версий со статусом DRAFT — наследие старого кода).

---

## D. PRODUCT GAPS (что отсутствует как продукт)

- OCR сканов и фото; версии документов (v2+); обзор/разбор low-confidence классификаций (review-очередь).
- Редактирование требований и их жизненный цикл (CONFIRMED/REJECTED); обязательность/приоритет требований.
- Автосвязка «требования → позиции КП» и расчёт coverage в КП.
- Замыкание clarification-петли (ответ→требование→ре-анализ).
- Approval↔версия КП; SUPERSEDED-семантика версий.
- Baseline с ценами/датами/маржой; Baseline vs Current на главном контуре.
- Авто-проводки PO→Cost(Committed), приёмка→Cost, акт→Revenue; валидация «act против executed работ».
- ACTION-сущность в Control Center (связанные задачи/действия по проблеме).
- Планировщик интеграционных синхронизаций; обработка inbox; источник-приоритеты между системами.
- Endpoint утверждения знаний; потребление знаний бизнес-потоками.
- Трассировка spec_item_id через закупку и монтаж.
- Object-level права; эскалация по возрасту проблемы.

## E. ARCHITECTURAL GAPS

- Source Priority Engine (единая политика слияния источников) — фундамент Truth, отсутствует.
- Truth: dead-измерения planned/changed/unknown; snapshot-таблица без writer; CONTRACT как источник не читается.
- Дублирующие реализации: 3 «мёртвых» агента vs inline-дубли (воркер документов, REST /equipment/match); rule-engine approvals vs API approvals; projects.actual_* как второй финансовый источник.
- Мёртвые статусы в словарях шире, чем производит код (Requirement.APPROVED, QuoteVersion.CALCULATED/SUPERSEDED, CR ANALYSIS/APPROVAL_REQUIRED, ClarificationRequest.CANCELLED).
- Evidence пишется фрагментарно (только классификация документов и seed); confidence не в evidence.
- Tenant-контекст фоновых задач не управляется системно (ContextVar без reset).
- Generic CRUD как «чёрный ход» для сущностей, у которых есть бизнес-жизненный цикл (installed-equipment, costs, revenues, acts, knowledge.status).

## F. SECURITY GAPS

1. Дефолтный jwt_secret + производный от него Fernet-ключ (все интеграционные креды/MFA/webhook-секреты) — компрометация дефолта = расшифровка всего.
2. SSRF через webhook URL / base_url коннекторов (внутренняя сеть).
3. Demo-учётки с ADMIN/PM/FINANCE при seed_demo_on_start=True.
4. Нет отзыва токенов (logout no-op), токен в query-параметрах.
5. Rate limit по спуфируемому X-Forwarded-For, in-memory; CORS `*`.
6. Uploads: MIME по имени файла, без сниффинга/AV.
7. Object-level права отсутствуют.
8. Prompt injection: помечены как данные только 3 из ~18 промптов.
9. /metrics, /docs без auth (информационная утечка).

## G. AI GAPS

- Декларативный governance: prompt/model registry не читаются кодом; structured outputs без валидации; телеметрия (output_hash/failure_type/FAILED) не заполняется.
- 3 агента никогда не запускались; work выполняют inline-дубли — реестр агентов вводит в заблуждение.
- Mock-эмбеддинги (хеш-мешок) — «векторный поиск» не является поиском; вызовы мимо gateway.
- Evaluation: история прогонов не сохраняется, регресс-гейта нет, golden dataset = 2 ручных кейса.
- Evidence на 7/9 критических AI-выводах отсутствует — проверяемость AI там, где он ценен, не обеспечена.
- Мислейбл: детерминированные правила пишут source="AI" (855 строк) — разрушает доверие к audit.
- Знания: пайплайн не течёт (0 CANDIDATE), approval-эндпоинта нет, search_knowledge отдаёт AI неподтверждённое.

## H. DATA INTEGRITY GAPS

- PRAGMA foreign_keys=0: каскады/ограничения не работают; следствие — 701 сирота и сломанный remap.
- Outbox-дефект (живой): события не доставляются, retry_count не сохраняется.
- Неидемпотентные подписчики at-least-once → дубли уведомлений после устранения дефекта/краша.
- PATCH last-write-wins без If-Match/версионности.
- Inbox отсутствует как обработчик.
- Многокоммитные места (jobs.fail, per-event commit в outbox) — частичные отказы возможны.
- per-event last_error в outbox отсутствует — «почему упало» только в логе.

## I. PRODUCTION READINESS

**Вердикт: к продакшену не готов.**
- Секреты/окружение: дефолтный секрет, CORS *, seed демо-данных, environment=development, --reload, .env отсутствует.
- Схема: Alembic не внедрён (create_all + PRAGMA-ALTER в рантайме).
- Процессы: воркер/scheduler in-process с uvicorn; нет Dockerfile/CI/rollback.
- Данные: бэкап без расписания (копия 2-суточной давности), restore/PITR/offsite/DR отсутствуют, файлы только на локальном диске.
- Наблюдаемость: лог 4.1 GB без ротации, alerting отсутствует; /health поверхностный.
- Блокер эксплуатации: остановленный outbox-конвейер.

## J. POST-P0 PRIORITY ROADMAP

**P1 — критично для концепции** (без этого система не соответствует собственным инвариантам):
1. Починить outbox (tenant-контекст per-event/org-batch, retry persist, per-event last_error) — иначе событийный слой мёртв.
2. place-order → провести через state machine (или легализовать shortcut в WORKFLOW_DEFINITIONS с правом); закрыть нестроковый status в generic PATCH.
3. Source Priority + Truth CONFLICT-измерение (минимум: contract-vs-spec сверка с показом CONFLICT вместо молчаливого выбора).
4. Финансовая семантика: разделить Planned/Committed/Actual/Projected в марже/health/воротах; авто-проводка PO→Cost(COMMITTED); акт→Revenue.
5. Approval ↔ версия КП (инвалидация PENDING и APPROVED при изменении контента).
6. Жёсткие материальные ворота исполнения (COMPLETED/ACCEPTED против delivered/installed; валидация installed-equipment).
7. Security-блок: секреты из env, SSRF-allowlist, отзыв токенов, отключение demo-seed вне dev.
8. FK ON + санация сирот (specification_versions) + запрет голых DELETE для жизненного цикла.
9. Fix HANDOVER replace-бага и ручного dedup Issues (RESOLVED).
10. Бэкап по расписанию + restore-процедура + ротация логов.

**P2 — важно для полноценного продукта:**
- Замыкание clarification-петли; редактирование/жизненный цикл требований; автосвязка требования→КП + coverage.
- Baseline: цены/даты/маржа; planned в Truth из baseline.
- ACTION-сущность Control Center (задачи по проблемам); эскалация по возрасту.
- Планировщик интеграций + inbox-обработка + source priority между системами.
- AI governance де-факто (валидация схем, телеметрия, реестры читаются кодом), перезапуск мёртвых агентов либо их удаление; evidence на AI-findings.
- UI: единые словари статусов/порогов/денег (mc-format как единственный источник), error boundary, гейты кнопок, overflow таблиц, deep links недостающих сущностей.
- Внедрение Alembic; unit/integration тесты; rate-limit за прокси.

**P3 — развитие:** OCR; версии документов; pgvector/FTS (после PG-миграции по blocker-листу); потребление знаний в потоках; tracing; mobile-доработки; AI evaluation с историей и регресс-гейтом.

**TECH DEBT:** мёртвые статусы/поля/таблицы (planned/changed/unknown, snapshots, requirement_parameters, CALCULATED/SUPERSEDED…); дубли агентов/механизмов согласований; projects.actual_* второй источник; полная нумерация сканом; 100MB upload в память; serial AI-очередь; 96 FK-колонок без индексов; smoke-докстринг «12 сценариев» vs 16.

---

## K. FULL END-TO-END TRACE (сводка; разделы 4 и 37)

**Изолированный proof (прогон в ходе аудита, без изменений demo):**
- `tests/e2e_p07_apply_chain.py` — **ALL CHECKS PASSED**: baseline (agreed=10) → CR analyze (ничего не меняет) → apply без approval = 409 → apply → v2 (14), v1 immutable → Demand REQUIRED 10→14, GAP 0→4 → Truth agreed=14 → Baseline неизменен → события+audit записаны.
- `tests/smoke/run_smoke.py` — **230/230 PASSED** (16 сценариев: quote/margin/approvals/demand/delivery/issues/closure/override×2/workflow-guard/checklist/coverage/double-counting/audit-extension/change-impact).

**Живая трассировка PRJ-2025-0031 (demo, read-only API):**
RFQ d463215e → КП 83a039c6 → договор 8e73e11b → проект (ACTIVE) → baseline v1 (quantities) → спецификация v5 → Demand (live: required/ordered/received/expected/gap, row_status COVERED, источники) → PO-2025-0192 → DLV-2025-0031 (5 прогонов аудита, shortage→Issue ISS-2025-0102, просрочка зафиксирована) → Truth (agreed 549 / ordered 549 / delivered 527 / installed 426 / shortage 22, lineage SPEC→PO→DLV→SN) → Health (overall CRITICAL: FINANCIAL WARNING, SUPPLY WARNING, EXECUTION WARNING, DOCUMENTATION WARNING, RISK CRITICAL, **HANDOVER "NOT_HEALTHY" — баг**) → ворота закрытия: NOT_READY с блокерами.

**Переходы, где звено отсутствует/ручное вне системы:** clarification-ответ→требование (MISSING), требования→позиции КП (MISSING/вручную), delivery→installed (без валидации), execution/акт→finance (MISSING), PO→Cost (MISSING), LEAD→RFQ при импорте (не связывается), документ-ответ клиента→clarification (не связывается).

---

## L. ГЛАВНЫЙ ВОПРОС АУДИТА

> **Если завтра MODULCONTROL подключить к реальной российской компании, которая продаёт и поставляет промышленное оборудование/инженерные решения, какие части системы уже реально могут работать как единый operational control layer, а какие ещё являются прототипом?**

**Уже реально работает как operational control layer (можно брать завтра, при условии починки outbox и секретов):**

1. **Контур поставки после подписания договора** — самое сильное: договор→проект→спецификация→потребность→закупка→заказ→поставка→аудит поставки→проблемы→Truth→ворота закрытия. Это детерминировано, объяснимо, с дедупликацией, evidence по отклонениям, запретом двойного счёта и подтверждено 230 smoke-проверками и живым проектом. РМЦ/снабженец получает реальный контроль: что заказано, что приехало, что не так, что блокирует закрытие.
2. **Контроль маржи при продаже** — Margin Guard + управляемый override + pre-send checklist: защита «не отправить клиенту убыточное КП» работает по-настоящему на всех путях.
3. **Управление изменениями в объёме** — анализ последствий и Apply с новой версией спецификации, с сохранением baseline и честным GAP в потребности (P0-7 доказан).
4. **Каркас безопасности/администрирования** — RBAC на backend, tenant-изоляция записей, audit-след, MFA.

**Прототип (в эксплуатацию отдавать нельзя / даст ложную уверенность):**

1. **Project Truth как «единая правда»** — без CONFLICT-измерения и source priority он показывает одно молчаливое число там, где у компании противоречие документов; именно это обещала концепция — этого нет.
2. **AI-слой** — по факту детерминированные правила с неверными метками «AI», мёртвые агенты, mock-эмбеддинги; ценен как rule-engine, бесполезен как «интеллект»; названия вводят в заблуждение пользователя.
3. **Документ-интеллект** — текстовые PDF/Excel/письма да; сканы (а в российской практике их большинство) — «чёрный ящик» со лживым статусом READY.
4. **Финансовый контур** — проводок из цепочки нет, смешение планового и фактического; как финансовый контроль проекта сегодня использовать нельзя.
5. **Уточнения/переговорная петля** — ответы клиента не возвращаются в требования: система не помнит, почему в КП то, что в нём есть.
6. **Приёмка работ** — ворота исполнения обходятся: этап можно принять без материала.
7. **Событийная обвязка** (уведомления/правила/вебхуки) — сейчас остановлена дефектом; до починки часть «операционного слоя» просто не приходит к пользователю.
8. **Интеграции с 1С/CRM** — коннекторы реальные, но без планировщика и приоритетов источников: в работе «по кнопке», в рутинном контуре не живут.

**Итог одной строкой:** MODULCONTROL сегодня — честный **детерминированный контроллер поставки** с сильными воротами (маржа/закрытие/изменения) и **прототипом интеллектуального слоя**; его главный невыполненный обет — «система показывает конфликт, а не выбирает число», и главный невыполненный контракт — «данные цепочки сами превращаются в финансы и события».

---

## M. ПОСЛЕ АУДИТА

P1 автоматически не начинается. Данный Gap Matrix фиксирует фактическое состояние; окончательный P1/P2 roadmap выбирается из раздела J после анализа матрицы. Ни одно из найденных несоответствий в ходе аудита не исправлялось.
