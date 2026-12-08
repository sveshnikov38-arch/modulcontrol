#!/bin/bash
# ============================================================================
# MODULCONTROL — maintenance-lock helper (харденинг хранения 13.10.2026, §19)
#
# Назначение: координировать плановые операции обслуживания (миграция ключей,
# переиндексация и т.п.) с self-heal supervisor'ом backend. Пока держится СВЕЖИЙ
# lock живого процесса, bootstrap.sh (шаг 1.0.6) ОТКАЗЫВАЕТСЯ поднимать backend
# (exit 11) — второй backend во время изменения состояния БД не возникает.
#
# Использование:
#   maintenance_lock.sh acquire "purpose" [ttl_sec=7200]   # создать lock (ошибка, если живой уже есть)
#   maintenance_lock.sh release                            # снять свой lock
#   maintenance_lock.sh release --force                    # снять чужой (админ-действие)
#   maintenance_lock.sh status                             # показать состояние (без секретов)
#
# Формат lock-файла: pid=NNN / expiry=EPOCH / purpose=TEXT (никаких секретов).
# Держатель lock — ПРОЦЕСС-ИНИЦИАТОР обслуживания (PPID вызывающего; можно
# переопределить MC_MAINT_HOLDER_PID). Пока он жив и expiry не истёк, bootstrap
# откладывает старт backend. Протухший (expiry в прошлом) или осиротевший
# (инициатор умер) lock при acquire заменяется; bootstrap снимает его автоматически.
# Использование: вызывайте acquire/release ИЗ процесса обслуживания (или его
# обёртки), чтобы pid-держатель был жив всё время операции.
#
# Коды выхода: 0 успех/свободно; 2 занято живым lock; 3 ошибка использования; 10 внутренняя ошибка.
# ============================================================================
set -euo pipefail

BACKEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
LOCK_FILE="$BACKEND_DIR/data/maintenance.lock"

now() { date +%s; }
holder_pid() { echo "${MC_MAINT_HOLDER_PID:-$PPID}"; }
holder_alive() {
  local pid="$1"
  [ -n "$pid" ] && ps -p "$pid" -o comm= >/dev/null 2>&1
}
lock_state() {
  # prints: <state> <pid> <expiry> <purpose>; state ∈ free|fresh|stale|orphan|malformed
  [ -f "$LOCK_FILE" ] || { echo "free - - -"; return 0; }
  local pid exp purpose
  pid="$(sed -n 's/^pid=//p' "$LOCK_FILE" | head -1)"
  exp="$(sed -n 's/^expiry=//p' "$LOCK_FILE" | head -1)"
  purpose="$(sed -n 's/^purpose=//p' "$LOCK_FILE" | head -1)"
  if [ -z "$pid" ] || [ -z "$exp" ]; then echo "malformed - - -"; return 0; fi
  if [ "$(now)" -lt "$exp" ]; then
    if holder_alive "$pid"; then echo "fresh $pid $exp ${purpose:--}"; else echo "orphan $pid $exp ${purpose:--}"; fi
  else
    echo "stale $pid $exp ${purpose:--}"
  fi
}

cmd="${1:-}"; [ -n "$cmd" ] || { echo "usage: $0 acquire|release|status [args]" >&2; exit 3; }

case "$cmd" in
  acquire)
    purpose="${2:-maintenance}"; ttl="${3:-7200}"
    case "$ttl" in (*[!0-9]*|'') echo "ttl must be integer seconds" >&2; exit 3;; esac
    state="$(lock_state)"; s="${state%% *}"
    if [ "$s" = "fresh" ]; then
      echo "REFUSED: живой maintenance-lock уже держит pid=$(echo "$state" | awk '{print $2}') до $(echo "$state" | awk '{print $3}') — обслуживание уже идёт" >&2
      exit 2
    fi
    if [ "$s" != "free" ]; then
      echo "NOTE: заменяю $s lock ($(echo "$state" | awk '{print $2,$3,$4}'))" >&2
      rm -f "$LOCK_FILE"
    fi
    mkdir -p "$(dirname "$LOCK_FILE")"
    new_exp=$(( $(now) + ttl ))
    HP="$(holder_pid)"
    # атомарное создание: noclobber — два параллельных acquire не создадут два lock
    if (set -o noclobber; { echo "pid=$HP"; echo "expiry=$new_exp"; echo "purpose=$purpose"; } > "$LOCK_FILE") 2>/dev/null; then
      chmod 600 "$LOCK_FILE"
      echo "ACQUIRED: maintenance.lock holder_pid=$HP expiry=$new_exp purpose=$purpose (backend bootstrap теперь отложен, exit 11)"
    else
      echo "REFUSED: lock создан параллельным acquire" >&2
      exit 2
    fi
    ;;
  release)
    [ -f "$LOCK_FILE" ] || { echo "release: lock отсутствует (free)"; exit 0; }
    state="$(lock_state)"; s="${state%% *}"; lpid="$(echo "$state" | awk '{print $2}')"
    if [ "${2:-}" = "--force" ] || [ "$lpid" = "$(holder_pid)" ]; then
      rm -f "$LOCK_FILE"
      echo "RELEASED: maintenance.lock снят (holder=$lpid, state=$s, by=$([ "${2:-}" = "--force" ] && echo force || echo owner))"
    else
      echo "REFUSED: lock держит другой процесс (pid=$lpid); используйте release --force при необходимости" >&2
      exit 2
    fi
    ;;
  status)
    state="$(lock_state)"
    echo "maintenance.lock: $state (path=$LOCK_FILE)"
    case "${state%% *}" in
      free) exit 0 ;;
      fresh) exit 2 ;;
      *) exit 0 ;;
    esac
    ;;
  *)
    echo "unknown command: $cmd" >&2
    exit 3
    ;;
esac
