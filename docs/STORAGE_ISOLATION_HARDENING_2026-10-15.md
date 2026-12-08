# STORAGE ISOLATION HARDENING & BACKUP SAFETY P0 — 2026-10-15

**Trace:** `1a13ee22b2e4f7e1`. **База цикла:** git HEAD `5f9e7fd` (пост-P0 reconciliation), живой backend :3010 HEALTHY 7/7 в начале и в конце цикла.
**Режим:** аудит → TDD → адресные исправления → тесты только во временных изолированных хранилищах → отчёт.
**Live activation / restart / recovery / retention в живом контуре / пересчёт финансов / изменения PO-2025-0192 / обновление `/home/sync/repo.tar` — НЕ выполнялись.** Секреты не читались и не выводились.

---

## A. Полный перечень поверхностей, способных изменять backup-файлы (PHASE 0 + PHASE 3)

Каноническая механика: `app/core/config.py:60` (`storage_dir` = `<backend>/data/storage`, env `MC_STORAGE_DIR` читается при импорте), `:80` (`backup_offsite_dir`, дефолт `/home/z/my-project/offsite-backups`); `app/services/maintenance_service.py:48,58,63` — `BACKUP_DIR`/`FULL_BACKUP_DIR`/`OFFSITE_DIR` вычисляются на уровне модуля из `settings` в момент импорта. Побочный эффект импорта `config.py`: `DATA_DIR.mkdir`/`STORAGE_DIR.mkdir` (идемпотентное создание каталогов).

| # | Поверхность | Операции | Доступ из тестов | Изоляция до цикла | Изоляция после цикла |
|---|---|---|---|---|---|
| 1 | `maintenance_service.create_backup` | запись в `BACKUP_DIR` | `e2e_p1_10:85` | env-дисциплина одного теста | гард импорта + call-time (`:86`) |
| 2 | `maintenance_service.create_full_backup` (+`rmtree` при fail) | запись/удаление в `FULL_BACKUP_DIR` | `e2e_p1_10` schedule-probe; `p1_6:433,489,497` (subprocess) | частичная (только e2e_p1_10) | гард импорта + call-time (`:126`) |
| 3 | `maintenance_service.full_retention` | `rmtree` каталогов full-бэкапов | e2e_p1_10 schedule-probe | частичная | call-time (`:181-182`) |
| 4 | `maintenance_service.apply_retention` | `unlink` root `.db` вне keep-set | `e2e_p1_10:112`; `backup_selftest:248,263,271` | параметр `backup_dir` — только дисциплина | call-time (`:315-316`) |
| 5 | `maintenance_service.copy_offsite` | запись+`unlink` в offsite | `e2e_p1_10:117`; `backup_selftest` (×5) | параметр `dest_dir` — только дисциплина | call-time (`:376`) |
| 6 | `maintenance_service.restore_full_backup` | запись+`rmtree` target | `scripts/restore_full.sh:23` (runbook) | явные аргументы | call-time (`:283`); runbook без маркера — поведение не менялось |
| 7 | `maintenance_service.rotate_logs` | gzip+`truncate` лога; дефолт — **живой** `/home/z/my-project/dev.log` | e2e_p1_10 (schedule-probe через `run_daily_maintenance`) | отсутствовала — живой дефолт | call-time (`:543`); параметр `log_path` + env `MC_MAINTENANCE_LOG_PATH` |
| 8 | `maintenance_service.run_daily_maintenance` | оркестрация пп.2-7 | `scheduler.py:300` (живой worker); e2e_p1_10 probe | — | `log_path` passthrough (`:565-580`) |
| 9 | `storage_monitor.emergency_cleanup` | `unlink` в `data/tmp`, **зашитом живом** `/home/z/my-project/log-archive`, `BACKUP_DIR`, `OFFSITE_DIR` | `p1_6:465` (subprocess) | отсутствовала (безмаркерные live-дефолты) | call-time гарды; параметры `temp_dir`/`log_archive_dir` (`storage_monitor.py:87-126`) |
| 10 | `tests/e2e_p1_10_backup_restore.py` | сценарии пп.1-8 в своём процессе | сам тест | индивидуальный гард одного файла (только BACKUP_DIR, импорт-тайм) | единый контракт `require_isolated_storage` (`:43-73`) + post-import проверка |
| 11 | `tests/backup_selftest.py` | импорт `maintenance_service` без перенаправления env | сам тест | **только дисциплина** явных аргументов (докстринг), структурного гарда не было | обязательный гард (`:32-43`), корень = каталог сценариев |
| 12 | `tests/p1_6_pilot_readiness.py` | subprocess `python3 -c` с импортом maintenance/storage_monitor | сам тест | env-дисциплина `PILOT_ENV` (фиксированный `/tmp/p16_pilot`) | маркер корня в `PILOT_ENV` (`:81`) + явные safe-list-каталоги cleanup (`:460-464`) |
| 13 | `tests/run_isolated.py` → дочерние тесты | наследование env | вся зачётная батарея | ** дыра инцидента: дочернему тесту `MC_STORAGE_DIR` не передавался** | инъекция маркера + дефолтных изолированных путей каждому ребёнку (`:66-74`) |
| 14 | `tests/isolated_backend.py` → uvicorn | бэкапы изолированного инстанса | батарея | storage env изолированы | + маркер корня (`:111-115`) |
| 15 | вложенные спавны (`regression_rfq_traceability:626`, `regression_rfq_hardening2:655`, `attention_center:476`, `truth_persistence:420`, race-worker) | наследуют env родителя | батарея | случайные | наследуют маркер+изоляцию харнесса; maintenance не импортируют |
| 16 | runbook-скрипты (`backup_db.sh`, `restore_db.sh`, `restore_full.sh`, `sanitize_orphans.py`) | запись/удаление по явным путям/env | вне тестовой батареи | by design | без изменений; `restore_full.sh` под маркером p1_6 гардируется |
| 17 | `app/core/config.py` import side-effect | `mkdir` каталогов | любой импорт app | существовала | без изменений (не разрушительная операция; гард не требуется) |

