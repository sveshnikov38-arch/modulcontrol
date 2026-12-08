# MODULCONTROL — FINAL G-1 ACTIVATION GATE

**Тип цикла:** read-only заключительный аудит после G-1.1 (никаких изменений кода/конфигурации/БД/Git/worklog/recovery-архива; единственный новый файл — настоящий отчёт).
**Дата запуска:** 2026-10-15 19:58 UTC. **Цель проверки:** готовность актуального кода к отдельному решению владельца об активации G-1 после коммита `ffdc082`.
**Ограничения соблюдены:** тесты и maintenance-функции не запускались; backup/restore/retention/cleanup/reload/restart не выполнялись; секреты не читались и не выводились (имена переменных окружения — без значений); проверка БД — только `sqlite3 …?mode=ro`; Git — только read-only команды.

---

## A. Резюме и итоговый статус

| # | Утверждение | Статус |
|---|---|---|
| A1 | Рабочее дерево чистое (кроме штатного heartbeat-шума `data/modulcontrol.db`); runtime-код на диске = `ffdc082` (после `ffdc082` менялась только БД-снапшотом в `b871238`) | `VERIFIED` |
| A2 | Коммит `ffdc082` присутствует в `main`; состав точно соответствует цели G-1.1 (санитизация тестовых entry points), production-код G-1 не тронут | `VERIFIED` |
| A3 | Startup-контракт (единственный издатель разрешения `bootstrap.sh`; тестовые entry points структурно стрипают `MODULCONTROL_LIVE_MODE`; маркер приоритетен; неоднозначность = отказ) подтверждён построчно по актуальному коду | `VERIFIED` |
| A4 | Живой backend — PID 1224, старт 15.10 04:47:08 UTC: **рестарта не было**, исполняется код **PRE-G1** (старее `6c6640c`); `MODULCONTROL_LIVE_MODE` в его env отсутствует | `VERIFIED` |
| A5 | Сохранённые результаты тестов соответствуют заявленным: regression 79/79 (RED-цепочка зафиксирована), `backup_selftest` 25/0 rc=0, `e2e_p1_10` 10/12 (оба отказа — известные pre-existing F.8) | `VERIFIED` |
| A6 | Побочных эффектов после G-1.1 нет: PO-2025-0192 и финансовый канон идентичны базлайну (ro-SQL), живые backup/offsite/log-каталоги и recovery-архив не менялись, секреты в коммитах отсутствуют | `VERIFIED` |
| A7 | **Итоговый статус: `READY FOR OWNER ACTIVATION APPROVAL`** — код готов к активации; активация = отдельное решение владельца (рестарт backend через штатный `bootstrap.sh`). Настоящий статус **не является** разрешением на рестарт и не объявляет активацию выполненной | — |

Единственный шаг до активации G-1 — перезапуск живого backend (сейчас исполняется PRE-G1 код). Этот шаг по-прежнему вне рамок настоящего аудита.

---

## B. Фактическая версия кода и полный состав релевантных коммитов

**B.1. Текущее состояние (на 19:58 UTC):**

- HEAD = `b871238` (`ef11298c-…`, 15.10 19:14:50 UTC) — единственное изменение: бинарный снапшот `data/modulcontrol.db` (0 вставок).
- Рабочее дерево: только `M mini-services/modulcontrol-backend/data/modulcontrol.db` (heartbeat живого backend — штатный шум).
- `git diff --name-status ffdc082 HEAD` → только `data/modulcontrol.db`. **Runtime-код на диске байт-в-байт соответствует `ffdc082`.**

**B.2. Линейка релевантных коммитов:**

| Коммит | Время (UTC) | Состав |
|---|---|---|
| `6c6640c` | 17:59:19 | G-1 LIVE-MODE STORAGE PERMISSION (вариант C) |
| `a741159` | 18:00:11 | снапшот БД |
| `4c47ac1` | 18:21:39 | снапшот владельца: отчёт `G1_PRE_ACTIVATION_REVIEW` (180 строк) + БД + 2 файла `tool-results/read_*.txt` |
| `ffdc082` | 19:13:47 | **G-1.1 TEST BOOTSTRAP ENVIRONMENT SANITIZATION** — 21 файл, +965 строк |
| `b871238` | 19:14:50 | снапшот БД (HEAD) |

**B.3. Точный состав `ffdc082`:**

