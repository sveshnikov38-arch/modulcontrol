# MODULCONTROL — UNACTIVATED RUNTIME DELTA REVIEW

**Тип цикла:** строго read-only сводная проверка совокупного пакета runtime-изменений, накопившихся на диске после запуска живого backend и ещё не загруженных в процесс. Тесты, миграции, backup/restore, retention, cleanup, reload/restart, активация не выполнялись; код, конфигурация, БД, Git, worklog, recovery-архив не изменялись; `PO-2025-0192` не изменялся; секреты не читались. Единственный новый файл — настоящий отчёт.
**Дата:** 2026-10-16 (проверка выполнена 04:03–04:2x UTC).

---

## A. Executive summary

| # | Утверждение | Статус |
|---|---|---|
| A1 | Исходная версия кода живого процесса определена доказательно: **`cb64a6d` "Initial commit" (15.10 04:46:53 UTC)** — процесс запущен 04:47:08, через 15 секунд после коммита; до первого пост-стартового снапшота `2804648` (05:35:33) исходники backend не менялись (117 файлов, 0 вставок/удалений — только .pyc-артефакты) | `VERIFIED` |
| A2 | Целевая версия: HEAD `7d1b3bb`; runtime-код на диске = HEAD (рабочее дерево чистое, кроме heartbeat-шума `data/modulcontrol.db`); фронтенд (`src/`, `prisma/`, `package.json`) в дельте отсутствует | `VERIFIED` |
| A3 | Совокупная runtime-дельта backend: **20 файлов** в 4 production-циклах (P0 → SIH-1 → G-1) + тестовая инфраструктура (SIH-2, G-1.1); каждый цикл имеет сохранённые изолированные батарейные доказательства | `VERIFIED` |
| A4 | Схема БД: модели backend, `migrations/`, `alembic.ini`, `app/core/migrations.py` в дельте **не менялись**; DDL в runtime-дельте отсутствует → **миграции не требуются** | `VERIFIED` |
| A5 | Startup-контракт целостен: единственный издатель `MODULCONTROL_LIVE_MODE=1` — `bootstrap.sh:272` до `exec uvicorn` (:276); supervisor/self-heal маршрутизирует через него и не менялся; env живого процесса не содержит конфликтных переменных (`MC_STORAGE_DIR`/`MC_BACKUP_OFFSITE_DIR`/`MC_DATABASE_URL` отсутствуют) | `VERIFIED` |
| A6 | Финансовые инварианты идентичны базлайну (ro-SQL): PO `PARTIALLY_RECEIVED`/753 340; позиции 6×763 340; проводка 753 340; ACTUAL 82 000; АКТ-2025-0044/Revenue 502 250; `finance_canon.py`/`finance_service.py` в дельте отсутствуют → `PO_TOTAL_MISMATCH` не устраняется автоматически | `VERIFIED` |
| A7 | **Итоговая рекомендация: `READY FOR OWNER ACTIVATION APPROVAL`** — все существенные runtime-изменения перечислены (§C), критические зависимости проверены (§D–§F), блокирующие риски отсутствуют (§H). Рестарт — отдельное решение владельца; настоящий отчёт **не является** разрешением на эксплуатационное действие | — |

---

## B. Исходное состояние живого процесса и достоверность определения версии

| Параметр | Значение | Доказательство |
|---|---|---|
| PID / родитель | 1224 / 1119 (`next-server` v16.1.3) | `ps` (04:0x UTC 16.10) |
| Время запуска | **Thu Oct 15 04:47:08 UTC** (backend); next-server — 04:47:06 | `ps -o lstart` |
| argv | `/home/z/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 3010 --timeout-graceful-shutdown 15` (без `--reload`) | `ps` |
| env (имена, без значений) | `DATABASE_URL=sqlite+aiosqlite:////…/data/modulcontrol.db`, `MC_FERNET_KEY`, `MC_JWT_SECRET`, `MODULCONTROL_ENVIRONMENT` | `/proc/1224/environ` (имена/путь; значения ключей не читались) |
| Конфликтные конфигурации | `MC_STORAGE_DIR`, `MC_BACKUP_OFFSITE_DIR`, `MC_DATABASE_URL`, `MODULCONTROL_LIVE_MODE` в env **отсутствуют** | `/proc/1224/environ` |
| **Исходная версия кода** | **`cb64a6d` "Initial commit" (04:46:53)** | (1) git-история начинается с `cb64a6d` (реинициализация репозитория 04:46:53); процесс стартовал 04:47:08 — через 15 сек; (2) `git diff cb64a6d 2804648 -- app/ bootstrap.sh` — 117 файлов, **0 вставок/0 удалений** (только .pyc): исходники не менялись до 05:35, т.е. код на диске в момент старта = `cb64a6d`; (3) все последующие аудиты независимо фиксировали «pre-SIH-1 код» и «LIVE CODE PRE-G1» для PID 1224 |