## B. Причина исходного инцидента и исправления

**Причина (`e2e_p1_10`, 15.10 ~08:00 UTC):** `run_isolated.py` задавал `MC_STORAGE_DIR`/`MC_BACKUP_OFFSITE_DIR` только uvicorn-подпроцессу. Процесс самого теста импортировал `maintenance_service` без них → модульные константы вычислились из дефолтов → `apply_retention()`/`copy_offsite()` выполнились над живым `data/backups` (удалён `modulcontrol-20261011-075649.db`, созданы `fake-0..7`; восстановлено байт-в-байт из repo.tar — см. POST_P0_INCIDENT_RECONCILIATION_2026-10-15.md).

**Исправления (минимальные, адресные):**

1. **`app/services/storage_guard.py` (новый, stdlib-only, без side-effect'ов):** единый fail-closed механизм. Маркер тестового процесса — env `MODULCONTROL_TEST_STORAGE_ROOT` (`:30`). `enforce_module_paths` (`:91`) — импорт-тайм проверка канонических resolved-путей всех производных каталогов (storage/backups/full/offsite): строго внутри корня, вне live-sentinel'ов (`<backend>/data`, `/home/z/my-project/offsite-backups`, `/home/z/my-project/db`, `/home/z/my-project/log-archive`, `/home/z/my-project/dev.log`, `/home/sync`) — иначе `StorageIsolationViolation` ДО любых файловых операций. `assert_write_path` (`:73`) — call-time перепроверка каждой разрушительной операции (закрывает TOCTOU-окно импорт-тайм гарда и symlink/относительные пути). **Без маркера оба механизма инертны — поведение живого контура не меняется ни на одну операцию.**
2. **`maintenance_service.py`:** import-тайм enforcement (`:58-64`); call-time гарды во всех 7 разрушительных функциях; `rotate_logs(log_path=None)` и `run_daily_maintenance(log_path=None)` — параметризация с неизменными live-дефолтами (+env-кнопка `MC_MAINTENANCE_LOG_PATH` для subprocess-контуров).
3. **`storage_monitor.py`:** `emergency_cleanup(temp_dir=None, log_archive_dir=None)` — явные safe-list-пути для тестов, live-дефолты сохранены; call-time гарды на все корни удаления.
4. **`scheduler.py`:** passthrough `log_path` в `daily_maintenance`/`daily_maintenance_scheduled` (registry живого воркера вызывает без аргументов — поведение идентично).
5. **`tests/storage_isolation.py` (новый):** `require_isolated_storage()` — обязательный первый вызов файлово-опасного теста ДО импорта app-модулей (создаёт/валидирует корень, дополняет env, отказ SystemExit при нарушении); `assert_module_paths_isolated()` — post-import перепроверка.
6. **`run_isolated.py:66-74`:** инъекция маркера и дефолтных изолированных `MC_STORAGE_DIR`/`MC_BACKUP_OFFSITE_DIR` каждому дочернему тесту — инцидентный вектор (наследование живых дефолтов) структурно закрыт для всей батареи.
7. **`isolated_backend.py:111-115`:** uvicorn-подпроцесс помечается корнем изоляции.
8. **`e2e_p1_10`:** индивидуальный гард заменён каноническим контрактом; `TemporaryDirectory` сценариев перенесён внутрь корня (`:190-194`) — гард при первом прогоне отказал прежнему `dest_dir` вне корня (правильное срабатывание, см. D); schedule-probe передаёт изолированный `log_path` (`:175-184`).
9. **`backup_selftest.py`:** обязательный гард до импортов, корень = каталог сценариев.
10. **`p1_6_pilot_readiness.py`:** маркер в `PILOT_ENV` (+`MC_CLEANUP_TMP_DIR`/`MC_CLEANUP_LOG_DIR`/`MC_MAINTENANCE_LOG_PATH` внутри пилотной зоны); cleanup-subprocess передаёт явные каталоги.

Архитектурные альтернативы (например, безмаркерный жёсткий гард в живых функциях) не внедрялись — вынесены в G как решение владельца.

## C. Тесты, которые теперь fail-closed при отсутствии/нарушении изоляции

| Тест/контур | Механизм отказа |
|---|---|
| Любой дочерний тест `run_isolated.py` (вся батарея) | маркер + изолированные пути от харнесса; импорт maintenance без них → `StorageIsolationViolation` на импорте |
| `tests/regression_storage_isolation.py` (новый, 35 проверок) | S1-S4, S6a, S8: отказ импорта (нет пути / живой путь / symlink / относительный); S7c: мутант backup_selftest без гарда отказывает; S10: call-time отказ на каталог вне корня без изменения файлов |
| `tests/backup_selftest.py` | `require_isolated_storage` до импортов; удаление `require_isolated_storage(` из исходника → отказ импорта в помеченном контуре (доказано мутант-тестом S7c) |
| `tests/e2e_p1_10_backup_restore.py` | канонический гард + post-import проверка; все операции в корне |
| `tests/p1_6_pilot_readiness.py` (все subprocess) | маркер в `PILOT_ENV`; забытая переменная в новом subprocess → fail-fast вместо молчаливого live-доступа |
| Конформность батареи (S12a-h) | харнесс обязан инъектировать изоляцию; каждый тест с доступом к backup-поверхностям обязан быть под гардом или в реестре — проверяется регрессией S12 |

## D. Прогоны (команды без секретов, каталоги, exit codes)

| # | Команда | Временный каталог | Exit | Результат |
|---|---|---|---|---|
| 1 | `python3 tests/regression_storage_isolation.py` (на неисправленном коде, TDD-репродукция) | suite-root `/tmp/mc-iso-suite-*`; пробы в `/tmp/mc-iso-*` | 1 | **19/35, 16 ожидаемых FAIL = воспроизведение дыр** (импорт с живыми путями при маркере: S1/S2/S3/S4/S6a/S8; обход backup_selftest: S7a/S7c; отсутствие инъекции харнесса: S12a-g; call-time отказ: S10). Артефакт: `tests/artifacts/20261015-095139Z-storage-isolation/01_…_PREFIX.out` |
| 2 | `python3 tests/run_isolated.py tests/e2e_p1_10_backup_restore.py` (первый прогон после фикса гарда) | uvicorn `/tmp/mc-isolated-ka7d8nmg`; тест-корень `/tmp/mc-p110-iso-*` | 1 | Крэш: `StorageIsolationViolation: copy_offsite — /tmp/p1-10-*/offsite вне корня` — **гард поймал реальную дыру самого теста** (offsite-dest вне объявленного корня). Артефакт: `…100033Z-isolated/` |
| 3 | `python3 tests/run_isolated.py tests/e2e_p1_10_backup_restore.py` (после переноса tmp в корень) | `/tmp/mc-isolated-2t8i_dnn`; `/tmp/mc-p110-iso-*` | 1 | **10/12 = точный pre-cycle базлайн** (те же 2 pre-existing FAIL F.8: retention/offsite против schema-only изолированной БД — вопрос владельца, не регрессия). Все изоляционно-значимые проверки PASS; пути всех кандидатов `/tmp/mc-p110-iso-*`. Артефакт: `…100336Z-isolated/01_….out` |
| 4 | `python3 tests/run_isolated.py tests/regression_p0_integrity.py` | `/tmp/mc-isolated-4qgrgoi_` | 0 | PASSED, 227 PASS-строк (`…100352Z-isolated/`) |
| 5 | `python3 tests/run_isolated.py tests/regression_po_transitions.py` | `/tmp/mc-isolated-*` | 0 | PASSED (`…100403Z-isolated/`) |
| 6 | `python3 tests/run_isolated.py tests/regression_financial_canon.py` | `/tmp/mc-isolated-n5w17wkm` | 0 | PASSED, 83 PASS-строки (`…100417Z-isolated/`) |
| 7 | `python3 tests/backup_selftest.py` | `/tmp/mc-backup-tests-*` (гард-корень = каталог сценариев) | 0 | PASS=25 FAIL=0 (`…100429Z-storage-isolation/03_backup_selftest.out`) |
| 8 | `python3 tests/regression_storage_isolation.py` (финал) | `/tmp/mc-iso-suite-*` | 0 | **35/35 PASSED** (`…100429Z-storage-isolation/02_…_POSTFIX.out`) |

Перед каждым файловым прогоном набор выводит диагностическую сводку корней (имена путей без секретов и содержимого); после — сверка списков+SHA-256. Диагностическая сводка живых каталогов (без секретов) снималась до/после всей батареи (см. F).

## E. Оставшиеся незащищённые (статически) файловые операции

| Операция | Статус | Комментарий |
|---|---|---|
| Тестовый процесс, запущенный ВНЕ харнесса и ВНЕ контракта (без маркера, без `require_isolated_storage`) | **MISSING (осознанный остаток)** | безмаркерная классификация «тест vs live» невозможна без изменения живого поведения (вариант — G-1). Компенсирующие контроли: S12-конформность в батарее + гард импорта при любом маркере |
| `scripts/backup_db.sh`, `restore_db.sh` (cron/runbook) | VERIFIED (by design) | пишут в живой контур по явным путям; тестами не вызываются (проверено статически) |
| `scripts/sanitize_orphans.py` дефолты = живая БД+backups | VERIFIED (by design) | runbook с env-оверрайдами (`MC_SANITIZE_*`); из тестов вызывается только с изолированными значениями (`e2e_p1_8:83-92`) |
| `run_daily_maintenance` в непомеченном процессе ротирует живой dev.log | VERIFIED (by design) | живое поведение сохранено (ограничение 100 МБ); в помеченных контурах — отказ/явный путь |
| `config.py` import: `mkdir` storage/data каталогов | VERIFIED (by design) | идемпотентное создание, не удаление; при соблюдении контракта mkdir уходит в тестовый корень |
| /tmp-остатки прогонов (`mc-p110-iso-*`, `mc-isolated-*`, пустые `mc-backup-tests-*`) | PARTIAL | вне живого контура и репозитория; `e2e_p1_10` исторически не чистит свой `_TEST_ROOT` (pre-existing), `isolated_backend` при падении uvicorn сохраняет root только при `MC_KEEP_ISOLATED=1`/фатальном старте — косметика, решение G-6 |

## F. Подтверждение отсутствия изменений в живых данных

Метод: read-only снимки (stat+SHA-256) живых каталогов и SQLite Backup API-копия живой БД (источник `mode=ro`) до и после всей тестовой активности.

| Объект | До цикла | После цикла | Вердикт |
|---|---|---|---|
| `data/backups/*` (6 позиций: `20261007`, `20261014`, `075649`, `fake-8/9`, `business-baseline.json`) | sha зафиксированы | **все sha/size/mtime идентичны** | VERIFIED — не изменены |
| `data/backups/full/*` (`full-20261015-044747`: database.db, storage.tar.gz, manifest.json) | sha зафиксированы | идентичны | VERIFIED |
| `/home/z/my-project/offsite-backups/*` (`20261015-044747.db` + manifest) | sha зафиксированы | идентичны | VERIFIED |
| `/home/z/my-project/log-archive/*` (`dev.log.20261007-163314.gz`) | sha зафиксированы | идентичен | VERIFIED (ротации не было) |
| `/home/z/my-project/dev.log` | 1810 B | 1906 B (+96 B) | живое штатное логирование (рост, не ротация/не truncate); архив не создавался |
| `data/tmp` | отсутствует | отсутствует | VERIFIED |
| Живая БД: счётчики (orgs 8 / projects 1397 / PO 1105 / PO-items 1109 / costs 450 / revenues 6 / acts 1 / documents 227) | базлайн | идентичны | VERIFIED |
| `PO-2025-0192` | header 753 340 / PARTIALLY_RECEIVED / Σ позиций 763 340 / costs 4 253 640 | идентичны | VERIFIED — финансовый канон и D-10 предупреждение не затронуты, пересчёт не выполнялся |
| `data/modulcontrol.db` в `git status` | modified (heartbeat-писатель, состояние с начала цикла) | modified (только runtime-шум) | ожидаемо; тесты БД не открывали (все прогоны на изолированных БД) |
| `/home/sync/repo.tar` + манифест | — | не читались на запись, не обновлялись | VERIFIED (по ТЗ) |
| Живой backend :3010 | HEALTHY 7/7 | HEALTHY 7/7 (после штатного авто-reload при правке `app/` — гард в непомеченном процессе инертен) | VERIFIED |

**Git-состав цикла (точный diff):** изменены `app/services/maintenance_service.py`, `app/services/storage_monitor.py`, `app/workers/scheduler.py`, `tests/{backup_selftest,e2e_p1_10_backup_restore,isolated_backend,p1_6_pilot_readiness,run_isolated}.py`; новые `app/services/storage_guard.py`, `tests/storage_isolation.py`, `tests/regression_storage_isolation.py`, артефакты прогонов, отчёт, worklog. `__pycache__`-бинарники — компиляционные следы изменённых исходников (репозиторий исторически их трекает). Случайных артефактов тестов и секретов в diff нет (скан: только pre-existing dummy-секреты pilot-теста `p1_6`, не менялись). Исторические файлы не удалялись, предыдущие отчёты не переписывались.

## G. Открытые вопросы владельца

1. **Безмаркерная защита (архитектурное решение):** сделать ли гард `storage_guard` обязательным для ВСЕХ процессов (например, отклонять destructive-вызовы в процессах без явного `MODULCONTROL_LIVE_MODE=1`)? Это меняет живое поведение/эксплуатацию (нужен маркер в start.sh/bootstrap/worker) — текущий цикл ограничился отдельным проверяемым контрактом тестов (ограничение 8 ТЗ соблюдено).
2. **F.8 (наследовано из P0-отчёта, без изменений):** 2 pre-existing FAIL `e2e_p1_10` (retention/offsite против schema-only изолированной БД, порог 10 МБ) — адаптация фикстур (`min_size=0` + счётчик только стандартных имён) или сохранение как есть. Базлайн профиля 10/12 воспроизведён точно.
3. **Глоссарий env-кнопок:** `MC_MAINTENANCE_LOG_PATH` (новое) и `MODULCONTROL_TEST_STORAGE_ROOT` (новое) — задокументировать в PLATFORM_STARTUP_AND_BACKUP_RECOVERY.md / runbook (документация вне рамок цикла).
4. **`MC_STORAGE_DIR` не охватывает БД:** гард изоляции проверяет storage/backup/offsite-пути; путь БД в помеченном процессе не проверяется (сознательно: DB-изоляция — отдельный контракт FINAL HARDENING §5; проверка сломала бы легитимные цепочки с `DATABASE_URL`-оверрайдом). Оставить как есть или расширить — решение владельца.
5. **e2e_p1_7 (смежное наблюдение, вне рамок):** тест выставляет `MC_DATABASE_URL` на живую `data/modulcontrol.db` в собственном процессе (только инстанциирование Settings; записи идут по HTTP в изолированный backend). Файловых операций с бэкапами не выполняет — в контракт не включён; рекомендуется отдельная DB-изоляционная ревизия.
6. **Косметика /tmp:** накопление `mc-p110-iso-*` (тест исторически не чистит `_TEST_ROOT`) и оболочек `mc-backup-tests-*` — добавить finally-очистку или platform-cleanup; вне живого контура.
7. **`emergency_cleanup` при EMERGENCY в помеченном pilot-контуре:** с live-дефолтами будет отказ гарда (p1_6 до EMERGENCY не доходит; в реальном pilot-развёртывании маркер не ставится — поведение прежнее). Принято как следствие контракта.

---

## Статусы по ТЗ

- **A (поверхности):** VERIFIED — 17 позиций, все идентифицированы и закрыты либо документированы by design.
- **B (причина/фиксы):** VERIFIED — механика инцидента воспроизведена TDD-репродукцией (16 FAIL), устранена единым контрактом.
- **C (fail-closed перечень):** VERIFIED — доказано негативными тестами (мутант, отсутствие env, symlink, относительный путь) на исправленном коде.
- **D (прогоны):** VERIFIED — 8 прогонов зафиксированы с артефактами; зачётная батарея зелёная; e2e_p1_10 = точный pre-cycle базлайн.
- **E (остатки):** один осознанный MISSING (безмаркерная классификация — вынесен владельцу G-1), остальное by design.
- **F (живые данные):** VERIFIED — бэкапы/offsite/лог-архив/канон PO-2025-0192 байт- и счётчик-идентичны; repo.tar не обновлялся.
- **Целевое утверждение цикла:** каждый обнаруженный тестовый путь разрушительных файловых операций закрыт обязательной изоляцией (гард импорта + call-time гард + инъекция харнесса + конформность S12) — **VERIFIED**; безмаркерная лазейка вне харнесса задокументирована и вынесена владельцу.

**Цикл завершён. Live activation, restart, реальное восстановление и новые продуктовые функции не выполнялись. Ожидание решения владельца.**
