#!/usr/bin/env bash
# W9 W1/W2 — launcher ИЗОЛИРОВАННОГО контура (порт 3020).
#
# Назначение: прямой запуск uvicorn с тестовыми параметрами БЕЗ боевого
# bootstrap.sh. Причины:
#   1) bootstrap.sh загружает боевые секреты из protected pfs и СБРАСЫВАЕТ
#      ambient MC_JWT_SECRET (fail-closed политика боевого контура) — изолированному
#      контуру боевые секреты не нужны: тестовый JWT-секрет задаётся здесь явно;
#   2) изолированный контур использует КОПИЮ канонической БД и КОПИЮ storage —
#      канонические пути не участвуют ни чтением, ни записью.
#
# БЕЗОПАСНОСТЬ (G1 §3 задания):
#   MODULCONTROL_WRITE_LOCKDOWN=1, MODULCONTROL_LIVE_MODE=0, MC_KIT_AUTO_ENABLED=0,
#   workers/scheduler не запускаются (lockdown startup), исторический
#   /home/sync/modulcontrol-live-runtime.env не читается и не изменяется.
set -euo pipefail
cd "$(dirname "$0")/.."

W12_DB_URL="sqlite+aiosqlite:////home/z/my-project/mini-services/modulcontrol-backend/data-w12/modulcontrol-w12.db"
export DATABASE_URL="$W12_DB_URL"
export MODULCONTROL_DATABASE_URL="$W12_DB_URL"
export MODULCONTROL_STORAGE_DIR="/home/z/my-project/mini-services/modulcontrol-backend/data-w12/storage"
export MODULCONTROL_WRITE_LOCKDOWN=1
export MODULCONTROL_LIVE_MODE=0
export MC_KIT_AUTO_ENABLED=0
export MC_BACKEND_AUTOSTART=0
export MC_JWT_SECRET="${W12_JWT_SECRET:-w12-isolated-jwt-secret-20261102}"
export MODULCONTROL_ENVIRONMENT=development
export MC_SECRETS_FILE=""

PORT="${W12_PORT:-3020}"
exec /home/z/.venv/bin/python3 -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
