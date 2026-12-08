# database.md — модель данных (ТЗ ч.3 §54, §8-11; R-03-054)

## 1. Движок и миграции

- Целевая СУБД PostgreSQL; фактическая — SQLite через aiosqlite (ADR-001).
  Прикладной код движка не знает; PG-специфика (RLS/pgvector/PITR) — план.
- Миграции — Alembic (`migrations/versions/`), единственный путь изменения
  схемы; ручные изменения production-БД запрещены (ТЗ §60). Применение с нуля —
  `tests/migrations_apply_from_zero.py` (diff с метаданными моделей пуст).

## 2. Каталог групп таблиц

Полный каталог — **`mini-services/modulcontrol-backend/docs/dev/DATABASE_GROUPS.md`**
(W14 Block F, сгенерирован из метаданных `app/models/*`). Кратко, 13 групп ТЗ 9.7
(+1 фактическая GOVERNANCE):

| # | Группа | Файл моделей | Ядро |
|---|---|---|---|
| 1 | AUTH | tenancy.py | organizations, users, organization_members, roles, permissions, role_permissions, user_roles, api_keys, auth_rate_limits |
| 2 | COMMERCIAL | commercial.py | clients, suppliers (+contacts), leads, rfqs, requirements (+parameters/classifications/answers), clarification_* |
| 3 | PROJECT | projects.py | projects, contracts (+versions/clauses/deviations), baselines(+items), specifications (+versions/items/parameters/diffs), change_requests(+items/impact), health, closure_override |
| 4 | DOCUMENT | documents.py | documents, document_versions, pages, chunks, links, extracted_rows, version_idempotency, evidence |
| 5 | EQUIPMENT | equipment.py | equipment, categories, parameters, alternatives, manufacturers, supplier_offers, supplier_price_history |
| 6 | PROCUREMENT | procurement.py | procurement_requests(+items), supplier_quotes(+items), purchase_orders(+items) |
| 7 | SUPPLY/WAREHOUSE | supply.py | deliveries(+items/audits), warehouses, stock_items, stock_movements, shortages |
| 8 | EXECUTION | execution.py | work_packages, tasks, installed_equipment, acts, as_built_documents, handover_checks |
| 9 | FINANCE | finance.py | costs, revenues, margin_checks, override_records, closure financial result |
| 10 | AI | ai.py | ai_agents, ai_prompts(+versions), ai_tasks, ai_runs, ai_findings, ai_tool_calls, ai_feedback, golden_cases, ai_evaluation_runs |
| 11 | INTEGRATIONS | integrations.py | integrations, integration_events, email_messages, webhook endpoints/deliveries, notifications, sync_mappings/conflicts |
| 12 | SYSTEM | system.py | jobs, outbox_events, events, workflows (WorkflowDefinition), feature flags, idempotency_keys, security_logs, audit_logs, system_status, business_rules |
| 13 | KNOWLEDGE/NOTIFY | knowledge.py, notifications.py | knowledge_entries, notification prefs/channels |
| 14* | GOVERNANCE (факт., сверх ТЗ) | governance.py | tags, entity_tags, custom_field_definitions/values (Block F) |

## 3. Сквозные конвенции полей

- PK — UUID; `organization_id` — на каждой бизнес-таблице (OrgMixin, ADR-004);
- `created_at/updated_at` — систематично; `created_by/updated_by` — на ~20
  основных таблицах (массовое добавление — SKIP, R-09-006 PARTIAL);
- soft delete — `deleted_at` на ядерных сущностях (проекты/контрагенты/
  оборудование/документы/финансы, ТЗ §62), физическое удаление — исключение
  (testовые golden_cases, технические журналы);
- domain-события — `events`+`outbox_events` атомарно с транзакцией (ADR-006);
- provenance/file_state на версиях документов (W9 W1).

## 4. Constraints и индексы

- CHECK quantity>0 / price>=0 / amount>=0 на позициях — миграция 0044
  (R-09-086, batch-recreate, данные сохранены);
- составные индексы горячих выборок org+status / org+project — миграция 0044
  (ix_quotes_org_status, ix_issues_org_project, ix_jobs_org_status; R-09-092);
- UNIQUE: users.email (0046, R-04-007), suppliers(org,name) (0046, R-04-065),
  projects/contracts (org,number), specification (id,version_number) и др.
- частичные индексы (sqlite_where) — переносятся на PG в ADR-001 плане.

## 5. Доступ

- Только repository/сервисный слой; API не пишет SQL напрямую;
- tenant_guard — before_flush контроль org (ADR-004);
- repository-слой: формальные классы не выделены — решение и точки расширения
  в `docs/dev/REPOSITORY_LAYER.md` (R-09-108 PARTIAL, честно).

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-03-054 (database.md) | DONE | этот файл + DATABASE_GROUPS.md |
| R-09-007 (каталог групп) | DONE | docs/dev/DATABASE_GROUPS.md (из метаданных моделей) |
| R-09-086/092 (CHECK/индексы) | VERIFIED | миграция 0044 + tests/w14_block_f_data.py F5 |
| R-04-007/065 (UNIQUE) | DONE | миграция 0046 + F1 |
| R-09-006 (soft delete/общие поля) | PARTIAL | deleted_at на ядерных; created_by не везде |
