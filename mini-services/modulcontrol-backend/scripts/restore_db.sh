#!/bin/bash
# P1-10: RESTORE SQLite MODULCONTROL из бэкапа — с доказательством (integrity_check).
#
# Использование: scripts/restore_db.sh <файл-бэкапа> [цель]
# Шаги:
#   1. integrity_check бэкапа (битый бэкап НЕ разворачивается);
#   2. safety-копия текущей БД (pre-restore-<ts>.db) — откат возможен;
#   3. замена файла БД атомарно (tmp + mv);
#   4. integrity_check развёрнутой БД;
#   5. REMINDER: перезапустить бэкенд (connection pool).
set -euo pipefail

BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DB_FILE="$BASE_DIR/data/modulcontrol.db"
PY=/home/z/.venv/bin/python3
[ -x "$PY" ] || PY="$(command -v python3)"

BACKUP="${1:?Использование: restore_db.sh <файл-бэкапа> [цель]}"
TARGET="${2:-$DB_FILE}"

[ -f "$BACKUP" ] || { echo "Бэкап не найден: $BACKUP"; exit 1; }

echo "[1/4] integrity_check бэкапа: $BACKUP"
"$PY" - "$BACKUP" << 'PYEOF'
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
result = conn.execute("PRAGMA integrity_check").fetchone()[0]
conn.close()
if result != "ok":
    print(f"БЭКАП ПОВРЕЖДЁН (integrity_check: {result}) — restore прерван")
    sys.exit(1)
print("integrity_check: ok")
PYEOF

TS="$(date +%Y%m%d-%H%M%S)"
SAFETY="${TARGET}.pre-restore-$TS"
if [ -f "$TARGET" ]; then
  echo "[2/4] safety-копия текущей БД: $SAFETY"
  cp "$TARGET" "$SAFETY"
else
  echo "[2/4] текущей БД нет — safety-копия не нужна"
fi

echo "[3/4] восстановление: $BACKUP → $TARGET"
cp "$BACKUP" "${TARGET}.restore-tmp"
mv "${TARGET}.restore-tmp" "$TARGET"

echo "[4/4] integrity_check развёрнутой БД"
"$PY" - "$TARGET" << 'PYEOF'
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
result = conn.execute("PRAGMA integrity_check").fetchone()[0]
tables = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
conn.close()
print(f"integrity_check: {result}; таблиц: {tables}")
if result != "ok":
    sys.exit(1)
PYEOF

echo "RESTORE ЗАВЕРШЁН: $TARGET (safety-копия прежнего состояния: ${SAFETY:-нет})"
echo "ВАЖНО: перезапустите бэкенд (connection pool держит прежний файл)."
