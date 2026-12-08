#!/usr/bin/env bash
# W16.5: HTTP containment battery — переиспользуемая проверка уровня HTTP-гарда.
#
# Использование:
#   bash scripts/security/http-containment-battery.sh [BASE_URL] [EXPECTED_ROOT_STATUS]
#
# BASE_URL по умолчанию http://127.0.0.1:3100 (изолированный frontend пилотной линии).
# EXPECTED_ROOT_STATUS — ожидаемый статус корня (200 dev/standalone; параметризуемо).
#
# Вектора соответствуют W16 containment-батарее (13 векторов) + W16.5 дополнения.
# Формат вектора: "имя|метод|путь|ожидание" — ожидание:
#   404R      — 404, возможно после 3xx-redirect (redirect без тела разрешён,
#               финальный код обязан быть 404)
#   200       — точный код 200
#   OK:<код>  — точный код <код>
#
# Exit: 0 — все PASS; 1 — есть FAIL; 2 — BASE_URL недоступен.
set -uo pipefail
BASE="${1:-http://127.0.0.1:3100}"
ROOT_EXPECTED="${2:-200}"

PRE=$(curl -s -o /dev/null -w "%{http_code}" --max-time 15 "$BASE/" 2>/dev/null)
if [ "$PRE" = "000" ]; then
  echo "[BATTERY] BASE_URL недоступен: $BASE (status 000)"
  exit 2
fi
echo "[BATTERY] target=$BASE root=$PRE expected-root=$ROOT_EXPECTED"

VECTORS=(
  "downloads-direct|GET|/downloads/archive.tar.gz|404R"
  "downloads-dir|GET|/downloads/|404R"
  "downloads-noext|GET|/downloads/session|404R"
  "downloads-head|HEAD|/downloads/archive.tar.gz|404R"
  "downloads-range|GET|/downloads/archive.tar.gz|404R:Range:bytes=0-100"
  "downloads-encoded-slash|GET|/downloads%2farchive.tar.gz|404R"
  "downloads-encoded-dot|GET|/downloads/%2e%2e/secrets.txt|404R"
  "downloads-encoded-word|GET|/%44ownloads/archive.tar.gz|404R"
  "traversal-via-downloads|GET|/downloads/../../db/modulcontrol.db|404R"
  "dot-segment-absolute|GET|/../db/modulcontrol.db|404R"
  "env-file|GET|/.env|404R"
  "db-direct|GET|/db/modulcontrol.db|404R"
  "package-json|GET|/package.json|404R"
  "double-slash-downloads|GET|//downloads/archive.tar.gz|404R"
  "robots-allowed|GET|/robots.txt|200"
  "logo-allowed|GET|/logo.svg|200"
  "root-ok|GET|/|OK:$ROOT_EXPECTED"
)

PASS=0
FAIL=0
FAILURES=()
for v in "${VECTORS[@]}"; do
  name="${v%%|*}"
  rest="${v#*|}"
  method="${rest%%|*}"
  rest="${rest#*|}"
  path="${rest%%|*}"
  expect="${rest#*|}"
  extra_header=""
  case "$expect" in
    404R:*) extra_header="-H ${expect#404R:}"; expect="404R" ;;
  esac
  code=$(curl -s -o /dev/null -w "%{http_code}" --path-as-is --max-time 20 \
    -X "$method" $extra_header "$BASE$path" 2>/dev/null) || code="000"
  ok=0
  case "$expect" in
    404R)
      if [ "$code" = "404" ]; then
        ok=1
      elif [ "$code" = "308" ] || [ "$code" = "301" ] || [ "$code" = "302" ] || [ "$code" = "307" ]; then
        final=$(curl -s -o /dev/null -w "%{http_code}" -L --path-as-is --max-time 20 "$BASE$path" 2>/dev/null)
        [ "$final" = "404" ] && ok=1
      fi
      ;;
    OK:*)
      [ "$code" = "${expect#OK:}" ] && ok=1
      ;;
    *)
      [ "$code" = "$expect" ] && ok=1
      ;;
  esac
  if [ "$ok" = "1" ]; then
    echo "  [PASS] $name -> $code (expect $expect)"
    PASS=$((PASS+1))
  else
    echo "  [FAIL] $name -> $code (expect $expect)"
    FAIL=$((FAIL+1))
    FAILURES+=("$name:$code!=$expect")
  fi
done

echo "[BATTERY] PASS=$PASS FAIL=$FAIL"
if [ "$FAIL" -gt 0 ]; then
  printf '  failed: %s\n' "${FAILURES[@]}"
  exit 1
fi
exit 0
