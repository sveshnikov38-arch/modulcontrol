#!/bin/bash
# MODULCONTROL — PILOT ENTRYPOINT (P1.6-1). Единственная документированная команда
# запуска pilot/production environment.
#
#   scripts/start_pilot.sh start     — запустить (backend + worker + health-gate)
#   scripts/start_pilot.sh stop      — корректная остановка (SIGTERM → drain)
#   scripts/start_pilot.sh restart   — stop + start
#   scripts/start_pilot.sh status    — состояние процессов + /health
#
# Топология пилота (single-process, P1.6-2):
#   - backend:  uvicorn app.main:app  (БЕЗ --reload; SSE tickets = in-memory, 1 процесс)
#   - worker:   python -m app.workers.runner (jobs + outbox + scheduler, flock-гард)
#   - database: SQLite по $DATABASE_URL (migrations: init_db = create_all + идемпотентные ALTER)
#   - storage:  $MC_STORAGE_DIR (входит в full backup вместе с БД — P1.6-4)
#
# FAIL-FAST гейты (P1.6-3): без production secrets запуск НЕВОЗМОЖЕН.
set -u
cd "$(dirname "$0")/.."

CMD="${1:-start}"
PORT="${MC_PILOT_PORT:-3010}"
HOST="${MC_PILOT_HOST:-127.0.0.1}"
BACKEND_PID_FILE="data/pilot-backend-$PORT.pid"
WORKER_PID_FILE="data/pilot-worker-$PORT.pid"
LOG_DIR="data/logs"
BACKEND_LOG="$LOG_DIR/pilot-backend-$PORT.log"
WORKER_LOG="$LOG_DIR/pilot-worker-$PORT.log"

PY="/home/z/.venv/bin/python3"
[ -x "$PY" ] || PY="$(command -v python3)"

fail() { echo "[pilot] REFUSED: $*" >&2; exit 2; }

# ---------------------------------------------------------------- FAIL-FAST гейты (P1.6-3)
gate() {
  [ "${MODULCONTROL_ENVIRONMENT:-}" = "production" ] || \
    fail "MODULCONTROL_ENVIRONMENT='${MODULCONTROL_ENVIRONMENT:-<unset>}' — production startup разрешён ТОЛЬКО при environment=production"
  [ -n "${MC_JWT_SECRET:-}" ] || fail "MC_JWT_SECRET не задан (production secrets обязательны)"
  [ -n "${MC_FERNET_KEY:-}" ] || fail "MC_FERNET_KEY не задан (отдельный секрет шифрования обязателен)"
  [ "${MC_JWT_SECRET}" != "change-me-in-production-modulcontrol" ] || fail "MC_JWT_SECRET = дефолтный секрет"
  # P1.6-PREFLIGHT FIX: дефолт config = seed_demo_on_start=true (для dev/demo).
  # Раньше гейт пропускал unset → воркер стартовал, backend падал на app-гейте
  # (orphan worker). Production требует ЯВНОГО =false.
  [ "${MODULCONTROL_SEED_DEMO_ON_START:-}" = "false" ] || \
    fail "MODULCONTROL_SEED_DEMO_ON_START не задан явно (=false). Дефолт true — demo-данные; в production укажите MODULCONTROL_SEED_DEMO_ON_START=false"
  [ "${MC_DEBUG:-false}" != "true" ] || fail "MC_DEBUG=true запрещён в production"
  [ "${MC_ALLOW_RELOAD:-false}" != "true" ] || fail "MC_ALLOW_RELOAD=true (uvicorn --reload) запрещён в production"
  [ "${MODULCONTROL_CORS_ORIGINS:-}" != "*" ] || fail "MODULCONTROL_CORS_ORIGINS='*' запрещён (нужен явный allowlist)"
  [ -n "${MODULCONTROL_CORS_ORIGINS:-}" ] || fail "MODULCONTROL_CORS_ORIGINS не задан (нужен явный allowlist)"
  # DATABASE_URL: credentials в коде отсутствуют; для SQLite — путь из env или дефолт data/
  if [ -z "${DATABASE_URL:-}" ]; then
    export DATABASE_URL="sqlite+aiosqlite:///$PWD/data/modulcontrol.db"
  fi
  # G-1.1 (15.10.2026): пилотные дочерние процессы (фоновые backend/worker)
  # НЕ наследуют ambient live-разрешение MODULCONTROL_LIVE_MODE: разрешение live
  # storage выдаёт ТОЛЬКО боевой bootstrap.sh до exec uvicorn. Санитизация
  # выполняется до запуска детей и до их импортов (сценарии S17 regression).
  unset MODULCONTROL_LIVE_MODE 2>/dev/null || true
}

