# W14 — MASTER SPECIFICATION COMPLETION: план блоков

Источник очереди: `docs/w14/MODULCONTROL_MASTER_REQUIREMENTS_REGISTRY.csv` (1105 REQ) +
`docs/w14/w14_work_queue.tsv` (277 не-финальных: 248 PARTIAL, 16 MISSING, 11 EXTERNAL_BLOCKED, 1 CONFLICT, 1 UNKNOWN).
Дельты статусов: `docs/w14/w14_status_delta.tsv` (применяются к CSV в W14-F).

## Принципы
- DELIVERY MODE: блок → реализация → изолированные тесты → коммит → дельта реестра → следующий блок.
- Тесты: `python3 tests/run_isolated.py tests/<suite>.py` (изолированный контур, НЕ живой :3010).
- W13-7 (`tests/w13_7_automated_e2e.py`, 15 переходов) — обязательная регрессия после backend-блоков.
- Аддитивные изменения; не ломать проверенное; честные статусы (mock ≠ live; EXTERNAL_BLOCKED с причиной).
- Урок Block A (P0 b93232a): после каждого блока — свежий изолированный прогон СВОЕГО набора + смежных.

## Статус блоков
- [x] W14-1: реестр 1105 REQ (26bb699)
- [x] W14-2: верификация по коду/тестам/W13 (внутри W14-1)
- [x] W14-3 Block A: rules lifecycle+actions, DLQ cancel, jitter (d83c15f) + P0-фикс envelope/cancel (b93232a)
      Дельта: R-10-004, R-10-008, R-05-043, R-10-010(частично, 4/11 действий), R-10-066, R-14-031, R-14-032, R-05-028(частично)
- [x] W14-3 Block B — API-платформа (ч.5, 21 REQ): R-05-003/005 (envelope/HTTP-коды/202-паттерн — верификация),
      R-05-052 (bulk: добавить actions для leads/rfqs/quotes/issues/jobs по ТЗ), R-05-053 (import staging→validation→preview→confirm),
      R-05-064+R-05-065 (OpenAPI-точность + генератор TS-типов scripts/generate-api-types.ts), R-05-068 (repository-слой — верификация),
      R-05-010/014/016/021/026/028/041/045/046 (точечные добивки эндпоинтов по факту проверки), R-05-063/077/078/079 (гл. правила — фиксация в docs/).
- [x] W14-3 Block C — UI (ч.2+ч.6, 28 REQ): R-06-005 (Command Palette), R-06-048/049 (таблицы: sorting/filter/columns/export/saved views),
      R-06-050 (Detail Drawer), R-06-051 (клавиатура), R-06-058 (deep links), R-06-062 (Global Create — верификация 11 сущностей),
      R-06-063 (Sidebar-группы), R-06-044 (Notification Preferences), R-06-045 (responsive-приоритеты), R-06-060 (Comments/Mentions),
      R-02-002 (верхняя панель), R-02-014+R-02-053 (поиск оборудования + глобальный поиск: backend /search + UI), R-02-061 (Multi-Company UI),
      R-06-009/012/015/017/018/019/024/033/036/037/038/041/042 (экранные добивки коммерции/Truth/CC/AI — по факту проверки).
- [x] W14-3 Block D — AI-слой (ч.7+ч.11, 39 REQ): R-07-007/054 (Agent/Tool Registry — полнота контрактов), R-07-008+R-11-006 (реестр агентов:
      Quote/Margin/Contract/Change/Procurement/Supplier/Execution/Forecast/Reporting Analyst и др.), R-07-013 (Technical Matching pipeline),
      R-07-039+R-11-010 (Agent Graph, параллелизм), R-07-056+R-11-012 (память/слои контекста), R-07-063 (Context Budget), R-07-072 (Self-Check),
      R-07-045+R-11-043/044/045 (AI Evaluation + Golden Dataset + Regression Gate), R-11-025 (Model Fallback), R-11-039/040 (AI Budget/Priority),
      R-11-053 (AI Governance Dashboard), R-11-055 (Degradation Modes), R-11-018 (Confidence Calibration), R-11-048 (контекст экрана),
      R-08-015 (Task Types), R-08-018 (event-driven AI), R-07-048 (Evidence), R-07-080/081 (DoD агента — docs).
