#!/bin/bash
# MODULCONTROL — DEMO ENTRYPOINT (W17-RUNTIME-RECOVERY, 20.11.2026).
# Живое демо для ЛК: disposable demo-контур в ШТАТНОМ demo-режиме продукта
# (development + seed_on_start — полный сценарий «Северный завод» на пустой БД).
#
#   scripts/start_demo.sh start     — запустить backend (foreground exec; для
#                                     supervisor-спавна как потомка Next.js)
#   scripts/start_demo.sh check     — только проверки (exit 0/2), без запуска
#
# АВТО-СБРОС (DEMO_RESET_ON_START=1 в demo.env): disposable-контур — при КАЖДОМ
# старте demo-БД (файл + wal/shm) и содержимое demo-storage очищаются, затем
# демо-сценарий пересидируется ДО bind-а порта (тот же init_db + sync_rbac +
# seed_if_empty, что и в lifespan приложения). Демо-изменения не переживают
# рестарт контура; пути жёстко ограничены /tmp/my-project/demo-live/
# (governed/pilot пары не затрагиваются).
#
# ============================================================================
# DEMO-GATE (DEMO-CONCURRENCY, 20.11.2026): атомарная последовательность
#   PY-ENV → CHECK → LOCK → [RESET → SEED] → START → HEALTHY
# под ЭКСКЛЮЗИВНОЙ блокировкой demo-runtime (flock на <DB>.runtime.lock,
# per-пара DB+storage: у negtests/других env-файлов свой lock).
#
# PY-ENV (инцидент 20.11.2026 ~15:18, рестарт песочницы): рестарт песочницы
# сбрасывает pip-пакеты /home/z/.venv (инцидент 11.10.2026). Governed
# bootstrap.sh восстанавливает окружение (его гарантии 1-3); demo-launcher НЕ
# умел — и проиграл гонку восстановления: supervisor спавнил ОБОИХ
# одновременно, bootstrap ещё ставил пакеты, demo уже выполнил DEMO-RESET
# (demo-БД удалена!) и упал на seed с ModuleNotFoundError: sqlalchemy.
# Контур остался мёртвым (502 на CTA лендинга) до следующей попытки.
# Теперь ДО любых действий gate: проверка/восстановление venv и критичных
# зависимостей ПОД flock ${VENV_DIR}.lock (сериализация с bootstrap.sh,
# исключена параллельная pip install в один venv). Отсутствие зависимостей
# = отказ (exit 8) ДО RESET — demo-БД не трогается (fail-closed).
#
# Проблема, которую закрывает gate: supervisor спавнит launcher при недоступном
# health (:3014). Транзиентный сбой health-check при ЖИВОМ backend (или второй
# Next.js-процесс после рестарта dev-сервера) без gate приводил бы к rm БД
# ПОД работающим uvicorn'ом (потеря данных demo-контура на лету).
#
# Гарантии gate (fail-closed):
#   CHECK  — существующий healthy demo backend (:PORT, ответ health со
#            "status":"HEALTHY") до ЛЮБОЙ очистки: REUSE (exit 0, reset не
#            выполняется, данные не трогаются);
#   LOCK   — эксклюзивный flock; второй конкурентный запуск ЖДЁТ holder'а,
#            опрашивая health: backend поднялся → REUSE; lock не освободился
#            за MC_DEMO_LOCK_WAIT_SECONDS (180) → отказ (exit 6);
#   HOLDER — содержимое lock-файла проверяется против /proc: живой PID
#            demo-runtime (uvicorn app.main:app / start_demo.sh с cwd backend)
#            = отказ reset (exit 3); живой ЧУЖОЙ PID (PID-reuse/сквоттер) =
#            отказ (exit 4); мёртвый PID = протухший маркер, восстановление;
#            нечитаемый/мусорный PID при свободном flock + health/порт молчат =
#            задокументированное восстановление с перезаписью (безопасность
#            обеспечивают независимые пробы health/flock/порта, не содержимое);
#   PORT   — LISTEN-сокет на demo-порту без health = отказ (exit 5): живой
#            процесс занимает порт, reset запрещён. bind-конфликт НЕ является
#            механизмом безопасности — reset отклоняется ДО любых rm.
#   START  — exec uvicorn НАСЛЕДУЕТ fd 9 (flock не закрывается exec'ом —
#            поведение bash проверено): ЖИВОЙ demo backend ДЕРЖИТ lock всю
#            свою жизнь ⇒ «backend жив ⇒ lock занят» — инвариант; здоровый
#            backend никогда не будет пересажен конкурентным запуском;
#   SEED-FAIL — падение сидирования = закрытие fd = авторазблокировка lock
#            следующим ждущим (самовосстановление без ручного снятия).
#
# pid живого demo-runtime проверяется по cmdline + cwd (/proc/<pid>): PID-reuse
# чужим процессом не проходит проверку принадлежности.
# ============================================================================
#
# Отличие от governed bootstrap.sh: governed launcher жёстко fail-closed на
# секретах PolarFS /home/user_skills и дефолтит WRITE_LOCKDOWN=1 (заморозка
# governed-контура по решению владельца, W16.6). Demo-контур — отдельная
# disposable пара DB+storage на PolarFS (/tmp/my-project/demo-live/) со своими
# секретами; записи РАЗРЕШЕНЫ (MODULCONTROL_WRITE_LOCKDOWN=0 в demo.env — явное
# решение, demo-режим продукта; governed-пара не затрагивается).
#
# Гейты (fail-fast):
#   - demo.env существует (600), иначе отказ;
#   - DATABASE_URL только внутри /tmp/my-project/demo-live/ (защита от
#     случайного указания governed/боевой БД);
#   - MODULCONTROL_ENVIRONMENT=development (production-режим здесь запрещён);
#   - секреты заданы и не равны публичному дефолту;
#   - CORS не «*» и задан явно;
#   - MC_DEBUG/MC_ALLOW_RELOAD запрещены.
#
# Порты: governed :3010 (bootstrap.sh), pilot :3012 (start_pilot.sh),
#        demo :3014 (этот launcher). Управляется supervisor'ом Next.js
#        (src/lib/backend-supervisor.ts: ensureDemoBackend, self-heal proxy).
set -u
cd "$(dirname "$0")/.."