| Файл | Δ | Содержание |
|---|---|---|
| `bootstrap_test.sh` | +7 | `unset MODULCONTROL_LIVE_MODE` (строка 108) — до контрольного импорта (247) и до `exec uvicorn` (256) |
| `scripts/start_pilot.sh` | +8 | `unset MODULCONTROL_LIVE_MODE` внутри `gate()` (строка 61) — до `nohup uvicorn` (131) и `nohup worker` (140) |
| `tests/storage_isolation.py` | +6 | `os.environ.pop("MODULCONTROL_LIVE_MODE", None)` в `require_isolated_storage` (строка 69) — до установки маркера |
| `tests/regression_storage_isolation.py` | +219 | сценарий S17 (проверки a–i, 12 контрольных точек T1–T6: статика, динамический двойник bootstrap_test.sh с заменой только exec-строки, pilot-статика, маркер+разрешение, изолированный storage, fail-closed, ambient-strip проба) |
| `docs/G1_1_TEST_BOOTSTRAP_ENVIRONMENT_SANITIZATION_2026-10-15.md` | +176 | отчёт цикла G-1.1 |
| `worklog.md` | +19 | запись цикла |
| `tests/artifacts/20261015-190405Z-g11/*` | +5 .out | RED/GREEN/backup_selftest/e2e артефакты (см. §E) |
| `tests/artifacts/20261015-1904xxZ-isolated/*`, `…190726Z-isolated/*` | .out + summary.json | изолированные S15-пробы и e2e-прогон |
| `tests/__pycache__/*.pyc` ×2 | бинарные | `regression_storage_isolation.cpython-312.pyc`, `storage_isolation.cpython-312.pyc` — байткод, обновлён прогонами |

**B.4. Неизменность production-реализации G-1:**

- `git diff ffdc082 HEAD -- bootstrap.sh app/services/storage_guard.py` — пусто.
- `git diff 6c6640c HEAD -- bootstrap.sh app/services/storage_guard.py` — пусто. **`bootstrap.sh` и production-гард не менялись с момента G-1** (единственный издатель разрешения сохранён).

**B.5. Тестовые артефакты в истории — инвентаризация и оценка риска:**

| Категория | Объём | Содержимое | Оценка риска |
|---|---|---|---|
| `tests/artifacts/*` | каталоги за 12–15.10 | текстовые .out (статусы PASS/FAIL, счётчики, синтетические org-коды пилотов; токенов и значений секретов нет) | низкий: гигиена репозитория |
| `tests/__pycache__/*.pyc` | 2 файла в `ffdc082` | байткод тестовых модулей | низкий: мусор в истории, отслеживать нецелесообразно |
| `tool-results/*` | 62 файла в истории (2 добавлены в `4c47ac1`) | кэши инструментов чтения/выполнения; упоминания `secrets.env` — **только пути** (`/home/sync/modulcontrol-secrets.env`, PFS `/home/user_skills/modulcontrol-secrets/`); значения не печатались (подтверждено контекстом) | низкий: чувствительных значений нет; рекомендация — исключить каталог из отслеживания в будущих циклах |
| Секреты в `ffdc082` | rg-скан diff по `MC_JWT_SECRET\|MC_FERNET_KEY\|sk-\|api_key\|password\|PRIVATE` — 9 совпадений, **все** — документация, статусы `[PASS]` и **синтетические** секреты двойника `g11-red-test-jwt-secret-…`/`g11-red-test-fernet-key-…` (фиктивные, в tempdir) | реальных ключей нет | `VERIFIED` отсутствия |

Историю не переписывали, артефакты не удаляли (по ограничениям цикла).

---

## C. Startup-контракт и тестовая изоляция

**C.1. Единственный издатель live-разрешения:**

- `bootstrap.sh:272` → `export MODULCONTROL_LIVE_MODE="${MODULCONTROL_LIVE_MODE-1}"` → `bootstrap.sh:276` → `exec "$PY" -m uvicorn app.main:app "$@"`. Экспорт до exec ⇒ переменная доступна процессу до импорта модулей. `MC_BOOTSTRAP_DRY_RUN=1` завершается `exit 0` (строка 260) **раньше** экспорта — DRY_RUN разрешение не выдаёт.
- Все штатные пути запуска проходят через `bootstrap.sh`: supervisor `src/lib/backend-supervisor.ts:34–42` (`getSpawnSpec()` собирает `path.join(backendDir, "bootstrap.sh")`; self-heal respawn переиспользует ту же спецификацию).

**C.2. Тестовые точки входа не передают live-разрешение (актуальные строки):**

