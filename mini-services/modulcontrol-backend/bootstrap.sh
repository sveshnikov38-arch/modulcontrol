#!/bin/bash
# ============================================================================
# MODULCONTROL backend — ЕДИНАЯ каноническая точка подготовки окружения и
# запуска uvicorn (mini-service, порт 3010).
#
# [TEST-OVERRIDE ISOLATION 14.10.2026, runbook §21] Изменения относительно
# single-source §20 (v3):
#   1.0.5 (v3.1): тестовый override ИСКЛЮЧЁН из боевого bootstrap. Единственное
#          подтверждение тестового режима «MC_BOOT_ISOLATED_TEST=1» не доказывает
#          изоляцию тестового окружения: supervisor наследует окружение Next.js
#          (...process.env), поэтому флаг мог бы попасть в боевой запуск из
#          ambient-env, и MC_SECRETS_FILE загрузил бы произвольный файл.
#          Теперь: ЛЮБОЕ непустое значение MC_BOOT_ISOLATED_TEST (кроме "0")
#          = fail-closed отказ боевого запуска. Тестовое переопределение источника
#          секретов живёт ТОЛЬКО в bootstrap_test.sh (эта же директория) и там
#          защищено независимыми условиями изоляции (не боевой PFS-файл, не
#          рабочая БД, не боевой порт 3010).
#          ДОПОЛНИТЕЛЬНО: ambient MC_JWT_SECRET/MC_FERNET_KEY сбрасываются перед
#          загрузкой файла секретов — ключи приходят ТОЛЬКО из файла (исключено
#          «смешивание» неполного файла с унаследованными переменными).
#          MC_SECRETS_FILE в боевом запуске по-прежнему ИГНОРИРУЕТСЯ (громкий
#          WARNING, файл НЕ читается).
#   1.0.5 (v3, §20): ЕДИНСТВЕННЫЙ источник боевых секретов — защищённая копия на
#          PolarFS (/home/user_skills, права 700/600 соблюдаются ядром).
#          Легаси-путь на ossfs ИСКЛЮЧЁН из резолюции (наличие файла там даёт
#          только предупреждение — файл НЕ читается и НЕ является источником).
#          НОВАЯ проверка: MC_FERNET_KEY ≠ публичный дефолт.
#   1.0.6: maintenance-lock — без изменений (см. §19): во время планового
#          обслуживания БД supervisor не поднимает второй backend (честный
#          отказ exit 11, авто-снятие протухшего lock).
#   1.0.8 (W17-RUNTIME-RECOVERY, 20.11.2026): самовосстановление governed-binding
#          после сброса песочницы. Reset корневой ФС стирает runtime-пару
#          data/modulcontrol.db + data/storage (runtime-данные НЕ входят в файловый
#          snapshot checkout'а) — прежний fail-closed отказывал запуску, и живое
#          демо :3000 получало 502 (POST /api/mc/auth/demo) до ручного
#          вмешательства. Теперь: если конфигурированный файл БД отсутствует/пуст,
#          а каноническая governed-пара на PolarFS (/tmp/my-project/governed-live/)
#          цела — DATABASE_URL/STORAGE_DIR перепривязываются на НЕЁ (тот же путь,
#          что у штатного restart-backend.sh; копия НЕ создаётся — исключено
#          расщепление WAL/-shm между путями). Fail-closed сохранён: governed-пара
#          отсутствует → прежний FATAL с указанием runbook-восстановления.
#          Отключение — явным MC_BOOTSTRAP_GOVERNED_FALLBACK=0.
#   1.0.7 (F2, 24.10.2026, решение владельца OD-1/OD-4): БЕЗОПАСНЫЕ ДЕФОЛТЫ
#          автозапуска. Раньше bootstrap молча выставлял
#          MODULCONTROL_LIVE_MODE=1 и MC_KIT_AUTO_ENABLED=1, когда переменные
#          НЕ заданы — supervisor/self-heal (src/lib/backend-supervisor.ts не
#          передаёт MC_* env) поднимал backend с полным live-maintenance и
#          auto-kit на устаревшем release (F0: небезопасный путь запуска).
#          Теперь отсутствие переменных = SAFE-BY-DEFAULT (live=0, kit=0):
#          backend стартует, health/readiness и API работают, но тяжёлые
#          фоновые операции (offsite-ретенция, полный kit) требуют ЯВНОГО
#          opt-in в окружении запуска (окно обслуживания владельца).
#          Явно заданные значения (включая пустое) уважаются как раньше.
# Остальное без изменений (см. инцидент 11.10.2026 и гарантии 1–5 ниже).
#
# Гарантии:
#   1. Интерпретатор — только venv приложения; случайное окружение НЕ принимается молча.
#   2. Отсутствующие зависимости восстанавливаются штатно из requirements.txt ПОД FLOCK.
#   3. После восстановления: контрольные импорты + pip check. Любая неудача = ясная
#      диагностика и НЕУСПЕШНЫЙ запуск.
#   4. Защита данных: sqlite-файл БД отсутствует/пуст — запуск прерывается.
#   5. Bootstrap выполняется один раз при СОЗДАНИИ процесса backend.
#
# Переопределяемые переменные (изолированные тесты инфраструктуры запуска,
# НЕ секретов):
#   MC_VENV_DIR / MC_REQUIREMENTS_FILE / DATABASE_URL
#   MC_BOOTSTRAP_SKIP_DB_CHECK=1  отключить проверку БД (только тесты!)
#   MC_BOOTSTRAP_DRY_RUN=1        только проверки, без exec uvicorn (тесты)
#
# ЗАПРЕЩЕНО в боевом bootstrap (fail-closed):
#   MC_BOOT_ISOLATED_TEST — тестовый режим отсутствует; используйте bootstrap_test.sh
#   MC_SECRETS_FILE       — игнорируется (боевой источник только защищённый PolarFS)
# ============================================================================
set -euo pipefail

