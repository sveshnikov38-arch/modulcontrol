# MODULCONTROL — P1.5 PILOT READINESS / CONTRACT FREEZE

Статус: **VERIFIED** · Дата: 2026-10-07 · Основа: POST-P1 (все 10 задач VERIFIED) + аудит P1.5

> Цель выполнена: текущее рабочее ядро MODULCONTROL зафиксировано как
> **предсказуемый, документированный и контролируемый кандидат на первый реальный пилот**.
> Новый продуктовый функционал не писался; P2 не начинался.

---

## 1. P0-8 FINAL STATUS — VERIFIED (контракт заморожен)

Аудит `place-order` (P1.5-1) подтвердил: семантика соблюдена, но выражена только строками в коде. Проведена минимальная формализация (без рефакторинга):

| Проверка | Результат | Доказательство |
|---|---|---|
| workflow definition | `APPROVED → ORDERED` только через place-order; `IN_REVIEW → APPROVED` требует `procurement.approve` | `app/domain/workflows.py` (+ entity-level `note` с контрактом) |
| audit event | PO `CREATE` с **структурными маркерами** `derived_from_request: true`, `pr_status: "APPROVED"`, `from_request`; **новый** PR-аудит `TRANSITION APPROVED→ORDERED via place-order` | `app/api/v1/procurement.py` |
| permission | place-order требует `procurement.create`; само одобрение — `procurement.approve` на уровне заявки (единственное согласование) | smoke scenario 10: 51/51 |
| source approval | PR в статусе APPROVED — единственный источник права на заказ; кто/когда одобрил — в AuditLog; PO↔PR связь `procurement_request_id` | модели + аудит |
| idempotency | повторный place-order → 422; DRAFT/IN_REVIEW → 422 WORKFLOW_ERROR; PATCH-байпас → 422; create-байпас → 422 | regression |
| regression | `tests/p15_contract_freeze.py` 27/27 + smoke 235/235 | живой прогон |

Формализация: `docs/PROCUREMENT-PLACE-ORDER-CONTRACT.md` (канонический контракт), `note` в `WORKFLOW_DEFINITIONS`, структурный аудит, PR-сторона перехода аудируется.

**Каноническая семантика:** «PO SENT при place-order — разрешённое производное следствие утверждённой Procurement Request (одно закупочное согласование — на уровне заявки)». **P0-8 = VERIFIED.**

## 2. API CONTRACT FREEZE — СФОРМИРОВАН

Read-only аудит всех API: **374 эндпоинта** под `/api/v1` (27 специализированных роутеров + generic CRUD 33 ресурса × 5 verbs) + 4 системных. Полная инвентаризация: по каждому критическому эндпоинту — request/response схема, auth, permission-коды, workflow-энфорсмент, side effects (outbox-события, производные Cost/Revenue, инвалидация согласований), идемпотентность, audit-действия, коды ошибок.

**Глобальная модель (заморожена):**
- **Auth**: JWT Bearer (header-only, 12h) / API-key; org-context через ContextVars + tenant_guard (before_flush); чужая организация → 404 (без утечки существования).
- **Конверт**: `{data, meta}` / `{error: {code, message, details, request_id}}`; каталог кодов: 401 UNAUTHORIZED, 403 FORBIDDEN/TENANT_ACCESS_DENIED, 404 NOT_FOUND, 409 ENTITY_CONFLICT/BUSINESS_RULE_BLOCKED/WORKFLOW_TRANSITION_REQUIRED, 422 VALIDATION_ERROR/WORKFLOW_ERROR, 429 RATE_LIMITED, 500 INTERNAL_ERROR.
- **Workflow-хребет**: `assert_transition` (спец-эндпоинты) + `enforce_patch_status` (generic PATCH) + create-guard (только initial-статус) + ENDPOINT_ONLY для DELIVERY/WORK_PACKAGE — PATCH не является байпасом ни в одном домене.
- **Идемпотентность**: Idempotency-Key middleware (24h, replay-заголовок) + доменные дедупы (approval PENDING, override `idempotent:true`, Issue fingerprint, Cost upserts по `source_type+source_id+status`).
- **Rate limits**: login 10/min/IP, API 600/min → 429 + Retry-After.
- **Аудит**: единый словарь действий (CREATE, UPDATE, TRANSITION, APPROVE, SEND_TO_CLIENT, MARGIN_OVERRIDE, CLOSURE_OVERRIDE, RECEIVE, VERIFY, RESOLVE, …) + SecurityLog.