| Точка входа | Механизм | Позиция относительно опасных операций |
|---|---|---|
| `bootstrap_test.sh` | `unset MODULCONTROL_LIVE_MODE` | :108 — **до** контрольного импорта `app.main` (:247) и **до** `exec uvicorn` (:256) |
| `scripts/start_pilot.sh` | `unset MODULCONTROL_LIVE_MODE` в `gate()` | :61 — до `nohup uvicorn` (:131) и `nohup worker` (:140) |
| `tests/run_isolated.py` | `env.pop("MODULCONTROL_LIVE_MODE", None)` | :78 — при формировании env ребёнка (+ pre-dispatch conformance-скан, REFUSED) |
| `tests/isolated_backend.py` | `env.pop(...)` | :109 — до спавна изолированного uvicorn (+ редирект `MC_STORAGE_DIR`/`MC_BACKUP_OFFSITE_DIR` в tempdir :112–113, маркер :118) |
| `tests/storage_isolation.py` `require_isolated_storage` | `os.environ.pop(...)` | :69 — в собственном окружении самогардированного теста, до импорта app-модулей и до установки маркера |

**C.3. Приоритет тестового маркера и fail-closed (`app/services/storage_guard.py`):**

- `:80–88` `live_mode_enabled()` — строгое `== "1"` после strip (`true/yes/0/пустое` разрешением не являются).
- `:102–134` `assert_write_path`: маркер-ветка (`declared is not None`) проверяет выход за корень и попадание в sentinels и **вообще не вызывает `live_mode_enabled()`** — приоритет маркера структурный, наличие ambient-разрешения тестовый процесс не «легализует».
- Немаркированный процесс: `:119–128` live-sentinel путь без разрешения → `StorageIsolationViolation` **до** операции; `:129` нейтральные явные пути разрешены (семантика runbook/restore не изменена).
- `:149–151` неоднозначный корень изоляции (`"/"`) → отказ до файловых операций.
- 8 точек вызова гарда сохранены: `maintenance_service.py` :86 (create_backup), :126 (create_full_backup), :181 (full_retention), :283 (restore_full_backup — нейтральный target), :315 (apply_retention), :376 (copy_offsite), :543 (rotate_logs); `storage_monitor.py` :97, :107, :118 (emergency_cleanup).
- Наблюдаемость отказа: `scheduler.py:349–354` — `StorageIsolationViolation` → persistent `system_status['maintenance'] = REFUSED_NO_LIVE_PERMISSION` + re-raise (`run_periodic` пишет traceback каждый тик); `_last_daily_maintenance` обновляется только при успехе (:361) — **ошибка резервирования не скрывается, ложного статуса успеха нет**.

**C.4. Новых точек входа нет:** поиск `-m uvicorn`/`uvicorn app.main` по актуальному дереву (без `tool-results`/артефактов) даёт только: `bootstrap.sh:276`, `bootstrap_test.sh:256`, `scripts/start_pilot.sh:131`, `tests/isolated_backend.py` (+ шаблонная строка проверки в `regression_storage_isolation.py:830`). Контракт не обходится.

Статус раздела: `VERIFIED`.

---

## D. Состояние живого процесса

Пассивная диагностика (`ps`, `/proc/1224/environ` — только имена переменных, значения не выводились):

| Параметр | Значение |
|---|---|
| PID | 1224 |
| PPID / родитель | 1119 (`next-server` — supervisor Next.js) |
| Время запуска (lstart) | **Thu Oct 15 04:47:08 2026 UTC** |
| argv | `/home/z/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 3010 --timeout-graceful-shutdown 15` (без `--reload`) |
| `MODULCONTROL_LIVE_MODE` в env | **отсутствует** (0 совпадений) |
| Прочие MODULCONTROL/MC_* имена в env | `MODULCONTROL_ENVIRONMENT`, `MC_JWT_SECRET`, `MC_FERNET_KEY` (значения не читались) |

Сопоставление времён: процесс стартовал 04:47:08 UTC — **раньше** коммита G-1 `6c6640c` (17:59:19) и **раньше** G-1.1 `ffdc082` (19:13:47). Следовательно:

- перезапуска после G-1.1 **не было** (lstart идентичен зафиксированному в PRE-ACTIVATION REVIEW и G-1.1 closeout);
- **фактический HEAD (`b871238`) ≠ исполняемый процессом код. Живой процесс исполняет PRE-G1 код** — защита live-storage в нём не активна (ожидаемо и совпадает с выводом `G1_PRE_ACTIVATION_REVIEW`: `LIVE CODE PRE-G1`). Совпадение Git-HEAD не является доказательством исполнения этого кода процессом.