- [x] W14-3 Block E — интеграции (ч.8+ч.12, 40 REQ): R-08-026+R-12-068/069 (Connector SDK/контракт), R-12-006..010/012 (email: pipeline,
      классификация, threading, entity matching, outgoing), R-12-013/014/015 (CRM-цепочка), R-12-019/020 (ERP sync), R-12-022/023 (Warehouse),
      R-12-024..026/029 (supplier-интеграции, price import, mapping), R-08-033+R-12-040 (webhooks security), R-12-049 (rate limits коннекторов),
      R-12-057/058/059/060/061 (sync-стратегии, preferred order, mapping table), R-08-047 (conflict resolution), R-12-030/033 (Excel import),
      R-08-037/040 (Import/Export engine), R-08-043+R-13-019 (upload security), R-12-042 (retry policy), R-12-044 (event envelope),
      R-12-048 (integration jobs), R-12-062/063 (data quality/provenance), R-12-067 (sandbox TEST/PROD), R-12-077 (correlation),
      R-12-082 (stale data UI), R-12-085 (Integration DoD), R-08-020 (классификация писем), R-08-024/025/028 (CRM/ERP/каталог коннекторов),
      R-08-031 (price history), R-08-046 (sync lifecycle), R-08-049 (auth-типы API), R-08-051+R-12-051 (OAuth2+шифрование токенов),
      R-08-052 (rate limiting), R-08-060/061/063/064/065 (sandbox/DoD/внешние блокеры — честные статусы).
- [x] W14-3 Block F — модель данных (ч.4+ч.9, 14 REQ): R-04-007+R-04-065 (UNIQUE org+email, org+supplier.name), R-04-057 (доменные события),
      R-09-006 (общие поля soft-delete — верификация), R-09-007 (каталог групп — doc), R-09-084 (tags+entity_tags), R-09-085 (custom fields),
      R-09-086/092 (CHECK/индексы — проверка фактического применения миграции 0044), R-09-095 (retention), R-09-104 (data quality layer),
      R-09-106 (source priority), R-09-108/113 (repository/DoD), R-09-033 (health findings), R-09-096 (backup — верификация существующего).
- [x] W14-3 Block G — безопасность (ч.13, 24 REQ): R-13-013 (ABAC), R-13-006/008/010 (auth-типы, сессии, re-auth), R-13-015 (project visibility),
      R-13-016/017 (sensitive data, document ACL), R-13-031 (шифрование — честный статус), R-13-035/037 (audit retention, ACCESS_DENIED),
      R-13-052 (optimistic concurrency), R-13-056/058 (backup encryption, DR RPO/RTO), R-13-059/060 (incident response, security alerts),
      R-13-061/065/067/069/071 (org settings, deletion, retention, AI policy), R-13-073/076 (security-тесты/DoD).
- [x] W14-3 Block H — наблюдаемость/надёжность (ч.14+ч.3 остаток, ~45 REQ): R-14-008..027 (метрики/перцентили/очереди/AI-метрики/SLA),
      R-14-029 (circuit breaker), R-14-031/032 (backoff/DLQ — A готово), R-14-039/040 (bulkhead, DB protection), R-14-045 (integration state machine),
      R-14-046..054 (deployment/CI/ migrations/rollback/canary), R-14-055..072 (dashboards/incidents/SLO/synthetic/capacity/maintenance/permissions),
      R-14-074..087 (AI observability, HITL, consistency checks, self-healing, DoD ч.14), R-03-061/062/064/068/072/075/076/079/084/085,
      R-03-048/049/050 (AI eval/regression/release gate), R-01-026/043, R-02-* хвосты, R-03-054/055 (docs+ADR).
- [x] W14-3 Block I — governance/docs (гл.1-3 meta + DoD): ADR-001..006, docs/{architecture,database,api,ai,security,workflows,modules}.md,
      DoD-чеклисты (backend R-05-079, агент R-07-080, интеграция R-12-085, security R-13-076, ч.14 R-14-087), 12-вопросный контракт фичи (R-05-077).
- [x] W14-4: прогон W13-7 automated E2E + смежные регрессии после всех блоков.
- [x] W14-F: применить дельту к CSV → финальный реестр; MODULCONTROL_MASTER_TZ_COMPLETION_REPORT.md; дефекты; внешние блокеры;
      приёмочные результаты; обновление матрицы; финальный коммит + checkpoint.

## Внешние блокеры (честный статус, не блокируют остальное)
R-03-008/R-04-002 (PostgreSQL — в песочнице SQLite; адаптер SQLite сознательно; live-PG = EXTERNAL_BLOCKED),
R-04-030/R-04-063/R-09-072/R-09-093 (pgvector/GIN/HNSW — только под PG), R-04-070/R-13-004 (RLS — PG-only; изоляция на app-слое),
R-03-043 (антивирус/sandbox — внешний сервис), R-07-083/R-11-025 (живые LLM-провайдеры — ключи), R-08-064 (живой IMAP/SMTP),
R-08-065/R-12-0xx (живые CRM/ERP/склад инстансы), R-09-002 (Redis/Object Storage стек).
