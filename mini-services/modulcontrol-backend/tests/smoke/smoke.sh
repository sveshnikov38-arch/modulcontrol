#!/bin/bash
# Smoke-контур MODULCONTROL (P0-1): 8 критических сценариев против живого API.
# Использование: ./tests/smoke/smoke.sh   (или bash tests/smoke/smoke.sh)
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
PY=/home/z/.venv/bin/python3
[ -x "$PY" ] || PY="$(command -v python3)"
cd "$DIR/.."   # корень бэкенда (для импорта smoke_common)
exec "$PY" tests/smoke/run_smoke.py