Статус раздела: `VERIFIED` (для активации потребуется штатный рестарт через `bootstrap.sh` — отдельное решение владельца).

---

## E. Доказательства сохранности данных и результаты предыдущих тестов

**E.1. Сохранённые результаты тестов (повторный запуск не производился):**

| Набор | Артефакт | Факт | Интерпретация |
|---|---|---|---|
| `regression_storage_isolation` RED | `tests/artifacts/20261015-190405Z-g11/01_regression_PREFIX_red.out` | двойник не дошёл до exec-пробы, rc=3 — ребёнок видел ambient `MODULCONTROL_LIVE_MODE=1` | до-фиксное поведение зафиксировано |
| RED (после фикса тест-дизайна) | `…/02_regression_PREFIX_red_fixed_testdesign.out` | **75/79, failed=4** — ровно `S17a`, `S17c`, `S17d`, `S17h` | TDD RED: отсутствуют ровно 4 поведения G-1.1 |
| `regression_storage_isolation` GREEN | `…/03_regression_POSTFIX_green.out` | **79/79 проверок PASSED, failed=0** + «живые data/backups и offsite-backups байт-идентичны до и после набора» | S1–S16 (67) + S17 (12) зелёные |
| `backup_selftest` | `…/04_backup_selftest.out` | `=== ИТОГ: PASS=25 FAIL=0 ===` | **Смысл записи «25/0, rc=0»: 25 проверок PASSED, 0 FAILED, exit-код 0.** Самотест резервного копирования (B-серия + изоляция S1) на синтетической БД (124 пустые таблицы) во временном каталоге `/tmp/mc-backup-tests-*`; живая БД и живые каталоги не используются |
| `e2e_p1_10` via `run_isolated` | `…/05_e2e_p1_10_via_run_isolated.out` + `tests/artifacts/20261015-190726Z-isolated/01_e2e_p1_10_backup_restore.out` | **10/12 шагов PASSED, failed=2**; child rc=1 ⇒ `run_isolated` печатает «0/1 PASSED» (правило rc, не новый отказ) | оба отказа — известные **pre-existing F.8**: (1) retention `remaining=11, removed=[]`, (2) offsite `BACKUP_INVALID` на schema-only изолированной БД («подозрительно мал», пустое ядро). Точное совпадение с пре-цикл baseline; F.8 существовали до G-1 и G-1.1 |

Статус: `VERIFIED` (всё, что заявлено в коммит-сообщении, подтверждается артефактами; недостающих доказательств нет — пунктов `NOT VERIFIED` не осталось).

**E.2. PO-2025-0192 и финансовый канон (ro-SQL, выполнено в 19:5x UTC):**

| Величина | Базлайн (worklog G-1.1 / PRE-ACTIVATION REVIEW) | Факт сейчас | Вывод |
|---|---|---|---|
| PO-2025-0192 | `PARTIALLY_RECEIVED`, 753340 | `PARTIALLY_RECEIVED`, 753340 | идентичен |
| Позиции PO | 6 позиций, Σ 763340, Δ −10000 | 6 позиций, Σ 763340 | идентичен |
| costs по PO | COMMITTED 753340 | COMMITTED 753340 (EQUIPMENT) | идентичен |
| ACTUAL | LOG 52000 + LAB 30000 = 82000 | LOGISTICS 52000 + LABOR 30000 = 82000 | идентичен |
| АКТ-2025-0044 / Revenue | APPROVED 502250 / ACT 502250 | APPROVED 502250 / Revenue(ACT) 502250 | идентичен |
| Счётчики | costs 450, revenues 6, acts 1, contracts 80, purchase_order_items 1109 | 450 / 6 / 1 / 80 / 1109 | идентичны; всего таблиц 128 |

Финансовый канон не изменялся. Пересчёт не выполнялся (только SELECT в `mode=ro`).

**E.3. Живые каталоги и recovery-архив (sha256 + mtime, read-only):**