CMD="${1:-start}"
# Литеральная форма `start_demo.sh start ...`: подкоманда не должна протекать в
# аргументы uvicorn (exec ... "$@"); supervisor-спавн ($1=--host) не затрагивается.
[ "${1:-}" = "start" ] && shift
HOST="${MC_DEMO_HOST:-127.0.0.1}"
PORT="${MC_DEMO_PORT:-3014}"
DEMO_ENV_FILE="${MC_DEMO_ENV_FILE:-/tmp/my-project/demo-live/demo.env}"
PY="/home/z/.venv/bin/python3"
[ -x "$PY" ] || PY="$(command -v python3)"

fail() { echo "[mc-demo] REFUSED: $*" >&2; exit 2; }
log()  { echo "[mc-demo] $*" >&2; }
# Отказ DEMO-GATE с различимым кодом (2=валидация env; 3/4/5/6/7 — gate,
# 8=PY-ENV (venv/зависимости), см. шапку)
refuse() { echo "[mc-demo] DEMO-GATE REFUSED (exit=$1): $2" >&2; exit "$1"; }

[ -r "$DEMO_ENV_FILE" ] || fail "demo.env не найден/не читается: $DEMO_ENV_FILE (создайте на PolarFS, chmod 600; см. W17-DEMO-CONTOUR)"
set -a
. "$DEMO_ENV_FILE"
set +a

[ "${MODULCONTROL_ENVIRONMENT:-}" = "development" ] || \
  fail "MODULCONTROL_ENVIRONMENT='${MODULCONTROL_ENVIRONMENT:-<unset>}' — demo-контур запускается ТОЛЬКО в development demo-режиме (production — это start_pilot.sh)"
[ -n "${MC_JWT_SECRET:-}" ] || fail "MC_JWT_SECRET не задан в $DEMO_ENV_FILE"
[ -n "${MC_FERNET_KEY:-}" ] || fail "MC_FERNET_KEY не задан в $DEMO_ENV_FILE"
[ "${MC_JWT_SECRET}" != "change-me-in-production-modulcontrol" ] || fail "MC_JWT_SECRET = публичный дефолт"
[ "${MC_FERNET_KEY}" != "change-me-in-production-modulcontrol" ] || fail "MC_FERNET_KEY = публичный дефолт"
[ "${MC_JWT_SECRET}" != "${MC_FERNET_KEY}" ] || fail "MC_JWT_SECRET = MC_FERNET_KEY — один ключ на две роли запрещён"
[ "${MODULCONTROL_CORS_ORIGINS:-}" != "*" ] || fail "MODULCONTROL_CORS_ORIGINS='*' запрещён (нужен явный allowlist)"
[ -n "${MODULCONTROL_CORS_ORIGINS:-}" ] || fail "MODULCONTROL_CORS_ORIGINS не задан (нужен явный allowlist)"
[ "${MC_DEBUG:-false}" != "true" ] || fail "MC_DEBUG=true запрещён"
[ "${MC_ALLOW_RELOAD:-false}" != "true" ] || fail "MC_ALLOW_RELOAD=true (uvicorn --reload) запрещён"
[ "${MODULCONTROL_WRITE_LOCKDOWN:-1}" = "0" ] || \
  log "WARNING: WRITE_LOCKDOWN='${MODULCONTROL_WRITE_LOCKDOWN:-<unset>}' — demo-контур ожидаемо работает с записями (=0); login/demo POST при активном lockdown отклоняются"

