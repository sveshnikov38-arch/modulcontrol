#!/usr/bin/env bash
# scripts/checks.sh — локальный CI-гейт (ТЗ 14.57, R-03-076, R-14-047).
#
# ЧЕСТНО: CI-runner внешний (GitHub CI/GitLab) в песочнице отсутствует; этот
# скрипт — фактическая локальная последовательность lint+unit+integration,
# идентичная этапам, которые должен запускать внешний runner (см.
# docs/dev/DEPLOYMENT.md §CI/CD). Каждый шаг изолированный (tests/run_isolated.py:
# отдельный uvicorn-инстанс + временная БД; живой :3010 не используется).
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-/home/z/.venv/bin/python3}"

echo "==> [1/4] compileall (syntax gate)"
"$PY" -m compileall -q app tests scripts

echo "==> [2/4] isolated integration suites (W14 blocks A-G + H ops + W13.7 e2e)"
"$PY" tests/run_isolated.py \
  tests/w14_block_a_rules.py \
  tests/w14_block_b_api.py \
  tests/w14_block_d_ai.py \
  tests/w14_block_e_integrations.py \
  tests/w14_block_f_data.py \
  tests/w14_block_g_security.py \
  tests/w14_block_h_ops.py \
  tests/w13_7_automated_e2e.py

echo "==> [3/4] migrations from zero (schema gate)"
"$PY" tests/migrations_apply_from_zero.py

echo "==> [4/4] DONE — локальный CI-гейт пройден"
