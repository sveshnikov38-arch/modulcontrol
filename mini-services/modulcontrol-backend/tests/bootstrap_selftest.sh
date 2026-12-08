#!/bin/bash
# ============================================================================
# Изолированные тесты bootstrap.sh (задача STARTUP RESILIENCE, 11.10.2026).
#
# ПРАВИЛА ИЗОЛЯЦИИ:
#   - НИ ОДНОЙ записи в рабочее окружение /home/z/.venv (T1 использует его
#     только на ЧТЕНИЕ: проверка импортов + DRY_RUN + SKIP_DB_CHECK);
#   - НИ ОДНОЙ ссылки на рабочую БД в этом скрипте (grep-проверка есть в
#     финальном отчете задачи); все DATABASE_URL тестов — во временном каталоге;
#   - все установки pip — во временные venv (/tmp/mc-boot-tests-*).
#   - тест НЕ запускает uvicorn (везде DRY_RUN, кроме отсутствия порта —
#     реальный спавн не нужен: провал bootstrap = exit 10).
#
# Запуск: bash tests/bootstrap_selftest.sh
# Код возврата: 0 = все сценарии пройдены.
# ============================================================================
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND="$(cd "$HERE/.." && pwd)"
BOOT="$BACKEND/bootstrap.sh"
ROOT="$(cd "$HERE/../../.." && pwd)"  # /home/z/my-project
TBASE="$(mktemp -d /tmp/mc-boot-tests-XXXXXX)"
SYS_PY=/usr/bin/python3

PASS=0; FAIL=0
ok()   { echo "  [PASS] $1"; PASS=$((PASS+1)); }
bad()  { echo "  [FAIL] $1"; FAIL=$((FAIL+1)); }
note() { echo "  [....] $1"; }

mk_dummy_db() { # $1 = путь к валидному sqlite
  "$SYS_PY" - "$1" <<'EOF'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.execute("CREATE TABLE IF NOT EXISTS t(x INTEGER)")
con.commit(); con.close()
EOF
}

expect_exit() { # $1=expected_exit $2=desc $3=logfile; grep-маркеры через $4 (опц.)
  local want="$1" desc="$2" logf="$3" marker="${4:-}" rc
  shift 3 || true
  rc="$(cat "$logf.rc" 2>/dev/null || echo '?')"
  if [ "$rc" = "$want" ]; then
    if [ -n "$marker" ] && ! grep -q "$marker" "$logf" 2>/dev/null; then
      bad "$desc (exit=$rc, но нет маркера '$marker')"
    else
      ok "$desc (exit=$rc$( [ -n "$marker" ] && echo ", маркер найден"))"
    fi
  else
    bad "$desc — ожидался exit=$want, получен $rc (лог: $logf)"
  fi
}

echo "=== bootstrap_selftest: временный каталог $TBASE ==="

# ---------------------------------------------------------------- T1: happy path
# Готовое окружение (рабочий venv — ТОЛЬКО чтение), проверки без БД, без запуска.
note "T1: готовое окружение, DRY_RUN (venv читается, БД не проверяется)"
( cd "$BACKEND" && MC_BOOTSTRAP_DRY_RUN=1 MC_BOOTSTRAP_SKIP_DB_CHECK=1 \
    bash "$BOOT" --host 127.0.0.1 --port 3010 ) >"$TBASE/t1.log" 2>&1
echo $? > "$TBASE/t1.log.rc"
expect_exit 0 "T1 готовое окружение → проверки пройдены, DRY_RUN" "$TBASE/t1.log"
grep -q "DRY-RUN" "$TBASE/t1.log" && ok "T1 DRY-RUN: exec uvicorn не выполнялся" || bad "T1 нет DRY-RUN строки"

# ---------------------------------------------------------------- T2: full self-heal
# Несуществующий venv → bootstrap сам создаёт (uv venv --seed), ставит
# зависимости из requirements.txt, повторно проверяет импорты. Полный цикл.
note "T2: полный self-heal — создание venv + восстановление зависимостей (1-2 мин)"
mkdir -p "$TBASE/t2"; mk_dummy_db "$TBASE/t2/dummy.db"
( cd "$BACKEND" && MC_VENV_DIR="$TBASE/t2-venv" MC_BOOTSTRAP_DRY_RUN=1 \
    DATABASE_URL="sqlite+aiosqlite:///$TBASE/t2/dummy.db" \
    bash "$BOOT" --host 127.0.0.1 --port 3010 ) >"$TBASE/t2.log" 2>&1
