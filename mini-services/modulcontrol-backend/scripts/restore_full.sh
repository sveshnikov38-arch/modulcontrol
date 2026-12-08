#!/bin/bash
# MODULCONTROL — FULL RESTORE (P1.6-4): DB + FILES ИЗОЛИРОВАННО.
#
#   scripts/restore_full.sh <full-backup-dir> <target-dir>
#
# Восстанавливает database.db + storage/ в <target-dir> и печатает отчёт
# верификации (checksums, integrity, orphan files/records).
# ЖИВЫЕ пути (DATABASE_URL, MC_STORAGE_DIR) НЕ затрагиваются никогда.
set -eu
cd "$(dirname "$0")/.."

BACKUP_DIR="${1:?usage: restore_full.sh <full-backup-dir> <target-dir>}"
TARGET_DIR="${2:?usage: restore_full.sh <full-backup-dir> <target-dir>}"

PY="/home/z/.venv/bin/python3"
[ -x "$PY" ] || PY="$(command -v python3)"

"$PY" - "$BACKUP_DIR" "$TARGET_DIR" <<'EOF'
import sys
from app.services import maintenance_service

backup_dir, target_dir = sys.argv[1], sys.argv[2]
restore = maintenance_service.restore_full_backup(backup_dir, target_dir)
verify = maintenance_service.verify_full_backup(backup_dir)
print("RESTORE:", restore)
print("VERIFY :", verify)
if verify["problems"] or verify["orphan_db_records_count"]:
    print("RESTORE VERIFY: PROBLEMS FOUND", file=sys.stderr)
    sys.exit(1)
print("RESTORE VERIFY: OK (checksums match, integrity ok, no orphan DB records)")
EOF