Оговорка о достоверности: состояние репозитория **до** 04:46:53 в Git недоступно (реинициализация), однако процесс стартовал **после** коммита, а чистота диска между 04:47 и 05:35 доказана диффом — подмена версии исключена. Статус: `VERIFIED`.

Целевая версия: HEAD `7d1b3bb` (15.10 20:07:29); `git status` — только `M data/modulcontrol.db`; `git diff HEAD -- app/ bootstrap.sh` — пусто. Коммиты после G-1.1 (`22ec84f`, `7d1b3bb`) — только отчёты + снапшоты БД. Статус: `VERIFIED`.

---

## C. Таблица runtime-изменений по циклам (cb64a6d → 7d1b3bb)

Полный листинг изменённых runtime-файлов (20): `api/v1/{apikeys,crud,documents,execution,finance_api,integrations,resources,supply}.py`; `core/{audit,context,ratelimit}.py`; `domain/workflows.py`; `services/{lifecycle_service,maintenance_service,storage_monitor}.py`; `services/storage_guard.py` (НОВЫЙ); `workers/scheduler.py`; `bootstrap.sh`; + тестовые entry points `bootstrap_test.sh`, `scripts/start_pilot.sh` (не production-runtime).

### C.1. P0 INTEGRITY HARDENING (`258d02b`, 15.10 08:15) — 13 файлов

| Цикл → файлы → назначение | Тестовые доказательства | Зависимости | Возможное влияние на работающий процесс | Статус |
|---|---|---|---|---|
| **P0 → `crud.py` (±46), `resources.py` (±28)** → A1: контракты статуса в generic PATCH/create: `_validate_status_value` (нестроковые/пустые → 422 до `setattr`), `allowed_statuses` для сущностей без машин, `ENDPOINT_ONLY` | `regression_p0_integrity` **226/226**; `po_transitions` **49/49**; `delivery_acceptance` 7/7 (артефакты `20261015-07xxxxZ-isolated` в коммите); полная батарея зелёная | Модели не менялись; машины в `workflows.py` расширены аддитивно | Законные запросы проходят; мусорные статусы (раньше писались в БД) → 422. Обратная совместимость с существующими данными: статусы в БД соответствуют контрактам | `VERIFIED` |
| **P0 → `context.py` (±41), `audit.py` (±13), `ratelimit.py` (±6), `apikeys.py` (+11)** → API-key: fail-closed org-контекст (истёкший ключ / org не ACTIVE → 401), `actor_db_id=None` для API-актора (фикс FK 500 при upload), атрибуция аудита | в составе 226/226 (сценарии S-серий API-key) | `tenant_guard.py`, `permissions.py`, `security.py`, `middleware.py` **не менялись** — RBAC/tenant-слой цел | Законные ключи активных org работают; истёкшие/сиротские → явный 401 (раньше — неявный доступ). FK-ошибок при API-upload больше нет | `VERIFIED` |
| **P0 → `workflows.py` (+22), `execution.py` (±98)** → машина **AS_BUILT**: `RECEIVED → CHECKED/CONFLICT → APPROVED` (terminal), check/transition endpoints, generic PATCH статуса → 409 | в составе 226/226 + po_transitions 49/49 | Аддитивная запись в `WORKFLOW_DEFINITIONS`; существующие машины не тронуты | После загрузки as-built документы получают контролируемый жизненный цикл; законный путь к `APPROVED` появляется впервые | `VERIFIED` |
| **P0 → `supply.py` (±87), `documents.py` (±34), `integrations.py` (±10), `finance_api.py` (+5), `lifecycle_service.py` (±14)** → приёмка PO только через машину `PURCHASE_ORDER` (линейная SENT→…→CLOSED, без «перепрыгивания» SENT→RECEIVED), атомарный инкремент `received_quantity` (один UPDATE), `ge=0` на количествах; точечные org-фильтры утечек | delivery_acceptance 7/7 + 226/226 | `sync_po_committed_cost` (вызывается из place-order/transition/supply/after-write) не менялся | Существующие заказы в `PARTIALLY_RECEIVED` легальны в машине; двойных приёмок/отрицательных отмоток больше нет | `VERIFIED` |