echo $? > "$TBASE/t2.log.rc"
expect_exit 0 "T2 self-heal: venv создан, зависимости восстановлены, импорты OK" "$TBASE/t2.log" "зависимости восстановлены"
grep -q "venv создан заново" "$TBASE/t2.log" && ok "T2 venv создан bootstrap'ом (uv venv --seed)" || note "T2 venv уже существовал"

# ---------------------------------------------------------------- T3: pip install fails
note "T3: pip install падает (несуществующий пакет) → ясная ошибка, без запуска"
printf 'mc-totally-nonexistent-package==9.9.9\n' > "$TBASE/bad-reqs.txt"
( cd "$BACKEND" && MC_VENV_DIR="$TBASE/t3-venv" MC_REQUIREMENTS_FILE="$TBASE/bad-reqs.txt" \
    MC_BOOTSTRAP_DRY_RUN=1 MC_BOOTSTRAP_SKIP_DB_CHECK=1 bash "$BOOT" --port 3010 ) >"$TBASE/t3.log" 2>&1
echo $? > "$TBASE/t3.log.rc"
expect_exit 10 "T3 pip install failed → FATAL (не имитирует успех)" "$TBASE/t3.log" "FATAL: pip install завершился ошибкой"

# ---------------------------------------------------------------- T4: install OK, imports fail
note "T4: установка прошла, но критичные импорты недоступны → FATAL"
printf 'uvicorn==0.44.0\n' > "$TBASE/partial-reqs.txt"
( cd "$BACKEND" && MC_VENV_DIR="$TBASE/t4-venv" MC_REQUIREMENTS_FILE="$TBASE/partial-reqs.txt" \
    MC_BOOTSTRAP_DRY_RUN=1 MC_BOOTSTRAP_SKIP_DB_CHECK=1 bash "$BOOT" --port 3010 ) >"$TBASE/t4.log" 2>&1
echo $? > "$TBASE/t4.log.rc"
expect_exit 10 "T4 imports missing after install → FATAL" "$TBASE/t4.log" "критичные импорты по-прежнему недоступны"

# ---------------------------------------------------------------- T5/T6/T7: проверки БД
note "T5: БД отсутствует → запуск прерван"
( cd "$BACKEND" && MC_VENV_DIR="$TBASE/t2-venv" MC_BOOTSTRAP_DRY_RUN=1 \
    DATABASE_URL="sqlite+aiosqlite:///$TBASE/missing/dir/none.db" \
    bash "$BOOT" --port 3010 ) >"$TBASE/t5.log" 2>&1
echo $? > "$TBASE/t5.log.rc"
expect_exit 10 "T5 DB missing → FATAL" "$TBASE/t5.log" "БД отсутствует"
[ ! -f "$TBASE/missing/dir/none.db" ] && ok "T5 отсутствующая БД НЕ была создана bootstrap'ом" || bad "T5 файл БД создан!"

note "T6: БД 0 байт → запуск прерван"
mkdir -p "$TBASE/t6"; : > "$TBASE/t6/empty.db"
( cd "$BACKEND" && MC_VENV_DIR="$TBASE/t2-venv" MC_BOOTSTRAP_DRY_RUN=1 \
    DATABASE_URL="sqlite+aiosqlite:///$TBASE/t6/empty.db" \
    bash "$BOOT" --port 3010 ) >"$TBASE/t6.log" 2>&1
echo $? > "$TBASE/t6.log.rc"
expect_exit 10 "T6 DB 0 bytes → FATAL" "$TBASE/t6.log" "БД пустая"

note "T7: валидная временная БД → проверки пройдены"
mkdir -p "$TBASE/t7"; mk_dummy_db "$TBASE/t7/valid.db"
( cd "$BACKEND" && MC_VENV_DIR="$TBASE/t2-venv" MC_BOOTSTRAP_DRY_RUN=1 \
    DATABASE_URL="sqlite+aiosqlite:///$TBASE/t7/valid.db" \
    bash "$BOOT" --port 3010 ) >"$TBASE/t7.log" 2>&1
