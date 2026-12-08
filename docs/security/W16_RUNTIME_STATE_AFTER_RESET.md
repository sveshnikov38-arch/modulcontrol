# W16 RUNTIME STATE AFTER RESET

Дата: 2026-11-16 (UTC). Фиксация фактического состояния runtime. Только
read-only наблюдения; никакие данные не изменялись.

## 1. БД (rootfs, `/home/z/my-project/db/`)

| Файл | Размер | Mtime | SHA256 | Таблицы | Alembic |
|---|---|---|---|---|---|
| `custom.db` | 24 576 B | 2026-10-18 15:04:41 UTC (не изменился после `dev.sh`/`db:push` 2026-11-16) | `6bf8f634f4944f01d71c4aebaecce892ac772473e5b478822649b09309f73936` | 2 | нет `alembic_version` |
| `modulcontrol.db` | 0 B | 2026-10-03 18:46:19 UTC | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` (SHA пустого файла) | 0 | — |

- `DATABASE_URL=file:/home/z/my-project/db/custom.db` (`.env`); provider sqlite.
- `dev.sh` выполнил `bun run db:push` при старте 2026-11-16: **mtime обоих
  файлов не изменился** — фактических изменений схемы в текущем снапшоте не
  зафиксировано (push не привнёс MODULCONTROL-схему в 24KB custom.db).
- Вывод: **текущие локальные БД — это W14-эраные заглушки/снимки, а НЕ рабочая
  БД MODULCONTROL.** Никаких миграций/upgrade не выполнялось и не должно
  выполняться до подтверждения источника (см. §4).

## 2. Backend (:3010)

- Процесс `bootstrap.sh/uvicorn/python` — НЕ запущен; `:3010/api/v1/health`
  недоступен (connection refused). Совпадает с до-reset состоянием.
- Директории данных `mini-services/modulcontrol-backend/{data,data-w8,data-w9,
  data-w8-fixture}` — root:root 700 (восстановлены сбросом; содержимое
  недоступно обычному процессу). Обход, права, пустые замены — НЕ применялись.
- Frontend Next.js (:3000) работает; его API-роуты, зависящие от Python
  backend, будут недоступны до восстановления backend-контура.

## 3. Frontend runtime

- Next.js dev server запущен штатным `.zscripts/dev.sh`; `/` → 200;
  W16 guard/middleware активны (`/downloads/*` → 404).
- Запущенный код — основная линия (worktree `/home/z/my-project`, HEAD
  `bcc0376` + незакоммиченные правки защиты). **Это НЕ пилотная линия W16.**
- Пилотный runtime (W15 DB + storage, :3110/:3100) НЕ восстановлен.

## 4. Источник для восстановления БД — решение владельца

Кандидаты (все закрытые, верифицированные):
- `MODULCONTROL_FULL_20261110_w15.tar.gz` (575MB) — консистентный снапшот W15
  (DB 410 554 368 B + storage 232 файла), SHA256 `5b53f422…` (OSSFS);
- offsite-backups DB-снимки (29 шт., все 29/29 сверены с манифестами —
  см. W16_ROOTFS_DEDUP_INTEGRITY.md);
- runbook: `docs/pilot/MODULCONTROL_RUNTIME_RESTORE_REPORT.md` (в ветке пилота).

Правило: восстановление — отдельная owner-approved операция (alembic upgrade
head ОБЯЗАТЕЛЕН на существующей БД; boot-путь не добавляет `organizations.parent_org_id`).

## 5. Честное утверждение

HTTP 200 главной страницы НЕ является признаком восстановленного W16 runtime.
Runtime W16 (пилот) в этой среде НЕ восстановлен; работает только frontend
оболочки с заглушечной БД и защитным контуром.