Матрица хранится в отчёте аудита P1.5-2 (worklog) и легла в основу разделов 3–4; рефакторинг не потребовался.

## 3. BUSINESS RULE FREEZE — СФОРМИРОВАНА

Каноническая таблица «операция → контракт» (15 операций; реализация проверена по file:line):

| Operation | Preconditions | Allowed Roles | Business Rules | Result | Audit |
|---|---|---|---|---|---|
| approve quote | PENDING approval + назначенный шаг; версия пиннута (P1-5) | шаг-согласующий; transition-путь: `quote.approve` | margin-guard пересчитывается в момент решения; BLOCKED без override → 409 | quote+версия → APPROVED | APPROVE / TRANSITION |
| send quote | checklist PASSED; статус APPROVED | `quote.update` | 409 BUSINESS_RULE_BLOCKED при блокерах; SMTP-сбой → 422 без смены статуса | SENT (+EmailMessage) | SEND_TO_CLIENT |
| override margin | violation вычислен системой; reason≥10; impact; confirm | `margin.override` | 409 после SENT/WON; нарушение остаётся видимым (APPROVED_WITH_EXCEPTION) | OverrideRecord EXECUTED + APPROVED | TRANSITION + MARGIN_OVERRIDE |
| create project | из карточки/договора/КП | `project.create` | только initial PLANNING (422); billing limit | Project PLANNING | CREATE |
| approve specification | версия с позициями, не APPROVED | `specification.update` | version approve: spec→APPROVED, current_version_id→версия | версия APPROVED | APPROVE_VERSION |
| approve change | CR в SUBMITTED/ANALYSIS/APPROVAL_REQUIRED | `change.approve` | не трогает версии/базлайн | CR APPROVED | APPROVE |
| apply change | CR APPROVED; есть текущая версия спецификации | `change.approve` | новая версия спецификации (APPROVED), PO/Cost/Baseline не тронуты; PROJECTED≠ACTUAL | CR IMPLEMENTED | APPLY |
| approve procurement | PR IN_REVIEW | `procurement.approve` | через PATCH по машине; create-байпас закрыт | PR APPROVED | UPDATE + событие |
| place order | PR APPROVED; есть позиции; поставщик в org | `procurement.create` | PO SENT = derived (контракт §1); COMMITTED Cost | PO SENT, PR ORDERED | CREATE(derived)+PR TRANSITION |
| receive delivery | не принята ранее; позиции из СВОЕГО заказа (P0-6) | `supply.update` | repeat → 422; кросс-заказ → 422 | RECEIVED + позиции + аудит поставки | RECEIVE |
| install equipment | принятая поставка > 0 (BLOCKED), остаток (OVERRIDE_REQUIRED) | `execution.create` | override-причина в notes + аудит; WARNING при браке | InstalledEquipment | CREATE (+маркер) |
| complete work package | связанный монтаж верифицирован; поставка ≠ 0 | `execution.update` | 409 BUSINESS_RULE_BLOCKED / override с причиной в readiness | WP COMPLETED | TRANSITION |
| close project | ворота: shortages, critical issues, документы, маржа, handover<60 | `project.update` | 409 со структурным списком блокеров | COMPLETED | TRANSITION |
| closure override | блокеры вычислены системой; причина ≥10 + по каждому блокеру ≥5; impact; confirm | `closure.override` | блокеры НЕ удаляются — effective_state COMPLETED_WITH_EXCEPTION | COMPLETED + OverrideRecord | CLOSURE_OVERRIDE + TRANSITION |
| resolve issue / dedup | resolve: CRITICAL требует resolution; dedup: только открытые (RESOLVED исключён — P1-9) | `issue.resolve` / `issue.create` | повтор цикла → НОВЫЙ Issue, история сохранена | RESOLVED / ACCEPTED_RISK / NEW | RESOLVE / OCCURRENCE |

## 4. DATA SOURCE OF TRUTH MATRIX — ЗАФИКСИРОВАНА