echo $? > "$TBASE/t7.log.rc"
expect_exit 0 "T7 валидная БД → OK" "$TBASE/t7.log"

# ---------------------------------------------------------------- T8: случайный интерпретатор
note "T8: bin/python3 — симлинк мимо venv → не принимается молча"
mkdir -p "$TBASE/fake-venv/bin"
ln -sf /usr/bin/python3 "$TBASE/fake-venv/bin/python3"
( cd "$BACKEND" && MC_VENV_DIR="$TBASE/fake-venv" MC_BOOTSTRAP_SKIP_DB_CHECK=1 \
    MC_BOOTSTRAP_DRY_RUN=1 bash "$BOOT" --port 3010 ) >"$TBASE/t8.log" 2>&1
echo $? > "$TBASE/t8.log.rc"
expect_exit 10 "T8 случайный интерпретатор отклонён" "$TBASE/t8.log" "не принадлежит venv"

# ---------------------------------------------------------------- T9: параллельный bootstrap
note "T9: два параллельных bootstrap на чистый venv → flock, без гонки, без дублей"
( cd "$BACKEND" && MC_VENV_DIR="$TBASE/t9-venv" MC_BOOTSTRAP_DRY_RUN=1 \
    MC_BOOTSTRAP_SKIP_DB_CHECK=1 bash "$BOOT" --port 3010 ) >"$TBASE/t9a.log" 2>&1 &
P1=$!
( cd "$BACKEND" && MC_VENV_DIR="$TBASE/t9-venv" MC_BOOTSTRAP_DRY_RUN=1 \
    MC_BOOTSTRAP_SKIP_DB_CHECK=1 bash "$BOOT" --port 3010 ) >"$TBASE/t9b.log" 2>&1 &
P2=$!
wait $P1; echo $? > "$TBASE/t9a.log.rc"
wait $P2; echo $? > "$TBASE/t9b.log.rc"
expect_exit 0 "T9a параллельный запуск №1" "$TBASE/t9a.log"
expect_exit 0 "T9b параллельный запуск №2" "$TBASE/t9b.log"
"$TBASE/t9-venv/bin/python3" -m pip check >/dev/null 2>&1 && ok "T9 venv консистентен после гонки (pip check)" || bad "T9 pip check не прошел"
INSTALLS=$(grep -c "восстановление из requirements" "$TBASE/t9a.log" "$TBASE/t9b.log" 2>/dev/null | awk -F: '{s+=$2} END {print s}')
[ "$INSTALLS" = "1" ] && ok "T9 установку выполнил ровно ОДИН процесс (flock)" || bad "T9 установок: $INSTALLS (ожидалась 1)"

# ---------------------------------------------------------------- T10: wiring supervisor
note "T10: backend-supervisor использует bootstrap.sh (wiring, без спавна)"
cd "$ROOT"
BUN_OUT="$(bun -e "
import { getSpawnSpec, ensureBackend } from '${ROOT}/src/lib/backend-supervisor.ts';
const s = getSpawnSpec();
const okSpec = s.cmd === 'bash' && s.args[0].endsWith('bootstrap.sh') &&
  s.args.includes('--port') && s.args[s.args.indexOf('--port')+1] === '3010' &&
  !s.args.includes('--reload');
console.log('SPEC_OK=' + okSpec);
const up = await ensureBackend(); // backend здоров → true, спавна НЕТ
console.log('ENSURE_OK=' + up);
" 2>&1)"
echo "$BUN_OUT" | grep -q "SPEC_OK=true" && ok "T10 spawn spec = bash bootstrap.sh :3010 без --reload" || bad "T10 spec: $BUN_OUT"
echo "$BUN_OUT" | grep -q "ENSURE_OK=true" && ok "T10 ensureBackend при живом backend → true (спавна нет, дубль не создан)" || bad "T10 ensure: $BUN_OUT"

echo "=== ИТОГ: PASS=$PASS FAIL=$FAIL (каталог тестов: $TBASE) ==="
[ "$FAIL" = "0" ] && exit 0 || exit 1
