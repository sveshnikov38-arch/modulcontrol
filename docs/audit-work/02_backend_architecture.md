# MODULCONTROL — Фактическая архитектура backend (карта фактов)

**Дата съёма:** 17.10.2026 · **Агент:** Task 1-b · **Режим:** READ-ONLY (БД только ro, код не менялся, backend не перезапускался)
**Корень:** `/home/z/my-project/mini-services/modulcontrol-backend/`
**Сверка живого контура:** `GET /health` (17.10) → `{"status":"HEALTHY", components: DATABASE/WORKER/SCHEDULER/OUTBOX/STORAGE/BACKUP/AI_PROVIDER = OK/OK}` (`app/main.py:254-269`).
**Характер документа:** карта ФАКТОВ с путями и диапазонами строк. Оценка соответствия ТЗ — вне области (следующая фаза). Явные несостыковки собраны в §13 «Аномалии».

---

## 1. Точка входа и конфигурация

### 1.1 Состав старта

| Компонент | Файл | Факт |
|---|---|---|
| FastAPI-приложение | `app/main.py` (306 строк) | `app = FastAPI(title="MODULCONTROL API", version=settings.app_version)` (main.py:73-83); API v1 монтируется на префикс `/api/v1` (main.py:303-305) |
| Lifespan | `app/main.py:26-55` | порядок: `setup_logging` → `settings.validate_production_security()` (fail-fast P1-7) → `register_tenant_guard()` → `init_db()` → `sync_rbac(session)` (системные роли — не demo) → in-process воркер (если `local_edition` или `environment != "production"`, main.py:42-45) → `seed_if_empty` (если `seed_demo_on_start` и не production, main.py:47-51) |
| Health-контур | `app/main.py:104-269` | `/live`, `/ready` (заглушки OK), `/health` — реальные проверки 7 компонентов: DATABASE, WORKER (heartbeat из `system_status`), SCHEDULER, OUTBOX (backlog/dead letters), STORAGE (disk_pct через storage_monitor), BACKUP (свежесть файла), AI_PROVIDER; пороги: worker 30/90 c, scheduler 120/300 c, backup 36 ч (main.py:114-119) |
| `/metrics` | `app/main.py:273-299` | Prometheus-текст; вне production открыт, в production требует `admin.monitoring` (main.py:61-70); gauges: `mc_job_queue_depth`, `mc_outbox_backlog`, `mc_ai_tasks_active` |
| Middleware-стек | `app/main.py:85-99` | порядок (снаружи внутрь): SecurityHeaders → RateLimit → Idempotency → CORS → Context; далее exception-хендлеры (`app/core/errors.py`) |
| Вещание | `app/api/v1/realtime.py` | SSE (`StreamingResponse`), `POST /realtime/ticket` (токен) + `GET /realtime/stream` (поллинг БД `POLL_INTERVAL_SECONDS=2.0`, realtime.py:36) — НЕ WebSocket |

### 1.2 Конфигурация (`app/core/config.py`, 142 строки)

- Pydantic-Settings, env-файл `<backend>/.env`; override — любые env с префиксами `MODULCONTROL_`/`MC_` (config.py:128-132). **Имена переменных** (значения не выводятся): `DATABASE_URL`, `MODULCONTROL_ENVIRONMENT`, `MODULCONTROL_JWT_SECRET`/`MC_JWT_SECRET`, `MC_FERNET_KEY`, `MODULCONTROL_STORAGE_BACKEND|STORAGE_DIR`, `S3_*`, `MODULCONTROL_AI_PROVIDER|AI_API_KEY|AI_BASE_URL|AI_MODEL_FAST|AI_MODEL_REASONING|AI_EMBEDDING_MODEL|AI_MONTHLY_BUDGET_LIMIT`, `MODULCONTROL_RATE_LIMIT_*`, `MODULCONTROL_UPLOAD_*`, `MODULCONTROL_CORS_ORIGINS`, `MODULCONTROL_FEATURE_FLAGS_DEFAULT`, `MODULCONTROL_LOCAL_EDITION`, `MODULCONTROL_SEED_DEMO_ON_START`, `MC_DEBUG`, `MC_ALLOW_RELOAD`, `MODULCONTROL_DISK_*_PCT`, `MODULCONTROL_BACKUP_OFFSITE_DIR`, `MODULCONTROL_KEEP_FULL_BACKUPS` (config.py:13-81).
- Дефолты ключевые: `ai_provider="mock"`, `ai_model_*="mock-*"` (config.py:45-50); `storage_backend="local"` (config.py:36); `backup_offsite_dir="/home/z/my-project/offsite-backups"` (config.py:80); `keep_full_backups=2` (config.py:81); пороги диска 80/90/95% (config.py:75-77); feature flags по умолчанию: `ai_quote_builder:true, ai_assistant:true, handover_audit:true, automated_actions:false, supply_analytics:true, email_connector:false, demo_mode:true` (config.py:63-66).
- `validate_production_security()` (config.py:100-125): в production отказ при дефолтном JWT, отсутствии Fernet, seed-on, CORS `*`, MC_DEBUG, MC_ALLOW_RELOAD.
- Создание каталогов: `DATA_DIR`, `STORAGE_DIR` mkdir на импорте (config.py:137-142).

### 1.3 БД (`app/core/db.py`, 127 строк)

- async-движок: `create_async_engine(settings.database_url)`, дефолт `sqlite+aiosqlite:///data/modulcontrol.db` (db.py:36-39); кастомный JSON-сериализатор Decimal/UUID/datetime (db.py:18-33).
- SQLite-хуки на каждое соединение: Unicode-`lower/upper` для кириллицы (db.py:46-54) и **`PRAGMA foreign_keys=ON`** (P1-8, db.py:55-63).
- `Base` + миксины: `UUIDPk` (uuid4 строкой), `Timestamps`, `OrgMixin.organization_id` (multi-tenant, ТЗ Part 9), `SoftDelete.deleted_at` (db.py:80-105).
- `init_db()` (db.py:113-122): `Base.metadata.create_all` + `run_migrations()` из `app/core/migrations.py` (идемпотентные ALTER TABLE, см. §8).
- Контекст запроса: ContextVar `current_organization_id / current_user_id / current_actor_type / current_request_id` (db.py:66-69).

### 1.4 Bootstrap-скрипт (`bootstrap.sh`, 279 строк) и G-1

- **Секреты fail-closed** (bootstrap.sh:75-142): единственный источник — защищённый файл на PolarFS `/home/user_skills/modulcontrol-secrets/modulcontrol-secrets.env`; легаси `/home/sync/modulcontrol-secrets.env` игнорируется (только WARNING); `MC_SECRETS_FILE` в боевом запуске игнорируется; `MC_BOOT_ISOLATED_TEST` → отказ (exit 10); ambient `MC_JWT_SECRET`/`MC_FERNET_KEY` сбрасываются перед загрузкой; проверки: непустые, ≠ дефолту, JWT ≠ FERNET (стр. 130-141).
- **Maintenance-lock** (bootstrap.sh:144-169): живой `data/maintenance.lock` → честный отказ старта (exit 11); протухший снимается.
- venv/зависимости под flock (bootstrap.sh:174-226): только `/home/z/.venv`, контрольные импорты `sqlalchemy,aiosqlite,uvicorn,pydantic_settings,multipart,openpyxl,docx,pypdf,jwt,httpx`, `pip check`.
- **Защита БД** (bootstrap.sh:231-251): БД отсутствует или 0 байт → отказ старта (не поднимать на пустой БД).
- **G-1 wiring** (bootstrap.sh:262-275): `export MODULCONTROL_LIVE_MODE="${MODULCONTROL_LIVE_MODE-1}"` — ЕДИНСТВЕННАЯ точка выдачи разрешения live-storage, экспорт ДО `exec uvicorn` (стр. 274-278). Отчёт активации: `docs/MODULCONTROL_G1_REACTIVATION_AND_DURABLE_CHECKPOINT_2026-10-17.md`.
- **storage_guard** (`app/services/storage_guard.py`, 178 строк): `MODULCONTROL_TEST_STORAGE_ROOT` маркирует тестовый процесс (изоляция); `live_sentinels()` = `data/` + offsite + `/home/z/my-project/db|log-archive|dev.log` + `/home/sync` (стр. 52-69); `live_mode_enabled()` — строго `"1"` (стр. 80-88); `assert_write_path()` — без маркера живой контур недоступен без `MODULCONTROL_LIVE_MODE=1`, отказ = `StorageIsolationViolation` (стр. 102-134); `enforce_module_paths()` — import-time гард maintenance-модулей (стр. 137-177); вызывается на импорте `maintenance_service` (maintenance_service.py:75).
- Планировщик пишет `REFUSED_NO_LIVE_PERMISSION` в `system_status['maintenance']` при отказе обслуживания (scheduler.py:294-352).
- Live-подтверждение процесса (из worklog G1-REACTIVATION-DURABLE-CP-1): PID 3445 с 08:24:45, `MODULCONTROL_LIVE_MODE=1` в environ, supervisor.log «live storage permission».

---

## 2. Модели БД и сверка с фактической БД

### 2.1 Реестр моделей