### C.2. SIH-1 Storage Isolation Hardening (`cc98bee`, 10:12; closeout `261b4fd` 11:17) — 4 файла

| Цикл → файлы → назначение | Тестовые доказательства | Зависимости | Возможное влияние | Статус |
|---|---|---|---|---|
| **SIH-1 → `storage_guard.py` (НОВЫЙ, +131)** → call-time гард `assert_write_path` + import-time `enforce_module_paths`: маркер-процесс обязан работать в изолированном корне, live-sentinel пути отказываются **до** операций; неоднозначный корень (`/`) — fail-closed | `regression_storage_isolation` **43/43** (S1–S13a-h, вкл. проверку реальных entry points) | Только stdlib; вызывается из maintenance/monitor | В немаркированном процессе с разрешением — инертен (см. G-1); в тестах — изоляция | `VERIFIED` |
| **SIH-1 → `maintenance_service.py` (±40), `storage_monitor.py` (±23), `scheduler.py` (±16)** → гард первой строкой всех разрушительных функций (create_backup, create_full_backup, full_retention, restore_full_backup, apply_retention, copy_offsite, rotate_logs, emergency_cleanup) | 43/43 + `backup_selftest` 25/25 + `e2e_p1_10` 10/12 (F.8 pre-existing) | Дефолты путей не менялись | На работающем (старом) процессе — нет; после рестарта — отказ без разрешения наблюдаем (см. F) | `VERIFIED` |

### C.3. SIH-2 (`461dc72`, 13:39) — production-runtime НЕ тронут

Исправление S12h (substring → regex) и S13 — только `tests/storage_isolation.py` + `tests/regression_storage_isolation.py`. В runtime-дельту не входит. Доказательства: 43/43, mutant dispatch REFUSED. Статус: `VERIFIED` (вне runtime).

### C.4. G-1 LIVE-MODE STORAGE PERMISSION (`6c6640c`, 17:59) — 4 файла

| Цикл → файлы → назначение | Тестовые доказательства | Зависимости | Возможное влияние | Статус |
|---|---|---|---|---|
| **G-1 → `storage_guard.py` (+56)** → `live_mode_enabled()` (строго `"1"`), live-ветка `assert_write_path`: немаркированный процесс без разрешения → `StorageIsolationViolation` на live-sentinel путях ДО операций; нейтральные пути (restore_full) разрешены как раньше; маркер приоритетен (маркер-ветка не читает live-режим) | **67/67** (43 + 24 новых S14–S16); mutant dispatch REFUSED; двойник с изолированным uvicorn | Вариант C утверждён владельцем (trace 1a1409d1cab452a5) | После рестарта через `bootstrap.sh` — обслуживание работает; мимо launcher — отказ (наблюдаемо, §F) | `VERIFIED` |
| **G-1 → `bootstrap.sh` (+13)** → `export MODULCONTROL_LIVE_MODE="${MODULCONTROL_LIVE_MODE-1}"` (:272) до `exec uvicorn` (:276); DRY_RUN выходит раньше (:260); контрольный импорт `app.main` отдельным подпроцессом до экспорта (безвреден) | S16 wiring-проверки в 67/67 | Все штатные entrypoints уже маршрутизировались через bootstrap.sh (supervisor-код не менялся) | Единственное изменение стартовой цепочки; сам запуск живого процесса не меняется | `VERIFIED` |
| **G-1 → `scheduler.py` (+47), `storage_monitor.py` (±12)** → наблюдаемость отказа: persistent `system_status['maintenance'] = REFUSED_NO_LIVE_PERMISSION` + re-raise (traceback каждый тик), `_last_daily_maintenance` только при успехе; при отказе cleanup — disk-статус сохраняется (нет monitoring-blackout) | 67/67 (S16a-h) | `_record_maintenance_status` — best-effort, не маскирует исходную ошибку | Тихого пропуска резервного копирования нет | `VERIFIED` |

### C.5. G-1.1 (`ffdc082`, 19:13) — production-runtime НЕ тронут