# DATABASE_URL: только внутри demo-области PolarFS (fail-closed против
# случайного указания governed/боевой БД)
case "${DATABASE_URL:-}" in
  sqlite+aiosqlite:////tmp/my-project/demo-live/*) : ;;
  *)
    fail "DATABASE_URL='${DATABASE_URL:-<unset>}' — demo-контур разрешает БД только под /tmp/my-project/demo-live/ (защита governed/боевых данных)"
    ;;
esac
DB_FILE="/${DATABASE_URL#sqlite+aiosqlite:////}"
if [ ! -f "$DB_FILE" ]; then
  log "demo-БД отсутствует ($DB_FILE) — будет создана при старте (init_db) и засеяна полным demo-сценарием (seed_on_start=true); это ШТАТНОЕ поведение demo-режима"
fi

# ============================================================================
# DEMO-GATE: CHECK → LOCK → HOLDER/PORT-проверки (см. шапку). Только для
# реального запуска (CMD != check: check — чистая валидация без запуска).
# ============================================================================
DEMO_HEALTH_URL="http://127.0.0.1:${PORT}/health"

# Идентичность + здоровье demo-контура: HTTP 200 И фирменная форма health
# MODULCONTROL ("status":"HEALTHY") — защита от REUSE чужого сервиса на порту.
demo_healthy() {
  curl -sf -m 2 "$DEMO_HEALTH_URL" 2>/dev/null | grep -q '"status":"HEALTHY"'
}

# Принадлежность PID именно demo-runtime: cmdline (uvicorn app.main:app или
# этот launcher) И рабочий каталог = корень backend (launcher делает cd,
# uvicorn наследует). Чужой процесс на том же PID (reuse) не пройдёт.
pid_is_demo_runtime() {
  local pid="$1" cmd cwd
  [ -n "$pid" ] || return 1
  case "$pid" in *[!0-9]*) return 1 ;; esac
  [ -r "/proc/$pid/cmdline" ] || return 1
  cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)" || return 1
  cwd="$(readlink "/proc/$pid/cwd" 2>/dev/null)" || return 1
  [ "$cwd" = "$PWD" ] || return 1
  case "$cmd" in
    *uvicorn*app.main:app*|*start_demo.sh*) return 0 ;;
    *) return 1 ;;
  esac
}

# LISTEN-сокет на demo-порту (локальный адрес всегда заканчивается :PORT)
port_listening() {
  command -v ss >/dev/null 2>&1 || return 1
  ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${PORT}\$"
}

write_lock_state() {
  printf 'state=%s\npid=%s\nstarted=%s\ncontour=demo-runtime\nport=%s\n' \
    "$1" "$2" "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$PORT" > "$LOCK_FILE"
}

