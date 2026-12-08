#!/bin/bash
# ============================================================================
# MODULCONTROL — ИЗОЛИРОВАННЫЙ ТЕСТОВЫЙ bootstrap (TEST-ONLY, runbook §21).
# НЕ ЯВЛЯЕТСЯ боевой точкой запуска: ни supervisor, ни dev.sh, ни start.sh, ни
# восстановление repo.tar этот файл НЕ вызывают (проверено wiring-тестом §21).
#
# Назначение: единственное место, где допускается переопределение источника
# секретов (MC_SECRETS_FILE) — для изолированных тестов загрузочной цепочки на
# синтетических ключах. Боевой bootstrap.sh тестового режима НЕ ИМЕЕТ (§21):
# MC_BOOT_ISOLATED_TEST там = fail-closed отказ.
#
# НЕЗАВИСИМЫЕ УСЛОВИЯ ИЗОЛЯЦИИ (каждое проверяется отдельно, все обязательны):
#   IA. Явный флаг: MC_BOOT_ISOLATED_TEST должен быть ровно "1" (отсутствие/0
#       = отказ — файл нельзя запустить случайно в боевом стиле).
#   IB. Явный тестовый файл секретов: MC_SECRETS_FILE обязателен (пустой/unset
#       = отказ).
#   IC. Файл секретов НЕ является боевым: запрещены защищённый PolarFS-файл,
#       ЛЮБОЙ файл внутри защищённого каталога /home/user_skills/modulcontrol-
#       secrets/ и легаси-ossfs путь (realpath-сравнение). Боевые секреты в
#       тесты не попадают.
#   ID. Явная изолированная БД: DATABASE_URL обязателен и должен быть sqlite;
#       sqlite-файл БД НЕ является рабочей БД и не лежит в рабочем data/ каталоге
#       backend (realpath-сравнение). Рабочая БД недоступна тестам на запись.
#   IE. Боевой порт 3010 запрещён в аргументах uvicorn (тестовый инстанс не
#       занимает и не имитирует боевой backend).
#   IF. Проверки ключей идентичны боевым и НЕ ослаблены: непустые; JWT ≠
#       публичный дефолт; FERNET ≠ публичный дефолт; JWT ≠ FERNET.
#   IG. Ambient MC_JWT_SECRET/MC_FERNET_KEY сбрасываются перед загрузкой файла
#       (ключи только из тестового файла; смешивание исключено).
#   IH. Maintenance-lock проверяется так же, как в боевом bootstrap (lock-файл
#       — в data/ каталоге ЭТОЙ копии, у стенда он свой).
#
# Допустимые тестовые переменные: MC_VENV_DIR / MC_REQUIREMENTS_FILE /
# MC_BOOTSTRAP_SKIP_DB_CHECK / MC_BOOTSTRAP_DRY_RUN.
# Запуск НЕ в DRY_RUN поднимает реальный uvicorn — использовать только на
# стенде с изолированной БД и неп боевого порта.
# ============================================================================
set -euo pipefail

log()  { echo "[mc-bootstrap-test] $*" >&2; }
fail() { log "FATAL: $*"; exit 10; }

# --- 0. G-1.1 (15.10.2026): санитизация окружения тестовой точки входа ---
# Унаследованное (ambient) разрешение live storage MODULCONTROL_LIVE_MODE
# структурно НЕ доходит до дочерних процессов тестового стенда: разрешение
# live storage выдаёт ТОЛЬКО боевой bootstrap.sh (до exec uvicorn). Переменная
# удаляется до контрольного импорта app.main и до запуска uvicorn — тестовый
# инстанс в любом окружении остаётся без live-разрешения (гарды maintenance
# отказывают на live-путях; сценарии S17 regression_storage_isolation).
unset MODULCONTROL_LIVE_MODE 2>/dev/null || true

BACKEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$BACKEND_DIR"

VENV_DIR="${MC_VENV_DIR:-/home/z/.venv}"
REQUIREMENTS="${MC_REQUIREMENTS_FILE:-$BACKEND_DIR/requirements.txt}"
CANONICAL_DB_URL="sqlite+aiosqlite:////home/z/my-project/mini-services/modulcontrol-backend/data/modulcontrol.db"
DATABASE_URL="${DATABASE_URL:-}"
DRY_RUN="${MC_BOOTSTRAP_DRY_RUN:-0}"