Только тестовая/пилотная инфраструктура: `bootstrap_test.sh` (+7, `unset` :108), `scripts/start_pilot.sh` (+8, `unset` :61), `tests/storage_isolation.py` (+6), `tests/regression_storage_isolation.py` (+219, S17). `bootstrap.sh` и production `storage_guard.py` — дифф пуст. Изменения тестовой инфраструктуры **не меняют production-поведение**. Доказательства: RED 75/79 (ровно S17a/c/d/h) → **79/79**; `backup_selftest` 25/0; `e2e_p1_10` 10/12 (F.8 pre-existing). Статус: `VERIFIED` (вне production-runtime).

### C.6. Документы и тестовые артефакты в целевом HEAD (не runtime, справочно)

- `docs/`: P0_INTEGRITY_HARDENING, SIH1_CLOSEOUT_RELOAD_PROVENANCE_AND_ISOLATION, STORAGE_ISOLATION_HARDENING, SIH2_FAIL_CLOSED_ENTRYPOINTS, G1_STORAGE_ISOLATION_ARCHITECTURE_DECISION, G1_LIVE_MODE_IMPLEMENTATION, G1_PRE_ACTIVATION_REVIEW, G1_1_TEST_BOOTSTRAP_ENVIRONMENT_SANITIZATION, POST_P0_INCIDENT_RECONCILIATION, MASTER_SYSTEM_AUDIT, FINAL_G1_ACTIVATION_GATE, FINAL_FINANCIAL_CANON_CLARIFICATION (все 2026-10-15).
- `tests/artifacts/*` (прогоны 12–15.10, .out + summary.json), `tool-results/*` (62 файла кэшей), `worklog.md`, `tests/__pycache__/*.pyc` + `app/**/__pycache__/*.pyc`.

---

## D. Совместимость изменений и выявленные конфликты

**Workflow и API:**
- A1 (`crud.py`) — входной гард **до** статус-машин: нестроковые/пустые статусы → 422; `allowed_statuses` применяется только к сущностям **без** машин; для `workflow_entity` действует машина и `/transition`. Margin Guard не затронут: QUOTE-переходы `CALCULATED→MARGIN_CHECK→APPROVED` (`workflows.py:43-44`, гард в `resources.py:929-932`) не менялись; обход Margin Guard через create остаётся закрытым (P0-2 сохранился, гард усилен `_validate_status_value`). Конфликтов с законными переходами не найдено — все машины в дельте либо не менялись, либо расширены аддитивно (AS_BUILT).
- RBAC/tenant/API-key: `tenant_guard.py`, `permissions.py`, `security.py`, `middleware.py` не менялись; изменения `context.py` локальны внутри `get_auth` (API-key ветка) и согласованы с существующим `tenant_filter` (org-контекст теперь проверен до выдачи контекста — конфликтов нет).
- Новые маршруты (`/as-built/{id}/check`, `/as-built/{id}/transition`) соответствуют существующим моделям (таблицы не менялись) и правам `execution.update`.

**Приёмка и as-built:**
- Меняются правила **новых** переходов: приёмка доставки теперь идёт только через машину `PURCHASE_ORDER` (SENT→CONFIRMED→PARTIALLY_RECEIVED→RECEIVED→CLOSED) с атомарным инкрементом; as-built — через check/transition. Существующие состояния данных легальны в машинах (PO-2025-0192 `PARTIALLY_RECEIVED` — штатный статус машины). Новых конфликтов состояний/аудита не выявлено: `actor_db_id` для USER-акторов не изменился, API-акторы получают атрибуцию в audit log вместо FK-колонок.

**Storage и startup:** см. §F (все штатные пути подключают разрешение до импорта; согласованность bootstrap/supervisor/scheduler/maintenance подтверждена; отказ обслуживания невозможен при штатном рестарте и наблюдаем при нештатном запуске).

**Вывод:** конфликтов накопленного пакета не обнаружено. Статус: `VERIFIED`.

---

## E. Схема данных и потребность в миграциях