is_running() { [ -f "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null; }

port_busy() {
  "$PY" - "$HOST" "$PORT" <<'EOF' 2>/dev/null
import socket, sys
s = socket.socket()
s.settimeout(1.0)
try:
    s.connect((sys.argv[1], int(sys.argv[2])))
    print("BUSY")
except Exception:
    print("FREE")
finally:
    s.close()
EOF
}

wait_health() {
  # Health-gate: ждём /health != CRITICAL до 60с. WORKER без первого бита даёт
  # CRITICAL первые секунды — это терпимо; устойчивый CRITICAL = старт провален.
  local i
  for i in $(seq 1 60); do
    sleep 1
    local body
    body="$($PY - "$PORT" <<'EOF' 2>/dev/null
import sys, urllib.request, json
try:
    r = urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/health", timeout=3)
    d = json.loads(r.read())
    print(d.get("status"))
except Exception:
    print("DOWN")
EOF
)"
    case "$body" in
      HEALTHY|DEGRADED)
        echo "[pilot] health gate: $body после ${i}s"
        $PY - "$PORT" <<'EOF'
import sys, urllib.request, json
try:
    r = urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/health", timeout=3)
    print(json.dumps(json.loads(r.read()), indent=2, ensure_ascii=False))
except Exception as e:
    print("health read failed:", e)
EOF
        return 0
        ;;
      CRITICAL) if [ "$i" -ge 45 ]; then echo "[pilot] health gate: CRITICAL не ушёл после ${i}s — старт провален"; return 1; fi ;;
      *) if [ "$i" -ge 45 ]; then echo "[pilot] health gate: backend не поднялся за ${i}s — старт провален"; return 1; fi ;;
    esac
  done
  return 1
}

cmd_start() {
  mkdir -p "$LOG_DIR"
  if is_running "$BACKEND_PID_FILE" || is_running "$WORKER_PID_FILE"; then
    echo "[pilot] уже запущен (backend pid=$(cat "$BACKEND_PID_FILE" 2>/dev/null), worker pid=$(cat "$WORKER_PID_FILE" 2>/dev/null))"; exit 0
  fi
  echo "[pilot] FAIL-FAST гейты production-конфигурации... OK"
  if [ "$(port_busy)" = "BUSY" ]; then
    fail "порт $PORT уже занят другим процессом — выберите другой MC_PILOT_PORT"
  fi
  echo "[pilot] database: $DATABASE_URL"
  echo "[pilot] migrations (create_all + идемпотентные ALTER)..."
  "$PY" -c "import asyncio; from app.core.db import init_db; asyncio.run(init_db())" || fail "migrations failed"
  # ACC-FIX3 (финальная приёмка): write-lockdown R2 (a3d0a93) fail-closed требует
  # alembic_version на стартовой БД (verify_schema_compatible). init_db (create_all)
  # таблицу alembic_version не создаёт — свежая pilot-установка падала при старте
  # backend («no such table: alembic_version»). Штампуем ТЕКУЩИЙ head следа
  # migrations (schema уже построена create_all + boot-ALTER; stamp без применения
  # цепочки — canary-структуры не создаются, см. migrations_existing_db_stamp_path).
  "$PY" -c "
import subprocess, sys
from alembic.config import Config
from alembic import command
cfg = Config('alembic.ini')
command.stamp(cfg, 'head')
" >> "$BACKEND_LOG" 2>&1 || fail "alembic stamp head failed"
  echo "[pilot] старт backend (uvicorn, host=$HOST port=$PORT, reload=OFF, debug=OFF)..."
  nohup "$PY" -m uvicorn app.main:app --host "$HOST" --port "$PORT" \
    --timeout-graceful-shutdown 15 >> "$BACKEND_LOG" 2>&1 &
  echo $! > "$BACKEND_PID_FILE"
  sleep 2
  if ! kill -0 "$(cat "$BACKEND_PID_FILE")" 2>/dev/null; then
    echo "[pilot] backend упал сразу после старта — последние строки $BACKEND_LOG:"
    tail -n 15 "$BACKEND_LOG"; cmd_stop; exit 1
  fi
  echo "[pilot] старт worker (jobs + outbox + scheduler, flock single-instance)..."
  nohup "$PY" -m app.workers.runner >> "$WORKER_LOG" 2>&1 &
  echo $! > "$WORKER_PID_FILE"
  if wait_health; then
    echo "[pilot] ЗАПУЩЕН: backend pid=$(cat "$BACKEND_PID_FILE"), worker pid=$(cat "$WORKER_PID_FILE")"
  else
    echo "[pilot] СТАРТ ПРОВАЛЕН — см. $BACKEND_LOG / $WORKER_LOG"; cmd_stop; exit 1
  fi
}

cmd_stop() {
  for pf in "$WORKER_PID_FILE" "$BACKEND_PID_FILE"; do
    if is_running "$pf"; then
      local pid; pid=$(cat "$pf")
      echo "[pilot] останавливаю $(basename "$pf") pid=$pid (SIGTERM)..."
      kill -TERM "$pid" 2>/dev/null
      local i
      for i in $(seq 1 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
      kill -0 "$pid" 2>/dev/null && kill -KILL "$pid" 2>/dev/null
      rm -f "$pf"
    fi
  done
  echo "[pilot] остановлено"
}

cmd_status() {
  echo "[pilot] backend: $(is_running "$BACKEND_PID_FILE" && echo "RUNNING pid=$(cat "$BACKEND_PID_FILE")" || echo STOPPED)"
  echo "[pilot] worker:  $(is_running "$WORKER_PID_FILE" && echo "RUNNING pid=$(cat "$WORKER_PID_FILE")" || echo STOPPED)"
  "$PY" - "$PORT" <<'EOF' 2>/dev/null || echo "[pilot] /health: недоступен"
import sys, urllib.request, json
r = urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/health", timeout=3)
print(json.dumps(json.loads(r.read()), indent=2, ensure_ascii=False))
EOF
}

case "$CMD" in
  start)   gate; cmd_start ;;
  stop)    cmd_stop ;;
  restart) cmd_stop; gate; cmd_start ;;
  status)  cmd_status ;;
  *) echo "usage: $0 {start|stop|restart|status}"; exit 1 ;;
esac
