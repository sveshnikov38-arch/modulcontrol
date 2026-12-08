#!/bin/bash
# Бэкап SQLite MODULCONTROL (ТЗ Part 14; Task 26-e).
# Онлайн-копия через sqlite3 Connection.backup (консистентный снапшот без остановки бэкенда),
# ретенция: хранятся последние 7 файлов в data/backups/.
# Cron-пример: 0 3 * * * /home/z/my-project/mini-services/modulcontrol-backend/scripts/backup_db.sh
set -euo pipefail

BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DATA_DIR="$BASE_DIR/data"
BACKUP_DIR="$DATA_DIR/backups"
DB_FILE="$DATA_DIR/modulcontrol.db"
PY=/home/z/.venv/bin/python
[ -x "$PY" ] || PY="$(command -v python3)"

mkdir -p "$BACKUP_DIR"
TS="$(date +%Y%m%d-%H%M%S)"
DEST="$BACKUP_DIR/modulcontrol-$TS.db"

"$PY" - "$DB_FILE" "$DEST" << 'PYEOF'
import sqlite3, sys

src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(src_path)
dst = sqlite3.connect(dst_path)
try:
    src.backup(dst)
    dst.close()
    src.close()
except Exception:
    import os
    dst.close()
    src.close()
    os.remove(dst_path)  # не оставляем битый бэкап
    raise
PYEOF

echo "backup created: $DEST ($(stat -c%s "$DEST") bytes)"

# Ретенция: оставить только последние 7 бэкапов
ls -t "$BACKUP_DIR"/modulcontrol-*.db 2>/dev/null | tail -n +8 | while read -r old; do
  rm -f "$old"
  echo "removed old backup: $old"
done