| Проверка | Результат | Доказательство |
|---|---|---|
| Модели backend (`app/models/*.py`) | **не менялись** | `git diff cb64a6d HEAD -- app/models/` — только .pyc (17 файлов, 0 вставок/удалений) |
| Миграции (`migrations/`, `alembic.ini`) | не менялись | `git diff cb64a6d HEAD -- migrations/ alembic.ini` — пусто |
| Стартовая механика (`app/core/migrations.py`) | не менялась; `create_all()` создаёт только новые таблицы | дифф пуст; комментарий `migrations.py:3` |
| DDL в runtime-дельте | отсутствует | `git diff … -- app/ \| rg "ADD COLUMN\|CREATE TABLE\|…"` — пусто |
| Вывод | **Миграции не требуются; предварительных условий перед запуском нет** | совокупность пустых диффов выше |

Статус: `VERIFIED`.

---

## F. Startup, live-mode и откат

**Startup-контракт (целевой код):** `bootstrap.sh:272` экспортирует `MODULCONTROL_LIVE_MODE=1` → `:276 exec uvicorn` (до импорта модулей); DRY_RUN выходит раньше (:260). Все штатные пути запуска маршрутизированы через `bootstrap.sh`: supervisor `src/lib/backend-supervisor.ts` (**не менялся в дельте** — `getSpawnSpec`/`spawnBackend`/self-heal перечитывают скрипт при каждом спавне). Тестовые entry points структурно стрипают переменную (G-1.1). Pilot-путь — собственные/нейтральные пути, `unset` в `gate()`.

**Может ли штатное обслуживание отказаться работать из-за конфликтующей конфигурации?** Нет: env живого процесса не содержит `MC_STORAGE_DIR`/`MC_BACKUP_OFFSITE_DIR`/`MC_DATABASE_URL` (§B) — после рестарта через `bootstrap.sh` maintenance получит дефолтные живые пути + разрешение. Риск был бы только при запуске uvicorn **мимо** launcher — тогда обслуживание откажется (`StorageIsolationViolation`).

**Будет ли отказ заметным?** Да, тройная наблюдаемость: persistent `system_status['maintenance'] = REFUSED_NO_LIVE_PERMISSION` (в БД и /health), traceback `periodic_task_failed` каждый тик (~60 с), disk-статус сохраняется при отказе cleanup; косвенно — BACKUP DEGRADED в /health (лаг ≤36 ч, известный R9). Ложного статуса успеха нет (`_last_daily_maintenance` только при успехе).

**Откат:**
- Механизм: `git checkout cb64a6d -- mini-services/modulcontrol-backend/app/ mini-services/modulcontrol-backend/bootstrap.sh` (целевые файлы дельты) + один рестарт backend через штатный `bootstrap.sh` (supervisor self-heal подхватит). Бизнес-данные не изменяются: схема БД в дельте не менялась (§E) ⇒ старый код совместим с текущей БД в обе стороны.
- Независимая копия кода base-эпохи: recovery-архив `/home/sync/repo.tar` (mtime 15.10 08:15:33, не обновлялся) собран на базе `cb64a6d` — в прошлом аудите сверено 132/132 `app-*.py` MATCH по sha256.
- Ограничения: автоматического отката нет — только ручная git-операция + рестарт; self-heal всегда спавнит код **текущего** дерева (нельзя «откатить» без возврата файлов); down-миграций не существует (и не требуется); фронтенд не затронут (откат не нужен).

Статус: `VERIFIED`.

---

## G. Сохранность бизнес-инвариантов

ro-SQL к живой БД (`mode=ro`, 04:1x UTC 16.10; без пересчётов и вызовов канона):

| Инвариант | Ожидание | Факт | Статус |
|---|---|---|---|
| PO-2025-0192 (заголовок) | `PARTIALLY_RECEIVED`, 753 340 ₽ | `PARTIALLY_RECEIVED`, 753 340 | `VERIFIED` |
| Позиции PO | 6 шт., Σ 763 340 ₽ | 6 шт., Σ 763 340 (41500×2 + 96200×5 + 2040×20 + 172×520 + 9300×1 + 59800×1) | `VERIFIED` |
| Активное расхождение | 10 000 ₽, предупреждение активно | 753 340 − 763 340 = −10 000; `_warn_mismatch` в коде (`finance_canon.py:335-344`), порог `:363/:386` | `VERIFIED` |
| Канонический `committed_total` | 763 340 ₽ (basis POSITIONS) | SQL-эквивалент формулы канона (Σ позиций) = 763 340; динамическое доказательство — read-only вызов на sha-верифицированной копии (POST_P0 reconciliation) | `VERIFIED` |
| Производная Cost-проводка | 753 340 ₽ (`amount = po.total`) | 753 340, `COMMITTED`, `EQUIPMENT` | `VERIFIED` |
| ACTUAL | 82 000 ₽ (LOG 52 000 + LAB 30 000) | 82 000 | `VERIFIED` |
| АКТ-2025-0044 / признанная выручка | APPROVED 502 250 / Revenue(ACT) 502 250 | APPROVED 502 250 / 502 250 | `VERIFIED` |
| Авто-устранение `PO_TOTAL_MISMATCH` | отсутствует | `finance_canon.py` и `finance_service.py` **в дельте отсутствуют** (не менялись с `cb64a6d`) — заголовок/проводка не выравниваются кодом; тест R4 кодифицирует запрет | `VERIFIED` |