**128 моделей** (по `__tablename__`) в 16 файлах `app/models/`. Полное соответствие: **в БД ровно 128 таблиц** (ro-запрос `sqlite_master`, `alembic_version` отсутствует) — лишних таблиц нет, «осиротевших» моделей нет.

| Файл (строки 1 = докстринг) | Моделей | Таблицы (ключевые поля, статусы, FK) |
|---|---|---|
| `tenancy.py` | 9 | `organizations` (status ACTIVE, plan TRIAL/FREE/PRO_MONTHLY/PRO_YEARLY, org_code, trial_ends_at, 13-34); `users` (status ACTIVE/INACTIVE, MFA-колонки mfa_secret/enabled/enrolled_at/backup_codes 37-52); `organization_members` (UNIQUE org+user, 55-62); `roles` (organization_id NULL = системная, 65-71); `permissions` (code UNIQUE, 74-78); `role_permissions`, `user_roles` (81-91); `api_keys` (key_hash, scopes JSON, expires_at, status ACTIVE 94-103); `auth_rate_limits` (106-111) |
| `commercial.py` | 12 | `clients` (SoftDelete, status ACTIVE, 13-25); `client_contacts` (28-37); `suppliers` (SoftDelete, rating, payment_terms 40-52); `supplier_contacts` (55-61); `leads` (SoftDelete; статус NEW..ARCHIVED, priority, estimated_value, probability, external_ref битрикс-стиля 64-78); `rfqs` (SoftDelete; статус NEW..ARCHIVED, source_channel EMAIL/UPLOAD/LEAD/IMPORT/API, 81-97); `requirements` (status UNKNOWN..APPROVED, confidence, source_document_id/version_id, matched_equipment_id, 100-120); `requirement_parameters` (отдельная таблица, не JSON, 123-134); `clarification_requests` (status DRAFT/APPROVED/SENT/ANSWERED/CANCELLED, 137-150); `clarification_answers` (append-only, 153-167); `requirement_classifications` (MANDATORY/DESIRABLE/ASSUMPTION/EXCLUSION/CONFLICT — только человек, 170-186); `requirement_extract_links` (basis/decision/status — журнал сопоставления при повторном извлечении, 189-223) |
| `equipment.py` | 7 | `manufacturers` (organization_id NULL = глобальный, 13-19); `equipment_categories` (self-FK 22-27); `equipment` (UNIQUE org+manufacturer+part_number, normalized_part_number, status ACTIVE, 30-44); `equipment_parameters` (47-56); `equipment_alternatives` (classification ORIGINAL..UNKNOWN, approved/approved_by — AI не одобряет, 59-69); `supplier_offers` (price, availability IN_STOCK..DISCONTINUED, lead_time_days, 72-86); `supplier_price_history` (append-only, 89-98) |
| `documents.py` | 6 | `documents` (entity_type/entity_id, document_type, pipeline-статусы UPLOADED→…→READY/FAILED/REVIEW_REQUIRED, classification, review_required, source, 13-27); `document_versions` (immutable, storage_key, sha256, ocr_status, extraction_status, 30-44); `document_pages` (47-55); `document_chunks` (RAG, embedding_json — pgvector-fallback, 58-69); `document_links` (SOURCE/RELATED/ATTACHMENT, 72-79); `evidence` (page_number, quoted_text, bounding_box, source_type DIRECT/DERIVED/INFERRED/HYPOTHESIS, 82-96) |
| `quotes.py` | 6 | `quotes` (SoftDelete; статус DRAFT..WON/LOST; агрегаты subtotal/discount/cost/margin/margin_percent/total; loss_reason, 13-31); `quote_versions` (UNIQUE quote+version; статус DRAFT/CALCULATED/APPROVAL_REQUIRED/APPROVED/SENT/SUPERSEDED, 34-51); `quote_items` (BUY+LOGISTICS+OTHER=REAL COST; cost_price, logistics_cost, other_cost, markup_percent, unit_price, discount, total; supplier_id; is_alternative, 54-72); `margin_checks` (OK/WARNING/APPROVAL_REQUIRED/BLOCKED, 75-83); `override_records` (журнал override Margin Guard: violation_snapshot, threshold/actual, reason+justification обязательны, 86-115); `quote_send_checks` (PASSED/BLOCKED — каждая попытка отправки, 118-132) |
| `projects.py` | 17 | `contracts` (SoftDelete; статус DRAFT..COMPLETED; client/project/quote FK; contract_value, 13-28); `contract_versions` (31-38); `contract_clauses` (Contract Intelligence, risk_level, confidence, 41-53); `projects` (SoftDelete; статус PLANNING..ARCHIVED; planned_revenue/cost/margin; actual_* — deprecated cache, «не источник истины» (P1-4, коммент 77-79); health_status, 56-84); `project_health_components` (8 измерений + explanation/reasons, 87-96); `project_baselines` (DRAFT/APPROVED immutable, 99-109); `project_baseline_items` (snapshot JSON, 112-119); `specifications` (DRAFT/APPROVED/LOCKED, 122-131); `specification_versions` (134-145); `specification_items` (quantity, unit_price, technical_attributes, ACTIVE/REMOVED/CHANGED, source_requirement_id, 148-163); `specification_item_parameters` (166-171); `specification_diffs` (change_type, financial_impact, 174-186); `change_requests` (DRAFT→SUBMITTED→ANALYSIS→APPROVAL_REQUIRED→APPROVED/REJECTED→IMPLEMENTED; type SCOPE/SUBSTITUTION/…, 189-204); `change_request_items` (207-215); `change_impact_runs` (P0-7, totals/params снимки, 218-239); `change_impact_findings` (БЫЛО/СТАЛО/Δ + evidence + issue_id, 242-269); `closure_override_records` (P0-4: blockers_snapshot, blocker_resolutions по каждому блокеру, reason/financial_impact/justification обязательны, 272-302) |
| `procurement.py` | 6 | `procurement_requests` (DRAFT/IN_REVIEW/APPROVED/ORDERED/CLOSED/CANCELLED, 13-22); `procurement_request_items` (OPEN/QUOTED/ORDERED/FULFILLED/CANCELLED, 25-34); `supplier_quotes` (REQUESTED/RECEIVED/COMPARING/ACCEPTED/REJECTED/EXPIRED; ai_comment — рекомендация, не решение, 37-51); `supplier_quote_items` (54-64); `purchase_orders` (DRAFT..CLOSED; total, 67-81); `purchase_order_items` (received_quantity — приёмка, 84-95) |
| `supply.py` | 6 | `deliveries` (EXPECTED/IN_TRANSIT/RECEIVED/INSPECTION/ACCEPTED/PARTIALLY_ACCEPTED/REJECTED, 13-26); `delivery_items` (ordered/delivered/accepted/rejected_quantity; condition OK/DAMAGED/REPLACED/DEVIATION; serial_numbers; source_document_ref; unit_price факт P0-6, 29-47); `delivery_audits` (PENDING/OK/DEVIATIONS/FAILED; quantity/equipment/document/substitution/overdelivery/schedule/price_status — UNKNOWN при отсутствии данных, 50-66); `shortages` (OPEN/PARTIALLY_CLOSED/CLOSED/CANCELLED; purchase_order_item_id = ключ дедупликации P0-6, 69-89); `warehouses` (92-96); `stock_items` (quantity/reserved; UNIQUE warehouse+equipment; organization_id nullable — backfill, 99-115) |
| `execution.py` | 8 | `work_packages` (PLANNED/READY/IN_PROGRESS/BLOCKED/COMPLETED/ACCEPTED; readiness JSON, 13-27); `tasks` (NEW/IN_PROGRESS/DONE/CANCELLED/OVERDUE; source RULE/AI/USER/ESCALATION, 30-48); `installed_equipment` (SPEC→DELIVERY→INSTALL связка; status INSTALLED/VERIFIED/APPROVED/REJECTED; verification_status PENDING/VERIFIED/CONFLICT, 51-68); `acts` (DRAFT/SUBMITTED/APPROVED/REJECTED; amount; approved_by, 71-83); `as_built_documents` (RECEIVED/CHECKED/CONFLICT/APPROVED; checked_by/at; conflict_summary, 86-94); `as_built_items` (MATCHED/MISSING/EXTRA/CHANGED, 97-104); `handover_checks` (IN_PROGRESS/COMPLETED/FAILED; readiness READY/READY_WITH_WARNINGS/NOT_READY/UNKNOWN; scores; blockers, 107-118); `handover_check_items` (PASS/WARNING/FAIL/UNKNOWN; evidence_id, 121-129) |
| `finance.py` | 8 | `budgets` (DRAFT/ACTIVE/SUPERSEDED; planned_*, 13-22); `budget_items` (category EQUIPMENT/LOGISTICS/LABOR/SUBCONTRACT/OTHER, 25-30); `costs` (PLANNED/COMMITTED/ACTUAL; source_type PURCHASE_ORDER/DELIVERY/MANUAL/AI, 33-44); `revenues` (PLANNED/…; source_type ACT/CONTRACT/MANUAL, 47-56); `issues` (12 типов ТЗ §13; NEW..CLOSED; fingerprint-дедуп; expected/actual/difference JSON; occurrence_count, 59-87); `risks` (RISK SCORE = PROBABILITY × IMPACT; risk_level LOW/MEDIUM/HIGH/CRITICAL; methodology JSON; DETECTED/ASSESSED/MITIGATION_PLANNED/MONITORED/CLOSED, 90-109); `approval_requests` (PENDING/APPROVED/REJECTED/CANCELLED; mode SEQUENTIAL/PARALLEL, 112-124); `approval_steps` (WAITING/CURRENT/APPROVED/REJECTED/SKIPPED, 127-136) |
| `ai.py` | 11 | `ai_agents` (code UNIQUE RFQ_ANALYZER/…; autonomy_level 0..4, 13-23); `ai_prompts` + `ai_prompt_versions` (версионирование, model_policy, 26-44); `ai_tasks` (QUEUED/RUNNING/VALIDATING/WAITING_APPROVAL/COMPLETED/FAILED/CANCELLED; degradation_mode FULL_AI/LIMITED_AI/RULES_ONLY/MANUAL, 47-65); `ai_runs` (provider/model/prompt_version/tokens/cost/latency/failure_type, 68-90); `ai_tool_calls` (risk_level READ/LOW_WRITE/HIGH_WRITE/EXTERNAL_ACTION, 93-104); `ai_findings` (DETECTED/VALIDATED/REVIEW_REQUIRED/CONFIRMED/RESOLVED/REJECTED; confidence_level; evidence_level; issue_id, 107-128); `ai_finding_evidence` (131-134); `ai_feedback` (CONFIRMED/REJECTED/CORRECTED/…, 137-147); `knowledge_entries` (RAW/CANDIDATE/APPROVED/ARCHIVED, 150-163); `golden_cases` (эталонные кейсы evaluation, 166-179) |
| `integrations.py` | 10 | `notifications` (severity CRITICAL/WARNING/ACTION/INFO, 13-25); `notification_channels` (IN_APP/EMAIL/TELEGRAM/WEBHOOK — адаптеры, 28-35); `integrations` (provider email_imap/crm/erp_1c/warehouse/supplier_api/telegram; status CONNECTED/DEGRADED/ERROR/DISCONNECTED/AUTH_ERROR/RATE_LIMITED; credentials_encrypted Fernet; freshness_minutes, 38-55); `integration_events` (58-71); `webhook_endpoints` (74-81); `webhook_deliveries` (QUEUED/SENT/DELIVERED/FAILED/RETRYING/DEAD, retry 1m/5m/15m/1h/6h, 84-97); `email_messages` (RECEIVED/PROCESSED/DRAFT/APPROVAL/SENT/FAILED; sha256-дедуп; classification, 100-117); `imports` (STAGING/VALIDATED/CONFIRMED/IMPORTED/FAILED; XLSX/CSV/JSON; mapping подтверждает пользователь, 120-133); `tariff_plans` (136-146); `usage_counters` (149-156) |
| `system.py` | 20 | `workflows` (definition JSON {initial, states, transitions}, 13-21); `workflow_instances` (24-31); `workflow_transitions` (34-42); `business_rules` (VALIDATION/GUARD/AUTOMATION; condition/action JSON; DRAFT/TESTING/ACTIVE/DRY_RUN/PAUSED/ARCHIVED, 45-59); `rule_executions` (explainability-лог, 62-72); `business_calendar_days` (75-86); `events` (доменные события, schema_version, 89-97); `outbox_events` (PENDING/PROCESSED/FAILED; retry_count; last_error; next_retry_at, 100-114); `inbox_events` (117-126); `jobs` (QUEUED/RUNNING/COMPLETED/FAILED/CANCELLED/RETRYING; очереди default/document/ai/high_priority; progress_stage, 129-149); `audit_logs` (immutable; actor_type USER/AI/SYSTEM/API/IMPORT/INTEGRATION; old/new_value; source WEB_UI/API/WORKER/RULE/AI; ai_run_id; request_id; ip/user_agent, 152-167); `security_logs` (170-178); `entity_activity` (181-190); `comments` (mentions, 193-200); `project_truth_snapshots` (203-210); `project_truth_conflict_resolutions` (UNIQUE org+conflict_id; chosen_source; reason; FINALIZATION P1-3, 213-245); `idempotency_keys` (248-256); `revoked_tokens` (259-264); `feature_flags` (267-274); `system_status` (worker/scheduler/disk/backup/maintenance heartbeats, 277-288) |
| `collaboration.py` | 1 | `saved_views` (UNIQUE user+resource+name; фильтры/сорт; 21-34). **Comment НЕ дублируется** — реэкспорт из system.py (стр. 17, докстринг 1-9 фиксирует причину) |
| `notifications.py` | 1 | `notification_preferences` (muted_types, channels {in_app,email}, digest NONE/DAILY, 11-22) |
| `types.py` | — | JsonType (JSONB-variant), Money=Numeric(18,2), Rate, Confidence, InetType, VectorType=Text (pgvector-fallback) |