log()  { echo "[mc-bootstrap] $*" >&2; }
fail() { log "FATAL: $*"; exit 10; }

BACKEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$BACKEND_DIR"

VENV_DIR="${MC_VENV_DIR:-/home/z/.venv}"
REQUIREMENTS="${MC_REQUIREMENTS_FILE:-$BACKEND_DIR/requirements.txt}"
CANONICAL_DB_URL="sqlite+aiosqlite:////home/z/my-project/mini-services/modulcontrol-backend/data/modulcontrol.db"
DATABASE_URL="${DATABASE_URL:-$CANONICAL_DB_URL}"
DRY_RUN="${MC_BOOTSTRAP_DRY_RUN:-0}"

# --- 1.0 Санитизация ambient DATABASE_URL ---
case "$DATABASE_URL" in
  sqlite*) : ;;
  *)
    log "WARNING: ambient DATABASE_URL не sqlite ('${DATABASE_URL:0:40}...') — использую канонический URL сервиса"
    DATABASE_URL="$CANONICAL_DB_URL"
    ;;
esac
export DATABASE_URL

# --- 1.0.5 Секреты: FAIL-CLOSED загрузка, ЕДИНСТВЕННЫЙ ИСТОЧНИК (ротация §18;
#            харденинг хранения §19; single-source §20; тест-override изоляция §21) ---
# Ротация отделила MC_JWT_SECRET (подпись JWT) от MC_FERNET_KEY (шифрование секретов).
# Молчаливый откат к публичному дефолту jwt_secret при потере файла/пустой переменной
# ЗАПРЕЩЁН: отсутствие секретов = явная диагностическая ошибка и НЕуспешный запуск.
#
# РЕЗОЛЮЦИЯ ИСТОЧНИКА (§20/§21):
#   * Обычный запуск (обычный старт / self-heal / восстановление): боевые ключи
#     загружаются ТОЛЬКО из защищённой копии на PolarFS /home/user_skills
#     (mode 700/600 соблюдаются ядром; читают только z+root).
#   * Легаси-путь на ossfs (/home/sync/...) НЕ ЯВЛЯЕТСЯ источником: на ossfs
#     права доступа НЕ соблюдаются (все 777, читают все пользователи контейнера).
#     Наличие файла там = только ПРЕДУПРЕЖДЕНИЕ (содержимое не читается никогда).
#   * Тестовый override в боевом bootstrap ОТСУТСТВУЕТ (§21): MC_BOOT_ISOLATED_TEST
#     с любым непустым значением кроме "0" = fail-closed отказ. Единственное
#     подтверждение тестового режима значением переменной не доказывает изоляцию
#     тестового окружения (ambient-env мог бы включить тестовый режим в боевом
#     запуске). Тестовое переопределение источника — ТОЛЬКО в bootstrap_test.sh.
#   * MC_SECRETS_FILE в боевом запуске ИГНОРИРУЕТСЯ с громким предупреждением —
#     окружение не может подменить боевой источник (файл НЕ читается).
#   * Ключи приходят ТОЛЬКО из файла: ambient MC_JWT_SECRET/MC_FERNET_KEY
#     сбрасываются перед загрузкой (исключено смешивание с унаследованным env).
#   * Проверки ключей (не ослабляются): непустые; JWT ≠ публичный дефолт;
#     FERNET ≠ публичный дефолт; JWT ≠ FERNET (включая legacy-схему
#     «fernet выведен из jwt»).
SECRETS_PFS="/home/user_skills/modulcontrol-secrets/modulcontrol-secrets.env"
# НЕ источник. Существует только для предупреждения об игнорируемом легаси-остатке.
SECRETS_LEGACY_OSS="/home/sync/modulcontrol-secrets.env"
case "${MC_BOOT_ISOLATED_TEST:-}" in
  ""|0) : ;;
  *)
    fail "MC_BOOT_ISOLATED_TEST='${MC_BOOT_ISOLATED_TEST}' задан, но боевой bootstrap.sh НЕ ИМЕЕТ тестового режима (изоляция тест-override, runbook §21). Боевой запуск прерван (fail-closed). Для изолированных тестов используйте bootstrap_test.sh на отдельном стенде"
    ;;
