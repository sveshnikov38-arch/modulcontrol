# MODULCONTROL — LIVE ROLLOUT REPORT

- **Дата:** 2026-10-28 (UTC), окно 08:47–09:30
- **Характер работ:** реальный production rollout runtime `a3d0a93` → `74fa48c` + миграция канонической БД `d6e7f8a9b0c1` → `d1e2f3a4b5c6` + включение штатной записи. Выполнено по явному поручению владельца, по плану `MASTER_SPEC_RUNTIME_ROLLOUT_PLAN.md` и контрольной точке подготовки `modulcontrol-rollout-prep-20261028T074458Z`.

---

## Статусы (каждый с доказательством)

### PRODUCT_CODE_HEAD
**`74fa48c`** (продукт) / git HEAD на момент rollout `8338aff` (docs-only поверх; в ходе финализации докоммиты `aab8cc2` — amend `8338aff` с добавлением ops-скрипта launcher'а, и `9fa4799` — данный отчёт + worklog).
Доказательство: `git log --oneline -8`; `git diff 74fa48c HEAD -- mini-services/modulcontrol-backend/app mini-services/modulcontrol-backend/migrations mini-services/modulcontrol-backend/tests src package.json` пуст (продукт не тронут доками; единственное дополнение в backend — `scripts/mc_daemon_start.py`, ops-launcher запуска); reflog: amend не затронул историю продуктовых коммитов (`32b32ce` → docs). Коммиты `2e18f6c`, `0efe313`, `74fa48c` в истории.

### LIVE_RUNTIME_REVISION
**`74fa48c`** — обновлён с `a3d0a93`.
Доказательство: uvicorn PID 2742 (старт 2026-10-28 09:24:25), cwd `/home/z/my-project/mini-services/modulcontrol-backend` (рабочее дерево `74fa48c`), cmdline `/home/z/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port 3010`. Старый runtime PID 4491 (`a3d0a93`) штатно остановлен SIGTERM до миграции.

### LIVE_RUNTIME_UPDATED
**YES.** Доказательство: health 200 при `write_lockdown=OFF`, код = `74fa48c`, схема = `d1e2f3a4b5c6` (head миграций нового кода); startup-лог `write_lockdown_startup` отсутствует в новом запуске (не lockdown), флаги изоляции из `/proc/2742/environ`.

### DATABASE_MIGRATION
**ПРИМЕНЕНА: `d6e7f8a9b0c1` → `d1e2f3a4b5c6`, 6 миграций** (e6f7a8b9c0d1 → f7a8b9c0d1e2 → a8b9c0d1e2f3 → b9c0d1e2f3a4 → c0d1e2f3a4b5 → d1e2f3a4b5c6).
Доказательство: `logs/alembic-upgrade-live.log` (EXIT=0, все 6 шагов INFO); `alembic_version` = `[('d1e2f3a4b5c6',)]`; таблиц 134→138; integrity ok; счётчики строк всех существующих таблиц не изменились (0 удалений/перезаписей), 4 новые таблицы по 0 строк. Миграция выполнена штатным Alembic-путём при остановленном backend, без workers, без параллельных записей, с maintenance.lock (PID-держатель живой).

### SCHEMA_COMPATIBILITY
**COMPATIBLE** с одним задокументированным наследием.
Доказательство: `alembic check` — единственный дифф `users.mfa_enabled` INTEGER↔BOOLEAN (унаследовано от create_all-эры D25; НЕ исправлялся вручную на live). Данные: `SELECT DISTINCT mfa_enabled` → `{0, NULL}` — полная совместимость с Boolean-семантикой, вне {0,1,NULL} значений нет, запуск не блокирует (backend стартовал и работает). ORM↔схема: новые колонки `requirements.priority/owner_comment`, `inbox_events.error`, `integrations.auto_sync_minutes`, `issues.merged_into_id` — на месте; прочих расхождений autogenerate не нашёл.

### FINANCIAL_CANON
**СОХРАНЁН 7/7, до/после миграции идентичен.** Никакого «автовыравнивания» не выполнялось.
Доказательство (snapshot pre/post, `logs/snapshot-*.json`): PO-2025-0192 header `753 340₽` (PARTIALLY_RECEIVED), 6 позиций сумма `763 340₽`; ACTUAL `52 000₽` LOGISTICS + `30 000₽` LABOR; costs COMMITTED по PO `753 340₽` (EQUIPMENT); АКТ-2025-0044 `502 250₽` v1 APPROVED; revenue ACTUAL от акта `502 250₽`. Дополнительно: набор `regression_financial_canon` PASSED на изолированном контуре.

### DOCUMENT_STORAGE
**ЦЕЛ.** Доказательство: 227 document_versions (221 реальный ключ + 6 seed-заглушек), missing_files=0, sha_mismatches=0 до и после миграции; storage 232 файла — `diff -rq` pre-rollout ↔ post-rollout: **идентичен**; манифест `storage-manifest/manifest.sha256` (232, verify OK). Известные 5 сирот и seed-заглушки НЕ удалялись (правило 7).

### LOCKDOWN_ACTIVE
**NO — снят штатно после прохождения всех ворот** (Этап H). До этого первый запуск новой версии работал в lockdown (PID 2058, `write_lockdown_startup mode=ACTIVE` в логе, изменяющие запросы отклонялись бы кодом WRITE_LOCKDOWN_ACTIVE; fail-closed проверен: незалогиненный GET → 401).

### WRITE_MODE
**ON (штатная запись включена).** Доказательство: health `write_lockdown: OFF` при `DATABASE: OK` (не ошибочный путь БД); смена выполнена единственной перезапуском только флага `MODULCONTROL_WRITE_LOCKDOWN=0` в источнике окружения запуска (`scripts/mc_daemon_start.py`), `LIVE_MODE=0`, `MC_KIT_AUTO_ENABLED=0`, `MC_BACKEND_AUTOSTART=0` сохранены (env-proof `env/backend-runtime.envproof.txt`). Live-мутации как тест НЕ выполнялись (правило; корректность write-путей доказана 25 изолированными наборами). Запущен ровно один backend (ps: 1 uvicorn).

### FRONTEND_PROXY
**РАБОТАЕТ.** Доказательство: `:3000/` → 200 (frontend перезапущен 08:48 на коде HEAD — включает UI-фиксы `0efe313`/`74fa48c`); прокси `/api/mc/** → :3010/api/v1/**` даёт структурный ответ backend (401 UNAUTHORIZED envelope без токена — цепочка доказана); `MC_BACKEND_AUTOSTART=0` добавлен в `.env` и в env запуска — автоспавн второго backend исключён (подтверждено: 1 uvicorn-процесс на протяжении всего окна).

### FUNCTIONAL_TESTS
**25/25 PASSED** (изолированные контуры, 6 последовательных партий, покрывают все 11 обязательных групп: лид→КП; baseline→CR→Demand; Truth/Priority/конфликты; финансы+waterfall; state machines/акты; Control Center/Issues; Outbox/каналы; OCR/документы; AI/Knowledge; Inbox/интеграции/SSRF; RBAC/tenant/proxy/DLQ). Артефакты: `tests/artifacts/20261028-09{0938,1006,1029,1128,1204,1803}*-isolated`. Полная батарея 85/85 PASS не перезапускалась — подтверждена ранее (коммит `2e18f6c`, artifacts 27–28.10). Live read-only: frontend 200, прокси ОК, health/ready/live 200, каноническая БД побайтово не менялась во время read-only проверок и 25 тестов (SHA `bfea3451…d132c` до/после). Аутентифицированный live-сценарий владельца не выполнялся — учётные данные недоступны честным путём (401 fail-closed доказан вместо этого).

### EXTERNAL_DEPENDENCIES
**Честная инвентаризация (без фиктивных успехов):**
- LLM: `ai_provider="mock"` (MC_AI_* не заданы) — AI-функции в mock-режиме; health AI_PROVIDER=OK означает только «mock настроен», НЕ реальную LLM.
- Русский OCR: `rus.traineddata` на системе отсутствует → OCR ограничен.
- Email/Telegram/CRM/1C: credentials не заданы → реальные отправки невозможны, состояния честно не-готовые.
- PostgreSQL: не используется (SQLite), клиент отсутствует.
- Антивирус: clamscan/clamdscan отсутствуют → AV-проверка загрузок ограничена.
Функции, не требующие этих сервисов, работают штатно (25/25); ограниченные показывают честное ограниченное состояние.

### OOM_SAFE
**YES.** Доказательство: изолированный UI-стенд :3100/:3110 остановлен до начала (освобождено ~1 ГБ); Chrome не запускался вовсе; одновременно работали только 1 frontend (:3000) + 1 backend (:3010) + последовательные одиночные тестовые uvicorn; доступная память ≥ 2.2 Gi на протяжении rollout; RSS нового backend стабильно ~165 МБ; своп/OOM-события отсутствуют (`free -h`, dmesg не проверялся повторно — новых OOM нет по состоянию системы).

### ROLLBACK_READY
**YES, три якоря:**
1. Pre-rollout D25 (`d6e7f8a9b0c1`, SHA `db62b818…876cd`) + старый код `a3d0a93` в `/home/z/isolated/rollback-a3d0a93-backend/` — для отката ДО открытия записи (пара код↔схема).
2. Pre-write якорь (`d1e2f3a4b5c6`, SHA `3c8c3d03…f3f3`, integrity ok) — состояние на момент снятия lockdown.
3. Текущее состояние — post-rollout checkpoint (ниже).
Процедуры: `RESTORE.md` обоих чекпоинтов. **Внимание:** после начала обычной записи автоматическая перезапись новой БД старыми якорями ЗАПРЕЩЕНА — откат только с сохранением новых пользовательских данных (см. RESTORE.md post-rollout).

### POST_ROLLOUT_CHECKPOINT
**`/home/sync/modulcontrol-post-rollout-20261028T092916Z/`** — MANIFEST 15 записей, verify OK: текущая БД + SHA + alembic + fk, манифест storage (232), env-proof флагов, версии кода, health-снимок, startup/alembic-логи, сводка 25/25 тестов, внешние зависимости, RESTORE.md (включая post-write rollback). Pre-rollout чекпоинт `modulcontrol-live-rollout-20261028T085017Z/` (MANIFEST 237, verify OK) не перезаписан.

---

## Что реально работает в live runtime
- Backend `74fa48c` на канонической БД `d1e2f3a4b5c6` и каноническом storage — **штатная запись открыта**.
- Frontend `:3000` (код HEAD) с прокси на новый backend.
- Worker/Scheduler: запущены, heartbeats свежие (WORKER/SCHEDULER OK), outbox pending=0, dead_letters=0.
- Все бизнес-API, покрытые 25 изолированными наборами (лид→КП→согласование, CR→Demand, финансы, акты, issues, outbox, документы, AI/knowledge, интеграции, security) — кодовые пути подтверждены.

## Что проверено только в изоляции
- Изменяющие бизнес-сценарии (25 наборов) — на изолированных копиях БД/storage по правилу «не тестировать бизнес-операции в реальной БД».
- Аутентифицированные live-сценарии — не выполнялись (нет честного доступа к учётным данным владельца).

## Ограничения (внешние сервисы) — известные, не скрываются
1. **Автобэкап заблокирован by design при LIVE_MODE=0:** `daily_maintenance` fail-closed отклоняется storage-guard SIH-1 (запись в live-backup-хранилище требует `MODULCONTROL_LIVE_MODE=1` — единственный ERROR в логе, `periodic_task_failed/daily_maintenance`, повторяется раз/сутки до решения владельца). HEALTH-компонент BACKUP честно DEGRADED («no backups yet», durable-fallback DURABLE_OK). Ручные бэкапы доступны (`scripts/backup_db.sh`, чекпоинты в `/home/sync`). **Требуется решение владельца:** включить `LIVE_MODE=1` в окне обслуживания для автобэкапов/kit, либо принять ручной режим бэкапов.
2. LLM/OCR(рус)/email/Telegram/CRM/AV — см. EXTERNAL_DEPENDENCIES.
3. `users.mfa_enabled` affinity INTEGER↔BOOLEAN — унаследованная особенность схемы D25, данные совместимы ({0,NULL}), запуску не мешает; исправление только штатной миграцией при следующем согласованном окне (ручная правка live запрещена).

## Наблюдательное окно
150+ секунд: status DEGRADED (только BACKUP), lockdown=OFF, DB/OUTBOX/WORKER OK, 0 ошибок кроме п.1, RSS стабилен. Рекомендация: наблюдение 24–48 ч (outbox pending/DLQ, storage, аудиты) штатными средствами.

## Rollback-команды (кратко)
```bash
# откат к pre-rollout (ДО открытия записи; сейчас исторический)
kill $(cat /tmp/mc-backend.pid)
cp /home/sync/modulcontrol-live-rollout-20261028T085017Z/db/modulcontrol.db \
   /home/z/my-project/mini-services/modulcontrol-backend/data/modulcontrol.db
cd /home/z/isolated/rollback-a3d0a93-backend && python3 scripts/mc_daemon_start.py <log> <pid> # с LOCKDOWN=1 env
# открытие записей: WRITE_LOCKDOWN=0; проверка: /health → write_lockdown=OFF, DATABASE=OK
```
Полные процедуры: `RESTORE.md` в обоих чекпоинтах.