Константы статусов/enum централизованы в `app/models/__init__.py:7-41` (ISSUE_TYPES 12 типов, статусы LEAD/RFQ/QUOTE/CONTRACT/PROJECT/PO/DELIVERY/CHANGE, MATCH_TYPES/RESULTS, CONFIDENCE_LEVELS с границами ТЗ §11, DOCUMENT_STATUSES, HEALTH_*, EVENT_TYPES, ACTOR_TYPES, SOURCE_TYPES).

### 2.2 Счётчики строк живой БД (ro, 17.10)

Крупные: `projects` 1397 · `issues` 1377 · `equipment` 1296 · `audit_logs` 32585 · `rule_executions` 170615 · `events` 19604 · `outbox_events` 19621 · `deliveries` 1052 · `purchase_orders` 1105 · `procurement_requests` 1090 · `quotes` 658 · `quote_versions` 669 · `quote_items` 699 · `shortages` 623 · `change_requests` 289 · `approval_requests` 497 · `costs` 450 · `handover_checks` 370 · `documents` 227 · `notifications` 898 · `clients` 153 · `suppliers` 273 · `leads` 97 · `rfqs` 133 · `requirements` 13 · `jobs` 290 · `email_messages` 126 · `acts` 1 · `as_built_documents` 1 · `budgets` 1 · `supplier_quotes` 2 · `organizations` 8 · `users` 16 · `roles` 13 · `permissions` 108 · `role_permissions` 422 · `ai_agents` 10 · `ai_tasks` 19 · `ai_runs` 3 · `ai_findings` 9 · `ai_tool_calls` 18 · `business_rules` 21 · `workflows` 5.

Пустые таблицы (0 строк): `workflow_instances`, `workflow_transitions`, `inbox_events`, `webhook_endpoints`, `webhook_deliveries`, `integration_events`, `notification_channels`, `contract_versions`, `tariff_plans`, `usage_counters`, `auth_rate_limits`, `requirement_classifications`, `requirement_extract_links`, `requirement_parameters`, `specification_item_parameters`, `specification_diffs`(16), `project_truth_snapshots`, `project_truth_conflict_resolutions`, `clarification_answers`, `ai_feedback` — интерпретация в §13.

---

## 3. Реестр API (`app/api/v1/`, 30 файлов)

**Объём:** 228 явных декорированных эндпоинтов (GET 110, POST 100, PATCH 8, DELETE 10, PUT 0) + generic-CRUD `crud.build_crud_router` 5 маршрутов × **33 ресурса** (`RESOURCE_SPECS`, resources.py:618-950: inline 27 + post-переопределения documents/projects/leads/rfqs/quotes/knowledge) = **165** → суммарно ≈ **393 маршрута** на `/api/v1`. Права: `AuthContext.require("<resource>.<action>")` (core/context.py:18-44, permissions каталог `core/permissions.py:9-116`, 108 кодов в БД). Каталог прав × роли: `SYSTEM_ROLES` 13 ролей (permissions.py:119-179): OWNER, ADMIN (полные), COMMERCIAL_MANAGER, SALES_MANAGER, TECHNICAL_SPECIALIST, PROJECT_MANAGER, PROCUREMENT_MANAGER, WAREHOUSE_MANAGER, FINANCIAL_MANAGER (margin.override), ENGINEER, INSTALLATION_MANAGER, VIEWER, AUDITOR.

По доменам (файл → эндпоинты; «svc» — какие сервисы вызываются):

