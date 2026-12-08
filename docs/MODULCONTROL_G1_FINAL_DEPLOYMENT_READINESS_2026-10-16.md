# MODULCONTROL — FINAL G-1 DEPLOYMENT READINESS GATE

**Тип цикла:** FINAL PRE-ACTIVATION AUDIT (однократная комплексная проверка перед развёртыванием и активацией)
**Дата:** 2026-10-16, 15:5x–16:4x UTC (18:5x–19:4x МСК)
**Trace:** `1a14572e6d7df82d` (chat `1877b2ad-2939-411e-9051-53396a5f077a`)
**Исходное состояние:** `RECOVERY PARTIAL` (отчёт `MODULCONTROL_MASTER_RECOVERY_REPORT_2026-10-16.md`, 15:38 UTC)

---

## 1. ИТОГОВЫЙ ВЕРДИКТ

## **B. GO WITH DOCUMENTED LIMITATION**

**Обоснование.** Безопасность механизма G-1, изоляция хранилища, возможность отката и соответствие «кандидат = протестированный код» подтверждены доказательствами (разделы 2–8). Ни одно из оставшихся ограничений не блокирует активацию; все они документированы и доказанно независимы от защитных механизмов:

1. **F.8** — `e2e_p1_10` 10/12: два провала байт-в-байт воспроизводят исторический прогон 15.10 13:33 (до появления G-1); первопричина — schema-only изолированная БД против валидатора содержимого; к G-1 отношения не имеет (раздел 5).
2. **Байт-тождественность** 11 из 14 реконструированных файлов утраченному вечернему состоянию (`7d1b3bb`) недоказуема — реконструкция выполнена по доказательствам и полностью покрыта регрессией; реконструированная версия **не является** доказанным побайтовым восстановлением.
3. Независимый платформенный снимок ~04:13 UTC **не получен** (запрос платформе подготовлен, владельцем не отправлен).
4. Штатный валидатор возвращает для кандидата `status: INVALID` с **единственной** проблемой — отсутствие `.env` (осознанная политика исключения секретов нового checkpoint, задокументирована в манифесте; платформа перезаписывает `.env` при boot, секреты в G-1-версии читаются только из PFS-файла). Все содержательные проверки валидатора (integrity, BACKUP_OK, канон, состав) — пройдены.

Активация **не выполняется** — требуется отдельное явное разрешение владельца (раздел 8 — план, не исполнение).

---

## 2. Зафиксированная версия к активации

**Три разных объекта (не смешивать):**

| Объект | Путь / идентификатор | Состояние |
|---|---|---|
| Рабочий каталог (recovery workspace) | `/home/sync/modulcontrol-master-recovery-20261016/workspace/base`, git HEAD **`d0e0d23`**, ветка main, рабочее дерево **чистое** | реконструированная версия, 4 коммита: `f611160` (base = P0 из архива) → `756f80b` (реконструкция 14 файлов) → `afabaf3` (тестовые доказательства) → `d0e0d23` (вечерние документы) |
| Содержимое архива (кандидат) | `/home/sync/modulcontrol-master-recovery-20261016/checkpoint-candidate-20261016/repo.tar.candidate-master-recovery-20261016-153417.tar` | 1006 members; **SHA-256 (пересчитан фактически): `9c1312b3399ff4087145bec6e75cc47e636a36f2620e7c4efadaf58bb233cd61`** — совпадает с `…153417.sha256` и полем манифеста |
| Код работающего процесса | cwd `/home/z/my-project/mini-services/modulcontrol-backend` (live git HEAD `7a3863f`, статус: только `M data/modulcontrol.db` — heartbeat) | **pre-SIH-1/pre-G-1** = P0 baseline: сверка `git archive f611160` vs живое дерево — `app/**`, `bootstrap.sh`, `bootstrap_test.sh`, `scripts/start_pilot.sh` **байт-идентичны** (отличие только `__pycache__`) |

### 2.1. Валидация кандидата (фактический прогон в этом аудите)

`repo_tar_tool.py validate --archive <кандидат> --no-live`, exit 0, `checked_utc 16:07:17Z`:

- members: **1006** (files 1006, dirs 0);
- БД: **BACKUP_OK**, integrity `ok`, 128 таблиц, канон-счётчики (PO 1105 / items 1109 / acts 1 / costs 450 / revenues 6 / orgs 8 / projects 1397), baseline `business-baseline-20261011`;
- канон: **match = true** (PO-2025-0192: header 753340 / items 6×763340 / delta −10000);
- `status: INVALID` — единственная проблема: «нет обязательного файла: .env (boot: перезаписывается платформой (DATABASE_URL))». Это осознанная политика манифеста кандидата (`exclusions_note`: env-файлы не включаются; в старом архиве `.env` содержал только DATABASE_URL без секретов). В живом дереве `.env` также **отсутствует** (проверено) — платформа поставляет DATABASE_URL через спавн-окружение, секреты читаются из PFS. На безопасность развёртывания не влияет (раздел 8).

### 2.2. Кандидат = код, на котором выполнялись успешные тесты

