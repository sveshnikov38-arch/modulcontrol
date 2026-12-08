# MODULCONTROL — BACKUP RECOVERY AND SAFE AUTOMATION (отчёт F2b)

**Дата:** 2026-10-28 (UTC) · **Исполнитель:** владелец → AI · **Статус: ВЫПОЛНЕНО, цель достигнута**

Устранена конкретная эксплуатационная проблема `BACKUP: DEGRADED` восстановлением
надёжного автоматического резервного копирования. Работающая система не отключалась;
права фоновых операций расширены **только** на предусмотренную процедуру резервного
копирования.

---

## 1. Причина первоначального `BACKUP: DEGRADED`

Живой backend (PID 2742 на момент диагностики) работал с env
`MODULCONTROL_LIVE_MODE=0` — наследие фазы write-lockdown (при открытии штатной
записи в rollout менялся только `MODULCONTROL_WRITE_LOCKDOWN`, остальные
safety-флагы оставались неизменными по плану переключения).

Механика отказа (подтверждено фактами, не реконструкцией):

- `storage_guard.assert_write_path` (G-1, `app/services/storage_guard.py`) без
  `MODULCONTROL_LIVE_MODE=1` отказывает ЛЮБУЮ файловую запись/удаление в
  live-хранилище (sentinels: `<backend>/data`, `/home/sync`, offsite, log-archive,
  dev.log) — в том числе в немаркированном живом процессе;
- ежедневная задача воркера `daily_maintenance` (`app/workers/scheduler.py`)
  начинается с `create_full_backup` → гард поднимает `StorageIsolationViolation`;
- планировщик честно фиксирует persistent-статус
  `system_status['maintenance'] = REFUSED_NO_LIVE_PERMISSION` (наблюдаемо в БД и
  в логе: отказы на каждом тике до исправления; последний — 2026-10-28T10:34);
- `data/backups/` и `data/backups/full/` пусты → `/health` считает свежесть по
  файлам и отдаёт `BACKUP: DEGRADED` (`reason: "no backups yet"`). Offsite-копии
  в `/home/sync/modulcontrol-offsite` существовали, но были собраны 23–25.10
  (до перевода контура в `LIVE_MODE=0`) и старше порога деградации.

## 2. Фактическое поведение `LIVE_MODE` (определено по коду)

`MODULCONTROL_LIVE_MODE` — это G-1-разрешение (решение владельца 15.10.2026,
вариант C) **только на maintenance-файлоперации** в live-хранилище в
немаркированном (живом) процессе: backup, retention, offsite, log rotation,
restore-руки runbook'ов. Оно:

- **НЕ** влияет на бизнес-API (записи HTTP — отдельный `MODULCONTROL_WRITE_LOCKDOWN`);
- **НЕ** включает recovery-kit (отдельный `MC_KIT_AUTO_ENABLED`, оставлен `=0`);
- **НЕ** связано с миграциями и изменениями бизнес-данных;
- выдаётся штатным launcher `bootstrap.sh` до импорта модулей.

Включение `LIVE_MODE=1` было отклонено как расширение прав сверх необходимого
(разрешило бы log rotation, restore в живой контур и legacy root .db-цепочку).
Существующей настройки именно автоматического резервного копирования в коде нет
(`keep_full_backups`/`keep_offsite` — параметры политики хранения;
`MC_KIT_AUTO_ENABLED` — kit-специфичный). Поэтому реализован отдельный
ограниченный флаг (вариант 2 задания).

## 3. Изменения кода и конфигурации (commit `4832af1`)

1. **`app/services/storage_guard.py`** — новый флаг
   `MC_AUTOMATIC_BACKUP_ENABLED` (значение строго `"1"` после strip — fail-closed
   по образцу `LIVE_MODE`; `true/yes/0/пустое/мусор` разрешением НЕ являются).
   Флаг разрешает live-sentinel пути ТОЛЬКО для операций штатной цепочки
   резервного копирования `AUTOMATIC_BACKUP_OPERATIONS = {create_backup,
   create_full_backup, full_retention, apply_retention, copy_offsite}` (строки
   совпадают с `what=` в call-sites). **Не разрешает:** rotate_logs,
   restore_full_backup, kit, очистки storage, изменения бизнес-данных.
   Приоритет маркера теста (`MODULCONTROL_TEST_STORAGE_ROOT`) сохранён: в
   тестовом процессе флаг инертен.