| Домен (файл) | Эндпоинты (метод путь) | Права / сервисы |
|---|---|---|
| **auth** `auth.py` (10) | POST /auth/register, /login, /mfa/enroll, /mfa/verify, /mfa/disable, /employee-login (вход по org_code MC-XXXXXX), /demo, /refresh, /logout; GET /auth/me | JWT + MFA TOTP (`services/mfa.py`); org_code/username (запрос 12.2) |
| **tenancy/admin** `admin.py` (24) | GET/POST /rules, /rules/simulate, /rules/{id}/test, /rules/executions; /calendar/days CRUD; /workflows; /feature-flags GET/POST; /permissions; /users GET/POST/PATCH/DELETE; /roles GET/POST/PATCH/DELETE; /organization GET/PATCH; /tariffs; /local-edition | `rule_engine`, BusinessCalendar, WorkflowDefinition; RBAC-администрирование |
| **apikeys** `apikeys.py` (3) | GET/POST /api-keys, DELETE /api-keys/{id} | scopes по каталогу PERMISSION_CODES (P0-1 F2); sha256-хеш |
| **approvals** `approvals.py` (3) | GET /approval-requests; POST /approval-requests/{id}/approve, /reject | approve-цепочки, mode SEQUENTIAL/PARALLEL |
| **attention** `attention.py` (1) | GET /attention/center | `attention_service` (READ-ONLY агрегат 8 источников) |
| **commercial** `clients.py` (6), `suppliers.py` (5), `leads.py` (1) | GET /clients/{id}/contacts|projects|quotes|issues|intelligence|analytics; аналогично /suppliers/{id}/…; POST /leads/{id}/transition | `lead_conversion_service` — единая WON-конверсия (создание/связывание клиента, перепривязка RFQ) |
| **rfqs** `rfqs.py` (15) | POST /import-excel, /from-email; POST /{id}/transition, /analyze; GET/PATCH /{id}/requirements…; POST /{id}/requirements/{rid}/transition, /match, /extract; GET /{id}/requirements/traceability, /extract-links; POST /extract-links/{id}/review; GET/POST /{id}/clarifications; POST /clarifications/{id}/action | `rfq_import` (Excel/email-парсер), `document_extractor` (HARDENING II: повторное извлечение без удаления связей), `matching_service`, `requirement_coverage_service`, классификация требований — только человеком (PATCH) |
| **quotes** `quotes.py` (16) | POST /quotes/{id}/transition; GET/POST /{id}/versions; POST /quote-versions/{id}/calculate, /margin-check; GET /{id}/items, /coverage, /diff; POST /{id}/submit-approval; GET /{id}/export (DOCX); POST /{id}/send; GET /{id}/send-checklist, /send-readiness; POST /{id}/readiness-override; GET/POST /{id}/margin-override | `domain/finance.calculate_quote` (маржа), `margin_guard_service` (единая защита APPROVED), `quote_transition_service.apply_quote_status_change` (P0-2: transition и PATCH идут через одну функцию), `quote_send_checklist_service`, `quote_readiness_service` (политика WARN), OverrideRecord |
| **contracts** `contracts.py` (3) | GET /contracts/next-number; POST /contracts/{id}/transition; POST /contracts/from-quote | workflow CONTRACT; Contract ↔ утверждённое КП |
| **projects** `projects.py` (33) | GET /projects/{id}/dashboard, /health, /truth (+ GET/POST /truth/snapshots, POST /truth/conflicts/{cid}/resolve, /truth/traceability), /timeline, /baselines; POST /baselines/{id}/approve; GET/POST /specifications…; GET /specifications/compare, /specification-items/{id}/supply-trace; POST /specification-versions/{id}/approve; POST /changes/{id}/submit|approve|reject|analyze|apply; GET /changes/{id}/impact; CRUD /changes/{id}/items; GET/POST /projects/{id}/closure-override; POST /projects/{id}/transition, /run-audit, /as-built-analysis, /handover-check; GET /forecast | `truth_service` + `truth_snapshot_service` (чистое чтение vs явные снимки), `source_priority` (конфликты), `closure_service` (ворота закрытия + override), `change_impact_service` (analyze/apply), `specification_service`, `analytics_service`, `finance_canon` |
| **procurement** `procurement.py` (10) | GET/POST /procurement-requests/{id}/items; POST /procurement-requests/{id}/place-order; GET /purchase-orders/{id}/items, /total-check; GET /{id}/supplier-quotes, /compare-suppliers; GET /projects/{id}/demand; POST /projects/{id}/demand/recalculate; POST /purchase-orders/{id}/transition | `demand_service` (P0-5), `finance_service.sync_po_committed_cost` (COMMITTED Cost), workflow PO; place-order — производный путь APPROVED PR → PO SENT (p15_contract_freeze) |
| **supply** `supply.py` (10) | POST /deliveries/{id}/receive (позиции, ge=0, атомарный инкремент, авто-статус PO только через машину); POST /deliveries/{id}/transition; GET /deliveries/{id}/items; POST /deliveries/{id}/items/{item}/link-spec; GET/POST /deliveries/{id}/audit; GET /shortages, /shortages/{id}; POST /shortages/{id}/resolve; GET /stock | `delivery_audit_service` (ORDERED vs DELIVERED vs SPEC, P0-6 overdelivery/schedule/price), `finance_service.sync_delivery_actual_cost`, shortage-дедупликация по PO-позиции |
| **execution** `execution.py` (5) | POST /work-packages/{id}/transition; POST /installed-equipment/{id}/verify; POST /as-built/{id}/check; POST /as-built/{id}/transition; POST /acts/{id}/transition | `execution_gate_service` (материальные ворота BLOCKED/PARTIAL/OPEN), as-built машина AS_BUILT (RECEIVED→CHECKED/CONFLICT→APPROVED, ENDPOINT_ONLY), ACT-переходы → Revenue (sync_act_revenue) |
| **finance** `finance_api.py` (7) | GET /projects/{id}/budget, /costs, /revenues, /finance-summary, /deal-link, /margin, /margin-waterfall | `finance_canon` (единый расчётный слой, §4.2) |
| **issues/risks** `issues.py` (7) | POST /issues; PATCH /issues/{id}; GET /issues, /issues/{id}; POST /issues/{id}/resolve; POST /risks/{id}/assess; POST /projects/{id}/risk-analysis | `issue_service` (fingerprint-дедуп), Risk Score probability×impact |
| **documents** `documents.py` (7) | POST /documents/upload; GET /{id}/processing-status, /versions, /download, /files/{key:path}, /evidence, /pages | `document_service` (pipeline 10 статусов), `storage.py` (local/S3-адаптер, signed_url) |
| **integrations** `integrations.py` (18) | GET /integrations/providers, /integrations; POST /integrations, /{id}/test, /{id}/sync; DELETE /{id}; POST /webhooks/incoming/{provider}; CRUD /webhooks; GET /{id}/deliveries; POST /{id}/test; GET /emails; POST /emails/inbound; POST /imports; POST /imports/{id}/confirm; GET /imports/{id} | `connectors` (реальные HTTP-провайдеры, §10), `webhooks` (HMAC + retry), `mailer` (SMTP) |
| **ai/assistant/dashboard** `dashboard.py` (21) | GET /search, /dashboard, /analytics/dashboard|commercial|procurement; POST /assistant/chat, /assistant/action; GET /ai/provider, /ai/agents; GET /ai-findings (+ /{id}/feedback, /{id}/evidence); GET/POST /ai/analyze; GET /ai/runs; GET /jobs/{id}; GET /notifications (+ /{id}/read, /read-all); GET /audit-logs, /security-logs | `ai.assistant` (ANSWER/WHY/EVIDENCE/IMPACT/ACTION, actions с requires_confirmation), `analytics_service`, `search_service` |
| **evaluation** `evaluation.py` (4) | GET/POST /ai/evaluation/cases; DELETE /{id}; POST /ai/evaluation/run | golden_cases (expected-проверки JSONPath-стиля) |
| **equipment** `equipment.py` (5) | GET /equipment/search; POST /equipment/match; GET/POST /equipment/{id}/alternatives; POST /equipment-alternatives/{id}/approve | `matching_service` + `domain/matching`; approve альтернатив — только человек |
| **comments/saved_views/prefs** (3+4+2) | GET/POST/DELETE /comments; CRUD /saved-views; GET/PATCH /notifications/preferences | |
| **billing** `billing.py` (3) | GET /billing/status, /billing/plans; POST /billing/subscribe | тариф plan на Organization (TRIAL/FREE/PRO_*) |
| **realtime** `realtime.py` (2) | POST /realtime/ticket; GET /realtime/stream | SSE-поллинг 2 c |
| **generic** `resources.py`→`crud.py` (33×5=165) | GET/POST /{resource}; GET/PATCH/DELETE /{resource}/{id} — clients, suppliers, equipment, equipment-categories, warehouses, stock-items, contracts, specifications, change-requests, purchase-orders, procurement-requests, supplier-quotes, deliveries, work-packages, tasks, installed-equipment, acts, as-built-documents, budgets, costs, revenues, risks, comments, supplier-offers, manufacturers, webhooks, emails, documents, projects, leads, rfqs, quotes, knowledge | единый `patch_item`/`create_item` со статус-гардами (см. ниже) |

**Гарды generic CRUD** (`crud.py`): `ResourceSpec` поля `workflow_entity`, `allowed_statuses` (P0-1 F1: tasks/budgets/supplier-quotes/emails/knowledge), `status_immutable` (specifications, change-requests), `ENDPOINT_ONLY` (deliveries/acts/work-packages → PATCH 409), `write_fields` (crud.py:48-61). `_validate_status_value` (crud.py:148-168) — статус обязан быть непустой строкой из allowed-набора; create для workflow-сущностей принуждает initial_state (crud.py:248-256); PATCH прогоняет `lifecycle_service.enforce_patch_status` → workflow-машину → `margin_guard` → `closure_gate` → `quote_send_check` (crud.py:347-355, lifecycle_service.py:144-146). Константы PO_COMMITTED_STATUSES/ACT-логика: `finance_service.py:63,75-77`.

