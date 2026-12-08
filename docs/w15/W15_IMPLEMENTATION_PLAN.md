# MODULCONTROL — W15 IMPLEMENTATION PLAN
Дата: 2026-11-09. База: git 303f609 (+ recovery-4 e2f6aba) — байт-точное восстановление после 4-го сброса песочницы.
Реестр: docs/w14/MODULCONTROL_MASTER_REQUIREMENTS_REGISTRY.csv — 1105 REQ; целевой пул: ровно 68 PARTIAL (извлечение: /home/z/diag/w15_partial.json — ID, пункт ТЗ, функция, Backend/UI/Data/Алгоритм/Права/Интеграции/Tests/Evidence).

## 0. Правила W15 (по директиве владельца)
- Режим IMPLEMENT AND VERIFY: минимальная полная реализация + тесты + evidence; никаких косметических закрытий статусов.
- Рабочие агенты НЕ коммитят; коммиты — только координатор, покомитно по блокам, полный diff перед коммитом.
- Мастер-реестр обновляется ДЕЛЬТАМИ (файлы /home/z/diag/w15_delta_<block>.tsv: `REQ ID → new_status → evidence → notes`); единственный писатель CSV — координатор.
- EXTERNAL_BLOCKED не маскируется; PARTIAL, у которого остаток ТОЛЬКО внешний, переводится в EXTERNAL_BLOCKED с документированным основанием (docs/w15/…_BLOCKERS update), внутренняя часть доводится до конца.
- W13-7 (15/15) и W14-регрессия (9/9) остаются зелёными; финансовый канон и историческая достоверность не нарушаются; tenant isolation/permissions проверяются в каждом затронутом контуре.
- Статусы: VERIFIED только с тестами+evidence; IMPLEMENTED — код полон, evidence не покрывает всё; PARTIAL остаётся при реальном остатке.
- Изоляция: тесты только через tests/run_isolated.py (isolated_backend), живой бэкенд :3010 (write_lockdown ACTIVE) не используется тестами; SQLite single-writer — параллельные записи в одну БД запрещены.

## 1. Блоки реализации (группировка 68 PARTIAL)

### W15-A — ч.10 Правила/SLA/Риски/Эскалация (16 REQ, backend)
R-10-005, R-10-006, R-10-034, R-10-038, R-10-039, R-10-041, R-10-051, R-10-071, R-10-072, R-10-073, R-10-075, R-10-077, R-10-078, R-10-088 (+ смежные).
Содержание: scope-иерархия правил GLOBAL/ORG/PROJECT/ENTITY (rule_engine), приоритет SYSTEM>ORG>PROJECT>ENTITY-SPECIFIC с политикой переопределения; procurement-правила (net_need, expired quote, price anomaly warning); delivery inspection 8 аспектов; discrepancy → ISSUE WRONG_ITEM + AI compatibility + BLOCKED/ACCEPTED_WITH_APPROVAL; execution readiness gate (equipment/documents/WP/permits → READY); risk rules: deadline/financial/margin/supplier/client + AI-объяснение (historical pattern/similar projects); escalation task T+0/T+1/T+3/T+5 конфигурируемая; SLA engine (RFQ clarification/supplier response/issue/approval, рабочие дни, org-настройка) + SLA violation → CREATE ISSUE + ESCALATION + NOTIFICATION; workflow versioning политика (v1/v2, без перескока существующих RFQ).
Файлы: app/services/rule_engine.py, app/domain/rules.py, app/services/scheduler.py, app/services/procurement_rules_service.py, app/services/delivery_audit_service.py, app/services/demand.py, app/services/rfq_qualification_service.py, app/api/v1/rules.py (+узкие точки вызова). БЕЗ миграций (если модель требует — зафиксировать в дельте для W15-D).
Тесты: tests/w15_block_rules.py (изолированный, ≥40 проверок: scope/priority, SLA violations, escalation ladder, readiness gate, discrepancy chain, риск-правила на фактических данных).

