#!/usr/bin/env bash
# MODULCONTROL — штатный перезапуск FastAPI backend (F2b, 28.10.2026).
#
# Гарантии:
#   - единственный инстанс на порту (чужой процесс на порту → ОТКАЗ, не kill);
#   - идентичность env: источник правды — MC_BACKEND_ENV_FILE (снапшот env
#     живого процесса, дополненный ТОЛЬКО MC_AUTOMATIC_BACKUP_ENABLED=1);
#   - изящная остановка (SIGTERM, окно 25с > --timeout-graceful-shutdown 15);
#   - health-контроль после старта (90с, /health = 200);
#   - отказ-safe: любой сбой стартa не осталяет контур без диагностики
#     (хвост лога печатается, exit != 0).
#
# Параметризация (для репетиции на изолированном стенде):
#   MC_BACKEND_DIR       каталог backend      (по умолчанию живой)
#   MC_BACKEND_PORT      порт                 (по умолчанию 3010)
#   MC_BACKEND_ENV_FILE  файл env (KEY=V)     (по умолчанию /home/sync/modulcontrol-live-runtime.env)
#   MC_BACKEND_LOG       файл лога            (по умолчанию <dir>/backend-live.log)
#
# Использование:
#   restart-backend.sh           # перезапуск (stop + start + health)
#   restart-backend.sh stop      # только остановка
#   restart-backend.sh start     # только старт (если порт свободен)
set -u
BACKEND_DIR="${MC_BACKEND_DIR:-/home/z/my-project/mini-services/modulcontrol-backend}"
PORT="${MC_BACKEND_PORT:-3010}"
ENV_FILE="${MC_BACKEND_ENV_FILE:-/home/sync/modulcontrol-live-runtime.env}"
LOG_FILE="${MC_BACKEND_LOG:-${BACKEND_DIR}/backend-live.log}"
PY="${MC_BACKEND_PY:-/home/z/.venv/bin/python3}"
HEALTH_URL="http://127.0.0.1:${PORT}/health"
LOCK="/tmp/mc-backend-restart-${PORT}.lock"

exec 9>"$LOCK" || exit 1
flock -n 9 || { echo "[restart-backend] другой перезапуск уже выполняется (${LOCK})"; exit 1; }

port_pid() {
  ss -tlnp 2>/dev/null | grep ":${PORT} " | grep -oP 'pid=\K[0-9]+' | head -1
}

stop_running() {
  local pid; pid="$(port_pid)"
  if [ -z "$pid" ]; then echo "[restart-backend] :${PORT} свободен — останавливать нечего"; return 0; fi
  local cmd; cmd="$(tr '\0' ' ' < "/proc/${pid}/cmdline" 2>/dev/null || true)"
  case "$cmd" in
    *uvicorn*app.main:app*) : ;;
    *) echo "[restart-backend] ОТКАЗ: :${PORT} занят НЕ-backend процессом (pid=$pid: ${cmd})"; exit 1 ;;
  esac
  echo "[restart-backend] останавливаю backend pid=$pid (SIGTERM, окно 25с)…"
  kill -TERM "$pid" 2>/dev/null || true
  for _ in $(seq 1 25); do
    kill -0 "$pid" 2>/dev/null || { echo "[restart-backend] pid=$pid завершён"; return 0; }
    sleep 1
  done
  echo "[restart-backend] pid=$pid не завершился за 25с — SIGKILL"
  kill -KILL "$pid" 2>/dev/null || true
  sleep 2
}

start_new() {
  if [ ! -f "$ENV_FILE" ]; then echo "[restart-backend] ОТКАЗ: env-файл не найден: $ENV_FILE"; exit 1; fi
  if ! grep -q '^DATABASE_URL=' "$ENV_FILE"; then
    echo "[restart-backend] ОТКАЗ: в env-файле нет DATABASE_URL: $ENV_FILE"; exit 1; fi
  cd "$BACKEND_DIR" || exit 1
  set -a; . "$ENV_FILE"; set +a
  echo "[restart-backend] старт uvicorn :${PORT} (cwd=$(pwd))"
  echo "[restart-backend] режим: WRITE_LOCKDOWN=${MODULCONTROL_WRITE_LOCKDOWN-<unset>} LIVE_MODE=${MODULCONTROL_LIVE_MODE-<unset>} KIT_AUTO=${MC_KIT_AUTO_ENABLED-<unset>} AUTO_BACKUP=${MC_AUTOMATIC_BACKUP_ENABLED-<unset>} AUTOSTART=${MC_BACKEND_AUTOSTART-<unset>}"
  nohup "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" \
    --timeout-graceful-shutdown 15 9>&- >> "$LOG_FILE" 2>&1 &
  local pid=$!
  echo "[restart-backend] новый pid=$pid, ожидаю /health (до 90с)…"
  local ok=""
  for _ in $(seq 1 45); do
    if curl -sf -o /tmp/mc-health-${PORT}.json "$HEALTH_URL" 2>/dev/null; then ok=1; break; fi
    kill -0 "$pid" 2>/dev/null || {
      echo "[restart-backend] ПРОВАЛ: процесс умер во время старта; хвост лога:"; tail -20 "$LOG_FILE"; exit 1; }
    sleep 2
  done
  if [ -z "$ok" ]; then
    echo "[restart-backend] ПРОВАЛ: /health не ответил за 90с; хвост лога:"; tail -20 "$LOG_FILE"
    exit 1
  fi
  echo "[restart-backend] health OK: $(python3 -c "import json;d=json.load(open('/tmp/mc-health-${PORT}.json'));print('status='+d.get('status','?'),'BACKUP='+d.get('components',{}).get('BACKUP','?'))" 2>/dev/null || cat /tmp/mc-health-${PORT}.json)"
  echo "[restart-backend] ГОТОВО: backend pid=$(port_pid) на :${PORT}"
}

case "${1:-restart}" in
  stop)  stop_running ;;
  start) start_new ;;
  restart|*) stop_running; start_new ;;
esac