---

## 4. Сервисный и доменный слой

### 4.1 `app/services/` — 36 модулей (13 587 строк суммарно)

| Сервис | Строк | Назначение (по докстрингу + коду) |
|---|---|---|
| `finance_canon.py` | 551 | **Единый финансовый канон** — один слой расчёта для всех потребителей (Truth, closure, analytics, finance_api, rule_engine, AI). Kinds: QUOTE_VERSION_MARGIN, BASELINE (Budget ACTIVE), COMMITTED (PO), ACTUAL (Delivery/Acт), PROJECT_FORECAST_MARGIN… Правила владельца 11.10: аванс ≠ выручка; ACT APPROVED → Revenue синхронно; D-10 — сумма заказа = Σ позиций (расхождение видно как PO_TOTAL_MISMATCH, авто-исправления нет). Формула маржи версии: `margin = total − cost; margin_percent = margin/total×100` (FINANCIAL_KINDS, finance_canon.py:70+) |
| `finance_service.py` | 320 | P1-4 семантика PLANNED/COMMITTED/ACTUAL/PROJECTED/BASELINE/CURRENT/VARIANCE; производные записи: `sync_po_committed_cost` (PO → Cost COMMITTED), `sync_delivery_actual_cost` (accepted delivery → ACTUAL Cost), `sync_act_revenue` (ACT APPROVED → Revenue) — upsert по source_type+source_id (идемпотентно) |
| `domain/finance.py` | 5.8K | Формулы: QuoteItemCalc.real_cost = (BUY+LOGISTICS+OTHER)×qty (ТЗ 17 ч.2); base_sale = buy×(1+markup%)×qty; sale = base_sale − discount; margin_guard_status (min 18%, critical 10%); margin_waterfall; forecast_margin (Decimal, ROUND_HALF_UP) |
| `margin_guard_service.py` | 111 | **Единая точка защиты КП** (P0-2): `evaluate_quote_guard()` — единственный источник оценки; блок APPROVED ниже критического порога не проходит ни одним путём; override → override_records |
| `closure_service.py` | 292 | **Единая точка Closure Gate** (P0-4): `evaluate_closure_gate()` — детерминированные блокеры из данных (handover NOT_READY, открытые shortages, открытые critical issues, as-built CONFLICT и т.п.); override осознанный → closure_override_records (кто/почему/влияние по КАЖДОМУ блокеру) |
| `truth_service.py` | 459 | Project Truth из связанных сущностей (не «магическая» таблица); Issue Engine, Project Health (8 измерений), delivery-линзы |
| `truth_snapshot_service.py` | 599 | P1-3 финализация: GET /truth — чистое чтение; снимок/резолюция конфликта — только явные POST-действия (право project.update), UNIQUE org+conflict_id, конфликт_id стабилен при неизменных сторонах |
| `domain/source_priority.py` | 9.4K | Ранги: APPROVED_SYSTEM_RECORD=10, APPROVED_DOCUMENT=20, SIGNED_CONTRACT=30, USER_CONFIRMED=40, EXTERNAL_INTEGRATION=50, AI_EXTRACTION=60, AI_INFERENCE=70 (стр. 27-33); `resolve_facts()`: RESOLVED / CONFLICT (обе стороны видны, resolution UNRESOLVED до явного решения; при равном ранге — более поздняя запись) |
| `attention_service.py` | 1063 | Attention Center — READ-ONLY агрегат: issues, Truth-конфликты, delivery/shortages, Margin Guard, approvals, Closure Gate, Change Impact, /health |
| `delivery_audit_service.py` | 763 | Аудит поставки: quantity/equipment/document/substitution + P0-6 overdelivery/schedule/price; UNKNOWN при отсутствии данных («не выдумываем отклонение»); авто-создание Issues с дедупом |
| `demand_service.py` / `domain/demand.py` | 542/16.5K | Demand Engine: REQUIRED→STOCK→RESERVED→AVAILABLE→ORDERED→CONFIRMED→EXPECTED→RECEIVED→RECEIVED_PENDING→INSTALLED→GAP; row_status COVERED/PARTIAL/OPEN/RISK; риск остановки проекта; recalculate синхронизирует Issues |
| `change_impact_service.py` | 896 | P0-7: расчётный слой последствий CR (БЫЛО→СТАЛО→ПОСЛЕДСТВИЯ с evidence); apply только после APPROVED; Issues дедуплицируются |
| `rule_engine.py` | 760 | Runtime правил: build_facts, бизнес-календарь (пн-пт + BusinessCalendarDay), прогон ACTIVE/DRY_RUN правил + builtin, RuleExecution-лог, действия CREATE_ISSUE/CREATE_APPROVAL/NOTIFY/ESCALATE/TASK |
| `domain/rules.py` | 9.2K | Condition Engine: 19 операторов (eq/gt/between/changed/overdue/within_days…), без произвольного кода; builtin_rules (margin) |
| `domain/workflows.py` | 16.8K | 16 статус-машин WORKFLOW_DEFINITIONS: LEAD, RFQ, QUOTE, CONTRACT, PROJECT, CHANGE_REQUEST, PROCUREMENT_REQUEST, PURCHASE_ORDER, DELIVERY, SHORTAGE, WORK_PACKAGE, AS_BUILT, ACT, ISSUE, RISK, REQUIREMENT (стр. 12-240); can_transition/assert_transition/allowed_targets (259-294); терминальные состояния объявлены |
| `document_service.py` / `document_extractor.py` | 301/350 | Document Intelligence pipeline UPLOAD→VALIDATE→SAVE→CLASSIFY→OCR/TEXT→EXTRACT→VALIDATE→MATCH→EVIDENCE→INDEX→READY; извлечение таблиц (pdf/docx/xlsx/csv); HARDENING II: повторное извлечение НЕ удаляет требования, журнал requirement_extract_links |
| `execution_gate_service.py` | 129 | Материальные ворота (P1-6): BLOCKED (принято 0 — монтаж невозможен), PARTIAL, OPEN; монтаж/закрытие WP под воротами |
| `requirement_coverage_service.py` | 531 | Покрытие КП и трассировка RFQ→исполнение ТОЛЬКО по доказанным связям (QuoteItem.requirement_id, SpecificationItem.source_requirement_id, дальше по specification_item_id) |
| `quote_readiness_service.py` / `quote_send_checklist_service.py` | 215/167 | Политика готовности КП (WARN до решения владельца) и pre-send чеклист (каждая попытка → quote_send_checks) |
| `quote_transition_service.py` | 115 | `apply_quote_status_change()` — обе точки смены статуса КП (transition и PATCH) проходят через одну функцию (P0-2) |
| `lifecycle_service.py` | 207 | Ворота закрытия проекта/договора + enforce_patch_status (единый PATCH-enforcement статусов) |
| `issue_service.py` | 183 | Issue Engine с fingerprint-дедупликацией (occurrence_count) |
| `matching_service.py` / `domain/matching.py` | 61/8.3K | Matching Engine: normalize_article (омоглифы А→A…), score_requirement_to_equipment, confidence_level (95-100 HIGH / 80-94 MEDIUM / 60-79 LOW / <60 HUMAN REVIEW), needs_human_review |
| `analytics_service.py` | 355 | Executive dashboard, коммерческая/закупочная аналитика, Intelligence (клиент/поставщик) |
| `search_service.py` | 224 | Глобальный поиск по сущностям |
| `specification_service.py` | 87 | Версии/позиции/сравнение спецификаций |
| `lead_conversion_service.py` | 57 | Единая WON-конверсия лида (transition и PATCH — один сервис) |
| `rfq_import.py` | 230 | Импорт RFQ из Excel/email (гибкое распознавание колонок/строк) |
| `connectors.py` | 938 | Реальные коннекторы (§10) |
| `mailer.py` | 52 | Исходящая почта через интеграцию provider=mailbox (SMTP+TLS, вложения DOCX); не подключён — честный DRAFT_ONLY |
| `storage.py` | 112 | StorageAdapter: LocalStorage + S3-адаптер (s3_endpoint_url/bucket из settings; локально подписанный URL — файловый вариант) |
| `webhooks.py` | 311 | Исходящие webhooks: outbox → enqueue → Job `webhook.deliver` → HTTP POST HMAC-SHA256; retry 1м/5м/15м/1ч/6ч → DEAD |
| `maintenance_service.py` | 32.2K байт | §12 |
| `backup_verifier.py` | 180 | §12 |
| `storage_monitor.py` | 214 | §12 |
| `mfa.py` | 114 | TOTP: секрет Fernet, backup-коды sha256, mfa-JWT 5 мин |

### 4.2 Сводка ключевых правил

