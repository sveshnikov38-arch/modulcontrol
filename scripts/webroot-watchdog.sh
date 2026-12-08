#!/bin/bash
# W16 web-root exposure auto-containment watchdog.
#
# Область сдерживания — СТРОГО только три артефакта экспозиции W16 внутри
# /home/z/my-project/public/downloads/ (см. W16_PUBLIC_ACCESS_CONTAINMENT.md):
#   MODULCONTROL_FULL_20261108_b13d4fb.tar.gz
#   MODULCONTROL_FULL_20261108_b13d4fb.tar.gz.manifest.txt
#   index.html
# Правила:
#   - удаляются ТОЛЬКО эти три файла по явным полным путям;
#   - каталог public/downloads снимается ТОЛЬКО если стал пуст;
#   - /home/sync, /home/sync/public-store, /home/sync/moved-from-root,
#     /home/user_skills и всё остальное — НИКОГДА не затрагиваются;
#   - один экземпляр (flock на watchdog.lock; второй запуск просто выходит).
set -u
EV_DIR="/home/z/security-evidence-w16"
LOG_DIR="$EV_DIR/logs"
WATCH_DIR="/home/z/my-project/public/downloads"
TARGETS=(
  "MODULCONTROL_FULL_20261108_b13d4fb.tar.gz"
  "MODULCONTROL_FULL_20261108_b13d4fb.tar.gz.manifest.txt"
  "index.html"
)
mkdir -p "$LOG_DIR" || exit 1
# ВАЖНО: redirection-only exec БЕЗ `||`-fallback — `exec fd>file || ...` под
# bash -x/отладкой форкает subshell и зависает в do_wait (наблюдение
# 20.11.2026); mkdir -p выше гарантирует каталог. Неудача открытия = смерть
# оболочки (fail-closed; cron при следующем запуске повторит).
exec 9>"$EV_DIR/watchdog.lock"
flock -n 9 || exit 0
log() { printf '%s %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*" >> "$LOG_DIR/watchdog.log"; }
log "watchdog started (pid $$, scope: $WATCH_DIR + 3 named artifacts only)"
while true; do
  for t in "${TARGETS[@]}"; do
    f="$WATCH_DIR/$t"
    if [ -e "$f" ]; then
      rm -f -- "$f" && log "CONTAINED: removed $f"
    fi
  done
  if [ -d "$WATCH_DIR" ] && [ -z "$(ls -A "$WATCH_DIR" 2>/dev/null)" ]; then
    rmdir "$WATCH_DIR" 2>/dev/null && log "rmdir $WATCH_DIR (пуст)"
  fi
  # 9>&-: ребёнок НЕ наследует lock-fd — иначе осиротевший после смерти bash
  # sleep удерживал бы flock и молча блокировал все новые экземпляры
  # (наблюдение 20.11.2026: orphan sleep 30 с fd 9 держал lock после
  # reaper-убийства родителя).
  sleep 30 9>&-
done
