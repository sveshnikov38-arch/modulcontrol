# P1.6 — PILOT BLOCKERS CLOSURE · МАСТЕР-ОТЧЁТ

**Дата:** 2026-10-07 · **Статус P1.5:** VERIFIED (принят) · **P2:** не начат
**Задача:** закрыть 5 реальных блокеров первого пилота и доказать, что MODULCONTROL можно безопасно запустить как первый реальный пилот. Новый продуктовый функционал не добавлялся.

**Главный принцип соблюдён:** система стала не «более функциональной», а **запускаемой → наблюдаемой → восстанавливаемой → безопасной → предсказуемой**.

---

## 0. СВОДКА ПО БЛОКЕРАМ (протокол AUDIT → FIX → TEST → VERIFIED)

| Блокер (из P1.5) | Что найдено при аудите | Минимальный фикс | Доказательство | Статус |
|---|---|---|---|---|
| **1. Production startup path отсутствует** | Запуск был только через dev `start.sh` (`--reload`, development env, ручной uvicorn) | `scripts/start_pilot.sh` (start/stop/restart/status): fail-fast гейты, миграции, backend без reload + graceful 15с, отдельный worker, health-gate 60с | Fresh-env boot 62/62; 10 негативных гейтов | **VERIFIED** |
| **2. Worker topology / death handling** | `python -m app.workers.runner` падал с **NameError всегда** (`__main__`-блок выше `_main`) — отдельный воркер вообще не мог стартовать; смерть asyncio-воркера при живом HTTP была бы «тихой»; SSE-стримы вешали graceful shutdown навсегда | Порядок `__main__`/`_main` исправлен; heartbeat воркера/планировщика в `system_status` (10с/60с); done-callback → `worker=DEAD`; flock single-instance (`<db-dir>/worker.lock`); `--timeout-graceful-shutdown 15` | kill -9 воркера → `/health WORKER=CRITICAL` → рестарт → OK; второй воркер → `WORKER_ALREADY_RUNNING`; 22/22 outbox | **VERIFIED** |
| **3. Production secrets/configuration** | Валидация P1-7 не ловила **пустой** JWT-секрет; debug/reload-режимы не запрещались | `validate_production_security` расширен (пустой секрет, MC_DEBUG, MC_ALLOW_RELOAD); гейты дублированы в entrypoint | 6 fail-fast subprocess-бутов + 4 REFUSED-гейта — все отвергнуты | **VERIFIED** |
| **4. Файлы вне backup/recovery** | Бэкапировалась только БД; `document_versions.storage_key` вне восстановления | `create_full_backup` (database.db + storage.tar.gz + manifest.json с sha256), `verify_full_backup` (checksums/integrity/orphans), `restore_full.sh` (изолированно), full-ретенция 2 | restore → boot копии → login → список документов → signed URL → файл скачан; orphans=0 | **VERIFIED** |
| **5. Disk capacity / storage lifecycle** | Инцидент «disk 100%» повторяем: порогов не было, сигналов не было | `storage_monitor.py`: 6 классов хранилищ, пороги WARNING 80/CRITICAL 90/EMERGENCY 95 (env), DISK-уведомления ADMIN/OWNER (дедуп 6ч), EMERGENCY safe-list очистка (никогда не трогает `data/storage`), задача планировщика | контролируемое давление 420 МБ → `/health CRITICAL` → уведомление → backup не молчит → очистка → восстановление | **VERIFIED** |

---

## 1. P1.6-1 — PRODUCTION STARTUP PATH

**Одна документированная команда:** `scripts/start_pilot.sh start` (stop/restart/status).

- **Гейты fail-fast:** environment≠production → REFUSED; пустой/дефолтный `MC_JWT_SECRET` → REFUSED; нет `MC_FERNET_KEY` → REFUSED; `SEED_DEMO_ON_START=true` → REFUSED; `MC_DEBUG`/`MC_ALLOW_RELOAD` → REFUSED; `CORS='*'`/не задан → REFUSED; занятый порт → REFUSED (защита от «поднялся не на том порту»).
- **Проверка живости:** после старта backend процесс проверяется `kill -0` до запуска воркера; падение сразу → старт провален с хвостом лога.
- **Health-gate:** 60с ожидание `/health` ∈ {HEALTHY, DEGRADED}; устойчивый CRITICAL = провал старта (авто-откат).
- **Fresh Environment Test (чистая среда /tmp/p16_pilot):** env → DB → migrations (create_all + идемпотентные ALTER) → backend → worker → scheduler → health-gate — пройдено; после старта: DB OK, worker жив (heartbeat), scheduler жив, outbox backlog=0, storage upload 200, auth 200, demo-seed OFF (0 организаций до регистрации).
- **Restart Test:** stop → недоступен → start → organizations сохранены, outbox records сохранены, PROCESSED не вырос (нет duplicate processing), worker+scheduler вернулись.
- **Дополнительный fix production-старта:** `sync_rbac` (системные роли/права — НЕ demo-данные) выполняется всегда; на чистой production-БД первый пользователь получает OWNER и рабочие права (иначе — 403 на всё).

