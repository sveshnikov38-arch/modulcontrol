#!/bin/bash
# MODULCONTROL backend launcher (mini-service, port 3010).
#
# С 11.10.2026 вся логика подготовки окружения (проверка venv/интерпретатора,
# восстановление зависимостей из requirements.txt под flock, pip check, защита
# от запуска на пустой/отсутствующей БД, контрольный импорт app.main) живёт в
# ЕДИНОМ bootstrap.sh — к нему приведены все entrypoint'ы:
#   - package.json "dev"   (загрузочная цепочка .zscripts/dev.sh)
#   - start.sh             (этот скрипт, ручной запуск)
#   - backend-supervisor   (spawn bash bootstrap.sh, см. src/lib/backend-supervisor.ts)
#
# История: раньше этот скрипт был self-healing, но загрузочный путь шёл через
# package.json "dev" МИНУЯ его → при сбросе pip-пакетов песочницей backend
# падал на import при «живом» reloader-процессе без порта («Ошибка backend»
# в UI). Подробности: docs/PLATFORM_STARTUP_AND_BACKUP_RECOVERY.md
set -euo pipefail
cd "$(dirname "$0")"

export DATABASE_URL="${DATABASE_URL:-sqlite+aiosqlite:////home/z/my-project/mini-services/modulcontrol-backend/data/modulcontrol.db}"
export MODULCONTROL_ENVIRONMENT="${MODULCONTROL_ENVIRONMENT:-development}"

exec bash ./bootstrap.sh --host 127.0.0.1 --port 3010 --reload --timeout-graceful-shutdown 15