| Fact | Authoritative Source | Derived Sources | Priority | Conflict Handling |
|---|---|---|---|---|
| client | `clients` (единая запись; lead WON → conversion service) | FK в quote/contract/project | — | FK-целостность (P1-8) |
| requirement | `requirements` (+parameters) | quote_items.requirement_id | — | — |
| equipment | `equipment` (каталог) | merge-ключ truth `eq:{id}` | — | material gate требует equipment_id |
| quote | **QuoteVersion** (для guard/согласования); header = зеркало последней версии (single writer) | export, rules | версия > header | один писатель — расхождение невозможно |
| contract | `Contract.contract_value` | truth-факт (SIGNED/ACTIVE/COMPLETED) | ранг 30 | vs спецификация → CONFLICT (P1-3) |
| specification | `SpecificationVersion` (APPROVED) + `current_version_id` | truth AGREED | ранг 10 (высший документный) | суперсессия версии ≠ конфликт |
| PO | `PurchaseOrder`+items | COMMITTED Cost, truth ordered/confirmed | — | DRAFT/CANCELLED не считаются |
| delivery | `DeliveryItem.accepted_quantity` | ACTUAL Cost, truth delivered | — | только ACCEPTED/PARTIALLY_ACCEPTED |
| cost | `Cost` (status PLANNED/COMMITTED/ACTUAL, source_type+source_id) | все производные суммы | — | дедуп по source-ключу |
| revenue | `Revenue` (**status=ACTUAL** — P1.5: PLANNED не смешивается) | finance-summary, truth, health | — | дедуп по source-ключу |
| margin | вычисляется: `revenue − (actual + max(committed−actual,0))` | health, closure, /margin | — | ЕДИНАЯ формула (P1.5: /margin и closure переведены на неё) |
| project status | `Project.status` (машина PROJECT) | dashboard | — | — |
| installed equipment | `InstalledEquipment` (+VERIFIED) | truth installed/approved | — | verify-only статус |
| project health / handover | вычисляется на запросе; кэш-снимки (ProjectHealthComponent, HandoverCheck) — НЕ источник | analytics | — | снимок с created_at |

**Второй независимой истины НЕТ** (P1.5: `projects.actual_*` больше не читается никем — последняя чтущая точка `analytics_overview` переведена на Cost/Revenue; seed-запись единственная, не писатель).

## 5. FINANCIAL CONTRACT — ЗАФИКСИРОВАН

| Семантика | Источник (авторитетный) | Write path | Read path |
|---|---|---|---|
| PLANNED | `Project.planned_revenue/cost/margin` | создание/правка проекта | finance-summary.planned; variance base |
| BASELINE | `Budget (ACTIVE)` | baselines approve | finance-summary.baseline; CR impact base |
| COMMITTED | `Cost(COMMITTED, source_type=PURCHASE_ORDER)` | **place-order** → upsert (идемпотентно) | derived sums; CURRENT; rule budget_overrun |
| ACTUAL | `Cost(ACTUAL, source_type=DELIVERY)` + `Revenue(ACTUAL, source_type=ACT)` | приёмка ACCEPTED/PARTIALLY_ACCEPTED → upsert; **акт APPROVED → Revenue (P1.5: подключено!)** | derived sums; truth; health |
| PROJECTED | Change Impact (`/changes/{id}/analyze`) | только свои таблицы; Cost/Revenue не пишет | /changes/{id}/impact; finance-summary — только note |
| CURRENT | формула `actual + max(committed−actual,0)` | — | finance-summary.current; truth.financial; **/margin (P1.5)**; **closure margin (P1.5)** |
| VARIANCE | `actual−committed`; `current−planned`; margin current vs planned | — | finance-summary.variance |

Проверка цепочек (живые регрессии): **PO→COMMITTED ✓, receipt→ACTUAL ✓, act→revenue ✓ (теперь автоматически для APPROVED-актов), Change Impact→PROJECTED ✓** — не смешиваются (regression_p1_4 15/15, p15_contract_freeze 27/27: PLANNED-выручка не попадает в ACTUAL; частичная приёмка не даёт двойного счёта 500+1000→1000).

## 6. PROJECT TRUTH CONTRACT — ЗАФИКСИРОВАНА

