# PILOT RUNBOOK (P1.6-8)

**Операционная книга пилота MODULCONTROL.** Бэкенд: `mini-services/modulcontrol-backend` (FastAPI). Frontend: `/home/z/my-project/src` (Next.js). Документ описывает ЕДИНСТВЕННЫЙ поддерживаемый способ запуска/остановки/диагностики pilot-контура. Источники: `scripts/start_pilot.sh`, `app/workers/runner.py`, `app/workers/scheduler.py`, `app/services/storage_monitor.py`, `app/services/maintenance_service.py`, `app/main.py` (/health, /metrics), `scripts/restore_full.sh`.

---

## Startup

Единая команда запуска (backend + worker + health-gate):

```bash
cd /home/z/my-project/mini-services/modulcontrol-backend && scripts/start_pilot.sh start
```

### Обязательные env (без них запуск REFUSED)

| Переменная | Значение | Назначение |
|---|---|---|
| `MODULCONTROL_ENVIRONMENT` | `production` | production-режим; любое другое значение → REFUSED |
| `MC_JWT_SECRET` | нестандартный секрет | подпись JWT; дефолтное значение → REFUSED |
| `MC_FERNET_KEY` | отдельный секрет | шифрование секретов интеграций; обязателен в production |
| `MODULCONTROL_CORS_ORIGINS` | явный allowlist (через запятую) | `*` и пустое значение → REFUSED |
| `DATABASE_URL` | SQLite URL (по умолчанию `sqlite+aiosqlite://.../data/modulcontrol.db`) | подставляется скриптом, если не задан |
| `MC_STORAGE_DIR` | путь к хранилищу файлов | активные бизнес-документы (входит в full backup) |
| `MODULCONTROL_SEED_DEMO_ON_START` | `false` | `true` → REFUSED (demo-данные в production запрещены) |
| `MC_PILOT_PORT` | порт backend (по умолчанию 3010) | имя PID/лог-файлов привязано к порту |

### FAIL-FAST гейты (скрипт + config, всё REFUSED с кодом 2)

1. `MODULCONTROL_ENVIRONMENT != production` → REFUSED.
2. `MC_JWT_SECRET` не задан или равен дефолту `change-me-in-production-modulcontrol` → REFUSED.
3. `MC_FERNET_KEY` не задан → REFUSED.
4. `MODULCONTROL_CORS_ORIGINS='*'` или не задан → REFUSED.
5. `MODULCONTROL_SEED_DEMO_ON_START=true` → REFUSED.
6. `MC_DEBUG=true` → REFUSED; `MC_ALLOW_RELOAD=true` (uvicorn --reload) → REFUSED.
7. Порт `MC_PILOT_PORT` занят другим процессом → REFUSED (выбрать другой порт).
8. Второй уровень (в `app/main.py` lifespan, `validate_production_security`) дублирует пп. 2–6 — старт приложения невозможен даже в обход скрипта.

### Что делает entrypoint (`start`)

1. FAIL-FAST гейты → проверка занятости порта.
2. **Миграции:** `init_db()` = `create_all` + идемпотентные ALTER (безопасно повторять).
3. **Backend:** `uvicorn app.main:app --host 127.0.0.1 --port $PORT` **БЕЗ `--reload`**, `--timeout-graceful-shutdown 15`; PID → `data/pilot-backend-$PORT.pid`; лог → `data/logs/pilot-backend-$PORT.log`.
4. **Worker:** отдельный процесс `python -m app.workers.runner` (jobs + outbox + scheduler; flock single-instance); PID → `data/pilot-worker-$PORT.pid`; лог → `data/logs/pilot-worker-$PORT.log`.
5. **Health-gate 60 с:** скрипт ждёт `/health` = HEALTHY/DEGRADED. Устойчивый CRITICAL (после ~45 с) или отсутствие ответа = старт провален → авто-`stop`, код 1. Первые секунды CRITICAL из-за «воркер ещё не бился» — штатно.

### Топология пилота — SINGLE-PROCESS

- **1 backend-процесс** (uvicorn, 1 процесс): SSE-уведомления in-memory (tickets/подписки живут в памяти процесса) + **1 отдельный worker-процесс** (`python -m app.workers.runner`).
- **НЕЛЬЗЯ поднимать второй backend или второй воркер.** Worker-гард: `flock` на `<db-dir>/worker.lock` — второй воркер на той же БД падает с `RuntimeError: WORKER_ALREADY_RUNNING` (fail-fast). Второй backend просто не получит порт (или разорвёт SSE-контракт).
- В dev-режиме воркер может жить in-process; в pilot/production — ОБЯЗАТЕЛЬНО отдельный процесс.

### Health-проверка после старта

```bash
scripts/start_pilot.sh status   # состояние процессов + живой /health
```