esac
if [ -n "${MC_SECRETS_FILE:-}" ]; then
  log "WARNING: MC_SECRETS_FILE задана, но в боевом запуске ИГНОРИРУЕТСЯ (файл НЕ читается; §20/§21: боевой источник только $SECRETS_PFS; тестовый override — только в bootstrap_test.sh на изолированном стенде)"
fi
if [ -e "$SECRETS_LEGACY_OSS" ]; then
  log "WARNING: обнаружен легаси-файл $SECRETS_LEGACY_OSS (ossfs; права доступа не соблюдаются) — он ИГНОРИРУЕТСЯ и НЕ является источником (§20); после аудита удалите его"
fi
if [ -r "$SECRETS_PFS" ]; then
  SECRETS_FILE="$SECRETS_PFS"
  SECRETS_SOURCE="protected pfs (PolarFS, mode-enforced)"
else
  fail "файл секретов не найден или не читается: $SECRETS_PFS — ЕДИНСТВЕННЫЙ разрешённый источник (PolarFS, mode 600, каталог 700). Запуск прерван (fail-closed: запуск на публичном ключе, fallback на легаси-ossfs, override через MC_SECRETS_FILE и тестовый режим в боевом bootstrap запрещены; восстановите защищённую копию согласно runbook §19.6/§20)"
fi
if [ ! -r "$SECRETS_FILE" ]; then
  fail "файл секретов не найден или не читается: $SECRETS_FILE — запуск прерван (fail-closed: молчаливый запуск на публичном ключе запрещён; восстановите файл согласно runbook §19.6/§20)"
fi
# Ключи ТОЛЬКО из файла: сброс ambient-значений исключает «смешивание»
# неполного файла с унаследованными переменными окружения (§21).
unset MC_JWT_SECRET MC_FERNET_KEY 2>/dev/null || true
set -a
. "$SECRETS_FILE"
set +a
if [ -z "${MC_JWT_SECRET:-}" ] || [ -z "${MC_FERNET_KEY:-}" ]; then
  fail "MC_JWT_SECRET/MC_FERNET_KEY не заданы или пусты в $SECRETS_FILE — запуск прерван (fail-closed)"
fi
if [ "$MC_JWT_SECRET" = "change-me-in-production-modulcontrol" ]; then
  fail "MC_JWT_SECRET совпадает с публичным дефолтом — запуск прерван (fail-closed)"
fi
if [ "$MC_FERNET_KEY" = "change-me-in-production-modulcontrol" ]; then
  fail "MC_FERNET_KEY совпадает с публичным дефолтом — запуск прерван (fail-closed)"
fi
if [ "$MC_JWT_SECRET" = "$MC_FERNET_KEY" ]; then
  fail "MC_JWT_SECRET и MC_FERNET_KEY совпадают — один ключ на две роли запрещён (fail-closed; отсекает и legacy-схему derive fernet от jwt)"
fi
log "секреты загружены (fail-closed OK) из: $SECRETS_SOURCE (значения не выводятся)"