- Сборка: SPECIFICATION (current_version_id) → PO → DELIVERY → INSTALLED + CONTRACT vs SPECIFICATION сверка по Source Priority.
- **TruthFact**: value, source, source_type, authority (ранг 7 уровней: APPROVED_SYSTEM_RECORD 10 → AI_INFERENCE 70), evidence, timestamp, status.
- **Состояния разрешения**: `RESOLVED` (источник один/согласованы), `CONFLICT` (источники расходятся → source_a/value_a/source_b/value_b/priority/resolution_status=UNRESOLVED/impact/action_required), `NO_DATA`. AI конфликты не решает.
- **STALE**: отсутствует (осознанно). Truth вычисляется на запросе из авторитетных строк — кэша фактов, который мог бы «устареть», нет; конфликты живут видимыми (UNRESOLVED) до решения человека. **Для пилота STALE НЕ нужен.** Минимальный дизайн на будущее (при появлении кэша фактов/медленных интеграций): per-fact `recorded_at` + серверный `is_stale = recorded_at < now − FACT_MAX_AGE(source_type)` как бейдж в карточке конфликта, без нового статуса.
- UI живьём: карточка CONFLICT с обоими источниками, приоритетом, UNRESOLVED, влиянием и действием (проверено браузером на демо-проекте: спецификация 973 700 vs договор 1 667 500).

## 7. OUTBOX PILOT CHECK — ЗЕЛЁНЫЙ (+ найден и устранён реальный дефект)

Эксплуатационные проверки (P1-1 regression 22/22 + живой стенд):

| Сценарий | Результат |
|---|---|
| multi-tenant изоляция | контекст org устанавливается per-event и сбрасывается (22/22) |
| one failing event | SAVEPOINT-откат частичных записей; остальные событияprocessed |
| retry/backoff | 60s/300s, per-event last_error, dead letter после 3 попыток |
| restart / worker crash | итерация по снимкам событий; bookkeeping Core-UPDATE; воркер жив |
| backlog drains | 800 зависших → drain (P1-1); повторно доказано в P1.5 |
| duplicate delivery | идемпотентные хендлеры, дублей уведомлений нет |
| one tenant failure → another continues | head-of-line блокировка устранена (next_retry_at-aware выборка) |

**Найден и устранён дефект эксплуатации** (P1.5-7): builtin sys-правила (`sys-margin-guard`, …) жили только в коде, их `rule_executions` нарушали FK → после включения FK (P1-8) все QUOTE_-события уходили в dead letter (82 FAILED на стенде). Фикс: business_rules = единый источник правил, builtin лениво засеиваются (идемпотентно, is_system=true). **Живое доказательство самовосстановления**: 82 dead-letter → requeue → 100% PROCESSED; инвариант `PROCESSED ⇒ last_error IS NULL` восстановлен (34 исторических артефакта санированы); PENDING→PROCESSING→PROCESSED и FAILED+retry — работают.

## 8. BACKUP / RESTORE — BUSINESS DATA PROOF

Контрольный restore выполнен **в изолированной среде** (/tmp/p15-isolated), прод БД не изменялась:

| Проверка | Результат |
|---|---|
| онлайн-снапшот (sqlite backup API) | integrity **ok**, 71 151 616 байт |
| checksum backup | `7e226ebe7977…c8de6f7` (sha256) |
| checksum restore | **идентичен** backup (bit-exact) |
| integrity восстановленной копии | **ok** |
| FK check на копии | **0 нарушений** |
| counts (29 таблиц: clients, leads, quotes, contracts, projects, specifications, procurement, PO, deliveries, issues, CR, finance, audit, …) | **live == restored по всем** |
| ключевые связи (14 проверок: PO→PR, PO→supplier, spec_version→spec, project→client, quote_version→quote, cost/revenue→project, revenue(ACT)→act, act→project, IE→project, delivery→PO, issue→project, CR→project, approval→quote) | **0 битых** |
| изолированный инстанс на копии | стартует, миграции идемпотентны, worker/scheduler живут, **полный пользовательский trace проходит на восстановленных данных** |

## 9. DATA SANITATION POST-CHECK — ЗЕЛЁНЫЙ

| Метрика | Значение |
|---|---|
| PRAGMA foreign_key_check (live) | **0** |
| business orphan scan (14 связей, live + restored) | **0** |
| удалено при санации P1-8 (отчёт orphan_sanitization_20261007-162310.json) | 160 018 orphan'ов, из них ~158,8k — телеметрия rule_executions по удалённым правилам |
| восстановимые business records | бизнес-история сохранена: counts live==restore, 28 532 audit_logs, 17 629 outbox_events, 1 257 проектов |
| FK enforcement | ON (connect listener), INSERT с чужим FK блокируется движком (e2e_p1_8) |