## 2. P1.6-2 — WORKER TOPOLOGY / FAILURE HANDLING

- **Worker crash:** `kill -9` воркера → наблюдаемый сигнал: `/health` → `CRITICAL` (компонент WORKER, heartbeat stale > 90с) → рестарт воркера (runbook-действие) → `/health WORKER=OK`, backlog дренажится.
- **Worker exception:** одно плохое событие не убивает воркер: `EVENT → retry (backoff) → FAILED + LAST_ERROR` (dead letter), воркер продолжает (regression P1-1: 22/22 на финальном коде).
- **Tenant isolation:** события org A и org B обработаны каждое под своим org, cross-tenant записей 0 (22/22 P1-1 + live-часть P1.6).
- **Backlog:** 40 PENDING → 40 PROCESSED без зависания; per-event commit; batch 50.
- **Single-process restriction:** зафиксирован явно — `flock <db-dir>/worker.lock`; второй воркер падает с `WORKER_ALREADY_RUNNING` (fail-fast); SSE tickets in-memory → single-process backend; Redis НЕ внедрялся.
- **Найдено и устранено:** (a) NameError при запуске воркер-процесса (blocker #2 по существу); (b) бесконечный graceful shutdown на SSE-соединениях (reload/рестарт зависал) → `--timeout-graceful-shutdown 15` во всех трёх способах запуска; (c) `rule_control_run` держал write-транзакцию на всю org → HTTP-записи голодали («database is locked» > 15с) → per-entity commit; (d) PK-конфликт builtin-правил между организациями (`sys-*` id глобальный) → per-org id + сечение по (org, name); (e) сирота-процесс, держащая flock, оставляла инстанс без воркера — теперь вторая попытка захвата fail-fast с внятной ошибкой, а живость воркера видна по heartbeat.

## 3. P1.6-3 — PRODUCTION SECRETS / CONFIGURATION

Негативные прогоны (реальный subprocess-старт uvicorn, не «наличие проверки»):

| Случай | Результат |
|---|---|
| production без MC_JWT_SECRET (пусто) | FAIL FAST (`MC_JWT_SECRET не задан (пустой или дефолтный)`) |
| production с дефолтным секретом | FAIL FAST |
| production с `SEED_DEMO_ON_START=true` | FAIL FAST |
| production с `MC_DEBUG=true` | FAIL FAST (новое) |
| production с `MC_ALLOW_RELOAD=true` | FAIL FAST (новое) |
| production с `CORS='*'` | FAIL FAST |
| entrypoint с development env | REFUSED |
| entrypoint без секретов | REFUSED |
| entrypoint с `CORS='*'` | REFUSED |
| entrypoint с seed=true | REFUSED |

Также: `MC_FERNET_KEY` отдельный (P1-7), `/docs`/`/redoc`/`openapi.json` выключены в production, `/metrics` требует auth+`admin.monitoring`, webhook secrets не в URL, SSRF-защита, database credentials в коде отсутствуют (SQLite path из env).

## 4. P1.6-4 — FILE BACKUP / RESTORE (DB + FILES)

- **Backup = DB + persistent file storage вместе:** `data/backups/full/modulcontrol-full-<ts>/{database.db, storage.tar.gz, manifest.json}`; manifest содержит sha256 обоих артефактов + file_count; онлайн-снапшот (sqlite3 backup API, timeout=30 — не падает «database is locked» при живом воркере); ежедневное расписание воркера (первый тик + каждые 24ч); ретенция 3 db / 2 full / 2 offsite; offsite-носитель через `MC_BACKUP_OFFSITE_DIR`.
- **Restore (изолированный):** `scripts/restore_full.sh <dir> <target>` — восстанавливает DB+FILES в отдельную директорию, живые пути не трогаются никогда; затем копия поднята как самостоятельный production-инстанс (:3013).
- **Проверки на восстановленной копии:** login OK → список документов OK → signed URL выдаётся (lineage жив) → файл скачан по подписанной ссылке (UI может открыть) → проекты доступны (Truth источники на месте).
- **Integrity:** sha256 DB и FILES совпадают с манифестом; `PRAGMA integrity_check=ok`; orphan files=0 (не считая seed-поставки); **orphan DB records=0** (каждый `document_versions.storage_key` имеет файл и наоборот).

## 5. P1.6-5 — DISK / STORAGE PROTECTION

- **Классы хранилищ** (location / retention / growth / cleanup): database (live), uploads (`data/storage` — **никогда не удаляется автоматически**), backups (3/2), offsite (2), logs (5×100МБ архивов), temporary (7 дней, safe-list).
- **Пороги:** WARNING 80% → DEGRADED; CRITICAL 90% → CRITICAL; EMERGENCY 95% → CRITICAL + безопасная очистка (env-перекрываемые: `MC_DISK_WARNING_PCT` и др.).
- **Сигналы заранее:** задача планировщика каждый тик (~60с) пишет замер в `system_status['disk']`; `/health` считает диск живьём; при WARNING+ ADMIN/OWNER получает DISK-уведомление (дедуп 6ч, fallback OWNER когда нет ADMIN-носителей).
- **Cleanup:** только safe-list (tmp>7д, лог-архивы и бэкапы сверх ретенции). Бизнес-документы не тронуты — проверено байт-в-байт.
- **Regression (controlled pressure):** создано 420 МБ реальных данных → `/health` → CRITICAL (STORAGE) при 87%, воркер жив, DB записывается, полный бэкап создан («не молчит»), уведомление получено → файл удалён → health восстановился. Сценарий «100% → crash» предотвращается за несколько тиков до него.

## 6. P1.6-6 — PILOT ROLE MATRIX

`docs/PILOT_ROLE_MATRIX.md` — сгенерирована по коду (`SYSTEM_ROLES`, 114 прав): 10 ролей EXECUTION-контура × (view/create/edit/approve/override/escalates to); карта 6 особых прав (`quote.approve`, `procurement.approve`, `change.approve`, `equipment.approve_alternative`, `margin.override`, `closure.override`); 11 спроектированных эскалаций E1–E11 как осознанные pilot rules; механизм `approval_escalation_role` (default ADMIN). 17 эскалаций из P1.5 trace классифицированы как настройка матрицы, не дефект. Критерий готовности пилота: 403-эскалации контрольного прогона ≤ осознанных override-решений.

## 7. P1.6-7 — PRODUCTION HEALTH

`/health` переписан: **HEALTHY / DEGRADED / CRITICAL** по реальным проверкам, «OK при мёртвом воркере» невозможно:

| Компонент | OK | DEGRADED | CRITICAL |
|---|---|---|---|
| DATABASE | SELECT 1 | — | нет соединения (DOWN) |
| WORKER | heartbeat ≤ 30с | ≤ 90с | нет heartbeat / dead-флаг / stale > 90с |
| SCHEDULER | beat ≤ 120с | ≤ 300с | stale > 300с |
| OUTBOX | pending≈0 | pending>100 или dead letters>0 | pending не дренажится > 300с |
| STORAGE | диск < 80% | WARNING 80–90% | CRITICAL/EMERGENCY ≥ 90% |
| BACKUP | свежее 36ч | старше 36ч / нет | — |
| AI_PROVIDER | сконфигурирован | — | DOWN |

Проверено live: смерть воркера → CRITICAL; давление диска → CRITICAL; восстановление → DEGRADED (честный диск-фактор песочницы 84%).

## 8. P1.6-8 — PILOT RUNBOOK

`docs/PILOT_RUNBOOK.md`: Startup (команда, env, гейты, топология), Shutdown, Restart, Backup, Restore, Worker failure (симптом → 4 шага), Disk warning (пороги, safe-list, действия), Secret rotation (последствия FERNET/JWT), Incident (порядок: status → логи → /health details → /metrics → таблицы → уведомления).

## 9. P1.6-9 — PILOT LIMITATIONS

`docs/PILOT_LIMITATIONS.md`: 21 возможность по трём уровням — 9 PILOT SUPPORTED / 8 PILOT RESTRICTED (single-process SSE, SQLite, финансы без внешней бухгалтерии, AI mock/текстовые форматы, clarification loop, интеграции off, отдельный worker) / 5 PILOT NOT SUPPORTED (OCR-сканы, автономный AI, авто-inbox, PG/масштабирование/HA, мобильное приложение). Ограничения не скрыты и не превращены в фичи.

## 10. FINAL PILOT SMOKE (финальный код, живой сервер :3010)

| Набор | Результат |
|---|---|
| P0 smoke (16 сценариев) | **235/235**, known_conflicts=0 |
| P1-1 outbox | 22/22 |
| P1-3 truth conflicts | 22/22 |
| P1-4 finance | 15/15 |
| P1-5 quote approval version | ALL PASSED |
| P1-6 material gates | ALL PASSED |
| P1-7 security | ALL PASSED |
| P1-8 foreign keys | ALL PASSED |
| P1-9 handover dedup | ALL PASSED |
| P1-10 backup/restore | 12/12 |
| P1.5 contract freeze | ALL PASSED |
| **P1.6 pilot readiness (11 частей)** | **62/62**, acceptance trace PASSED |

`PRAGMA foreign_key_check` живой БД: 0. Lint чист. UI браузером: лендинг → демо-кабинет (read-only) → дашборд → проекты (PRJ-2025-0031 живые данные), консоль без ошибок.

## 11. REAL PILOT ENVIRONMENT + ACCEPTANCE TRACE

- **Изолированное пилотное окружение** создано из чистой среды (не demo DB): `MODULCONTROL_ENVIRONMENT=production`, собственные секреты, собственная БД и storage, demo-seed off, отдельный worker. **PILOT ORGANIZATION** зарегистрирована в нём; демо-стенд использован только на чтение.
- **Полный пользовательский путь** (tests/p15_pilot_trace.py на пилотном инстансе): **FULL CHAIN PASSED** — CLIENT → LEAD → RFQ → DOCUMENT → REQUIREMENTS → MATCHING → QUOTE → MARGIN → CONTRACT → PROJECT → BASELINE → SPECIFICATION → PROCUREMENT → PO → DELIVERY → AUDIT → EXECUTION → FINANCE → HANDOVER → CLOSURE, плюс CHANGE → ANALYZE → APPROVE → APPLY → NEW SPEC → DEMAND → IMPACT. Каждый шаг: роль, действие, результат, аудит, негативные пути; RBAC-эскалации фиксируются открыто.

## 12. SECURITY NEGATIVE TEST (pilot instance)

| Проверка | Результат |
|---|---|
| Expired token | 401 |
| Revoked refresh (после logout) | 401 |
| Wrong tenant (чужая org) | данные пилота не видны |
| Insufficient role (SALES → admin.users) | 403 |
| Invalid file (исполняемый MZ) | 422 |
| Oversized file (лимит конфигурируем) | 422 |
| Default/пустой секрет в production | startup FAIL FAST |
| Production dev-mode (debug/reload) | startup FAIL FAST |
| Demo seed в production | FAIL FAST / OFF |

---

## 13. КРИТЕРИИ ПРИЁМКИ P1.6 (12/12)

| # | Критерий | Статус |
|---|---|---|
| 1 | Production startup работает из чистой среды | VERIFIED |
| 2 | Worker перезапускается после crash | VERIFIED |
| 3 | Outbox не зависает и не теряет события | VERIFIED |
| 4 | Default configuration невозможна в production | VERIFIED |
| 5 | Files входят в backup/restore | VERIFIED |
| 6 | Disk не может тихо довести систему до 100% | VERIFIED |
| 7 | Health реально отражает критические отказы | VERIFIED |
| 8 | Pilot workflow имеет понятную RBAC-модель | VERIFIED |
| 9 | Recovery: DB + files восстанавливаются вместе | VERIFIED |
| 10 | Runbook существует | VERIFIED |
| 11 | Pilot trace полностью пройден | VERIFIED |
| 12 | Существующий P0/P1 не сломан | VERIFIED (235/235 + все регрессии) |

**Технический долг, зафиксированный отдельно (не блокер пилота):** alembic-ревизии для новых колонок (system_status создаётся create_all), PostgreSQL-перенос (offsite bucket), Redis-тикеты при выходе из single-process, `rotate_logs` путь лога через env.

---

# ВЕРДИКТ: PILOT READY

> **MODULCONTROL готов к первому ограниченному пилоту в реальной компании в пределах явно указанных Pilot Limitations** (`docs/PILOT_LIMITATIONS.md`): single-process backend (SSE in-memory), отдельный worker, SQLite, ручные интеграции, AI на текстовых форматах, без OCR/автономного AI/авто-inbox.

Условия запуска пилота (runbook):
1. Развёртывание только через `scripts/start_pilot.sh` (production-гейты обязательны).
2. Пользователи и роли — по `docs/PILOT_ROLE_MATRIX.md` до старта.
3. Ежедневный контроль `/health` и DISK-уведомлений; offsite-носитель смонтировать на внешний bucket.
4. Первый контрольный прогон сценария — с реальным распределением ролей (критерий эскалаций — §6).

Только теперь может формироваться P2 roadmap (решение — за владельцем продукта; P2 автоматически не начинался).