Извлечением из tar: **все 14 изменённых файлов** — SHA-256 кандидата ≡ SHA-256 workspace (кода, на котором исполнялись финальные прогоны). mtime-анализ: последний редакт production/тест-кода — **12:28:20 UTC** (`maintenance_service.py`, `backup_selftest.py`, `e2e_p1_10_backup_restore.py`); все финальные доказательства — артефакты **09–16 (12:30–15:16 UTC)** — исполнялись на этом неизменном состоянии. Артефакты 04/05/07/08 (12:18–12:28) — промежуточные (до behavior-fix) и корректно перекрыты финальными 09/10.

### 2.3. Дельта production-кода относительно P0-baseline (`f611160` = содержимое `/home/sync/repo.tar`)

Ровно **14 файлов** (3 ORIGINAL_SURVIVED + 11 RECONSTRUCTED); остальные 992 member'а — без изменений:

| # | Файл | Тип | SHA-256 (16) в кандидате |
|---|---|---|---|
| 1 | `app/services/storage_guard.py` | ORIGINAL_SURVIVED (G-1-финал) | `6bf4ee8939705d18` |
| 2 | `app/services/maintenance_service.py` | RECONSTRUCTED (SIH-1) | `bd3ae33db1407169` |
| 3 | `app/services/storage_monitor.py` | RECONSTRUCTED (SIH-1+G-1) | `bc1fc37b87904237` |
| 4 | `app/workers/scheduler.py` | RECONSTRUCTED (SIH-1+G-1) | `71895a7b97887924` |
| 5 | `bootstrap.sh` | RECONSTRUCTED (G-1) | `754470cefcdf7bb6` |
| 6 | `bootstrap_test.sh` | RECONSTRUCTED (G-1.1) | `f72d4b9ea347615e` |
| 7 | `scripts/start_pilot.sh` | RECONSTRUCTED (G-1.1) | `7bf901fd593b0735` |
| 8 | `tests/storage_isolation.py` | ORIGINAL_SURVIVED (SIH-2+G-1.1) | `585a843c9d3c7cb8` |
| 9 | `tests/regression_storage_isolation.py` | ORIGINAL + адаптация фикстуры п.6.4 | `eb8ece5539005735` (оригинал `d72be2382b0a30e5` сохранён) |
| 10 | `tests/run_isolated.py` | RECONSTRUCTED (SIH-1/SIH-2/G-1) | `34be2eb1ba9be111` |
| 11 | `tests/isolated_backend.py` | RECONSTRUCTED | `27aad77166ae2c48` |
| 12 | `tests/backup_selftest.py` | RECONSTRUCTED | `d49c6d17f2baadee` |
| 13 | `tests/e2e_p1_10_backup_restore.py` | RECONSTRUCTED | `259630a8ed85903c` |
| 14 | `tests/p1_6_pilot_readiness.py` | RECONSTRUCTED | `57cf879e6862c04c` |

### 2.4. Наличие механизмов в кандидате

- **G-1** — `bootstrap.sh:274` `export MODULCONTROL_LIVE_MODE="${MODULCONTROL_LIVE_MODE-1}"` (после DRY_RUN-выхода :258–261, до `exec uvicorn` :278); `storage_guard.py`: `live_mode_enabled()` строго `== "1"` (strip), call-time `assert_write_path`.
- **G-1.1** — `bootstrap_test.sh:50` `unset MODULCONTROL_LIVE_MODE`; `scripts/start_pilot.sh:58` `unset` (в `gate()` до nohup-запуска детей).
- **SIH-1** — call-time `assert_write_path` в 9 местах (`maintenance_service.py:83,123,179,284,315,435,546,548`; `storage_monitor.py:102,111,118,120`) + import-time `enforce_module_paths` (`maintenance_service.py:74`).
- **SIH-2** — `tests/storage_isolation.py` (харнесс-контракт) + pre-dispatch conformance-скан `tests/run_isolated.py:68` + инъекция маркера `run_isolated.py:85` / `isolated_backend.py:113`.

### 2.5. Старый архив не изменён

`/home/sync/repo.tar` SHA-256 пересчитан в этом аудите: **`0aa88aa7c8b77b7d7ac26f4e68bba8f639a3020a09457f4d1aa430623b3ce23a`** — идентичен зафиксированному в отчёте восстановления. Все `repo.tar.backup-*` (25 файлов, 12.10–15.10) на месте. Кандидат **не** размещён как действующий архив.

### 2.6. Живой процесс (способ запуска — из фактического окружения)

