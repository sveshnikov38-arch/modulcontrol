#!/bin/bash
# Быстрый подъём фронтенда MODULCONTROL (когда dev-цепочка мертва).
# Запускать в ФИНАЛЬНОМ tool-call хода агента — песочница убивает процессы
# на границах tool-call'ов (см. runbook §13).
set -u
cd /home/z/my-project
H=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1:3000/ 2>/dev/null)
if [ "$H" = "200" ]; then echo "frontend already UP"; exit 0; fi
[ -f dev.log ] && cp dev.log "dev.log.saved-$(date +%Y%m%d-%H%M%S).log" 2>/dev/null
nohup bun run dev </dev/null >/dev/null 2>&1 &
disown
for i in $(seq 1 40); do
  sleep 2
  H=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1:3000/ 2>/dev/null)
  if [ "$H" = "200" ]; then echo "frontend UP (http 200) after ~$((i*2))s"; exit 0; fi
done
echo "frontend FAILED to come up"; tail -5 dev.log 2>/dev/null; exit 1