# --- 1.0.6 Maintenance-lock: не стартовать второй backend во время обслуживания БД ---
# Операции миграции/обслуживания (например, key_migration_tool --apply) останавливают
# backend и меняют состояние БД; supervisor (self-heal) в это время может попытаться
# поднять ВТОРОЙ backend (наблюдалось 13.10.2026 при ротации: transient PID 4833).
# Свежий maintenance.lock (живой держатель + не истёкший TTL) = честный отказ от
# запуска (exit 11) ДО любых манипуляций с venv/БД. Протухший/осиротевший lock
# снимается автоматически (expiry TTL защищает от зависшего lock насовсем).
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
    log "FATAL: идёт плановое обслуживание (maintenance.lock держит pid=$ML_PID до expiry=$ML_EXP) — запуск backend отложен (exit 11; supervisor повторит после снятия lock)"
    exit 11
  fi
  log "WARNING: устаревший maintenance.lock (holder alive=$ML_ALIVE, fresh=$ML_FRESH) — снимаю и продолжаю"
  rm -f "$MAINT_LOCK"
fi

log "backend dir: $BACKEND_DIR"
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
print(f"[mc-bootstrap] python: {sys.executable} (sys.prefix: {sys.prefix})", file=sys.stderr)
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
    || fail "pip install завершился ошибкой (сеть/пакеты/конфликт версий). Запуск прерван: не выдаём ложный статус работающего сервера."
  deps_ok || fail "после установки критичные импорты по-прежнему недоступны (конфликт зависимостей?). Запуск прерван."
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
    sqlite+aiosqlite:////*) DB_FILE="/${DATABASE_URL#sqlite+aiosqlite:////}" ;;
    sqlite+aiosqlite:///*)  DB_FILE="${DATABASE_URL#sqlite+aiosqlite:///}" ;;
    sqlite:////*)           DB_FILE="/${DATABASE_URL#sqlite:////}" ;;
    sqlite:///*)            DB_FILE="${DATABASE_URL#sqlite:///}" ;;
    *) DB_FILE="" ;;
  esac
  if [ -n "$DB_FILE" ]; then
    # --- 1.0.8 W17-RUNTIME-RECOVERY: governed-fallback (см. changelog в шапке) ---
    GOVERNED_DB="/tmp/my-project/governed-live/modulcontrol.db"
    GOVERNED_STORAGE="/tmp/my-project/governed-live/storage"
    DB_MISSING_OR_EMPTY=0
    if [ ! -f "$DB_FILE" ]; then
      DB_MISSING_OR_EMPTY=1
    else
      CAND_SIZE="$(stat -c%s "$DB_FILE" 2>/dev/null || echo 0)"
      [ "${CAND_SIZE:-0}" -gt 0 ] || DB_MISSING_OR_EMPTY=1
    fi
    if [ "$DB_MISSING_OR_EMPTY" = "1" ] && [ "${MC_BOOTSTRAP_GOVERNED_FALLBACK:-1}" != "0" ]; then
      GOV_SIZE="$(stat -c%s "$GOVERNED_DB" 2>/dev/null || echo 0)"
      if [ "${GOV_SIZE:-0}" -gt 0 ]; then
        log "GOVERNED-FALLBACK: $DB_FILE отсутствует/пуст (сброс песочницы?), governed-пара на PolarFS цела ($GOVERNED_DB, $GOV_SIZE bytes) — перепривязываю runtime на governed (единый источник правды, W16.6; копия не создаётся)"
        DATABASE_URL="sqlite+aiosqlite:////tmp/my-project/governed-live/modulcontrol.db"
        export DATABASE_URL
        DB_FILE="$GOVERNED_DB"
        if [ -d "$GOVERNED_STORAGE" ]; then
          if [ -z "${STORAGE_DIR:-}" ] && [ -z "${MODULCONTROL_STORAGE_DIR:-}" ] && [ -z "${MC_STORAGE_DIR:-}" ]; then
            export STORAGE_DIR="$GOVERNED_STORAGE"
            export MODULCONTROL_STORAGE_DIR="$GOVERNED_STORAGE"
            export MC_STORAGE_DIR="$GOVERNED_STORAGE"
            log "GOVERNED-FALLBACK: storage → $GOVERNED_STORAGE (storage env владельцем не заданы)"
          else
            log "GOVERNED-FALLBACK: storage env заданы владельцем — не переопределяю"
          fi
        else
          log "GOVERNED-FALLBACK: каталог $GOVERNED_STORAGE отсутствует — storage остаётся прежним (проверьте полярную пару)"
        fi
      fi
    fi
    if [ ! -f "$DB_FILE" ]; then
      fail "БД отсутствует: $DB_FILE — запуск прерван, чтобы не поднять backend на новой пустой БД вместо существующей (проверьте DATABASE_URL; при сбросе песочницы governed-пара /tmp/my-project/governed-live/ не найдена — восстановление по runbook §19.6/§20)"
    fi
    DB_SIZE="$(stat -c%s "$DB_FILE" 2>/dev/null || echo 0)"
    [ "$DB_SIZE" -gt 0 ] || fail "БД пустая (0 байт): $DB_FILE — запуск прерван (защита бизнес-данных)"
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
# --- 7. G-1 (решение владельца 15.10.2026, вариант C): разрешение live storage ---
# ЕДИНСТВЕННАЯ точка выдачи разрешения штатного использования live storage.
# Экспорт выполняется ДО exec uvicorn — переменная присутствует в окружении
# процесса до старта интерпретатора и, следовательно, до любого импорта модулей
# (контрольный импорт app.main выше — отдельный подпроцесс, сам импорт безвреден).
# ${VAR-1}: ОТСУТСТВУЮЩЕЕ значение → 0 (БЕЗОПАСНЫЙ дефолт, F2 1.0.7: live-хранилище
# и ретенция offsite без явного opt-in владельца запрещены); ЯВНО заданное значение
# (включая пустое) уважается — окно обслуживания задаёт MODULCONTROL_LIVE_MODE=1
# в окружении запуска. DRY_RUN завершается ВЫШЕ этого блока и разрешение НЕ выдаёт.
# Все штатные точки запуска (supervisor/self-heal, package.json dev, start.sh,
# .zscripts/dev.sh) маршрутизируются через этот launcher — альтернативных
# издателей разрешения нет; тестовые entry points переменную структурно
# удаляют (G-1.1) и боевой launcher не вызывают.
export MODULCONTROL_LIVE_MODE="${MODULCONTROL_LIVE_MODE-0}"
log "live storage permission: MODULCONTROL_LIVE_MODE='${MODULCONTROL_LIVE_MODE}'"