**Вывод: массовая санация не уничтожила бизнес-историю** — удалены только функционально мёртвые записи (телеметрия/сироты), nullable-ссылки разорваны явно (SET NULL), backup до санации сохранён.

## 10. DEPLOYMENT READINESS

| Аспект | Статус | Примечание |
|---|---|---|
| environment/secrets | NO (as-is) | нет backend/.env(.example); MC_JWT_SECRET/MC_FERNET_KEY/CORS должны быть выделены до пилота |
| startup | WITH CONSTRAINTS | start.sh самовосстанавливающийся, но dev-only; production-старт-скрипта нет |
| workers | WITH CONSTRAINTS | in-process воркер вне production; `python -m app.workers.runner` существует, но ничем не запускается; смерть воркера невидима (/health всегда QUEUE: OK) |
| scheduler | OK | daily_maintenance в воркере, 24h, ретенция backup=3/offsite=2 |
| migrations | WITH CONSTRAINTS | runtime create_all+ALTER авторитетны; Alembic отстал (1 ревизия) — техдолг до PG |
| storage | WITH CONSTRAINTS | локальный FS; **uploads не входят в backup** |
| logs | WITH CONSTRAINTS | dev.log ротируется (100MB→gzip, KEEP=5); supervisor.log/backend.log — нет |
| backup/restore | OK (доказано §8) | расписание+ретенция+offsite+restore с integrity |
| rollback | THIN | данные — restore_db.sh; код — без версионированных деплоев (git-ревизия вручную) |

**PILOT BLOCKERS (must-fix перед первым реальным пилотом):**
1. Production-старт-путь: `start_prod.sh`/unit — env=production, без --reload, секреты заданы (иначе fail-fast не достигается).
2. Воркер-топология production: запуск `app.workers.runner` отдельным процессом + heartbeat воркера в /health (сейчас смерть воркера невидима).
3. Секреты: сгенерировать и сохранить MC_JWT_SECRET + MC_FERNET_KEY; задать MODULCONTROL_CORS_ORIGINS allowlist (иначе fail-fast).
4. Бэкап загруженных файлов (data/storage) — добавить в offsite или явно принять риск.
5. Дисковые лимиты: мониторинг + сверка KEEP (backup_db.sh=7 vs service=3).