### W15-B — ч.6 UI-комплектация (10 REQ, frontend; backend только без миграций)
R-06-015 (17 вкладок), R-06-041 (win rate: previous period/sample/by segment), R-06-044 (notification preferences: каналы/категории), R-06-045 (мобильные приоритеты, таблицы→карточки), R-06-048 (sorting/filtering/column selection/pagination/bulk actions), R-06-049 (Saved Views MY/TEAM/COMPANY), R-06-058 (deep links по-объектные), R-06-060 (comments: вложения/mentions/activity), R-06-062 (Global Create Menu 11 сущностей).
Содержание: единая таблица-обвязка (колонки-селектор, чекбоксы+bulk, пейджер UI), сохранённые виды с scope-ами (backend-фильтр, если колонка scope уже есть; иначе задокументировать потребность схемы для W15-D), deep-link генерация для 6 типов объектов, create-menu до 11 сущностей, вложения в комментариях через существующий upload API, аналитика win-rate с previous period и сегментами на существующих данных, мобильная компоновка карточек, 17 вкладок workspace.
Файлы: src/components/mc/** (views/operations.tsx, commercial.tsx, projects.tsx, app-shell.tsx, create-menu.tsx, comment-thread.tsx, saved-views-bar.tsx, mc-hash.ts и др.), при необходимости app/api/v1/saved_views.py, app/api/v1/comments.py, app/api/v1/analytics.py (БЕЗ изменения схем БД).
Тесты: bun run lint (0 ошибок), HTTP-смоки :3000, изолированные API-тесты новых фильтров (tests/w15_block_ui_api.py); браузерная верификация — координатором после блока.

### W15-C — AI Evaluation / Golden Dataset / Regression Gate (9 REQ)
R-03-048, R-03-049, R-03-050, R-07-045, R-11-004 (19-й task type), R-11-043, R-11-044, R-11-045, R-14-019, R-14-066.
Содержание: golden dataset версии + наполнение детерминированными эталонами (RFQ/Spec/Contract/Delivery/Equipment/Quote; сиды из фикстур), evaluation run с метриками extraction accuracy / matching precision+recall / FPR / FNR / confidence calibration / schema validity / human acceptance rate; compare между версиями; regression gate: политика блокировки (пороги критических ошибок/FP/качества) + enforcement-эндпоинт + статус в dashboard; AI quality capture: human acceptance/correction, hallucination flag; cost-per-task и performance (latency) regression запись в evaluation runs; автоматический блокер release-gate (report check script).
Файлы: app/ai/** (runners, agents, prompt_registry), app/api/v1/evaluation.py, app/models/ai.py (+ЕДИНСТВЕННАЯ миграция блока, если нужна), tests/w15_block_ai_eval.py (≥30 проверок на детерминированном провайдере, без внешних LLM-ключей).
Ограничение честности: метрики считаются на доступном провайдере (mock/deterministic); живые LLM — EXTERNAL_BLOCKED (не маскировать).

### W15-D — Модель данных / Тенантность / Billing / Retention (7 REQ)
R-09-006 (базовые поля created_by/updated_by + soft delete), R-09-033 (health findings гранулярность), R-02-061 (holding/company разграничение — тесты), R-03-061 + R-13-067 (retention policies per org: documents/logs/AI runs/emails/notifications + enforcement), R-03-072 (Invoice: модель/API/статусы), R-13-071 (AI provider policy: allowed/blocked models, data classes, context, бюджет — enforcement).
Файлы: app/core/db.py, app/models/** (вкл. новую миграцию — ЕДИНСТВЕННЫЙ писатель миграций W15), app/services/retention_service.py, app/api/v1/…, app/core/billing.py, tests/w15_block_data.py (+migrations from-zero прогон).
Миграции: применяются к изолированному контуру; живая БД обновляется координатором после регрессии.

### W15-E — Интеграции: внутренняя полнота (6 REQ)
R-12-004 (матрица типов: добавить XML/EDI парсеры, SFTP/FTP адаптеры), R-08-029 (supplier импорт XML/EDI + нормализация в SupplierProduct/Offer/Availability), R-12-037 (messaging: Telegram Bot API/Slack webhook/Teams webhook — исходящие отправители с изолированными тестами против локальных stub-серверов), R-08-036 (DLQ: admin re-send универсальный по каналам), R-08-043 + R-13-019 (upload security: довести MIME/malware-hook/hash/metadata), R-08-052 (per-integration rate limits завершение), R-08-019 (email pipeline: normalizer/attachment extractor внутренняя полнота; живые IMAP/SMTP — внешний остаток).
Файлы: app/services/connectors.py, app/services/webhooks.py, app/api/v1/integrations.py, app/services/document_service.py (точечно), app/core/ratelimit.py, tests/w15_block_integrations.py (stub-серверы на 127.0.0.1, изолированный контур).
Ограничение честности: реальные внешние системы не подключаются; адаптеры и парсеры проверяются против локальных stub/фикстур; живые creds остаются в блокерах.

### W15-F — Security ч.13 (внутренняя часть, 4 REQ)
R-13-017 (document ACL: наследование от проекта + ужесточение — реализация + тесты), R-13-073 (security-тесты: расширение набора tenant isolation/permissions/upload/SSRF/CSRF на новые контуры W15), R-13-076 (Security DoD 21 критерий — документ docs/dev/SECURITY_DOD_W15.md + чеклист), R-13-031 (at-rest шифрование: внешняя часть остаётся в блокерах, документируется компенсирующее posture).
Файлы: app/models/documents.py (точечно), app/api/v1/documents.py, app/services/document_service.py, tests/w15_block_security.py, docs/dev/SECURITY_DOD_W15.md.

### W15-G — Процесс/архитектура ч.5 (6 REQ)
R-05-063 (контрактное тестирование: централизация схем ответов для НОВЫХ контуров W15 + contract-check скрипт по OpenAPI), R-05-068 + R-09-108 (repository layer: базовый класс + reference-репозитории для правил/SLA W15-A с транзакционными границами; инкрементальная адаптация, без параллельных реализаций существующего), R-05-077 (Feature Contract 12 вопросов — шаблон + применение к каждому W15-блоку в отчёте), R-05-078 (запреты разработки — docs/dev/DEV_PROHIBITIONS_W15.md чеклист), R-05-079 (DoD backend-фичи — docs/dev/DOD_CHECKLIST_W15.md), R-05-005 (202+job_id для долгих операций: аудит покрытия, доведение OCR/импорт/отчёты), R-05-026 (documents upload/process/status контракт по ТЗ).
Файлы: app/repositories/** (новый слой, адресный), app/schemas/** (минимальная централизация), docs/dev/*.md, tests/w15_block_process.py.

### W15-H — Внешние блокеры (обновление реестра блокеров)
Обновить docs/w14/MODULCONTROL_W14_EXTERNAL_BLOCKERS.md → W15-редакция (11 блокеров + кандидаты на переклассификацию из PARTIAL, у которых остаток только внешний): по каждому — внешний сервис, credential/инстанс, готовность адаптера, что проверено без подключения, что проверить после доступа. Файл: docs/w15/W15_EXTERNAL_BLOCKERS.md.

## 2. Порядок и параллелизм
1) W15-A ∥ W15-B (файлы не пересекаются) → координатор: verify + дельты + коммит(ы).
2) W15-C → W15-D (миграции) → W15-E → (W15-F ∥ W15-G) → W15-H.
3) После каждой группы: профильные наборы + смежные W14-наборы; после всех — полная регрессия 9/9 + новые W15-наборы + migrations from-zero.
4) Применение дельт к мастер-CSV (единственный писатель), обновление отчётов, коммиты, durable-копия /home/sync.

## 3. Артефакты W15
docs/w15/W15_IMPLEMENTATION_PLAN.md (этот файл), docs/w15/W15_IMPLEMENTATION_REPORT.md, docs/w15/W15_TEST_REPORT.md, docs/w15/W15_EXTERNAL_BLOCKERS.md, дельты и обновлённый MODULCONTROL_MASTER_REQUIREMENTS_REGISTRY.csv, записи worklog.md, коммиты по блокам, durable checkpoint /home/sync/w15-criticals-*.