# PERSISTENCE R2 (Этап 6): активация автоматического полного recovery-kit
# (ежедневно через существующий scheduler; ≤1 успеха в сутки UTC; durable state
# на /home/sync/modulcontrol-offsite/kits/auto/.auto-kit-state.json; ретенция
# 7 поколений). Безопасность подтверждена тестами R2 (Этапы 2-5) и контролируемым
# запуском 22.10.2026 (kit 194156, RESTORE_OK). Ожидаемый release-коммит берётся
# из durable state (expected_release_sha) — env не требуется.
# F2 1.0.7: дефолт 1 → 0 (решение владельца OD-1/OD-4): случайный запуск
# фонового kit с устаревшим release (expected_release_sha в state отстаёт от
# кода) сжигает суточные попытки и создаёт ложную деградацию. Включение —
# только ЯВНЫМ MC_KIT_AUTO_ENABLED=1 в окружении контролируемого запуска.
export MC_KIT_AUTO_ENABLED="${MC_KIT_AUTO_ENABLED-0}"
log "auto recovery kit: MC_KIT_AUTO_ENABLED='${MC_KIT_AUTO_ENABLED}'"

# WRITE-LOCKDOWN IMPLEMENTATION GATE: глобальный режим запрета записей.
# FAIL-CLOSED: дефолт launcher'а = "1" (записи запрещены); открывает записи
# ТОЛЬКО явное MODULCONTROL_WRITE_LOCKDOWN=0 в окружении запуска (отдельное
# решение владельца). Семантика в приложении ещё строже: ЛЮБОЕ значение кроме
# строго "0" (включая отсутствие переменной и мусор) = lockdown включён.
# Флаг НЕ связан с MODULCONTROL_LIVE_MODE (G-1, maintenance-хранилище).
export MODULCONTROL_WRITE_LOCKDOWN="${MODULCONTROL_WRITE_LOCKDOWN-1}"
log "write lockdown: MODULCONTROL_WRITE_LOCKDOWN='${MODULCONTROL_WRITE_LOCKDOWN}' (fail-closed: всё кроме '0' = записи запрещены)"

log "запуск: $PY -m uvicorn app.main:app $*"
exec "$PY" -m uvicorn app.main:app "$@"