**POST-PILOT INFRASTRUCTURE:** Redis/DB-backed SSE-тикеты (multi-process), PostgreSQL (Alembic-ревизии всех ALTER'ов, pg_dump, rowid→sequence-курсор, SQLSTATE-обработка IntegrityError), systemd/контейнеры с restart policy, настоящий offsite bucket (S3), агрегация логов + alerting на `mc_outbox_backlog`, версионированные деплои/rollback, CI с P1-регрессиями.

**SQLite → PostgreSQL:** текущее хранилище SQLite; код PG-ready по движку (asyncpg, JSONB-варианты, SKIP LOCKED, dialect-gated PRAGMA), блокеры переноса перечислены выше (пост-пилот).

## 11. SSE TICKETS — ОГРАНИЧЕНИЕ ЗАДОКУМЕНТИРОВАНО

Контракт: `POST /realtime/ticket` (JWT только в header; одноразовый ticket, TTL 60с, in-memory store `realtime.py:48`) → `GET /realtime/stream?ticket=…` (курсор по outbox, heartbeat 15с, жизнь 300с → reconnect с новым билетом через 3с).

**Ограничение: ровно ОДИН backend API-процесс.** Билет, выданный процессом A, не будет найден процессом B → вечный 401-цикл клиента. Fallback отсутствует by design (JWT в query запрещён — P1-7). Также от числа процессов зависят rate-limit-окна и scheduler-замки. **Текущая топология (Caddy → Next proxy → 127.0.0.1:3010, 1 uvicorn) — единственно поддерживаемая.** Молча поднимать `--workers N`/несколько инстансов ЗАПРЕЩЕНО до переноса тикетов в общий store (post-pilot).

Живые негативные проверки: stream без ticket → **401**; ticket без auth → **401**; access_token в query → **401**.

## 12. PRODUCTION CONFIG CHECK

| Пункт | Enforcement | Проверено |
|---|---|---|
| MC_JWT_SECRET обязателен | fail-fast RuntimeError | **живой негативный тест: старт production без секретов падает со списком 4 проблем** |
| MC_FERNET_KEY отдельный | fail-fast | там же |
| demo seed OFF | fail-fast + жёсткое отключение в lifespan | там же |
| CORS allowlist | fail-fast при `*` | там же |
| DEBUG | флага нет, db_echo=False | — |
| reload OFF | только соглашение (start.sh dev) | BLOCKER №1 |
| docs policy | /api/docs, /redoc, /openapi.json отключены в production | код (main.py) |
| metrics auth | production: auth + admin.monitoring | код |
| webhook security | SSRF-гарды (private/loopback/link-local + DNS), re-check перед доставкой, HMAC-подпись, Fernet-секрет | код + e2e_p1_7 |
| file storage | local FS; S3-адаптер готов, production-требования нет | BLOCKER №4 |
| backup schedule | в воркере, 24h | e2e_p1_10 |

Не считать конфигурацию production-ready «потому что код умеет»: **все проверки активируются только реальным env=production стартом, которого сейчас нет** (PILOT BLOCKER №1).

## 13. USER FLOW ACCEPTANCE — ПОЛНЫЙ TRACE ПРОЙДЕН

Сценарий «Техническая поставка» (27 шагов, `tests/p15_pilot_trace.py`, изолированный инстанс на восстановленной копии БД, вердикт **FULL CHAIN PASSED**):

| # | Этап | Кто | Действие → Результат | Audit |
|---|---|---|---|---|
| 0 | Организация+роли | Владелец | register + 4 сотрудника (продажи/закупки/финансы/мастер) | REGISTER, CREATE |
| 1–2 | Клиент, RFQ | Продажи | карточка клиента, RFQ-00001 | CREATE |
| 3 | Заявка клиента | Продажи | импорт Excel → требование (1) | CREATE |
| 4 | Подбор | Продажи→(эскалация) | match требования на оборудование каталога | MANUAL_MATCH |
| 5–6 | КП + маржа | Продажи | версия v1 (backend-расчёт, total 1 040 000, маржа 16,3% → WARNING) | CREATE_VERSION |
| — | **Отказ-путь** | Продажи | PATCH статуса мимо согласования → **422** | — |
| 7 | Согласование КП | Владелец | submit-approval → approve (версия пиннута, P1-5) | SUBMIT_APPROVAL, APPROVE |
| 8 | Отправка | Продажи | checklist → email (DRAFT — ящик не подключён), КП SENT | SEND_TO_CLIENT |
| 9–10 | Договор | Владелец (эскалация) | from-quote (+проект) → машина CONTRACT до ACTIVE | CREATE_FROM_QUOTE, TRANSITION |
| 11 | Проект | Владелец | PLANNING→ACTIVE + базлайн APPROVED | TRANSITION, APPROVE |
| 12 | Спецификация | Владелец | версия v1 (2×560 000) APPROVED, current_version_id | APPROVE_VERSION |
| 13 | Заявка закупки | Закупки | PR + позиция → IN_REVIEW | CREATE |
| 14 | **Отказ-путь** | Закупки | place-order из IN_REVIEW → **422 WORKFLOW_ERROR** | — |
| — | Согласование закупки | Закупки (`procurement.approve`) | → APPROVED | UPDATE |
| 15 | place-order | Закупки | **PO SENT** (derived контракт §1), COMMITTED 1 000 000 | CREATE(derived)+PR TRANSITION |
| 16 | **Отказ-путь** | — | монтаж до поставки → **422 BLOCKED** (ворота P1-6) | — |
| 17–18 | Поставка | Владелец (эскалация supply.*) | приёмка 2/2 с ценами → INSPECTION→ACCEPTED + автo-аудит поставки (findings=0) | RECEIVE, TRANSITION |
| 19–20 | Монтаж+верификация | Владелец/Мастер | ворота PASS (принято 2) → VERIFIED | CREATE, VERIFY |
| 21 | Пакет работ | Мастер | PLANNED→READY→IN_PROGRESS→COMPLETED (ворота пройдены) | TRANSITION |
| 22 | Акт | Владелец (эскалация execution.*) | APPROVED → **Revenue(ACTUAL) создан автоматически** (P1.5-контракт) | CREATE |
| 23 | Финансы | Финансы | finance-summary: committed 1 000 000 / actual cost 1 000 000 / actual revenue 1 120 000 / margin CURRENT; **Truth CONFLICT (договор 1 040 000 vs спецификация 1 120 000, UNRESOLVED)** | — |
| 24 | Handover | Владелец | NOT_READY (overall 75) — честный статус | — |
| 25 | **Отказ-путь** | Владелец | закрытие → **409 BUSINESS_RULE_BLOCKED**, blockers=[UNSIGNED_DOCUMENT×4] | — |
| 26 | Override | Владелец (`closure.override`) | каждый блокер объяснён → COMPLETED_WITH_EXCEPTION | CLOSURE_OVERRIDE + TRANSITION |
| 27 | След | Система | AuditLog: 48+ записей, ключевые действия всей цепочки присутствуют | — |

UI-верификация (браузер, живой демо-стенд): лендинг → демо-кабинет → дашборд → проекты → карточка проекта → **Truth-конфликт-карточка** → **Финансы (CURRENT-семантика: выручка 1 002 500 = ACTUAL-only, затраты 835 340, маржа 167 160, 16,7%)** → ворота закрытия BLOCKED с блокерами. Мобильная вёрстка 390px корректна; sticky-footer паттерн (min-h-screen flex + mt-auto) подтверждён; консоль без ошибок.

## 14. ОГРАНИЧЕНИЯ ПИЛОТА

### PILOT SUPPORTED (можно реально использовать)
- Полный коммерческий цикл: клиент → RFQ (включая импорт Excel-заявок) → КП (версии, маржа-гард, согласование по версии, отправка/чеклист) → договор → проект.
- Проектный контур: базлайн, спецификации с версиями и утверждением, change requests (анализ/apply с PROJECTED≠ACTUAL), закупки (заявка→согласование→place-order→PO), поставки (приёмка, аудит, автоматические Cost), монтаж под материальными воротами, пакеты работ, акты (авто-выручка), handover/closure с воротами и управляемым override.
- Проблемы/риски с дедупликацией; Project Truth с конфликтами источников; финансы с разделённой семантикой; аудит всей цепочки.
- Realtime SSE (single-process), уведомления, вебхуки (SSRF/HMAC), роли/права, MFA, API-ключи, биллинг-лимиты.
- Backup/restore с расписанием и доказательством восстановления.

### PILOT RESTRICTED (можно с ограничениями — явно сообщать клиенту)
- **Только текстовые PDF/DOCX/XLSX** в документах (магические байты проверяются; OCR сканов НЕТ).
- **Single-process deployment** (SSE-тикеты, rate-limiter, scheduler-замки — в памяти процесса).
- **SQLite** как хранилище: один писатель, не для высоких параллельных нагрузок; PG — post-pilot.
- **Матрица ролей требует настройки**: в штатном trace 17 операций выполнил владелец из-за отсутствия прав у специализированных ролей (продажи не создают договоры/подбор, закупки не принимают поставки, у исполнителя нет execution.create, у финансов нет acts) — перед пилотом настроить роли под штатное распределение обязанностей.
- Email-отправка КП требует подключённого SMTP-ящика (без него DRAFT_ONLY).
- Offsite-бэкап в песочнице — вторая директория (в бою монтировать внешний носитель).
- Ручной sync интеграций (email-коннектор выключен по флагу).

### PILOT NOT SUPPORTED (не обещать клиенту)
- OCR сканов/распознавание отсканированных документов.
- Полностью автономный AI без человека в контуре (все AI-шаги — jobs с проверкой человека).
- Автоматический inbox (письма сами не превращаются в RFQ).
- Production PostgreSQL / multi-process / горизонтальное масштабирование.
- Мобильное приложение (только адаптивный web).
- Электронный документооборот/ЭЦП, интеграции с 1С/ERP (connectors-каркас готов, но не включён).

## 15. P2 — НЕ НАЧИНАТЬ. Итоговая таблица

| Feature | Pilot Status | Constraint | Priority |
|---|---|---|---|
| Полный цикл сделка→закрытие | READY | — | MUST HAVE FOR PILOT |
| Procurement approval + place-order (P0-8 контракт) | READY | контракт заморожен (docs/) | MUST HAVE FOR PILOT |
| Truth conflicts / source priority | READY | STALE отложен (не нужен пилоту) | MUST HAVE FOR PILOT |
| Финансовая семантика (7 buckets) | READY | /margin и closure в CURRENT | MUST HAVE FOR PILOT |
| Material gates / execution | READY | override только с причиной | MUST HAVE FOR PILOT |
| Security block (P1-7) | READY | требуется production-env старт | MUST HAVE FOR PILOT |
| Backup/restore | READY | файлы (storage) вне бэкапа | MUST HAVE FOR PILOT |
| Production start script + secrets | MISSING | PILOT BLOCKER | MUST HAVE FOR PILOT |
| Worker heartbeat в /health | MISSING | PILOT BLOCKER | MUST HAVE FOR PILOT |
| Настройка ролевой матрицы под штат | PARTIAL | 17 эскалаций в trace | MUST HAVE FOR PILOT |
| SMTP-интеграция для КП | OPTIONAL | без него DRAFT_ONLY | SHOULD HAVE |
| Мониторинг диска/бэкапов | PARTIAL | ручной контроль | SHOULD HAVE |
| Alembic-ревизии всех колонок | MISSING | техдолг миграций | SHOULD HAVE |
| Offsite на внешний bucket | PARTIAL | монтирование носителя | SHOULD HAVE |
| PostgreSQL migration | NOT READY | 6 блокеров (§10) | POST-PILOT |
| Multi-process / SSE в общем store | NOT READY | single-process контракт | POST-PILOT |
| OCR / сканы | NOT SUPPORTED | — | POST-PILOT |
| Email-коннектор / авто-inbox | NOT SUPPORTED (флаг off) | ручной sync | POST-PILOT |
| 1С/ERP интеграции | NOT SUPPORTED | каркас connectors | FUTURE |
| Мобильное приложение | NOT SUPPORTED | адаптивный web | FUTURE |
| Автономный AI (без человека) | NOT SUPPORTED | human-in-the-loop | FUTURE |

### Разделение
- **MUST HAVE FOR PILOT**: READY-строки + три закрытых блокера (production-старт, heartbeat, роли).
- **SHOULD HAVE**: SMTP, мониторинг, Alembic, offsite-носитель.
- **POST-PILOT**: PostgreSQL, multi-process, OCR, email-коннектор.
- **FUTURE**: ERP-интеграции, мобильное приложение, автономный AI.

## 16. КРИТЕРИЙ ЗАВЕРШЕНИЯ P1.5

| Критерий | Статус |
|---|---|
| P0-8 контракт окончательно зафиксирован | ✅ VERIFIED (док+метаданные+структурный аудит+регрессия) |
| API contracts сформированы | ✅ 374 эндпоинта инвентаризированы, глобальная модель заморожена |
| business rules matrix сформирована | ✅ 15 операций (§3) |
| data source matrix сформирована | ✅ 14 фактов, второй истины нет |
| finance semantics зафиксирована | ✅ 7 buckets + цепочки проверены живьём; act→REVENUE подключён |
| Truth semantics зафиксирована | ✅ RESOLVED/CONFLICT/NO_DATA; STALE определён и отложен осознанно |
| outbox pilot check зелёный | ✅ 22/22 + живое самовосстановление 82 dead letters; найден/устранён FK-дефект sys-правил |
| restore бизнес-данных доказан | ✅ bit-exact, integrity ok, counts/links ==, полный trace на копии |
| post-FK sanity check зелёный | ✅ foreign_key_check=0, orphans=0, бизнес-история сохранена |
| deployment blockers известны | ✅ 5 PILOT BLOCKERS + POST-PILOT список (§10) |
| pilot limitations явно сформулированы | ✅ SUPPORTED/RESTRICTED/NOT SUPPORTED (§14) |
| полный пользовательский trace пройден | ✅ 27 шагов FULL CHAIN PASSED + UI-верификация браузером |

**Регрессионная защита после всех изменений P1.5:** smoke 235/235 (16 сценариев, known_conflicts=0) · P1-1 22/22 · P1-3 22/22 · P1-4 15/15 · P1-5 ALL · P1-6 ALL · P1-7 ALL · P1-8 ALL · P1-9 ALL · P1-10 12/12 · p15_contract_freeze 27/27 (изолированно и live) · pilot trace PASSED.

**Вердикт: P1.5 = VERIFIED. Ядро MODULCONTROL — контролируемый кандидат на первый реальный пилот при закрытии 5 PILOT BLOCKERS. P2 не начат (ожидание решения владельца).**