- **Маржа/costs**: расчёт маржи версии КП — `domain/finance.calculate_quote` + `finance_canon` (kind QUOTE_VERSION_MARGIN); производные затраты/выручка — `finance_service.sync_*`; канонические kinds — `finance_canon.FINANCIAL_KINDS` (finance_canon.py:70+).
- **Source Priority**: `domain/source_priority.py` (ранги 10..70, стр. 27-33; conflict_id — sha256-хеш сторон, стр. 52).
- **Truth/конфликты**: `domain/truth.py` (TruthLine: agreed/planned/ordered/confirmed/expected/delivered/installed/approved/changed/unknown/at_risk + match_basis EQUIPMENT_ID|PART_NUMBER|UNMATCHED — связывание по описанию запрещено, стр. 11-75) + `truth_service` + `truth_snapshot_service`.
- **Closure**: `closure_service.evaluate_closure_gate()` + `lifecycle_service` (проект в COMPLETED блокируется при NOT_READY/открытых недопоставках) + `closure_override_records`.
- **Demand**: `domain/demand.compute_demand` (стр. 209+) — серверная формула GAP; statuses PO/DELIVERY зафиксированы константами (стр. 119-127).

---

## 5. AI-подсистема (`app/ai/`)

### 5.1 Gateway (`ai/gateway.py`, 237 строк)

- «Ни один модуль не вызывает провайдера напрямую» (докстринг). Политики: FAST/BALANCED/REASONING/VISION/LONG_CONTEXT/EMBEDDING/OCR (стр. 20); маппинг политик на модели настроек — `model_for_policy` (192-201).
- Провайдеры **реализованы в самом gateway.py** (каталог `app/ai/providers/` — пустой): `MockProvider` (детерминированный, staged-ответы по input_hash; default = `{"status":"MOCK_NO_RESPONSE", …}`; псевдо-embedding 64-мерный hash-bag, стр. 56-97), `OpenAICompatibleProvider` (httpx POST /chat/completions, temperature 0.1, json_object, timeout 120; /embeddings, стр. 124-173), `GeminiProvider` (наследник, стр. 176-178). Реестр: mock/openai/openai-compatible/gemini; **неизвестное имя → mock** (185-189).
- **Fallback**: исключение основного провайдера → mock-вызов с meta.fallback_reason="provider_error", fallback_used=True (219-226).
- **Журналирование**: каждый вызов → строка `AiRun` (provider/model/policy/tokens/latency/cost/input_hash) (228-236); журнал tool calls → `AiToolCalls`; бюджет: `ai_monthly_budget_limit` (0 = без лимита) — поле настроек, явного enforcement-кода в gateway не обнаружено.
- Ошибки: не-JSON ответы разбираются `_parse_model_json` (срез фенсеров, стр. 101-121); run/finding fail → `fail_task` (ai/agents.py:123-126).

### 5.2 Агенты (`ai/agents.py`) — 18 агентов

Реестр `AGENT_SPECS` (стр. 38-95): DOCUMENT_CLASSIFIER, DOCUMENT_ANALYZER, RFQ_ANALYZER, EQUIPMENT_MATCHER, SUBSTITUTION_ANALYST, CONTRACT_AUDITOR, SPECIFICATION_ANALYST, DELIVERY_AUDITOR, PROJECT_AUDITOR, FINANCIAL_ANALYST, RISK_ANALYST, HANDOVER_AUDITOR, AS_BUILT_AUDITOR, CLARIFICATION_AGENT, KNOWLEDGE_AGENT, FORECAST_AGENT, ASSISTANT, ROOT_CAUSE_AGENT. У каждого: purpose, task_types, tools, permissions, model_policy, output_schema, autonomy_level (0..4). Orchestrator `run_agent` (189-214): создаёт AiTask → RUNNING → runner → валидация «output обязателен dict» → COMPLETED/FAILED. `save_finding` (131-173): AI finding — НЕ бизнес-факт; confidence<0.6 → REVIEW_REQUIRED; evidence-строки пишутся в `evidence` + связку `ai_finding_evidence`; дедуп по fingerprint.

### 5.3 Runners (`ai/runners.py`, 70K, 18 @runner) и инструменты (`ai/tools.py`, 11 @tool)

- Runner'ы зарегистрированы для всех 18 агентов (runners.py:66-1080). Архитектура: **детерминированный анализ поверх инструментов БД + Model Gateway только для формулировок** — т.е. при mock-провайдере анализ остаётся осмысленным (правила, диффы, сверки), а LLM-часть деградирует честно.
- 11 инструментов с permission/risk-уровнями (tools.py:23-48, 83-270): get_project_truth, get_issues, search_equipment, get_rfq, get_requirements, get_document_text, get_document_tables, get_equipment, get_alternatives, search_knowledge, get_financials — все READ/risk READ, allowed_agents ["*"]; `invoke_tool` проверяет права агента и пишет `ai_tool_calls` (48-70). **execute_sql у AI нет** (докстринг tools.py).
- Assistant (`ai/assistant.py`): ответ строится из данных системы (не выдумывается) — ключевые слова запроса → выборки issues/shortages/tasks/docs + citations; действия возвращаются с `requires_confirmation` (Human-in-the-loop, докстринг/стр. 1-10).
- Evaluation: golden_cases (модель ai.py:166-179) + POST /ai/evaluation/run (api/v1/evaluation.py:166).

---

## 6. События и автоматизация

### 6.1 Событийный каркас

- `core/events.py`: `emit_event` пишет `EventRecord` + `OutboxEvent` атомарно с бизнес-транзакцией (outbox-паттерн; events.py:63-88); `process_outbox` (124+) — at-least-once доставка, retry/backoff (`next_retry_at`, `last_error` — P1-1); подписки декоратором `@events.on(...)` (50) / `on_any` (59).
- **Подписчики уведомлений** (`events/subscribers.py`, 7 хендлеров): ISSUE_CREATED (99), PROJECT_CREATED (138), CONTRACT_CREATED (167), PURCHASE_REQUEST_CREATED+PURCHASE_ORDER_CREATED (193), CLIENT_CREATED (227), APPROVAL_REQUESTED+APPROVAL_DECIDED (250), JOB_FAILED (286). Адресация по ролям через `ROLE_ALIASES` + fallback на ADMIN (стр. 19-45, 56).
- **Автозапуск правил** (`events/rule_runner.py`): RULED_EVENTS (48+) — PROJECT_CREATED, BASELINE_APPROVED, HANDOVER_*, CONTRACT_CREATED, DELIVERY_RECEIVED/AUDITED, SHORTAGE_DETECTED, SUBSTITUTION_DETECTED, REQUIREMENT_EXTRACTED, SPECIFICATION_CHANGED, CHANGE_APPROVED, QUOTE_* (QUOTE_CREATED/UPDATED/SUBMITTED/APPROVED/SENT/WON/LOST — активны с Task 32), RFQ_CREATED; осознанно НЕ подключены ISSUE_*/DOCUMENT_*/CLIENT_CREATED/JOB_FAILED и DELIVERY_ITEM (дедуп-соображения, докстринг 6-37).

### 6.2 Воркеры (`app/workers/`)

- `runner.py`: главный цикл — jobs + outbox + retry; **in-process** старт при `local_edition`/не-production (main.py:42-45) либо `python -m app.workers.runner`. P1.6-2: flock single-instance (`<data>/worker.lock`), heartbeat в `system_status['worker']` каждые 10 c, done-callback → DEAD (runner.py:1-60). Периодика планировщика 60 c.
- `scheduler.py` — задачи (каждый тик/интервал): revive_zombie_jobs (RUNNING > 15 мин → QUEUED), fail_stale_ai_tasks (> 15 мин → FAILED), deadline_reminders (окно 3 дня, дедуп 24 ч), approval_sla_check (48 ч → эскалация роли org.settings.approval_escalation_role, раз в сутки), overdue_task_escalation (дедуп 24 ч), rule_control_run (ежедневный прогон правил по активным PROJECT/открытым QUOTE, RULE_CONTROL_RUN_INTERVAL 24 ч), daily_maintenance_scheduled (24 ч). Side-effect импорт rule_runner — подписчики правил всегда зарегистрированы.
- `handlers/`: `DOCUMENT_PROCESSING` (полный пайплайн со статусами этапов, дедуп AsBuilt при пересверке), `AI_ANALYSIS` + `PROJECT_AUDIT` (через Orchestrator), `webhook.deliver` (webhooks.py:130).
- Реестр jobs: `core/jobs.py` HANDLERS (enqueue с idempotency_key, priority 10/30/50/90 → очереди high_priority/default/low).

---

## 7. Права, изоляция, аудит