Статус раздела: `VERIFIED`.

---

## H. Остаточные риски

| # | Риск | Характер | Комментарий |
|---|---|---|---|
| R1 | `bootstrap.sh` уважает явно «принесённое» ambient `MODULCONTROL_LIVE_MODE=1` | операционная дисциплина | не блокер; вне технической зоны |
| R8 | `tests/artifacts/`, `__pycache__/*.pyc`, `tool-results/` отслеживаются в Git | гигиена | секретов нет (аудиты 15.10); решение владельцу; чистка = переписывание истории |
| F.8 | `e2e_p1_10` 10/12 (retention/offsite на schema-only фикстурах) | pre-existing | не связан с дельтой; не блокер |
| R9 | Косвенность /health-наблюдаемости (BACKUP DEGRADED, лаг ≤36 ч) | принят | компенсируется persistent maintenance-статусом |
| H1 | Пакет грузится **одним рестартом** (P0+SIH-1+G-1 впервые): первое же ночное обслуживание пойдёт под G-1-гардом | операционный | ожидаемое поведение; контрольные признаки после рестарта: строка `live storage permission: MODULCONTROL_LIVE_MODE='1'` в логе bootstrap; наличие переменной в env нового процесса; отсутствие REFUSED_NO_LIVE_PERMISSION в `system_status['maintenance']` |
| H2 | Recovery-архив не обновлялся с 15.10 08:15 — целевой код в архив не попадёт, если не обновить его отдельным решением | операционный | для отката не критично (архив и так содержит base-код); решение владельцу о времени обновления |
| H3 | Первый после рестарта тик scheduler запустит `daily_maintenance` — создаст свежий бэкап живой БД в `data/backups` | ожидаемое поведение | по дизайну (`_last_daily_maintenance=None` после старта); не риск, но факт, который владелец должен ожидать |

Блокирующих рисков (`BLOCKED`) нет.

---

## I. Рекомендация владельцу

**Статус: `READY FOR OWNER ACTIVATION APPROVAL`.**

1. Совокупный пакет неактивированных runtime-изменений (P0 → SIH-1 → G-1; SIH-2 и G-1.1 — вне production-runtime) перечислен полностью (§C), каждый цикл подкреплён сохранёнными изолированными батарейными доказательствами (226/226; 43/43; 67/67; 79/79; backup_selftest 25/0; e2e 10/12 с известными F.8).
2. Критические зависимости проверены: схема БД не менялась — миграции не требуются (§E); startup-контракт целостен, конфликтных конфигураций в env живого процесса нет, отказ обслуживания при штатном рестарте исключён и наблюдаем при нештатном (§F); RBAC/tenant/Margin Guard не конфликтуют (§D).
3. Финансовые и операционные инварианты идентичны базлайну; `PO_TOTAL_MISMATCH` остаётся активным и не устраняется автоматически (§G).
4. Механизм отката существует и не затрагивает бизнес-данные (§F).
5. Рестарт backend через штатный `bootstrap.sh` — **отдельное решение владельца** (технически совместим с ранее отложенным SIH-2 G.2 одним рестартом). Настоящий отчёт не является разрешением на эксплуатационное действие: перезапуск, активация, тестовые записи, миграции и обновление recovery-архива не выполнялись.

---

*Метод: read-only git-команды (log/diff/ls-tree/show), чтение исходников и отчётов, ro-SQL к живой БД, пассивная диагностика `/proc/1224` (имена переменных без значений). Тесты не запускались — батарейные счётчики взяты из сохранённых артефактов и worklog предыдущих циклов.*