Компоненты `/health` (`GET http://127.0.0.1:$PORT/health`): **DATABASE, WORKER, SCHEDULER, OUTBOX, STORAGE, BACKUP, AI_PROVIDER**. Семантика общего статуса: **HEALTHY** — всё OK; **DEGRADED** — часть функций недоступна/замедлена (стало: heartbeat воркера 30–90 с, scheduler 120–300 с, бэкап старше 36 ч, outbox pending>100 или есть dead letters, диск ≥ WARNING); **CRITICAL** — критический контур остановлен (воркер мёртв >90 с, outbox-очередь не дренажится >300 с, диск ≥ CRITICAL, БД недоступна).

### Frontend

- Next.js в `/home/z/my-project/src`. Для стенда: `bun run dev`; для production-сборки: `bun run build && bun run start`.
- Ожидает backend на `127.0.0.1:3010` (или порт из `MC_PILOT_PORT`); прокси `/api/mc/** → 127.0.0.1:$PORT/api/v1/**` (`MC_BACKEND_URL` переопределяет). Backend должен быть запущен ДО frontend.

## Shutdown

```bash
scripts/start_pilot.sh stop
```

SIGTERM **обоим** процессам (worker, затем backend). Backend имеет 15 с graceful shutdown (`--timeout-graceful-shutdown 15`) — дренаж SSE-соединений и незавершённых запросов. Скрипт ждёт до 10 с, затем KILL; PID-файлы удаляются. Данные в SQLite и storage не затрагиваются.

## Restart

```bash
scripts/start_pilot.sh restart   # stop + start (гейты проверяются заново)
```

**После сбоя процесса:**
- Данные в SQLite сохранены (транзакционная модель; WAL не требуется — короткие транзакции), outbox-события и jobs персистентны в БД.
- Zombie-jobs: задачи в статусе `RUNNING` дольше **15 минут** (`ZOMBIE_JOB_MINUTES`) планировщик возвращает в очередь `QUEUED` — воркер продолжает обработку после рестарта.
- Stale AI-задачи (`RUNNING` дольше лимита) → FAILED с ошибкой, система не висит.
- После рестарта проверить `status` + `/health` (WORKER должен дать свежий heartbeat ≤10 с).

## Worker failure

**Симптом:** `/health` → `components.WORKER = CRITICAL` (heartbeat в `system_status['worker']` старше **90 с** или `dead: true`) ИЛИ процесс воркера мёртв (`status` показывает STOPPED при живом backend).

**Действия по порядку:**
1. `scripts/start_pilot.sh status` — отличить «мертв процесс» от «мертв heartbeat».
2. Посмотреть `data/logs/pilot-worker-<PORT>.log` (последние строки; `worker_task_died`, `WORKER_ALREADY_RUNNING`, ошибки БД).
3. `scripts/start_pilot.sh restart`.
4. Убедиться, что OUTBOX дренажится: `details.OUTBOX.pending` в `/health` падает до 0; `dead_letters` не растёт.

**Важно:** плохое событие НЕ убивает воркер. Событие outbox после 3 неудачных попыток получает `FAILED` + `last_error` (dead letter), воркер продолжает цикл. Просмотр dead letters: таблица `outbox_events WHERE status='FAILED'` (requeue — вернуть в PENDING). Аналогично jobs: ошибка обработчика → `jobs.fail` (RETRYING с backoff), цикл живёт.

## Disk warning

**Пороги** (env: `MC_DISK_WARNING_PCT` / `MC_DISK_CRITICAL_PCT` / `MC_DISK_EMERGENCY_PCT`, дефолты 80/90/95 %):

| Уровень | /health STORAGE | Действие системы |
|---|---|---|
| WARNING ≥80 % | DEGRADED | лог + уведомление ADMIN (`DISK`, дедуп 6 ч) |
| CRITICAL ≥90 % | CRITICAL | лог + уведомление ADMIN |
| EMERGENCY ≥95 % | CRITICAL | + автоматическая БЕЗОПАСНАЯ очистка (`storage_monitor.emergency_cleanup`) |

**EMERGENCY-очистка затрагивает ТОЛЬКО safe-list:** temp-файлы старше 7 дней (`data/tmp`), лог-архивы сверх ретенции 5, бэкапы сверх ретенции (3 db / 2 full / 2 offsite). **ЗАПРЕЩЕНО удалять вручную что-либо в `data/storage` — это активные бизнес-документы** (orphan-файлы только репортятся, не удаляются).

**Классы хранилищ** (из `app/services/storage_monitor.py`):

| Класс | Location | Retention | Cleanup |
|---|---|---|---|
| database | `data/modulcontrol.db` | live | VACUUM (ручной, см. ниже) |
| uploads | `data/storage/` (org-*/doc-*/vN-*) | активные бизнес-документы | ЗАПРЕЩЕНО удалять автоматически |
| backups | `data/backups/` (db + full/) | db=3 / full=2 | apply_retention / full_retention |
| offsite | `MC_BACKUP_OFFSITE_DIR` | keep=2 | copy_offsite retention |
| logs | `dev.log` + `log-archive/` | 5 архивов × 100 МБ | rotate_logs |
| temporary | `data/tmp/` | 7 дней | emergency_cleanup (safe-list only) |