- **Аутентификация**: JWT HS256 (access 12 ч, refresh 30 дней) + **API-key** (sha256-хеш, expires_at, организация ACTIVE — fail-closed 401 после P0-1 F2; `context.py:75-128`, actor_db_id не пишет api:<name> в user-FK) + MFA TOTP; `/auth/demo` — demo-вход (auth.py:281).
- **AuthContext** (`core/context.py:18-44`): user_id, organization_id, permissions set, roles, is_demo, actor_type; `require()` → 403; `tenant_filter(auth)` выставляет ContextVar'ы.
- **Tenant Guard** (`core/tenant_guard.py`): SQLAlchemy before_flush на уровне sync Session — cross-tenant write → IntegrityError; автозаполнение organization_id на new-объектах; GLOBAL_TABLES (roles, manufacturers, ai_agents, security_logs, auth_rate_limits и таблицы без колонки) — стр. 30-40. RLS-замена для SQLite (ТЗ Part 13).
- **Аудит** (`core/audit.py`): `audit()` — каждая операция CREATE/UPDATE/DELETE/APPROVE/REJECT/AI_ACTION → `audit_logs` (immutable, old/new_value, source по умолчанию из контекста — P0; стр. 17-56); `activity()` → entity_activity; `notify()` → notifications (с учётом notification_preferences muted_types); `security_event()` → security_logs; `emit_event()` → events+outbox. В БД: audit_logs 32 585 строк, security_logs 667.
- **Soft-delete**: миксин `SoftDelete` на clients/suppliers/leads/rfqs/contracts/projects/equipment/documents (+ deleted_at добавлен миграцией для quotes/rfqs — core/migrations.py COLUMNS).
- **Rate limit**: `core/ratelimit.py` — login 10/мин, API 600/мин (настройки), ключ деградации в digest бакета (после P0-1 — включая API-key); `auth_rate_limits` (in-DB счётчик логина).
- **Idempotency** (`core/idempotency.py`): `Idempotency-Mfa-Key`/`Idempotency-Key` → `idempotency_keys` (UNIQUE org+key+endpoint), переигрывание POST-ответов до контекста.
- **Envelope**: `core/envelope.py` — `{data, meta}` / 202 accepted; ошибки — `core/errors.py` (единый `{error:{code,message,details,request_id}}`, register_exception_handlers в main).
- **Permissions**: 108 кодов `<resource>.<action>` + wildcard `task.*`; `has_permission` (permissions.py:184); спец-права: `margin.override`, `closure.override`.

---

## 8. Seed и миграции

- **Seed** (`app/seed/bootstrap.py`, 1245 строк): `seed_if_empty` (59) — если организаций нет и `seed_demo_on_start`; сценарий «Северный завод» (докстринг: запрос → ТЗ → КП v1→v3 с Margin Guard → договор → проект → спецификация v3→v5 → закупка → недопоставка 18/20 → Issue → монтаж → as-built → handover); функции: `_seed_rbac` (118), `_seed_org_users` (141, демо-орг «ООО «МодульИнжиниринг» (демо)»), `_seed_catalog` (175: производители/категории/оборудование), `_seed_partners` (284), `_seed_scenario` (314 — основной демо-набор), `_seed_rules_workflows_agents` (1099: BusinessRules/WorkflowDefinitions/AiAgents), `_seed_knowledge_integrations` (1216). Файлы демо-документов — `data/storage/seed/{PROJECT,CONTRACT,RFQ,DELIVERY}/*.pdf`.
- **sync_rbac** (76) — идемпотентный, выполняется на КАЖДОМ старте независимо от seed (main.py:37-40): системные роли из `SYSTEM_ROLES` + недостающие Permission/RolePermission.
- **Миграции**: Alembic (`alembic.ini`, `migrations/`) — **одна ревизия**: `migrations/versions/20261003_1738-83a4647eb892_initial_schema.py`; env берёт URL из settings. Реальная эволюция схемы в локальной сборке — `core/migrations.py` COLUMNS (идемпотентные ALTER + backfill: org_code/trial_ends_at, username, MFA-колонки, webhook secret_encrypted, deleted_at КП/RFQ, stock_items.organization_id, delivery_items.unit_price, delivery_audits 3 статуса P0-6, shortages.purchase_order_item_id, outbox last_error/next_retry_at — стр. 19-45) + backfill-функции.
- **Скрипты**: `scripts/backup_db.sh`, `restore_db.sh` (integrity-check + safety-копия), `restore_full.sh` (изолированное восстановление DB+FILES), `sanitize_orphans.py` (протокол BEFORE→BACKUP→MIGRATION→AFTER→VALIDATION перед FK-ON), `start_pilot.sh`, `security/key_migration_tool.py`, `security/maintenance_lock.sh`.

---

## 9. Тесты (`tests/`, инвентаризация, запуск не выполнялся)

Харнес: `run_isolated.py` (каждый набор — свой uvicorn на случайном порту + tempdir-SQLite + свой storage/offsite), `isolated_backend.py`, `storage_isolation.py` (обязательный контракт изоляции), `bootstrap_selftest.sh`; артефакты прогонов — `tests/artifacts/`.

| Файл | Строк | Назначение |
|---|---|---|
| `smoke/run_smoke.py` | 2333 | 12 критических сценариев P0-1..P0-4 + P0-8 watchlist (сквозная цепочка SMOKE-{ts}) |
| `smoke/smoke_common.py` | 318 | каркас smoke; fail-closed на живой :3010 (не падает в дефолт) |
| `regression_p0_integrity.py` | 726 | S1 A1 статус-гарды / S2 API-key tenant / S3 приёмка PO / S4 as-built (226 проверок) |
| `regression_financial_canon.py` | 903 | 16 сценариев канона + 4 воспроизведения исторических расхождений (D-10) |
| `regression_rfq_hardening2.py` | 710 | 18 сценариев повторного извлечения/истории связей |
| `regression_rfq_traceability.py` | 683 | 20 сценариев трассировки RFQ→требования |
| `regression_delivery_acceptance.py` | 678 | приёмка поставки + SPEC→PO→DELIVERY трассировка |
| `regression_storage_isolation.py` | 1107 | TDD fail-closed контракта изоляции |
| `regression_shortage_resolution.py` | 555 | разрешение дефицитов + пересчёт Demand |
| `regression_attention_center.py` | 532 | 15 сценариев Attention Center |
| `regression_spec_linking.py` | 471 | ручное сопоставление позиций поставки |
| `regression_truth_persistence.py` | 461 | 17 сценариев FINALIZATION (снимки/конфликты) |
| `p15_pilot_trace.py` | 469 | полный user-flow «Техническая поставка» (15+ шагов) |
| `regression_po_transitions.py` | 454 | контракт PO /transition + данные UI-карточки |
| `e2e_p07_apply_chain.py` | 409 | CR APPROVED → APPLY → новая версия спеки |
| `regression_acts_lifecycle.py` | 349 | жизненный цикл акта → Revenue |
| `regression_p1_1_outbox.py` | 298 | multi-org outbox, retry/backoff, poisoned-context |
| `regression_truth_matching_strictness.py` | 297 | строгость связывания позиций + межпроцессные снимки |
| `regression_demo_stabilization.py` | 241 | T-02/T-03/T-04 демо-фиксы |
| `p15_contract_freeze.py` | 256 | контрактная заморозка, place-order производный путь |
| `e2e_financial_write_guards.py` | 303 | D-3/D-7 защита ручных финансовых записей |
| `backup_selftest.py` | 308 | изолированные тесты backup/offsite-харденинга |
| `e2e_p1_10_backup_restore.py` | 211 | backup/restore/retention/offsite/log rotation |
| `regression_p1_3_truth_conflicts.py` | 219 | Source Priority + конфликты |
| `regression_p1_4_finance.py` | 225 | PO→COMMITTED, delivery→ACTUAL, ACT→Revenue идемпотентно |
| `e2e_p1_7_security.py` | 190 | реальные негативные security-запросы, production fail-fast |
| `e2e_p1_8_foreign_keys.py` | 184 | FK enforcement + санация |
| `regression_demo_seed_canon.py` | 160 | демо-seed ↔ канон (D-9) |
| `e2e_p1_6_material_gates.py` | 149 | материальные ворота монтажа |
| `e2e_p1_5_quote_approval_version.py` | 140 | approve привязан к версии КП |
| `e2e_p1_9_handover_dedup.py` | 107 | HANDOVER NOT_HEALTHY → CRITICAL + дедуп |
| `p1_6_pilot_readiness.py` | 707 | консолидированная регрессия pilot readiness (2 FAIL дисковых pressure-сценариев — окружение, pre-existing) |
| `_snapshot_race_worker.py` | 81 | воркер межпроцессного теста снимков |

---

## 10. Интеграции (`services/connectors.py`, 938 строк)

- Каталог провайдеров (ProviderSpec с полями/секретами, стр. 88-225): **Bitrix24** (CRM, web-hook REST), **amoCRM**, **Почтовый ящик (IMAP/SMTP mailbox)**, **1С:OData** (erp_1c), **Telegram** (messaging) — объявлены реальные HTTP-провайдеры: `test_connection()` — боевой запрос к API, `sync_provider()` — реальный импорт (лиды CRM → leads, номенклатура → equipment); secret=True поля шифруются Fernet → `integrations.credentials_encrypted` (стр. 27-52).
- Факт в живой БД: `integrations` — 3 записи; `integration_events` — 0 (обменов не происходило); `webhook_endpoints/deliveries` — 0.
- **Входящая почта**: `POST /integrations/webhooks/incoming/{provider}`, `POST /emails/inbound` + `POST /rfqs/from-email` — парсер писем в RFQ (rfq_import.py); email_messages 126 (в основном тест/демо). Mailer — реальный SMTP при подключённом ящике, иначе DRAFT_ONLY (mailer.py:1-10).
- feature flag `email_connector:false` (config.py:65) — email-коннектор по умолчанию выключен.
- Вывод: интеграционный каркас полноценный (коннекторы/шифрование/журнал/синхронизация), но в живом контуре внешние системы фактически не подключены (0 обменов) — все рабочие данные созданы вручную/через API/seed/smoke.

---

## 11. Хранилище файлов (`data/storage/`)