if [ "$CMD" != "check" ]; then
  # ==========================================================================
  # PY-ENV: dependency-gate ДО любых действий gate (см. шапку, инцидент
  # 20.11.2026). Образец — bootstrap.sh §1-3 (гарантии 1-3 governed): только
  # venv-интерпретатор (молчаливый fallback на системный python3 выше
  # перекрывается), venv при отсутствии — штатное восстановление, критичные
  # импорты → восстановление из requirements.txt под flock ${VENV_DIR}.lock
  # → контрольная проверка. Список импортов синхронизирован с
  # CRITICAL_IMPORTS bootstrap.sh.
  # ==========================================================================
  PYENV_VENV_DIR="${MC_DEMO_VENV_DIR:-/home/z/.venv}"
  PYENV_PY="$PYENV_VENV_DIR/bin/python3"
  PYENV_LOCK="${PYENV_VENV_DIR}.lock"
  PYENV_REQUIREMENTS="${MC_DEMO_REQUIREMENTS_FILE:-$PWD/requirements.txt}"
  PYENV_IMPORTS="sqlalchemy,aiosqlite,uvicorn,pydantic_settings,multipart,openpyxl,docx,pypdf,jwt,httpx"
  pyenv_log() { echo "[mc-demo] PY-ENV: $*" >&2; }

  # venv-lock (тот же файл, что у bootstrap.sh: ${VENV_DIR}.lock) — сериализация
  # с его pip-восстановлением. fd 8; закрытие ДО exec uvicorn (backend не должен
  # держать venv-lock всю жизнь — иначе bootstrap при следующем рестарте ждёт).
  # Открытие fd с предварительной проверкой записи: неудачный `exec 8<>file`
  # завершает оболочку немедленно (как и для fd 9 ниже).
  PYENV_HAS_LOCK=0
  if command -v flock >/dev/null 2>&1; then
    if touch "$PYENV_LOCK" 2>/dev/null && [ -w "$PYENV_LOCK" ]; then
      exec 8<>"$PYENV_LOCK"
      PYENV_LOCK_WAIT_LIMIT="${MC_DEMO_VENV_LOCK_WAIT_SECONDS:-180}"
      PYENV_WAITED=0
      while ! flock -n 8; do
        if [ "$PYENV_WAITED" -ge "$PYENV_LOCK_WAIT_LIMIT" ]; then
          refuse 8 "venv-lock $PYENV_LOCK не освободился за ${PYENV_LOCK_WAIT_LIMIT}s — восстановление зависимостей не подтверждено, запуск отменён ДО любых reset-действий (fail-closed; следующая попытка supervisor'а повторит запуск)"
        fi
        sleep 1
        PYENV_WAITED=$((PYENV_WAITED + 1))
      done
      if [ "$PYENV_WAITED" -gt 0 ]; then
        pyenv_log "venv-lock получен после ${PYENV_WAITED}s ожидания (bootstrap восстанавливал окружение)"
      fi
      PYENV_HAS_LOCK=1
    else
      pyenv_log "WARNING: lock-файл $PYENV_LOCK недоступен для записи — восстановление без блокировки (риск параллельного pip install, как и WARNING bootstrap.sh)"
    fi
  else
    pyenv_log "WARNING: flock недоступен — восстановление без блокировки"
  fi

  # Интерпретатор: только venv (bootstrap §2; случайное окружение не принимается
  # молча). Отсутствие venv (рестарт песочницы стирает и его) = штатное
  # восстановление, не молчаливый отказ.
  if [ ! -x "$PYENV_PY" ]; then
    pyenv_log "venv python отсутствует ($PYENV_PY) — штатное восстановление venv..."
    if command -v uv >/dev/null 2>&1; then
      uv venv --seed "$PYENV_VENV_DIR" || fail "PY-ENV: uv venv --seed $PYENV_VENV_DIR не удался"
    else
      PYENV_BASE_PY="$(command -v python3 || true)"
      [ -n "$PYENV_BASE_PY" ] || fail "PY-ENV: не найден ни $PYENV_PY, ни uv, ни системный python3"
      "$PYENV_BASE_PY" -m venv "$PYENV_VENV_DIR" || fail "PY-ENV: python3 -m venv $PYENV_VENV_DIR не удался"
    fi
    [ -x "$PYENV_PY" ] || refuse 8 "venv создан, но интерпретатор $PYENV_PY не появился (fail-closed)"
    pyenv_log "venv создан заново: $PYENV_PY"
  fi

  "$PYENV_PY" - "$PYENV_VENV_DIR" <<'PYEOF' || refuse 8 "интерпретатор $PYENV_PY не принадлежит venv $PYENV_VENV_DIR (случайное окружение не принимается молча; fail-closed)"