# Защищённые боевые объекты (НЕ для тестов; realpath-сравнение ниже).
SECRETS_PFS="/home/user_skills/modulcontrol-secrets/modulcontrol-secrets.env"
SECRETS_PFS_DIR="/home/user_skills/modulcontrol-secrets"
SECRETS_LEGACY_OSS="/home/sync/modulcontrol-secrets.env"
PROTECTED_DB="/home/z/my-project/mini-services/modulcontrol-backend/data/modulcontrol.db"
PROTECTED_DATA_DIR="/home/z/my-project/mini-services/modulcontrol-backend/data"

# --- 0. Гард IE: боевой порт 3010 запрещён (пара --port 3010 и форма =) ---
case " $* " in
  *" --port 3010 "*|*" --port=3010 "*)
    fail "боевой порт 3010 запрещён в тестовом режиме (гард IE, §21): тестовый инстанс не должен занимать/имитировать боевой backend" ;;
esac

# --- 1.0 Санитизация DATABASE_URL: явный и изолированный — обязательны (гард ID) ---
if [ -z "$DATABASE_URL" ]; then
  fail "гард ID (§21): тестовый режим требует ЯВНОГО DATABASE_URL на изолированную БД — рабочая БД защищена от записи тестами"
fi
case "$DATABASE_URL" in
  sqlite*) : ;;
  *)
    fail "гард ID (§21): тестовый режим требует ЯВНОГО изолированного sqlite DATABASE_URL (получен не-sqlite URL; рабочая БД и внешние БД защищены от записи тестами)"
    ;;
esac

# --- 1.0.5 Секреты: тестовый файл с независимыми гардами (IA/IB/IC/IF/IG) ---
case "${MC_BOOT_ISOLATED_TEST:-}" in
  1) : ;;
  ""|0)
    fail "гард IA (§21): это ИЗОЛИРОВАННЫЙ ТЕСТОВЫЙ bootstrap — запуск требует явного MC_BOOT_ISOLATED_TEST=1 (боевой запуск через bootstrap.sh; случайный запуск тест-копии запрещён)"
    ;;
  *)
    fail "гард IA (§21): MC_BOOT_ISOLATED_TEST='${MC_BOOT_ISOLATED_TEST}' недопустимо (ровно 1)"
    ;;
esac
if [ -z "${MC_SECRETS_FILE:-}" ]; then
  fail "гард IB (§21): тестовый режим требует явного MC_SECRETS_FILE (путь к ТЕСТОВОМУ файлу секретов)"