- Структура: `data/storage/seed/{ENTITY_TYPE}/*.pdf` (файлы демо-сценария), `data/storage/org-<orgid>/doc-<docid>/v<N>-<имя файла>` (загруженные документы; наблюдаются org-259c4ce0…, org-db91b07e…, org-6bc26831… — последние преимущественно SMOKE-заглушки *.txt).
- Пишет: `services/storage.py` LocalStorage (save/read/delete/signed_url; путь нормализуется — `..` → `_`, storage.py:24-38) через `document_service`/`documents.py:24` (upload); ключ документа — `document_versions.storage_key`. S3-адаптер активируется `storage_backend="s3"` (не активен).
- Харденинг: upload-ограничения `upload_max_bytes` 100 МБ + расширения; `/documents/files/{key:path}` отдаёт только из STORAGE_DIR.
- Объём (из worklog D1/DISK-FREE): storage ≈ 1.9 МБ бизнес-файлов; основной вес data/ — БД и копии.

---

## 12. Резервное копирование

- **Цикл (ежедневно, scheduler → daily_maintenance)**: backup → retention → offsite → log rotation (`maintenance_service.run_daily_maintenance`, 566+; scheduler.py:320-370).
- **BACKUP**: онлайн-снапшот SQLite Backup API → `data/backups/modulcontrol-YYYYMMDD-HHMMSS.db` (create_backup, 77+); **FULL**: `data/backups/full/modulcontrol-full-<ts>/{database.db, storage.tar.gz, manifest.json}` (create_full_backup, 115+).
- **Ретенция**: `KEEP_BACKUPS=3` (db), `KEEP_OFFSITE=2`, `keep_full_backups=2` (settings), `MAX_LOG_BYTES=100 МБ`, `KEEP_LOG_ARCHIVES=5` (maintenance_service.py:51-56). Отбор/ретенция только по каноническому имени `^modulcontrol-\d{8}-\d{6}\.db$` (BACKUP_NAME_RE, стр. 59) — мусор fake-*.db исключается, не удаляется молча.
- **OFFSITE**: `copy_offsite()` → `OFFSITE_DIR = settings.backup_offsite_dir` = `/home/z/my-project/offsite-backups` (config.py:80); проверки: свободное место `DEFAULT_MIN_FREE_MB=512`, свежесть `DEFAULT_OFFSITE_MAX_AGE_H=48` (стр. 60-63). **Нюанс**: offsite-каталог на том же overlay-диске workspace (перенос на /home/sync обсуждается в DISK-FREE-анализе, решение за владельцем).
- **Верификация содержимого** (`backup_verifier.py`): BACKUP_OK/BACKUP_STALE/BACKUP_INVALID по обязательным таблицам (REQUIRED_TABLES: organizations, users, projects, quotes, contracts, purchase_orders, purchase_order_items, costs, revenues, acts — стр. 24-35) и бизнес-базлайну (`data/backups/business-baseline.json`); урок инцидента 11.10 (schema-only копия прошла integrity_check).
- **Restore**: `scripts/restore_db.sh` / `restore_full.sh` (изолированно, живые пути не трогает).
- **G-1**: все разрушительные операции проходят `storage_guard.assert_write_path` (§1.4); отказ → `REFUSED_NO_LIVE_PERMISSION` в system_status.
- Health-контроль: BACKUP-компонент `/health` считает DEGRADED при возрасте последней копии > 36 ч (main.py:119, 228-247). Текущее: latest_age_h ≈ 3.7, OK.
- История в `data/backups/`: modulcontrol-20261007-203423, -20261011-075649, -20261014-202658 (+ full от 17.10 06:02 и 08:25; offsite: modulcontrol-20261017-082509.db); аномальные `modulcontrol-fake-8.db`, `modulcontrol-fake-9.db` — pre-existing (вопрос владельцу, worklog P0-1).

---

## 13. Аномалии, упрощения и заглушки (наблюдения)

1. **`app/repositories/` и `app/schemas/` — пустые** (только пустые `__init__.py`). Слои, заявленные структурой, не существуют; Pydantic-схемы запросов не централизованы (generic CRUD принимает `payload: dict` — crud.py; спец-маршруты валидируют вручную).
2. **`app/ai/providers/` — пустой каталог**; все провайдеры в `gateway.py`. Провайдер по умолчанию — **mock** (`ai_provider="mock"`): без `.env`-ключа реальные LLM-вызовы не выполняются; MockProvider без staged-ответа возвращает `MOCK_NO_RESPONSE` (gateway.py:77). При этом runner'ы агентов в основном детерминированы — анализ не «пустой», но LLM-формулировки деградируют.
3. **AI-бюджет не enforced в коде**: `ai_monthly_budget_limit` есть в настройках (config.py:51) и cost пишется в ai_runs, но механизма блокировки по лимиту в gateway/agents не обнаружено.
4. **17 таблиц с 0 строк** при живой эксплуатации (§2.2): `workflow_instances/workflow_transitions` (WorkflowDefinition сеется, но инстансы не материализуются — статусы живут в колонках сущностей), `project_truth_snapshots`/`project_truth_conflict_resolutions` (механизм реализован, не использовался), `requirement_classifications/extract_links/parameters`, `inbox_events`, `webhook_*`, `integration_events`, `contract_versions`, `notification_channels`, `tariff_plans`/`usage_counters` (billing-модель не заполнена), `auth_rate_limits`, `clarification_answers`, `ai_feedback`.
5. **Асимметрия данных демо/пилота**: requirements=13, supplier_quotes=2, acts=1, as_built_documents=1, budgets=1 при projects=1397 — большинство проектов порождены smoke/тестами и не проходят полный цикл; контрольные контуры (акты, as-built, бюджеты) в живой БД почти не exercised.
6. **Alembic фактически не сопровождается**: единственная ревизия initial_schema (03.10); вся последующая эволюция — самописные идемпотентные ALTER в `core/migrations.py` (риск расхождения с заявленным «Alembic в production», db.py:114).
7. **Offsite на том же диске**: `backup_offsite_dir=/home/z/my-project/offsite-backups` — не отдельный носитель (анти-паттерн «offsite» внутри workspace; перенос обсуждается, решение не принято).
8. **`/ready` — заглушка** (`{"status":"OK"}` без проверок, main.py:109-111) в отличие от глубокого `/health`.
9. **Незадокументированные статусы свободно-словарных сущностей**: clients/suppliers/equipment/warehouses (status без allowed_statuses; webhooks — сознательно без набора, вопрос владельцу из P0-1) — значения в БД разнообразны, контракт не зафиксирован.
10. **Deprecate-поле в живой схеме**: `projects.actual_revenue/cost/margin` — «deprecated cache», не пишутся и не источник истины (projects.py:77-82), но колонки остаются и могут сбивать потребителей вне канона.
11. **`system_status` heartbeat-зависимость health**: WORKER/SCHEDULER в /health зависят от записи в БД — свежий пустой контур (без воркера) даёт CRITICAL по умолчанию (только не у живого контура).
12. **Grep TODO|FIXME|stub|mock|placeholder по app/**: 0 TODO/FIXME; находки — только UI-плейсхолдеры полей коннекторов (connectors.py:88-225), `NotImplementedError` в абстрактном BaseProvider (gateway.py:41,44) и легитимные упоминания mock. Техдолг не маркирован в коде — фиксируется только в докстрингах/документах.

---

## 14. Краткая оценка зрелости слоёв (субъективная сводка фактов выше)

- **Точка входа/конфигурация/bootstrap**: высокая — fail-closed секреты, maintenance-lock, G-1-разрешение, health с реальными проверками, production-гарды.
- **Модель данных**: высокая — 128 моделей = 128 таблиц, naming/типы консистентны, tenant-колонка+гард, soft-delete, outbox/inbox, аудит-модель соответствуют ТЗ-интентам; слабое место — эволюция схемы в обход Alembic.
- **API**: высокая по покрытию (≈393 маршрута, 33 generic-ресурса, спец-контракты переходов), средняя по типизации (payload: dict в generic-слое — основной риск, частично закрытый `_validate_status_value`/allowed_statuses).
- **Домен/сервисы**: высокая — единственные точки расчёта (canon, margin guard, closure, source priority, demand) с запретом параллельных путей; объём 13.6K строк сервисов; документы/правила обильные.
- **AI**: средняя — полный каркас (18 агентов, gateway, tools, findings, evaluation), но провайдер по умолчанию mock, бюджет не enforced, реальных LLM-прогонов мало (ai_runs=3).
- **События/воркеры**: высокая — outbox at-least-once, single-instance flock, heartbeat, планировщик с дедупами; инстансы workflow-таблицы не используются (статусы в сущностях).
- **Интеграции**: каркас высокая / фактическое использование низкая (реальные провайдеры есть, обменов 0).
- **Резервирование**: высокая — консистентные снапшоты, full-бэкапы DB+файлы, верификация содержимого, offsite, restore-скрипты; nuance — offsite на одном диске, ретенция заточена под песочницу.
- **Тесты**: высокая — ~28 наборов изолированных регрессий/e2e/smoke с fail-closed харнесом; известные исключения: p1_6 pressure-сценарии (окружение) и p1_10 (фикстуры ретенции).