import os, sys
venv = os.path.realpath(sys.argv[1])
prefix = os.path.realpath(sys.prefix)
sys.exit(0 if prefix == venv else 1)
PYEOF

  "$PYENV_PY" -m pip --version >/dev/null 2>&1 || refuse 8 "pip недоступен в $PYENV_PY (venv без seed?) — восстановление зависимостей невозможно (fail-closed)"

  pyenv_deps_ok() { "$PYENV_PY" -c "import $PYENV_IMPORTS" >/dev/null 2>&1; }
  if pyenv_deps_ok; then
    pyenv_log "критичные зависимости на месте (контрольные импорты пройдены)"
  else
    [ -f "$PYENV_REQUIREMENTS" ] || refuse 8 "requirements не найден: $PYENV_REQUIREMENTS — восстановление зависимостей невозможно (fail-closed; запуск отменён ДО reset, demo-БД не тронута)"
    pyenv_log "критичные зависимости отсутствуют (рестарт песочницы?) — восстановление из requirements.txt (без обновлений; сериализовано venv-lock с bootstrap.sh)..."
    "$PYENV_PY" -m pip install --no-input --disable-pip-version-check -r "$PYENV_REQUIREMENTS" \
      || refuse 8 "pip install завершился ошибкой (сеть/пакеты/конфликт версий). Запуск отменён ДО reset: не выдаём ложный статус работающего контура, demo-БД не тронута (fail-closed)"
    pyenv_deps_ok || refuse 8 "после установки критичные импорты по-прежнему недоступны (конфликт зависимостей?) — запуск отменён ДО reset (fail-closed)"
    "$PYENV_PY" -m pip check >/dev/null 2>&1 || refuse 8 "pip check обнаружил несовместимые зависимости — запуск отменён ДО reset (fail-closed)"
    pyenv_log "зависимости восстановлены и проверены (импорты + pip check)"
  fi

  if [ "$PYENV_HAS_LOCK" = "1" ]; then
    flock -u 8
    exec 8>&-
  fi
  # Весь launcher далее работает ТОЛЬКО на venv-интерпретаторе (перекрывает
  # ранний молчаливый fallback PY="$(command -v python3)" при отсутствующем
  # venv — источник рассинхрона окружения seed/uvicorn).
  PY="$PYENV_PY"

  # --- CHECK: существующий healthy demo backend до ЛЮБОЙ очистки ---
  if demo_healthy || { sleep 1; demo_healthy; }; then
    log "DEMO-GATE CHECK: существующий healthy demo backend :${PORT} — REUSE (reset/seed не выполнялись, данные не тронуты)"
    exit 0
  fi

  # --- LOCK: эксклюзивная блокировка demo-runtime этой пары DB+storage ---
  LOCK_FILE="${DB_FILE}.runtime.lock"
  if ! command -v flock >/dev/null 2>&1; then
    refuse 7 "flock недоступен — конкурентная защита reset невозможна, запуск отменён (fail-closed)"
  fi
  mkdir -p "$(dirname "$LOCK_FILE")" 2>/dev/null
  # Проверка доступности lock-файла ДО exec-редиректа (неудачный `exec 9>file`
  # без команды завершает оболочку немедленно, не дав выполнить fail-closed
  # отказ). ВАЖНО: файл НЕ трункируется (`touch`/`<>`) — holder-маркер
  # (state/pid) пишется ПОСЛЕДНИМ holder'ом и читается ниже после flock.
  touch "$LOCK_FILE" 2>/dev/null || refuse 7 "не удалось создать lock-файл $LOCK_FILE — эксклюзивность не гарантирована (fail-closed)"
  if [ ! -w "$LOCK_FILE" ] || [ ! -w "$(dirname "$LOCK_FILE")" ]; then
    refuse 7 "lock-файл $LOCK_FILE недоступен для записи — эксклюзивность не гарантирована (fail-closed)"
  fi
  # <> = открытие read-write БЕЗ truncation: маркер holder'а сохраняется
  exec 9<>"$LOCK_FILE"
  LOCK_WAIT_LIMIT="${MC_DEMO_LOCK_WAIT_SECONDS:-180}"
  LOCK_WAITED=0
  while ! flock -n 9; do
    # Второй supervisor-запрос: ждём первый, опрашивая health — backend
    # поднялся → REUSE (здоровый backend не пересаживается).
    if demo_healthy; then
      log "DEMO-GATE LOCK: backend :${PORT} поднялся во время ожидания lock — REUSE (данные не тронуты)"
      exit 0
    fi
    if [ "$LOCK_WAITED" -ge "$LOCK_WAIT_LIMIT" ]; then
      refuse 6 "lock $LOCK_FILE не освободился за ${LOCK_WAIT_LIMIT}s — конкурентный reset/seed не подтверждён (fail-closed)"
    fi
    sleep 1
    LOCK_WAITED=$((LOCK_WAITED + 1))
  done
  if [ "$LOCK_WAITED" -gt 0 ]; then
    log "DEMO-GATE LOCK: lock получен после ${LOCK_WAITED}s ожидания (предыдущий holder завершился)"
  fi

  # --- HOLDER-STATE: принадлежность PID именно demo-runtime (fail-closed) ---
  LOCK_PID="$(sed -n 's/^pid=//p' "$LOCK_FILE" 2>/dev/null | head -1)"
  if [ -n "$LOCK_PID" ]; then
    if kill -0 "$LOCK_PID" 2>/dev/null; then
      if pid_is_demo_runtime "$LOCK_PID"; then
        refuse 3 "holder lock-файла жив и является demo-runtime (pid=${LOCK_PID}), но health :${PORT} не отвечает — работающий процесс не пересаживается: reset запрещён (fail-closed; повтор после завершения/остановки pid)"
      fi
      refuse 4 "holder lock-файла жив, но НЕ demo-runtime (pid=${LOCK_PID}, PID-reuse/чужой процесс?) — состояние блокировки некорректно, reset запрещён (fail-closed)"
    fi
    log "DEMO-GATE HOLDER: протухший маркер lock (pid=${LOCK_PID} не жив) — flock свободен, продолжаю (безопасность обеспечивают независимые пробы health/flock/порта)"
  fi

  # --- PORT: слушатель на demo-порту без health = живой процесс, reset запрещён.
  # bind-конфликт НЕ используется как механизм безопасности — отказ ДО rm.
  if port_listening; then
    refuse 5 "порт :${PORT} занят LISTEN-сокетом, но health не отвечает — живой процесс занимает demo-контур, reset запрещён (fail-closed)"
  fi

  # --- RESET (только DEMO_RESET_ON_START=1; disposable demo-live) ---
  if [ "${DEMO_RESET_ON_START:-0}" = "1" ]; then
    write_lock_state "resetting" "$$"
    log "DEMO-RESET: очистка disposable demo-БД и demo-storage перед стартом"
    rm -f "$DB_FILE" "$DB_FILE-wal" "$DB_FILE-shm"
    if [ -n "${MODULCONTROL_STORAGE_DIR:-}" ]; then
      case "$MODULCONTROL_STORAGE_DIR" in
        /tmp/my-project/demo-live/*)
          find "$MODULCONTROL_STORAGE_DIR" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
          ;;
        *)
          log "DEMO-RESET: storage вне demo-live (${MODULCONTROL_STORAGE_DIR}) — не трогаю"
          ;;
      esac
    fi
    log "DEMO-RESET: пересидирование demo-сценария до bind-а порта (init_db + sync_rbac + seed_if_empty)"
    RESET_LOG=$(mktemp)
    if ! "$PY" -c "
import asyncio
from app.core.db import SessionLocal, init_db
from app.seed.bootstrap import seed_if_empty, sync_rbac

async def main():
    await init_db()
    async with SessionLocal() as session:
        await sync_rbac(session)
        await seed_if_empty(session)
    print('DEMO-SEED-OK')

asyncio.run(main())
" >"$RESET_LOG" 2>&1; then
      cat "$RESET_LOG" >&2; rm -f "$RESET_LOG"
      fail "DEMO-RESET: сидирование упало — запуск отменён (fail-closed; lock авторазблокируется закрытием fd)"
    fi
    grep -q "DEMO-SEED-OK" "$RESET_LOG" || { cat "$RESET_LOG" >&2; rm -f "$RESET_LOG"; fail "DEMO-RESET: сидирование не подтверждено (DEMO-SEED-OK отсутствует)"; }
    tail -1 "$RESET_LOG" >&2
    rm -f "$RESET_LOG"
    log "DEMO-RESET: demo-БД готова — uvicorn стартует на пересидированной БД"
  fi

  # --- START: exec uvicorn НАСЛЕДУЕТ fd 9 (flock не закрывается exec —
  # поведение bash проверено): живой backend держит lock всю свою жизнь.
  write_lock_state "running" "$$"
  log "DEMO-GATE START: exec uvicorn :${PORT} (flock наследуется — backend держит lock всю жизнь)"
fi

# Контрольные импорты приложения (как в bootstrap §5)
"$PY" -c "import app.main" || fail "импорт app.main упал — traceback выше"

log "demo contour: env=$DEMO_ENV_FILE db=$DB_FILE storage=${MODULCONTROL_STORAGE_DIR:-<unset>}"
log "запуск: $PY -m uvicorn app.main:app --host $HOST --port $PORT"

if [ "$CMD" = "check" ]; then
  log "CHECK-OK: все проверки пройдены (запуск не выполнялся)"
  exit 0
fi

exec "$PY" -m uvicorn app.main:app --host "$HOST" --port "$PORT" \
  --timeout-graceful-shutdown 15 "$@"