- **PID 1170**, старт **06:00:28 UTC 16.10**, PPID **1124** (`next-server (v16.1.3)`); непрерывен весь день (перепроверено в конце аудита).
- Команда: `/home/z/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 3010 --timeout-graceful-shutdown 15` (аргументы = spec supervisor'а; `--reload` отсутствует — осознанно в `backend-supervisor.ts`).
- Механизм: `src/lib/backend-supervisor.ts` → `ensureBackend()` (при старте Next через `src/instrumentation.ts:register()` и лениво на каждом запросе `/api/mc/**`) → `spawn bash bootstrap.sh --host 127.0.0.1 --port 3010 --timeout-graceful-shutdown 15`, env: `DATABASE_URL` (канонический sqlite-путь), `MODULCONTROL_ENVIRONMENT=development`.
- `/proc/1170/environ`: `MODULCONTROL_LIVE_MODE` **отсутствует** (ожидаемо для pre-G-1); `MODULCONTROL_ENVIRONMENT=development`; тестовых переменных нет.
- `/health` (проверено, GET): `HEALTHY`, все компоненты OK (STORAGE disk 72.9% OK; BACKUP latest_age 10.5h).

---

## 3. Матрица безопасности G-1 и изоляции хранения

| # | Требование | Фактическое доказательство | Статус |
|---|---|---|---|
| 4.1-a | `MODULCONTROL_LIVE_MODE=1` задаётся штатным bootstrap.sh в правильном месте, до uvicorn | `bootstrap.sh:262–278`: экспорт на :274 **после** DRY_RUN-выхода (:258–261) и **до** `exec uvicorn` (:278); аудит-строка :275 | `VERIFIED` |
| 4.1-b | Флаг не включается неявно через унаследованное окружение тестов | Харнессы структурно удаляют переменную: `run_isolated.py:84 env.pop`, `isolated_backend.py:108 env.pop`; `bootstrap_test.sh:50 unset`; `start_pilot.sh:58 unset`; гард даёт **приоритет маркеру** над ambient-разрешением (`storage_guard.py:102–134`) | `VERIFIED` |
| 4.1-c | Отсутствие явного разрешения → отказ, а не продолжение | `assert_write_path` без маркера и без `LIVE_MODE=1` → `StorageIsolationViolation` ДО операции для всех live-sentinel'ов (`storage_guard.py:117–129`); строго `== "1"` (:88) — true/yes/0/пустое не являются разрешением; поведенческие S16b/d/e в 79/79 | `VERIFIED` |
| 4.1-d | Тестовые entry points не наследуют live-флаг от родителя | G-1.1 санитизация в 4 точках (см. 4.1-b) + динамические двойники T1/T2 в S17a/b/c (артефакт 09) | `VERIFIED` |
| 4.1-e | Нет обхода через другой entry point | Инвентаризация всех точек запуска uvicorn в живом дереве: `bootstrap.sh` (боевой), `bootstrap_test.sh` (тестовый, unset), `start_pilot.sh` (unset в gate()); `start.sh:22` и `package.json dev` и supervisor — все маршрутизируются через `bootstrap.sh`; альтернативных издателей разрешения нет (wiring T10 в `backup_selftest` 25/25) | `VERIFIED` |
| 4.2-a | Гард в момент вызова, а не только при импорте | Call-time `assert_write_path` во всех 9 разрушительных операциях: create_backup :83, create_full_backup :123, full_retention :179, restore_full_backup :284, apply_retention :315, copy_offsite :435, rotate_logs :546+:548, emergency_cleanup tmp/archive :102/:111 + BACKUP/OFFSITE :118/:120 | `VERIFIED` |
| 4.2-b | Отказ наблюдаем (результат/статус/журналы) | `storage_monitor.py:147–155`: отказ cleanup не гасит disk-статус — `payload["cleanup"]={"refused":true,"status":"REFUSED_NO_LIVE_PERMISSION",…}` + `logger.error("emergency_cleanup_refused")`; `scheduler.py:292–360`: persistent `system_status['maintenance']` = REFUSED_NO_LIVE_PERMISSION/FAILED/OK (best-effort) + re-raise | `VERIFIED` |
| 4.2-c | Фоновые задачи покрыты | `scheduler.py`: daily maintenance обёрнут записью persistent-статуса; REFUSED → `_last_daily_maintenance` не обновляется (ретрай) | `VERIFIED` |
| 4.2-d | run_isolated fail-closed ДО диспетчеризации | `run_isolated.py:67–76`: conformance-скан до создания subprocess/uvicorn/tempdir; артефакт `11_run_isolated_refused_mutant.out`: `[REFUSED] … запуск не выполнялся (fail-closed, SIH-2)`, `0/1 PASSED` | `VERIFIED` |
| 4.3-a | Санитизация bootstrap_test.sh / start_pilot.sh | Код (см. 4.1-b) + поведенческие S17a/b/c/d (динамические двойники, артефакт 09) | `VERIFIED` |
| 4.3-b | Отказ от небезопасного fallback на live API/DB/хранилище | Каждый набор через `run_isolated.py`: uvicorn на случайном порту, tempdir-БД, изолированные storage/offsite/маркер; заголовки артефактов: «Рабочая БД и живой backend :3010 не используются» | `VERIFIED` |
| 4.3-c | Независимость тестовой БД/хранилища от production | Встроенная сверка S-серий: живые `data/backups` + `offsite-backups` байт-идентичны до/после каждого прогона (артефакт 09, PASS во всех прогонах); `git status` живого дерева за цикл — только heartbeat БД | `VERIFIED` |
| 4.3-d | S-серии отражают поведение, а не наличие строк | 79-проверочный набор исполняется (артефакты RED 49/79 → GREEN 79/79 — RED доказывает, что проверки реально тестируют поведение, а не текст); REFUSED-mutant; динамические двойники entry points | `VERIFIED` |
| 4.4 | Безопасность штатного запуска | См. раздел 3.1 | `VERIFIED` (с оговоркой раздела 3.1) |

### 3.1. Статическая трассировка штатного запуска (п. 4.4)

**bootstrap.sh сам по себе НЕ выполняет**: миграций, изменений бизнес-данных, seed, операций обслуживания хранилища, ротации/очистки. Он делает только: fail-closed загрузку секретов (единственный источник — PFS `/home/user_skills/modulcontrol-secrets/modulcontrol-secrets.env`, mode 700/600 — проверено), maintenance-lock (exit 11 при живом обслуживании), восстановление venv/зависимостей под flock, проверку существования/непустоты файла БД (отказ запускаться на пустой БД), контрольный импорт `app.main` в отдельном подпроцессе.

**Вызываемый код (app lifespan) при старте выполняет** (и уже выполняет это в ТЕКУЩЕЙ живой версии при каждом старте — файлы `app/main.py`, `app/core/db.py`, `app/core/migrations.py`, `app/seed/bootstrap.py` в кандидате **идентичны** живым/базовым, реконструкцией не затронуты):

1. `init_db()`: `create_all` (создаёт только новые таблицы) + `run_migrations()` (идемпотентные досоздания колонок; документировано в коде). Штатный путь каждого рестарта, включая текущий живой процесс.
2. `sync_rbac` — идемпотентная досинхронизация каталога прав.
3. `seed_if_empty` — только если `seed_demo_on_start && environment != "production"`; на живой БД (8 организаций) функция завершается после проверки `Organization.limit(1)` → **no-op**, повторного засева нет. Live-env: `MODULCONTROL_ENVIRONMENT=development` — условие вызова выполняется, но БД непустая.
4. Воркер: первый тик `run_periodic` выполняет `daily_maintenance_scheduled` (`_last_daily_maintenance = None` после старта → интервал-гейт не срабатывает) → full backup → верификация → retention → offsite → log rotation. **Это существующее поведение** (текущая живая версия делает то же самое без гардов; последний backup 06:01 UTC, `/health` BACKUP age 10.5h). В новой версии при запуске через bootstrap.sh разрешение выдано → обслуживание выполняется штатно и пишет persistent-статус; при запуске БЕЗ bootstrap.sh обслуживание откажется fail-closed (REFUSED_NO_LIVE_PERMISSION) — безопасное поведение по умолчанию.

**Вывод по 4.4:** рестарт не вводит ни одной новой неконтролируемой операции схемы/данных относительно текущей живой версии; все операции старта идемпотентны и уже исполнялись живым процессом. Условие NO-GO («невозможно доказать отсутствие неконтролируемых изменений») не наступило.

---

## 4. Матрица тестов (артефакты, команды, exit-коды, соответствие коду)

Все прогоны — изолированный контур recovery workspace: `/home/z/.venv/bin/python3 tests/run_isolated.py <набор>` из `…/workspace/base/mini-services/modulcontrol-backend` (uvicorn на случайном порту, tempdir-БД, инъекция маркера изоляции, `MODULCONTROL_LIVE_MODE` удаляется из env детей).

| Контур | Заявлено | Артефакт (факт) | Exit | Время (UTC 16.10) | Код = кандидату |
|---|---|---|---|---|---|
| Storage isolation / S17 (финал после behavior-fix) | 79/79 | `/home/sync/modulcontrol-master-recovery-20261016/test-artifacts/09_regression_after_behavior_fix.out` — «79/79 проверок PASSED, failed=0»; RED-фаза задокументирована: `red-phase/01_regression_PREFIX_red_20261016.out` (49/79, 12:11) | 0 | 12:30 | да (mtime кода ≤12:28:20) |
| `backup_selftest` | 25/25 | `…/10_backup_selftest_final.out` — «ИТОГ: PASS=25 FAIL=0» | 0 | 12:30 | да |
| `p0_integrity` | 226 | `workspace/…/tests/artifacts/20261016-123119Z-isolated/01_regression_p0_integrity.out` — «PASS=226 FAIL=0» | 0 | 12:32–12:38 | да |
| `po_transitions` | 49 | `…20261016-123119Z-isolated/02_regression_po_transitions.out` — «PASS=49 FAIL=0» | 0 | 12:32–12:38 | да |
| `financial_canon` | 82/82 | `…20261016-123119Z-isolated/05_regression_financial_canon.out` — «82/82 проверок PASSED» | 0 | 12:32–12:38 | да |
| P0-батарея (6 наборов: 226/49/71/47/82/34) | 6/6 | `…/12_battery_p0_core.out` — «6/6 PASSED, failed=0» (+ 03/04/06 out: 71/47/34 PASS) | 0 | 12:32–12:38 | да |
| Расширенная регрессия | 15/15 | `…/13_battery_extended.out` — «14/15 PASSED» (единственный FAIL — attention_center, тайминг холодного старта 70.4s) + `…/14_attention_center_retry.out` — «1/1 PASSED, 86.1s» | 1→0 (ретрай) | 12:38–12:40 | да |
| Smoke (16 сценариев) | 235/235 | `…/15_smoke.out` («[PASSED] exit=0, 71.6s») + `tests/artifacts/20261016-151428Z-isolated/01_run_smoke_report.json` — `total:235, passed:235, failed:0` | 0 | 15:14 | да |
| Pilot trace (full chain) | 27 шагов | `…/16_pilot_trace.out` — «PILOT TRACE: FULL CHAIN PASSED (клиент → … → закрытие, 27 шагов)» | 0 | 15:15 | да |
| `e2e_p1_10` | 10/12 (F.8) | `…/08_e2e_p1_10_final_20261016.out` + `tests/artifacts/20261016-122821Z-isolated/01_e2e_p1_10_backup_restore.out` | 1 (ожид.) | 12:28 | да |
| REFUSED-proof (fail-closed до диспетчеризации) | отказ до subprocess | `…/11_run_isolated_refused_mutant.out` — «[REFUSED] … запуск не выполнялся (fail-closed, SIH-2)», 0/1 | 1 (ожид.) | 12:32 | да (сканер) |

Промежуточные артефакты 02/03/04 (12:16–12:18, GREEN до behavior-fix), 05/06/07 — промежуточные, перекрыты финальными 09/10/08; в матрицу финальных доказательств не включены (доступны для истории).

---

## 5. Отдельный разбор F.8 (`e2e_p1_10` 10/12)

**Точные две ошибки (из артефакта 16.10 12:28, `20261016-122821Z-isolated/01_…out`):**

1. `[FAIL] retention: старые бэкапы удалены, хранится не больше KEEP — remaining=11, removed=[]`
2. `[FAIL] offsite: последний бэкап скопирован на отдельный носитель — {'copied': None, 'status': 'BACKUP_INVALID', 'note': 'нет пригодного источника (все кандидаты не прошли проверку содержимого)', 'invalid_candidates': [{'candidate': '…/backups/modulcontrol-20261016-122829.db', … 'problems': ['подозрительно мал для копии с данными: 2822144 байт (< min_reasonable 10485760; schema-only пустая БД ≈ 2.7 МБ)', 'пустое ядро бизнес-данных (schema-only копия?): organizations, users, projects, purchase_orders']}]}`

**Первопричина:** изолированная БД харнесса создаётся схемой (`create_all` + минимальный сид) и не содержит бизнес-данных объёма ≥ порога валидатора содержимого бэкапов (min_reasonable 10 МБ + непустое ядро бизнес-таблиц). Валидатор корректно отказывает в признании такой копии пригодной; retention не удаляет непроверенных кандидатов молча (штатная защитная семантика) и offsite не копирует непроверенный источник. Это **работа защитного валидатора в тестовой среде**, а не дефект guards.

**Историческое подтверждение:** уцелевший артефакт `originals/snapshot-only/…/tests/artifacts/20261015-133112Z-isolated/01_e2e_p1_10_backup_restore.out` (прогон **15.10 13:33**, до реализации G-1 тем же вечером) показывает **идентичные** два провала с идентичным текстом (remaining=11/removed=[]; BACKUP_INVALID, schema-only, 2826240 байт < 10485760). Точный исторический базлайн 10/12.

**Отношение к G-1:** независимое. Провалы относятся к содержимому тестовой БД фикстуры против эвристики валидатора; обе операции (retention/offsite) в этом прогоне ДОСТУПНЫ и выполняются (гарды их пропускают — пути внутри изолированного корня), отказ возникает на этапе содержательной валидации. Безопасность запуска, хранение данных и резервное копирование живого контура не затрагиваются (живой валидатор на реальной БД 270 МБ проходит: BACKUP_OK в кандидате, offsite в живом контуре работает — `/health` BACKUP OK, age 10.5h).

**Решение по правилу владельца:** доказано ранее существовавшее независимое ограничение, не создающее риска активации G-1 → допускается `GO WITH DOCUMENTED LIMITATION`. Порог/проверки не ослаблялись; 12/12 не добивались. Вариант устранения (осознанное сидирование демо-ядра в изолированную БД харнесса) — отдельное решение владельца.

---

## 6. Бизнес-канон (read-only сверка живой БД, 16:13–16:14 UTC)

Подключение `file:…mode=ro`, только SELECT. Сравнение с базовой линией отчёта восстановления (15:38 UTC) — возможно и выполнено:

| Инвариант | Канон | Факт (этот аудит) | 15:38 baseline | Статус |
|---|---|---|---|---|
| PO-2025-0192 заголовок | 753 340 ₽, `PARTIALLY_RECEIVED` | 753 340, `PARTIALLY_RECEIVED` | идентично | `VERIFIED` |
| Позиции | 6 шт., Σ 763 340 ₽ | 6 шт., 763 340 | идентично | `VERIFIED` |
| D-10 (модуль) / «заголовок − позиции» | 10 000 ₽ / −10 000 ₽ | 10 000 / −10 000 | идентично | `VERIFIED` |
| `PO_TOTAL_MISMATCH` активен | да (вычисляемое предупреждение `finance_canon.py`; предусловие — расхождение) | расхождение подтверждено → предупреждение активно; не устранялось | идентично | `VERIFIED` |
| Заказ в аналитике | соответствующий проект | PO project_id `66a5ffe2…` = проект АКТ-2025-0044 (канон-проект) | идентично | `VERIFIED` |
| Канонический `committed_total` (по позициям) | 763 340 ₽ | 763 340 | идентично | `VERIFIED` |
| Производная Cost-проводка (из `po.total`) | 753 340 ₽, COMMITTED | 753 340, COMMITTED (описание «Закупка по PO-2025-0192»); каноническим не считается | идентично | `VERIFIED` |
| ACTUAL канон-проекта | 82 000 ₽ (LOGISTICS 52 000 + LABOR 30 000) | 52 000 + 30 000 = **82 000** (разрез `project_id` канон-проекта, status ACTUAL) | идентично | `VERIFIED` |
| АКТ-2025-0044 | APPROVED, признанная выручка 502 250 ₽ | APPROVED, 502 250; Revenue(ACT) 502 250 | идентично | `VERIFIED` |
| Счётчики таблиц | PO 1105 / items 1109 / acts 1 / costs 450 / revenues 6 / orgs 8 / projects 1397 | идентичны | идентичны | `VERIFIED` |

Аудит ничего не исправлял и не менял; расхождение D-10 сохранено как каноническое состояние до контролируемого решения владельца.

---

## 7. Резервные копии и откат

### 7.1. Инвентаризация (путь / размер / SHA-256 / проверка)

| # | Актив | Путь | Размер | SHA-256 | Проверка |
|---|---|---|---|---|---|
| 1 | Старый действующий архив (код P0-baseline) | `/home/sync/repo.tar` | 716 001 280 | `0aa88aa7c8b77b7d7ac26f4e68bba8f639a3020a09457f4d1aa430623b3ce23a` | пересчитан в аудите; не изменён; содержит код, байт-идентичный живому дереву |
| 2 | Recovery candidate | `/home/sync/modulcontrol-master-recovery-20261016/checkpoint-candidate-20261016/repo.tar.candidate-master-recovery-20261016-153417.tar` (+ `.sha256`, `.MANIFEST.json`) | 721 776 640 | `9c1312b3399ff4087145bec6e75cc47e636a36f2620e7c4efadaf58bb233cd61` | пересчитан; штатный валидатор: БД BACKUP_OK, канон match (см. 2.1) |
| 3 | **Свежая копия живой БД** (создана и проверена в этом аудите) | `/home/sync/modulcontrol-master-recovery-20261016/backup-history-preserved/live-modulcontrol-db-20261016-final-audit.db` | 270 475 264 | `c3e706fb6fbf67a595c013bc105769a124fed1bd66d344422402742d9b1ab7aa` | SQLite Backup API (источник mode=ro); `PRAGMA integrity_check` = ok; хеш копий /tmp и /home/sync совпадает; счётчики канона сверены |
| 4 | Полная история `data/backups/full` из `/tmp/my-project` (**сохранена впервые**, 32 каталога 07.10–16.10, 92 файла) | `/home/sync/modulcontrol-master-recovery-20261016/backup-history-preserved/data-backups-full-history-20261016.tar` | 5 946 716 160 | `e8dab036b8f5dd0fa3337079193f8fd783cebc9173e040723c888aa8f03e4c98` | 92/92 member'ов; выборочная побайтовая сверка (database.db: `ce8bd592…`) совпала; источник не удалялся и не перемещался |
| 5 | Конфигурация/переменные окружения (без значений секретов) | состав задокументирован: `bootstrap.sh` читает секреты из `/home/user_skills/modulcontrol-secrets/modulcontrol-secrets.env` (существует, mode 700/600, владелец z); DATABASE_URL — канонический sqlite-путь (передаётся supervisor'ом); `MODULCONTROL_ENVIRONMENT=development`; `.env` в живом дереве отсутствует | — | — | наличие и права проверены; значения не читались и не выводились |
| 6 | Копия текущего живого кода | `/home/sync/repo.tar` (п.1): доказана байт-идентичность его содержимого живому дереву (сверка `git archive f611160` ↔ live, отличия — только `__pycache__`); дополнительно живой git (`7a3863f`) хранит прежние версии 11 заменяемых файлов | — | — | diff -rq + cmp |
| 7 | Исторические точки возврата | 25 × `repo.tar.backup-20261012…20261015-*.tar` + `/home/sync/modulcontrol-*` каталоги (включая pre-activation-20261014) — на месте | ~9 ГБ суммарно | не пересчитывались (не являются активным планом отката) | наличие |

Каждая копия создана/проверена штатным механизмом; источники не удалялись.

### 7.2. План отката к текущей рабочей версии (точный; НЕ исполнять без необходимости)

**Реквизиты:** код = содержимое `/home/sync/repo.tar` (SHA `0aa88aa7…`) = текущее живое дерево; БД = `live-modulcontrol-db-20261016-final-audit.db` (SHA `c3e706fb…`); запуск = supervisor self-heal через `bash bootstrap.sh`.

1. **Остановить новую версию:** `kill <PID uvicorn>` (graceful 15с встроен). Supervisor сам НЕ перезапускает мгновенно — спавн происходит на следующем запросе `/api/mc/**` или при рестарте Next (guard 5с + waitForHealth 150с).
2. **Вернуть код** (любой из двух эквивалентных способов):
   - `git -C /home/z/my-project checkout -- mini-services/modulcontrol-backend/app/services/maintenance_service.py mini-services/modulcontrol-backend/app/services/storage_monitor.py mini-services/modulcontrol-backend/app/workers/scheduler.py mini-services/modulcontrol-backend/bootstrap.sh mini-services/modulcontrol-backend/bootstrap_test.sh mini-services/modulcontrol-backend/scripts/start_pilot.sh mini-services/modulcontrol-backend/tests/backup_selftest.py mini-services/modulcontrol-backend/tests/e2e_p1_10_backup_restore.py mini-services/modulcontrol-backend/tests/isolated_backend.py mini-services/modulcontrol-backend/tests/p1_6_pilot_readiness.py mini-services/modulcontrol-backend/tests/run_isolated.py` (все 11 — git-tracked, прежнее содержимое = HEAD);
   - удалить добавленные 3 файла: `app/services/storage_guard.py`, `tests/storage_isolation.py`, `tests/regression_storage_isolation.py` (не tracked);
   - независимый fallback: извлечь те же пути из `/home/sync/repo.tar` (`tar -xf /home/sync/repo.tar -C /tmp/restore-staging ./mini-services/…`) и скопировать поверх.
3. **Вернуть запуск:** `kill <PID>` если backend успел подняться; убедиться, что в `supervisor.log` после этого появился спавн от **старого** bootstrap (строка «live storage permission» **отсутствует**); `curl http://127.0.0.1:3010/health` → HEALTHY; `/proc/<PID>/environ` не содержит `MODULCONTROL_LIVE_MODE`.
4. **БД** — только при доказанной деградации (integrity/канон-проверка fail): остановить backend, сохранить текущий файл с таймстампом, `cp live-modulcontrol-db-20261016-final-audit.db data/modulcontrol.db`, запустить. Штатный механизм безопасного обслуживания БД — maintenance.lock (bootstrap не стартует второй backend во время обслуживания).
5. **Проверка состояния сервиса после отката:** `/health` HEALTHY (DATABASE/WORKER/SCHEDULER/STORAGE/BACKUP OK); счётчики канона read-only (раздел 6); отсутствие записей `REFUSED_*` в `system_status['maintenance']`.

**Условия немедленного отката после активации** — см. 8.5.

---

## 8. План развёртывания и активации G-1 (единственный конкретный; НЕ исполнять без разрешения владельца)

**Всё ниже — из фактического окружения (никаких придуманных сервисов/путей).**

### 8.1. Источник и цель
- Источник: `/home/sync/modulcontrol-master-recovery-20261016/checkpoint-candidate-20261016/repo.tar.candidate-master-recovery-20261016-153417.tar`, SHA-256 `9c1312b3399ff4087145bec6e75cc47e636a36f2620e7c4efadaf58bb233cd61` (перед началом — пересчитать и сверить).
- Цель: живое дерево `/home/z/my-project/mini-services/modulcontrol-backend/` (только 14 файлов из раздела 2.3; остальное дерево не трогается).

### 8.2. Продвижение candidate → целевая версия с сохранением старого состояния
1. Извлечь 14 файлов из кандидата в staging (`mkdir -p /tmp/g1-deploy-staging && tar -xf <кандидат> -C /tmp/g1-deploy-staging ./mini-services/modulcontrol-backend/…`) и сверить SHA-256 каждого с разделом 2.3 (байт-в-байт = протестированному коду).
2. `.env` и секреты **не копировать** (их в кандидате нет по политике; живое дерево их не содержит; секреты — только PFS, DATABASE_URL подставит supervisor).
3. Скопировать 14 файлов в цель поверх (старое состояние сохраняется: 11 файлов git-tracked в live-HEAD `7a3863f`, 3 — добавляемые новые, откат описан в 7.2).

### 8.3. Запуск и проверка health/status
- Активация запуска: `kill <PID 1170>` → supervisor (`backend-supervisor.ts`: `ensureBackend()` на запросе `/api/mc/**` или при старте Next) спавнит `bash bootstrap.sh --host 127.0.0.1 --port 3010 --timeout-graceful-shutdown 15` — уже **новый** bootstrap.sh (все проверки + экспорт `MODULCONTROL_LIVE_MODE=1` до `exec uvicorn`). Альтернатива — штатный рестарт платформы; ручной остановки next-server не требуется.
- Журнал запуска: `/home/z/my-project/mini-services/modulcontrol-backend/supervisor.log` (append, подтверждено).

### 8.4. Подтверждение, что процесс загрузил новую версию (минимальные post-start проверки, все read-only)
1. `curl -s http://127.0.0.1:3010/health` → `HEALTHY`, компоненты OK (порог ожидания — 150с, SPAWN_TIMEOUT supervisor'а).
2. В свежем хвосте `supervisor.log` присутствует строка `[mc-bootstrap] live storage permission: MODULCONTROL_LIVE_MODE='1'` — уникальный признак новой версии bootstrap (старый эту строку не пишет).
3. `grep -c MODULCONTROL_LIVE_MODE /proc/<новый PID>/environ` ≥ 1 (имя переменной; значение не выводить).
4. `ps -o cmd -p <PID>` = `… uvicorn app.main:app --host 127.0.0.1 --port 3010 --timeout-graceful-shutdown 15`.
5. (в течение первого тика воркера) read-only SQL: `SELECT value FROM system_status WHERE key='maintenance'` → `OK` — подтверждение, что G-1-разрешение реально дошло до maintenance-контура.
6. Read-only канон-проверка (раздел 6) — значения должны совпасть с этим отчётом.

### 8.5. Условия немедленного отката
- `/health` не HEALTHY в течение 150с; повторные FATAL в `supervisor.log` (секреты/venv/БД);
- строка `REFUSED_NO_LIVE_PERMISSION` в `system_status['maintenance']` (с флагом=1 это признак аномалии окружения);
- ошибки бизнес-API на смоук-запросах read-only; `PRAGMA integrity_check` ≠ ok;
- неконтролируемый рост/удаление в `data/backups` / `offsite-backups` против штатной семантики.
→ при любом из них: процедура 7.2 (полностью репетируема, все реквизиты проверены).

### 8.6. Что произойдёт при старте (ожидаемо, штатно)
lifespan: init_db (идемпотентно) + sync_rbac + seed_if_empty (no-op на непустой БД); первый тик воркера выполнит daily maintenance (backup → retention → offsite → rotation) с выданным разрешением и запишет persistent-статус. Это паритет с текущим поведением живой версии.

---

## 9. Ограничения и нерешённые вопросы

| # | Ограничение | Влияние на активацию | Действие |
|---|---|---|---|
| 1 | F.8 (e2e_p1_10 10/12) — pre-existing, независим от G-1 (раздел 5) | нет | решение владельца: принять статус-кво либо осознанное сидирование изолированной БД демо-ядром |
| 2 | 11 из 14 файлов — реконструкция по доказательствам; байт-тождественность `7d1b3bb` недоказуема | нет (поведение полностью покрыто регрессией; контракт подтверждён поведенческими S-сериями) | при предоставлении платформенного снимка — побайтовая сверка и апгрейд статуса |
| 3 | Независимый платформенный снимок ~04:13 UTC не получен | нет для отката (свой набор копий достаточен — раздел 7) | отправка запроса платформе — за владельцем (текст в отчёте восстановления, раздел B) |
| 4 | Валидатор кандидата: `INVALID` — только из-за исключённого `.env` (политика секретов) | нет (платформа поставляет DATABASE_URL при boot; в живом дереве `.env` отсутствует и сейчас) | ничего; осознанная политика манифеста |
| 5 | Тайминг-флейк attention_center (холодный старт воркера 70.4s fail → retry PASSED 86.1s) | нет (инфраструктурный тайминг, не код) | при желании — отдельная настройка таймаута ожидания |
| 6 | `p1_6_pilot_readiness` напрямую не запускался (тяжёлый пилот-стенд :3012/:3013; исторически тоже не запускался) | нет (те же механизмы покрыты S8/S12f/g статически + smoke/pilot full chain) | отдельный цикл при желании владельца |
| 7 | `start_pilot.sh`: +5 строк против исторических +8 (компактнее комментарий) | нет (семантика unset-до-nohup идентична, S17d) | сверка при получении внешней копии |
| 8 | Рестарт активирует P0+SIH-1+G-1 пакет впервые на живом контуре; поведение maintenance при запуске — ожидаемое штатное (8.6) | учтено в плане/условиях отката | мониторинг первого тика по 8.4-5 |

**Нерешённые вопросы владельцу (для следующего шага):** (1) подтверждение активации по плану раздела 8; (2) решение по F.8; (3) отправка запроса платформе; (4) решение по замене `/home/sync/repo.tar` кандидатом (после активации, по желанию).

---

## 10. Список выполненных действий (read-only vs изменяющие)

**Read-only (не меняли систему):** пересчёт SHA-256 кандидата, старого архива; листинг/выборочное извлечение tar в память; `repo_tar_tool.py validate --no-live` (tempdir в /tmp); `git log/status/archive` (workspace и live); `diff -rq`/`cmp` (live ↔ base); чтение кода (bootstrap.sh, storage_guard.py, maintenance_service.py, storage_monitor.py, scheduler.py, run_isolated.py, isolated_backend.py, bootstrap_test.sh, start_pilot.sh, backend-supervisor.ts, main.py, db.py, config.py, seed/bootstrap.py); `ps`/`/proc/1170/{cwd,environ,stat}` (значения секретов не читались — только имена переменных); SQL-сверки канона и `system_status` в режиме `mode=ro`; чтение всех тестовых артефактов и манифестов; `curl GET /health` (read-only эндпоинт); `tar -tf`/`tar -xO` проверка истории бэкапов.

**Изменяющие (только изолированная/долговечная среда, вне живого дерева и вне живых процессов):**
1. Создана свежая проверенная копия живой БД: `/tmp/live-modulcontrol-db-final-audit.db` (SQLite Backup API, источник mode=ro) → `/home/sync/…/backup-history-preserved/live-modulcontrol-db-20261016-final-audit.db` (integrity ok, SHA совпадает).
2. Сохранена в долговечное хранилище полная история `/tmp/my-project/.../data/backups/full` (5,95 ГБ tar, 92/92 файлов, SHA `e8dab036…`); источник не удалялся и не перемещался.
3. Создан `/tmp/audit-base` (извлечение `git archive f611160` для сверки) и служебные файлы в /tmp.
4. Написаны настоящий отчёт (workspace `docs/` + долговечная копия в `reports/`) и запись worklog.

**НЕ выполнялись (запрещены аудитом):** активация G-1 / запуск новой версии на живом backend; остановка/перезапуск процессов; изменения живой БД/схем/данных; миграции; замена `/home/sync/repo.tar`; перезапись/удаление кандидата; удаление/перемещение исходных материалов; тесты записи на живом API; ротация секретов; ослабление проверок. Живой процесс PID 1170 не прерывался (старт 06:00:28 подтверждён до и после аудита); `/home/sync/repo.tar` не изменён (пересчитан).

---

*Метод: фактические SHA-256 (никаких префиксов из отчётов); тройная сверка «рабочий каталог ↔ архив ↔ работающий процесс»; статическая трассировка запуска; доказательства — только существующие артефакты (без повторной регрессии, т.к. код кандидата байт-идентичен протестированному); канон — read-only. Секреты не читались и не выводились. Аудит выполнен за один цикл.*

**Остановка. Ожидание явного решения владельца по активации. G-1 не активирован.**