2. **`app/services/maintenance_service.py`**:
   - `run_daily_maintenance`: отказ `rotate_logs` (вне объёма флага) изолирован —
     фиксируется честно как `logs.rotated=false, status=REFUSED_NO_LIVE_PERMISSION`
     и не переводит всё обслуживание в FAILED (бэкап к этому моменту создан и
     проверен); kit остаётся изолирован (без изменения);
   - `create_full_backup`: manifest.json обогащён `schema_revision` (revизия
     alembic ИЗ КОПИИ БД) и `financial_snapshot` (counts+sums ключевых финансовых
     таблиц из копии; read-only raw SQL; дрейф схемы фиксируется как
     `missing`, не срывая бэкап) — выполнение требований к backup (§3 задания).
3. **`restart-backend.sh`** (новый, корень репо) — штатный перезапуск backend:
   flock без наследования fd потомком, отказ убивать чужой процесс на порту,
   SIGTERM-окно 25с > `--timeout-graceful-shutdown 15`, health-контроль 90с,
   источник env — один файл (`/home/sync/modulcontrol-live-runtime.env`,
   chmod 600).
4. **Конфигурация runtime**: env живого процесса = снапшот прежнего env
   (`/home/sync/modulcontrol-backup-fix-20261028T103000Z/runtime-env-snapshot.env`,
   8 переменных) + **единственное добавление** `MC_AUTOMATIC_BACKUP_ENABLED=1`
   (`/home/sync/modulcontrol-live-runtime.env`). Без изменений остались:
   `MODULCONTROL_WRITE_LOCKDOWN=0` (штатная запись), `MODULCONTROL_LIVE_MODE=0`,
   `MC_KIT_AUTO_ENABLED=0` (kit выключен), `MC_BACKEND_AUTOSTART=0`,
   `MC_TRUSTED_PROXY_HOPS=1`, `DATABASE_URL` (canonical).

Ретенция использует существующую проверенную verified-slot политику
(`f2_safe_maintenance_test`, hardening 11.10.2026): keep_full_backups=2,
keep_offsite=2; удаляются только ПРОВЕРЕННЫЕ копии вне keep-set; при отсутствии
проверенных ничего не удаляется; новый бэкап создаётся и проверяется ДО ретенции.

## 4. Изолированная проверка

- **Новый тест `tests/f2b_automatic_backup_flag_test.py` — 41/41 PASS**
  (через `tests/run_isolated.py`, изолированный корень, артефакт
  `tests/artifacts/20261028-102630Z-isolated`): parse-семантика (10), guard-семантика
  subprocess-пробами без файловых операций (8: флаг разрешает только цепочку
  backup; rotate_logs/restore — отказ даже с флагом; мусор — отказ; нейтральные
  пути не изменились; маркер приоритетен), функциональная цепочка
  backup→verify→retention→offsite с manifest-проверками (13), изоляция отказа
  rotate_logs в `run_daily_maintenance` (6), restore_full_backup (4).
- **Регрессия maintenance-поверхности PASS**: `f2_safe_maintenance_test` (1/1),
  `e2e_p1_10_backup_restore` (1/1) — изолированные контуры. Полная регрессия 85
  не перезапускалась (по условию задания).
- **Сквозная репетиция на изолированном стенде :3110** (копия production-БД,
  полностью перенаправленные storage/offside/durable-пути, живой контур не
  тронут — проверено): воркер первым тиком собрал полный backup + offsite-копию,
  manifest показал ревизию `d1e2f3a4b5c6` и финансовый канон, совпадающий с
  pre-change checkpoint; `/health` стенда → `HEALTHY / BACKUP: OK`.
  Там же отрепетирован полный цикл restart-backend.sh (start / stop running /
  stop) — найден и исправлен дефект наследования flock-дескриптора потомком.

## 5. Созданный backup (live, реальный запуск задачи)

После контролируемого перезапуска воркер собрал полный бэкап **на живом контуре**
(первый тик после старта, 2026-10-28T10:35:07Z):

- `data/backups/full/modulcontrol-full-20261028-103507/`
  (database.db 404 213 760 байт + storage.tar.gz 15 633 байта / 232 файла + manifest.json);
  **database.db SHA-256** `91bf2557efec83e2e0c8a429e32ebf526ee91f77ad9209ffe781b0009e5b49cd`;
- offsite-копия `/home/sync/modulcontrol-offsite/modulcontrol-20261028-103507.db`
  (durable-носитель DURABLE_OK) + манифест; **SHA-256 копии совпадает с источником**;
  прежняя исправная копия от 25.10 сохранена (retention keep=2, ничего не удалено);
