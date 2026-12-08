# G-1 РЕАЛИЗАЦИЯ: ЯВНЫЙ РАЗРЕШИТЕЛЬНЫЙ РЕЖИМ LIVE STORAGE (ВАРИАНТ C) — 2026-10-15

**Trace:** `1a1409d1cab452a5` (channel `zai-web`). Решение владельца: **YES — вариант C**, отдельный цикл реализации, 10 ограничений ТЗ соблюдены.
**База цикла:** git HEAD `e8763c7` (main). Режим: TDD → минимальная реализация → изолированные тесты → статический ре-аудит → отчёт.
**Не выполнялись:** рестарт/reload живого backend (PID 1224, старт 04:47:08, не перезапускался — перепроверено `ps` до/после), изменение бизнес-БД, live activation, restore/retention/cleanup в живых каталогах, обращение тестов к live backup/offsite на запись, изменение ключей, обновление `/home/sync/repo.tar` и offsite-манифеста, изменение финансовой семантики и бизнес-логики.

---

## A. Резюме и итоговый статус

### Статус цикла: **G-1 (вариант C) РЕАЛИЗОВАН — VERIFIED в объёме цикла (изоляция); live activation НЕ проводилась (по ТЗ п.8)**

| Ограничение ТЗ | Статус | Обоснование |
|---|---|---|
| 1. A и B сохранены как доп. уровни | **VERIFIED** | A: самогарды/инъекция/S12h-сеть не тронуты (43/43 предбатарея зелёная). B: env-глоссарий + правило launcher'а + запрещённые прямые запуски внесены в PLATFORM_STARTUP_AND_BACKUP_RECOVERY.md §G-1 и PILOT_RUNBOOK.md |
| 2. Проверка wiring ДО изменения кода | **VERIFIED** | Раздел B: разрешение выдаёт ЕДИНСТВЕННЫЙ канонический launcher `bootstrap.sh` до `exec uvicorn`; все штатные точки (supervisor+self-heal, package.json dev, start.sh, .zscripts/dev.sh) маршрутизируются через него — сверено чтением каждого файла; альтернатива (env в supervisor) отклонена с анализом hazard'а in-memory-кода |
| 3. Отказ наблюдаем, тихого пропуска нет | **VERIFIED (статически + батарея)** | scheduler: `system_status['maintenance']` = `REFUSED_NO_LIVE_PERMISSION`/`FAILED`/`OK` + traceback каждый тик (`_last_daily_maintenance` только при успехе — ретрай каждые ~60с); storage_monitor: отказ cleanup НЕ гасит disk-статус (`cleanup.refused` в payload + `emergency_cleanup_refused` error-лог); S16a/b |
| 4. Тесты по умолчанию без разрешения; canonical path validation | **VERIFIED** | маркер приоритетен (S14d: даже при наличии переменной live-путь отказан в помеченном процессе); харнесс удаляет переменную из env детей (S15a/b/c, динамически с подъёмом изолированного uvicorn); канонический resolve+sentinels без изменений (S2/S3/S4/S10 зелёные) |
| 5. Надёжность wiring доказана — blocker'а нет | **VERIFIED** | Раздел B.4: экспорт в bootstrap.sh читается при КАЖДОМ спавне (в т.ч. self-heal respawn старым in-memory supervisor-кодом) — окно «новый код без разрешения» структурно исключено; инвариантность live-поведения при respawn — доказана семантикой ветки разрешения |
| 6. TDD, только изолированный контур | **VERIFIED** | RED 56/67 (11 новых FAIL = отсутствующие G-1-поведения) → GREEN 67/67; пробы S14 — чистые решения гарда (нулевой файловый I/O, доказано S14b-nt/S14j); живые каталога — только read-only сверка |
| 7. Ключи/restore/retention/cleanup live, recovery-архив | **VERIFIED (отсутствие)** | git diff — 7 адресных файлов, секретов нет (скан); recovery-архив/манифест не тронуты |
| 8. Без live activation/reload/restart | **VERIFIED (отсутствие)** | PID 1224 без изменений; код G-1 в живом процессе НЕ загружен; активация — отдельное решение |
| 9. Без изменения финансовой семантики | **VERIFIED** | изменения: storage_guard (гард), scheduler (статус обслуживания), storage_monitor (фиксация отказа cleanup), bootstrap.sh (env), tests/* — бизнес-логика/модели/API/финансы не затронуты; канон БД идентичен |
| 10. Отчёт | **VERIFIED** | этот документ |

---

## B. Wiring разрешения (ограничение 2) — доказательство ДО изменения кода

### B.1. Факты (сверено чтением фактических файлов HEAD `e8763c7`)

1. **`bootstrap.sh`** — единая каноническая точка: проверки окружения → контрольный импорт → `exec "$PY" -m uvicorn app.main:app "$@"` (`:276`). Комментарий файла: «ЕДИНАЯ каноническая точка…»; header `start.sh` и `backend-supervisor.ts` подтверждают.
2. **`src/lib/backend-supervisor.ts`**: `getSpawnSpec()` → `bash bootstrap.sh --host 127.0.0.1 --port 3010 …` (`:37-56`); спавн при старте сервера через `instrumentation.ts` и лениво при первом запросе `/api/mc/**` (**self-heal respawn**) — т.е. автоматический перезапуск backend тоже идёт через bootstrap.sh. Flock в bootstrap исключает дубликаты.
3. **`package.json` "dev"** (backend) → `bash bootstrap.sh --host … --port 3010 --reload`; **`start.sh`** → `exec bash ./bootstrap.sh …`; **`.zscripts/dev.sh`** → `bun run dev` для каждого mini-service → backend package.json → bootstrap.sh.
4. **`bootstrap_test.sh`** — автономный файл, боевой bootstrap.sh НЕ вызывает (проверка S16h: нет ни одной не-комментарийной строки с вызовом) → утечки разрешения в тестовые инстансы через тестовый bootstrap нет. Гард IE запрещает ему порт 3010.
5. **`start_pilot.sh`** — запускает uvicorn/worker НАПРЯМУЮ (`nohup`, `:123,132`), с production-гейтами и собственным контрактом `DATABASE_URL`/`MC_STORAGE_DIR`. Разрешение пилоту НЕ выдаётся: его штатные пути вне live-sentinel'ов → maintenance работает; ошибочная конфигурация на живые пути → отказ (fail-closed, требуемое поведение). Задокументировано в PILOT_RUNBOOK.md.

### B.2. Дизайн: разрешение выдаёт сам launcher

`bootstrap.sh` перед exec: `export MODULCONTROL_LIVE_MODE="${MODULCONTROL_LIVE_MODE-1}"` (`:272`) + лог-строка аудита (`:273`). Переменная присутствует в окружении процесса **до старта интерпретатора → до любого импорта модулей** (ограничение 2 выполнено буквально).

`${VAR-1}`: отсутствующее → `1` (боевой запуск); ЯВНО заданное (включая пустое) уважается — тестовые инстансы могут остаться без разрешения.

### B.3. Отклонённая альтернатива (обоснование надёжности, ограничение 5)

Инъекция переменной в `spawnBackend()` supervisor'а отвергнута: УЖЕ работающий next-server держит СТАРЫЙ in-memory код supervisor'а; при crash-respawn до рестарта next-server он бы заспавнил backend БЕЗ переменной, в то время как на диске уже лежит G-1-код → отказ обслуживания в живом контуре. Экспорт в bootstrap.sh свободен от этого hazard'а: файл читается заново при каждом спавне, каким бы ни был in-memory код родителя.

### B.4. Следствие для self-heal respawn (честная фиксация)

После цикла ЛЮБОЙ respawn backend (crash/self-heal) загрузит G-1-код С разрешения (bootstrap.sh экспортирует) → поведение live-контура для maintenance идентично текущему (ветка разрешения пропускает live-пути; все остальные ветки гарда не затрагивают непомеченный live-процесс). Это не «live activation» в смысле ТЗ п.8 (она = осознанный рестарт + верификация владельцем), но факт загрузки кода при respawn задокументирован. Верификация на живом стенде — отдельное решение (раздел G).

---

## C. Минимальная реализация (7 файлов, +406/−9 строк, без бизнес-логики)

| Файл | Изменение |
|---|---|
| `app/services/storage_guard.py` | `LIVE_MODE_ENV="MODULCONTROL_LIVE_MODE"` (`:48`); `live_mode_enabled()` — строго `== "1"` после strip (`:80-88`); `assert_write_path`: немаркированная ветка — live-sentinel путь без разрешения → `StorageIsolationViolation` ДО операций, с разрешением → разрешён, нейтральный путь → разрешён как раньше (`:102-134`); докстринг-контракт G-1 |
| `app/workers/scheduler.py` | `_record_maintenance_status` (best-effort, rollback+merge+commit `system_status['maintenance']`, никогда не маскирует исходную ошибку) (`:308-324`); `daily_maintenance_scheduled`: REFUSED_NO_LIVE_PERMISSION / FAILED / OK статусы, исключение пробрасывается (traceback каждый тик) (`:346-360`); импорт `StorageIsolationViolation` (stdlib-only модуль) |
| `app/services/storage_monitor.py` | `check_and_record`: отказ `emergency_cleanup` оборачивается в `payload["cleanup"]={"refused":True,…}` + `emergency_cleanup_refused` error-лог — disk-замер и статус СОХРАНЯЮТСЯ (устранён monitoring-blackout) (`:141-152`) |
| `bootstrap.sh` | экспорт разрешения + лог-строка до exec uvicorn (`:263-273`) |
| `tests/run_isolated.py` | `env.pop("MODULCONTROL_LIVE_MODE")` — дети не наследуют разрешение (`:76-78`) |
| `tests/isolated_backend.py` | то же для uvicorn-потомка (`:106-109`) |
| `tests/regression_storage_isolation.py` | S14 (гард-семантика live-mode, 12 проверок), S15 (харнесс-стрип, 3), S16 (наблюдаемость+wiring, 9); spawn_probe очищает переменную |

НЕ изменены: `maintenance_service.py` (гарды уже стояли первой строкой каждой функции), `enforce_module_paths` (импорт-тайм остался маркер-гейтед — импорт безвреден, отказ на call-time), модели/API/финансы, runbook-скрипты (`backup_db.sh`/`restore_db.sh`/`sanitize_orphans.py` — вне maintenance-поверхности, прямой sqlite3/файловые операции, статус-кво SIH-1 A#16).

---

## D. TDD: точные команды и результаты (артефакты `tests/artifacts/20261015-174715Z-g1c/`)

| # | Команда | Результат | Exit | Изоляция |
|---|---|---|---|---|
| D1 RED | `/home/z/.venv/bin/python3 tests/regression_storage_isolation.py` (до реализации) | **56/67, 11 FAILED = все новые G-1-поведения**: S14a/b (гард пропускал live-пути немаркированного процесса: `allowed:True` для data/backups, offsite, dev.log), S14k (значение не проверялось: `true/yes/0/'' → allowed`), S15a/b/c (харнесс не стрипал; ребёнок динамически ВИДЕЛ переменную, rc=3), S16a–e (нет статуса отказа, нет фиксации cleanup-отказа, нет строгой проверки, нет экспорта в bootstrap) | 1 (ожид.) | пробы: subprocess `python3 -c` с зачищенным env; synthetic-файлы в mkdtemp; живые каталога — read-only |
| D2 GREEN | та же команда после реализации | **67/67 PASSED** (43 прежних + 24 новых; LIVE-нетронутость PASS) | 0 | то же |
| D3 | `/home/z/.venv/bin/python3 tests/backup_selftest.py` | **PASS=25 FAIL=0** | 0 | собственный `mc-backup-tests-*` root, self-guard, cleanup |
| D4 | `/home/z/.venv/bin/python3 tests/run_isolated.py tests/e2e_p1_10_backup_restore.py` | **10/12 — ТОЧНЫЙ pre-cycle базлайн** (2 FAIL = F.8 retention/offsite против schema-only изолированной БД, pre-existing SIH-1/SIH-2, валидатор 11.10) | 1 (ожид.) | харнесс: uvicorn на случайном порту, tempdir-БД, маркер |
| D5 | `/home/z/.venv/bin/python3 tests/run_isolated.py /tmp/mc-g1c-mutant/backup_selftest.py` (мутант без гарда) | **[REFUSED]** — запуск не выполнялся; pre-dispatch конформность (артефакт `20261015-175321Z-isolated/summary.json`, refused=1) | 1 (ожид.) | отказ ДО isolated_backend |
| D6 | контрольный импорт: `import app.main; import app.workers.scheduler; import app.services.storage_monitor` + assert новых контрактов (с каноническим DATABASE_URL) | OK — модули импортируются, `live_mode_enabled() is False` без переменной | 0 | import-only, без файловых операций |

Замечания честности: (i) S15c RED/GREEN фиксируется по artifact-файлу ребёнка (stdout run_isolated перенаправляет туда) — первая GREEN-прогонка 66/67 была следствием способа чтения, не механики; (ii) S16 — статические проверки (исходники), runtime-поведение статуса обслуживания верифицируется при активации (раздел G); (iii) S14-пробы не выполняют файлового I/O над live-путями — доказано в самих пробах (существование несуществующих probe-путей до/после: S14b-nt/S14j) и LIVE-нетронутостью набора.

---

## E. Статический ре-аудит: guard-приоритет каждой разрушительной поверхности (семантика C)

| Поверхность | Call-time гард (первая строка функции) | Немаркированный, БЕЗ разрешения | Немаркированный, С разрешением | Помеченный (тест) |
|---|---|---|---|---|
| `create_backup` (`:86` → `BACKUP_DIR`) | `assert_write_path` | **отказ** (S14a) | разрешён | внутри корня (S5) |
| `create_full_backup` (`:126` → `FULL_BACKUP_DIR`) | `assert_write_path` | **отказ** (S14a) | разрешён | внутри корня |
| `full_retention` (`:181`) | `assert_write_path` | **отказ** (S14a, путь BACKUP_DIR) | разрешён | внутри корня |
| `apply_retention` (`:315`) | `assert_write_path` | **отказ** | разрешён | внутри корня (S9) |
| `copy_offsite` (`:376` → `OFFSITE_DIR`) | `assert_write_path` | **отказ** (S14b) | разрешён | внутри корня |
| `restore_full_backup` (`:283` → target_dir) | `assert_write_path` | нейтральная цель — **разрешена** (S14e, runbook-семантика); live-цель — отказ | разрешён | внутри корня |
| `rotate_logs` (`:543` → `DEFAULT_LOG_PATH` dev.log) | `assert_write_path` | **отказ** (S14b) | разрешён | внутри корня (явный log_path) |
| `emergency_cleanup` (monitor `:97,107,118` → data/tmp, log-archive, BACKUP_DIR, OFFSITE_DIR) | `assert_write_path` ×4 | **отказ** (S14b) + запись отказа в disk-статус (S16b) | разрешён | явные каталоги внутри корня (S12g) |
| импорт maintenance (`enforce_module_paths`, `maintenance_service.py:63`) | импорт-тайм | без изменений (маркер-гейтед; импорт безвреден) | без изменений | S1–S4 |

Класс «python3 -c вне контракта» — **закрыт технически** (S14a/b: отказ до операций при любой попытке live-пути). Класс «новый скрипт напрямую» — **закрыт технически** (та же механика; конформность-сеть и pre-dispatch REFUSED сохранены как дополнительные слои A/B). Класс «произвольный код, минующий maintenance-функции» (прямой `shutil.rmtree`/`os.remove`/SQL поверх файла БД) — **НЕ закрыт ни вариантом C, ни A/B** (слой ОС/прав, вне поверхности; зафиксировано в G-1 брифе §1.5).

Symlink/относительные пути: канонический `resolve()` в `_problems` и в новой немаркированной ветке идентичен (S2/S3/S4 зелёные после изменения — регрессии нет). Дочерние процессы: харнесс стрипает разрешение структурно (S15a/b/c); дети НЕ-харнесс кода наследуют отсутствие разрешения → fail-closed (безопасное направление).

Wiring-статика: S16d/e (экспорт до exec, уважение пустого значения), S16f/g (все entrypoints через bootstrap.sh), S16h (bootstrap_test.sh не вызывает боевой launcher) — PASS.

---

## F. Неизменность живых данных и production-конфигурация

| Объект | Baseline (17:43) → После (18:0x) | Результат |
|---|---|---|
| `data/backups` (5 файлов: 20261014-202658, 20261011-075649, 20261007-203423, fake-8/9, business-baseline.json) | sha256 | **байт-идентично** |
| `data/backups/full/modulcontrol-full-20261015-044747/` (3 файла) | sha256 | **байт-идентично** |
| `/home/z/my-project/offsite-backups` (2 файла) | sha256 | **байт-идентично** |
| `/home/z/my-project/log-archive` (1 файл) | sha256 | **байт-идентично** |
| `/home/z/my-project/dev.log` | 2871B/1792085216 → 2967B/1792086086 | рост +96B — **штатное логирование живого backend** (PID 1224 пишет непрерывно; в SIH-1/SIH-2 тот же класс шума); операций над файлом не было |
| Живая БД (ro): 8/16/1397/658/80/1105/450/6/1; PO-2025-0192 = PARTIALLY_RECEIVED, 753340 | до/после | **идентично**; system_status: disk/scheduler/worker (ключа maintenance ещё нет — код не загружен живым процессом) |
| Живой backend | PID 1224, lstart Thu Oct 15 04:47:08 2026 | **не перезапускался** |
| `/home/sync/repo.tar`, offsite-манифест | не обновлялись | **VERIFIED** |
| /tmp-остатки цикла | `mc-backup-tests-*` (S7c-мутант создаёт root до отказа импорт-гарда — механика SIH-1/SIH-2, G-6-класс), `mc-p110-iso-*` (G-6, известная косметика e2e_p1_10); `mc-g1c-mutant` удалён после прогона; 2 старых `mc-isolated-*` — 07:39/07:43, до цикла | вне живого контура |

**Production-конфигурация (состояние на момент отчёта):** все изменения G-1 лежат на диске и закоммичены; живой процесс PID 1224 исполняет pre-SIH-1 код (ни SIH-1, ни SIH-2, ни G-1 не загружены). При ЛЮБОМ следующем старте через bootstrap.sh (включая self-heal respawn) backend получит разрешение и загрузит накопленный код — поведение maintenance при этом идентично текущему; осознанная активация и верификация на живом стенде — отдельное решение владельца.

---

## G. Владельцу: активация и остаточные риски

1. **Активация**: решить, когда верифицировать G-1 на живом стенде (рестарт через bootstrap.sh). Рекомендуемая пост-верификация: лог-строка `live storage permission: MODULCONTROL_LIVE_MODE='1'` в bootstrap-выводе; появление `system_status['maintenance']` (status OK после первого daily-тика); `/health` BACKUP не DEGRADED.
2. **Остаточные риски (после C)**: (a) ambient-загрязнение `MODULCONTROL_LIVE_MODE=1` в shell-профилях — обесценило бы модель; правило: переменную задаёт только bootstrap.sh, в окружении сессий её быть не должно (задокументировано); (b) произвольный код вне maintenance-поверхности — не закрыт (слой ОС/прав); (c) путь БД вне охвата гарда (SIH-1 G-4/G-5) — не менялось; (d) runbook-скрипты прямого sqlite3 (`backup_db.sh`, `restore_db.sh`, `sanitize_orphans.py`) — вне поверхности, env-дисциплина как раньше; (e) runtime-поведение новых статус-записей (`system_status['maintenance']`) верифицировано статически + модульно, полный цикл — при активации.
3. **G-6 косметика /tmp-остатков** (перенос из SIH-2): `mc-backup-tests-*`/`mc-p110-iso-*` — как раньше, вне живого контура.
4. **Документация**: env-глоссарий + правило launcher'а внесены (G.3/G.4 закрыты); правило регистрации будущих тестовых файлов (G.7 — README тестов) остаётся открытым.

---

## H. Метод и добросовестность

PHASE 0/5 — строго read-only (`ps`, sha256, ro-SQLite, чтение исходников; снапшоты до/после). Записи цикла: 7 адресных файла (3 в `app/`+`bootstrap.sh` — впервые одобренное владельцем изменение production-поверхности в рамках G-1; 3 в `tests/`; правки) + docs (PLATFORM §G-1, PILOT_RUNBOOK) + worklog + этот отчёт + артефакты прогонов. Ни один тест не обращался к live backup/offsite/log-каталогам на запись (S14-пробы — чистые решения гарда; LIVE-нетронутость PASS в каждом прогоне набора). Секреты не читались; git diff просканирован. Recovery-архив/манифест не обновлялись. Исторические отчёты не правились. После отчёта — остановка, ожидание решения владельца (активация/верификация).

**Статусная лексика:** VERIFIED / PARTIAL / MISSING / NOT VERIFIED / BLOCKED — использована по тексту.