fi
TEST_SECRETS_RESOLVED="$(readlink -f -- "$MC_SECRETS_FILE" 2>/dev/null || printf '%s' "$MC_SECRETS_FILE")"
case "$TEST_SECRETS_RESOLVED" in
  "$SECRETS_PFS"|"$SECRETS_PFS_DIR"|"$SECRETS_PFS_DIR"/*|"$SECRETS_LEGACY_OSS")
    fail "гард IC (§21): тестовый файл секретов НЕ может быть боевым источником ($SECRETS_PFS), легаси-ossfs ($SECRETS_LEGACY_OSS) или любым файлом внутри защищённого каталога ($SECRETS_PFS_DIR/) — боевые секреты в тесты не попадают"
    ;;
esac
if [ ! -r "$MC_SECRETS_FILE" ]; then
  fail "тестовый файл секретов не найден или не читается: $MC_SECRETS_FILE — запуск прерван (fail-closed)"
fi
SECRETS_FILE="$MC_SECRETS_FILE"
SECRETS_SOURCE="isolated test mode (bootstrap_test.sh, гард-цепочка §21 пройдена)"
# Гард IG: ключи ТОЛЬКО из тестового файла.
unset MC_JWT_SECRET MC_FERNET_KEY 2>/dev/null || true
set -a
. "$SECRETS_FILE"
set +a
if [ -z "${MC_JWT_SECRET:-}" ] || [ -z "${MC_FERNET_KEY:-}" ]; then
  fail "MC_JWT_SECRET/MC_FERNET_KEY не заданы или пусты в $SECRETS_FILE — запуск прерван (fail-closed; гард IF)"
fi
if [ "$MC_JWT_SECRET" = "change-me-in-production-modulcontrol" ]; then
  fail "MC_JWT_SECRET совпадает с публичным дефолтом — запуск прерван (fail-closed; гард IF)"
fi
if [ "$MC_FERNET_KEY" = "change-me-in-production-modulcontrol" ]; then
  fail "MC_FERNET_KEY совпадает с публичным дефолтом — запуск прерван (fail-closed; гард IF)"
fi
if [ "$MC_JWT_SECRET" = "$MC_FERNET_KEY" ]; then
  fail "MC_JWT_SECRET и MC_FERNET_KEY совпадают — один ключ на две роли запрещён (fail-closed; гард IF)"
fi
log "секреты загружены (fail-closed OK) из: $SECRETS_SOURCE (значения не выводятся)"

# --- Гард ID (продолжение): изолированность sqlite-файла БД ---
TEST_DB_FILE=""
case "$DATABASE_URL" in
  sqlite+aiosqlite:////*) TEST_DB_FILE="/${DATABASE_URL#sqlite+aiosqlite:////}" ;;
  sqlite+aiosqlite:///*)  TEST_DB_FILE="${DATABASE_URL#sqlite+aiosqlite:///}" ;;
  sqlite:////*)           TEST_DB_FILE="/${DATABASE_URL#sqlite:////}" ;;
  sqlite:///*)            TEST_DB_FILE="${DATABASE_URL#sqlite:///}" ;;
esac
if [ -n "$TEST_DB_FILE" ]; then
  TEST_DB_RESOLVED="$(readlink -f -- "$TEST_DB_FILE" 2>/dev/null || printf '%s' "$TEST_DB_FILE")"
  case "$TEST_DB_RESOLVED" in
    "$PROTECTED_DB"|"$PROTECTED_DATA_DIR"/*)
      fail "гард ID (§21): тестовая БД НЕ может быть рабочей ($PROTECTED_DB) или лежать в рабочем data/ каталоге ($PROTECTED_DATA_DIR/) — рабочая БД защищена от записи тестами"
      ;;
  esac
  export DATABASE_URL
else
  export DATABASE_URL
fi

# --- 1.0.6 Maintenance-lock: как в боевом bootstrap (гард IH) ---
MAINT_LOCK="$BACKEND_DIR/data/maintenance.lock"
if [ -f "$MAINT_LOCK" ]; then
  ML_PID="$(sed -n 's/^pid=//p' "$MAINT_LOCK" | head -1)"
  ML_EXP="$(sed -n 's/^expiry=//p' "$MAINT_LOCK" | head -1)"
  ML_ALIVE=0
  if [ -n "$ML_PID" ] && ps -p "$ML_PID" -o comm= >/dev/null 2>&1; then
    ML_ALIVE=1
  fi
  ML_FRESH=0
  if [ -n "$ML_EXP" ] && [ "$(date +%s)" -lt "$ML_EXP" ] 2>/dev/null; then
    ML_FRESH=1
  fi
  if [ "$ML_ALIVE" = "1" ] && [ "$ML_FRESH" = "1" ]; then
    log "FATAL: идёт плановое обслуживание (maintenance.lock держит pid=$ML_PID до expiry=$ML_EXP) — запуск отложен (exit 11)"
    exit 11
  fi
  log "WARNING: устаревший maintenance.lock (holder alive=$ML_ALIVE, fresh=$ML_FRESH) — снимаю и продолжаю"
  rm -f "$MAINT_LOCK"
fi

log "backend dir (test copy): $BACKEND_DIR"
log "venv: $VENV_DIR"

# --- 1. Блокировка ПЕРЕД любыми манипуляциями с venv/зависимостями ---
LOCK_FILE="${VENV_DIR}.lock"
mkdir -p "$(dirname "$VENV_DIR")"
LOCKED=0
if command -v flock >/dev/null 2>&1; then
  exec 9>"$LOCK_FILE"
  flock -w 900 9 || fail "не удалось взять lock $LOCK_FILE за 900с (параллельный bootstrap?)"
  LOCKED=1
else
  log "WARNING: flock недоступен — создание venv/установка зависимостей без блокировки"
fi

# --- 2. Интерпретатор: только venv приложения, без молчаливых fallback ---
PY="$VENV_DIR/bin/python3"
if [ ! -x "$PY" ]; then
  log "venv python отсутствует ($PY) — штатное восстановление venv..."
  if command -v uv >/dev/null 2>&1; then
    uv venv --seed "$VENV_DIR" || fail "uv venv --seed $VENV_DIR не удался"
  else
    BASE_PY="$(command -v python3 || true)"
    [ -n "$BASE_PY" ] || fail "не найден ни $PY, ни uv, ни системный python3"
    "$BASE_PY" -m venv "$VENV_DIR" || fail "python3 -m venv $VENV_DIR не удался"
  fi
  [ -x "$PY" ] || fail "venv создан, но интерпретатор $PY не появился"
  log "venv создан заново: $PY"
fi

"$PY" - "$VENV_DIR" <<'PYEOF' || fail "интерпретатор $PY не принадлежит venv $VENV_DIR (случайное окружение не принимается молча)"
import os, sys
venv = os.path.realpath(sys.argv[1])
prefix = os.path.realpath(sys.prefix)
print(f"[mc-bootstrap-test] python: {sys.executable} (sys.prefix: {sys.prefix})", file=sys.stderr)
sys.exit(0 if prefix == venv else 1)
PYEOF

"$PY" -m pip --version >/dev/null 2>&1 || fail "pip недоступен в $PY (venv без seed?)"

# --- 3. Зависимости: проверка → восстановление (под тем же flock) → проверка ---
CRITICAL_IMPORTS="sqlalchemy,aiosqlite,uvicorn,pydantic_settings,multipart,openpyxl,docx,pypdf,jwt,httpx"
deps_ok() { "$PY" -c "import $CRITICAL_IMPORTS" >/dev/null 2>&1; }

if deps_ok; then
  log "критичные зависимости на месте (контрольные импорты пройдены)"
else
  [ -f "$REQUIREMENTS" ] || fail "requirements не найден: $REQUIREMENTS"
  log "обязательные зависимости отсутствуют — восстановление из $(basename "$REQUIREMENTS") (без обновлений)..."
  "$PY" -m pip install --no-input --disable-pip-version-check -r "$REQUIREMENTS" \
    || fail "pip install завершился ошибкой. Запуск прерван: не выдаём ложный статус работающего сервера."
  deps_ok || fail "после установки критичные импорты по-прежнему недоступны. Запуск прерван."
  "$PY" -m pip check || fail "pip check обнаружил несовместимые зависимости. Запуск прерван."
  log "зависимости восстановлены и проверены (импорты + pip check)"
fi
if [ "$LOCKED" = "1" ]; then flock -u 9; exec 9>&-; fi

# --- 4. Рабочая директория и БД (lock уже отпущен) ---
[ "$(pwd)" = "$BACKEND_DIR" ] || fail "неверная рабочая директория: $(pwd) != $BACKEND_DIR"

if [ "${MC_BOOTSTRAP_SKIP_DB_CHECK:-0}" = "1" ]; then
  log "проверка БД пропущена (MC_BOOTSTRAP_SKIP_DB_CHECK=1 — только тесты!)"
else
  case "$DATABASE_URL" in
    sqlite*) DB_FILE="$TEST_DB_FILE" ;;
    *) DB_FILE="" ;;
  esac
  if [ -n "$DB_FILE" ]; then
    if [ ! -f "$DB_FILE" ]; then
      fail "БД отсутствует: $DB_FILE — запуск прерван (для нового тестового стенда создайте БД или задайте MC_BOOTSTRAP_SKIP_DB_CHECK=1)"
    fi
    DB_SIZE="$(stat -c%s "$DB_FILE" 2>/dev/null || echo 0)"
    [ "$DB_SIZE" -gt 0 ] || fail "БД пустая (0 байт): $DB_FILE — запуск прерван"
    log "БД: $DB_FILE ($DB_SIZE bytes)"
  else
    log "DATABASE_URL не sqlite ($DATABASE_URL) — проверка файла БД пропущена"
  fi
fi

# --- 5. Контрольный импорт приложения (тот же, что выполняет uvicorn при старте) ---
"$PY" -c "import app.main" || fail "импорт app.main упал — traceback выше; запуск прерван"
log "app.main импортируется успешно"

# --- 6. Запуск uvicorn (аргументы определяет вызывающий entrypoint) ---
if [ "$DRY_RUN" = "1" ]; then
  log "DRY-RUN: все проверки пройдены; выполнил бы: $PY -m uvicorn app.main:app $*"
  exit 0
fi
log "запуск: $PY -m uvicorn app.main:app $*"
exec "$PY" -m uvicorn app.main:app "$@"