- manifest: `schema_revision=["d1e2f3a4b5c6"]`, `integrity=ok`,
  `document_versions_count=227`, финансовый снимок **побайтово совпадает** с
  pre-restart checkpoint: quotes 658/23 029 520₽; PO 1105/19 081 340₽; costs
  450/4 253 640₽; revenues 6/1 202 500₽; acts 1/502 250₽ (ACT-2025-0044).

## 6. Проверка восстановления

`restore_full_backup` проверен в изолированной среде (тест T5): восстановленная
копия — `integrity_check=ok`, SHA БД совпадает с манифестом источника, файлы
хранилища восстановлены, БД читаема (суммы/ревизия читаются из восстановленной
копии), живые пути не затрагиваются (гард). Штатные runbook-скрипты восстановления
(`scripts/restore_db.sh`, `scripts/restore_full.sh`) не менялись; восстановление
на живой контур не выполнялось (задание ограничило проверку тестовым контуром).

## 7. Состояние планировщика

- Воркер/планировщик: OK; задача выполняется раз в сутки
  (`DAILY_MAINTENANCE_INTERVAL_SECONDS = 24*3600`), первый тик после старта
  гарантирует свежий бэкап сразу после развёртывания; повторных запусков нет
  (в логе ровно один `daily_maintenance_done`).
- `system_status['maintenance'] = {"status": "OK", "backup_integrity": "ok",
  "offsite_status": "BACKUP_OK", "auto_kit_status": "KIT_DISABLED",
  "logs_rotated": false}` — kit остаётся выключенным отдельным флагом,
  отказ log rotation зафиксирован честно (вне объёма нового флага).
- Ошибок в логе backend после перезапуска нет (исторические ERROR 10:30–10:34 —
  отказы старого процесса до исправления).

## 8. Конечный статус

- **`/health`: status=HEALTHY, BACKUP=OK** (latest_age_h 0.0, durable
  `/home/sync/modulcontrol-offsite`, DURABLE_OK), RECOVERY_KIT=OK (KIT_DISABLED —
  управляемо выключен), DATABASE/WORKER/SCHEDULER/OUTBOX/STORAGE — OK.
- `/ready` = OK, `/live` = OK; frontend `:3000` = 200, прокси `/api/mc/**` →
  backend подтверждён (401 на защищённом маршруте — ответ живого backend).
- Финансовый канон живой БД после перезапуска не изменился (совпадает с
  pre-restart checkpoint); 227 документ-ссылок целы (0 отсутствующих файлов);
  5 orphan-файлов хранилища — ранее существовавшие артефакты smoke-тестов 09.10,
  информационно, не являются проблемой целостности.

## 9. Перезапуск runtime: необходимость и последствия

Перезапуск был необходим: env процесса читается при старте, изменить окружение
живого процесса на лету запрещено заданием. Процедура подготовлена и отрепетирована
на изолированном стенде, pre-change checkpoint создан (`/home/sync/
modulcontrol-backup-fix-20261028T103000Z/`: согласованный снапшот БД SQLite
Backup API, SHA-256 `efcba0907e28155dcdc033517d9b6f679e96f05e819dcaab50c44eab96539d6e`,
138 таблиц, integrity ok, storage.tar.gz, runtime-env снапшот для отката,
RECOVERY.md, SHA256SUMS). Затем выполнен ОДИН контролируемый перезапуск
(PID 2742 → 5256, изящный SIGTERM, тот же код-каталог, HEAD `4832af1`).
Последствия: простой backend <10с; frontend не перезапускался; записи не
отключались; откат — `RECOVERY.md` (env-снапшот без нового флага + снапшот БД +
`git checkout e1133f6 -- app`), потребность в откате отсутствует.

## 10. Ограничения (честно)

- Log rotation (`dev.log`) остаётся заблокированным при `LIVE_MODE=0` — сознательное
  решение (вне минимально необходимого объёма прав); `dev.log` = 8КБ, риска нет.
  При необходимости — отдельное решение владельца (например `LIVE_MODE=1` или
  расширение allowlist).
- Recovery-kit остаётся выключен (`MC_KIT_AUTO_ENABLED=0`) — не менялось.
- Восстановление на живой контур не выполнялось (только изолированная проверка
  функции restore) — на живом контуре restore остаётся runbook-операцией.
- Автоматический backup для нового контура подтверждён одним реальным запуском
  (первый тик). Следующий плановый — через 24ч; мониторинг — `/health` (BACKUP
  становится DEGRADED при возрасте >36ч) и `system_status['maintenance']`.