**Действия при WARNING:**
1. `df -h` — понять, что растёт (бэкапы? логи? tmp?).
2. VACUUM БД: `sqlite3 data/modulcontrol.db 'VACUUM;'` (возвращает freelist; делать при остановленной записи/окне).
3. Уменьшить ретенцию бэкапов (KEEP_BACKUPS / `MC_KEEP_FULL_BACKUPS`).
4. Вынести offsite на внешний носитель (смонтировать bucket в `MC_BACKUP_OFFSITE_DIR`).

## Backup

**Расписание:** ежедневно воркером (первый тик после старта + каждые 24 ч, задача `daily_maintenance` в scheduler). Полный бэкап **DB+FILES**:

```
data/backups/full/modulcontrol-full-<ts>/
├── database.db      # консистентный снапшот SQLite (integrity проверяется)
├── storage.tar.gz   # весь MC_STORAGE_DIR (бизнес-документы)
└── manifest.json    # sha256 обоих артефактов + file_count/bytes
```

**Ретенция:** 3 db-снапшота (`KEEP_BACKUPS`), 2 полных (`MC_KEEP_FULL_BACKUPS`), 2 offsite (`KEEP_OFFSITE`). **Offsite-копия:** `MC_BACKUP_OFFSITE_DIR` (в бою — смонтированный внешний bucket; локально — вторая директория).

**Ручной бэкап** (из директории backend):

```bash
cd /home/z/my-project/mini-services/modulcontrol-backend && python3 -c \
  "from app.services import maintenance_service; print(maintenance_service.create_full_backup('manual'))"
```

Свежесть бэкапа видна в `/health` → `details.BACKUP.latest_age_h` (DEGRADED при >36 ч).

## Restore

**Изолированный restore (НЕ трогает живые пути):**

```bash
scripts/restore_full.sh <full-backup-dir> <target-dir>
```

Восстанавливает `database.db` + `storage/` в `<target-dir>` и печатает отчёт верификации: sha256 обоих артефактов против `manifest.json`, `integrity_check` БД, orphan-записи/orphan-файлы. Любая проблема → код 1 (`RESTORE VERIFY: PROBLEMS FOUND`).

**Откат живого инстанса:** остановить (`stop`) → заменить `DATABASE_URL` / `MC_STORAGE_DIR` на восстановленные пути → `start`.

**Проверки после restore:** `/health` = HEALTHY; логин пользователя работает; документы/проекты открываются; файлы скачиваются из storage.

## Secret rotation

1. Сгенерировать новый `MC_JWT_SECRET` и/или `MC_FERNET_KEY`.
2. `scripts/start_pilot.sh stop`.
3. Обновить env (файл окружения/секретохранилище).
4. `scripts/start_pilot.sh start` (гейты проверят непустоту и не-дефолтность).

**ВАЖНО:**
- Смена **`MC_FERNET_KEY`** делает нечитаемыми зашифрованные секреты интеграций (webhook-подписи, ключи коннекторов) — их нужно ПЕРЕВВОДИТЬ в настройках интеграций.
- Смена **`MC_JWT_SECRET`** инвалидирует все выданные токены — пользователи перелогинятся (refresh-токены отклоняются).
- Ротация делается в окно обслуживания; перед ротацией — ручной полный бэкап.

## Incident

Куда смотреть по порядку:

1. **`scripts/start_pilot.sh status`** — живы ли оба процесса + полный `/health` (компоненты + details).
2. **Логи:** `data/logs/pilot-backend-<PORT>.log` и `data/logs/pilot-worker-<PORT>.log` (structured logs: `worker_task_died`, `job_failed`, `disk_threshold_crossed`, `emergency_cleanup_executed`).
3. **`/health` details:** `OUTBOX.pending / dead_letters / oldest_pending_s`, `STORAGE.disk_pct / level`, `BACKUP.latest_age_h`, `WORKER.age_s`.
4. **Метрики `/metrics`** (в production требует auth + право `admin.monitoring`): `mc_job_queue_depth`, `mc_outbox_backlog`, `mc_ai_tasks_active`.
5. **Таблицы БД:** `jobs` (зависшие RUNNING >15 мин — планировщик сам оживит; рост QUEUED = воркер не успевает), `outbox_events` (status FAILED = dead letters), `audit_logs` (кто что сделал), `security_logs` (входы/отказы/revocation).
6. **Уведомления ADMIN:** `DISK` (порог диска, дедуп 6 ч), `DEADLINE` (Issues к дедлайну, дедуп 24 ч), `APPROVAL` (согласование зависло дольше SLA → роль `approval_escalation_role`), `ESCALATION` (просроченные задачи).

**Классификация быстрая:** CRITICAL только WORKER → перезапуск воркера (§ Worker failure); CRITICAL OUTBOX + растущий pending → воркер жив, но не дренажит (смотреть лог воркера, dead letters); CRITICAL STORAGE → § Disk warning; DEGRADED BACKUP → ручной бэкап (§ Backup).

---
*Runbook соответствует коду на 2026-10-07 (P1.6-1..P1.6-7: entrypoint, worker topology, fail-fast, full backup, storage monitor, health-компоненты).*