| Объект | Факт (mtime UTC) | Вывод |
|---|---|---|
| `data/backups` (7 файлов + full/3) | самые поздние: `modulcontrol-20261011-075649.db` 08:05:02 (восстановление после инцидента — задокументировано), `full/…044747` 04:47:48–49 | **не затрагивались после G-1.1** (цикл был 18:00–19:14) |
| `offsite-backups` (2 файла) | 04:47:48 / 08:01:06 | не затрагивались |
| `log-archive` (1 архив) | 10-07 | не затрагивался |
| `dev.log` | 3305 B, mtime **19:45:32** — рост ПОСЛЕ G-1.1 | штатное логирование Next.js (`package.json:6` `"dev": "next dev … \| tee dev.log`); не является maintenance-операцией и не результат тестов. Для `rotate_logs` этот путь остаётся под гардом (`DEFAULT_LOG_PATH`) |
| `/home/sync/repo.tar` | 716 001 280 B, mtime **08:15:33** | recovery-архив **не обновлялся** (идентичен closeout G-1.1) |
| `/home/sync/repo.tar.MANIFEST.json` | 1620 B, mtime 08:16:10 | не обновлялся |

**E.4. Секреты:** скан `ffdc082` — только синтетика (§B.5); `tool-results` — только пути к PFS; боевой secrets.env и его значения не читались и не выводились.

Статус раздела: `VERIFIED`.

---

## F. Остаточные риски и вопросы владельца

| # | Риск / вопрос | Характер | Статус | Комментарий |
|---|---|---|---|---|
| R1 | `bootstrap.sh` уважает **любое явно заданное** значение `MODULCONTROL_LIVE_MODE` (ambient `"1"` можно «принести» извне) | операционная дисциплина | открыт (принят) | G-1.1 закрыл R2 только для **тестовых** entry points; штатный launcher остаётся единственным издателем разрешения, но не защищён от «принесённого» ambient — вне технической зоны |
| R8 | `tests/artifacts/*`, `__pycache__/*.pyc`, `tool-results/*` отслеживаются в Git и накапливаются в истории | гигиена репозитория | открыт (вопрос владельцу) | секретов нет (§B.5); чистка = переписывание истории — отдельное решение; до тех пор рекомендуется не отслеживать эти каталоги в будущих циклах |
| F.8 | `e2e_p1_10` 10/12 (retention/offsite на schema-only фикстурах) | известный pre-existing | открыт (не блокер) | существует до G-1; набор с фикс. дефектом фикстур; не связан с активацией |
| R9 | Косвенность наблюдаемости резервного копирования через `/health` (BACKUP DEGRADED, лаг ≤36 ч) | наблюдаемость | открыт (принят) | компенсируется persistent `system_status['maintenance']` и per-tick traceback |
| — | `dev.log` растёт (Next.js tee) | штатное поведение | информационное | не тестовый артефакт; при будущей ротации путь под гардом |
| — | Момент активации G-1 | решение владельца | ожидает решения | активация = рестарт backend через штатный `bootstrap.sh` (сейчас процесс PRE-G1); удобно совместить с отложенным SIH-2 G.2 одним рестартом |

Блокирующих рисков (`BLOCKED`) нет.

---

## G. Рекомендация по отдельному решению об активации

**Статус: `READY FOR OWNER ACTIVATION APPROVAL`.**

1. Код в состоянии HEAD `b871238` (runtime-файлы = `ffdc082`) полностью готов к активации G-1: контракт стартапа цел (`§C`), реализация G-1 не тронута с `6c6640c` (`§B.4`), тестовые entry points структурно не пропускают live-разрешение, TDD-доказательства RED→GREEN зафиксированы артефактами (`§E.1`).
2. Активация требует **одного штатного рестарта backend через `bootstrap.sh`** — только живой процесс (PID 1224, PRE-G1) продолжает исполнять код без защиты. Рестарт по-прежнему **не входит** в мандат настоящего аудита и должен быть выполнен отдельным явным решением владельца (рекомендуется в согласованное технологическое окно; технически совместим с отложенным SIH-2 G.2).
3. После рестарта рекомендуется контрольная проверка признаков активации (из PRE-ACTIVATION REVIEW §D): наличие `MODULCONTROL_LIVE_MODE` в env нового процесса, строка `live storage permission: MODULCONTROL_LIVE_MODE='1'` в логе bootstrap, отсутствие отказов `StorageIsolationViolation` на штатных ночных операциях.
4. Настоящий отчёт **не является** разрешением на эксплуатационное действие: активация не выполнена, рестарт не производился, recovery-архив не обновлялся.

---

*Аудит выполнен исключительно read-only методами (git read-only, чтение файлов, `sqlite3 mode=ro`, `ps`/`/proc` без значений секретов, `stat`/`sha256` живых файлов). Тесты, maintenance-функции, backup/restore/retention/cleanup/reload/restart не запускались. После публикации отчёта — стоп, ожидание решения владельца.*
