# RELEASE_GATE — чеклист перед release (ТЗ ч.3 §50, R-03-050)

Правило ТЗ: **упал критический тест → release blocked**. Все прогоны —
изолированный контур (`tests/run_isolated.py`: отдельный uvicorn, случайный
порт, временная SQLite-БД, временные storage/offsite; живой :3010 не трогается).

## 1. Стадии по порядку (следующая не начинается при красной предыдущей)

| # | Стадия | Наборы (фактические) | Критерий |
|---|---|---|---|
| 1 | Lint/типы | eslint/tsc для `src/**` (frontend), ruff/py-компиляция backend | 0 ошибок |
| 2 | Unit/integration API | `w14_block_a_rules`, `w14_block_b_api`, `w14_block_d_ai`, `w14_block_e_integrations`, `w14_block_f_data`, `w14_block_g_security`, `ai_budget_w14` + регрессии `regression_*` (30+), `master_spec_*`, `e2e_p*` | 0 FAIL |
| 3 | E2E сценарий | `w13_7_automated_e2e` — 15 переходов цепочки (лид→…→закрытие) | 15/15 |
| 4 | Миграции | `migrations_apply_from_zero` (+ `migrations_existing_db_stamp_path`) | apply без ошибок, diff пуст |
| 5 | AI evaluation gate | golden dataset прогон: `w14_block_d_ai` D7 + `regression_ai_agents_c10` (30+ кейсов/6 агентов) | gate PASS (порог агента) |
| 6 | Security checks | `w14_block_g_security` (83), `e2e_p1_7_security`, `security_w12_def015_def023` | 0 FAIL |
| 7 | Smoke живого контура | `tests/smoke/run_smoke.py` | PASS, конверты/права/org-изоляция |

Запуск: `python3 tests/run_isolated.py tests/<suite>.py [tests/<suite2>.py …]` —
итог в `tests/artifacts/<stamp>/summary.json` (верифицируемый протокол).

## 2. Критические тесты (падение = блок)

- финансовый канон: `regression_financial_canon`, `e2e_financial_write_guards`;
- ворота D-1/переходы: `pkt2_act_gate_test`, `master_spec_s4_state_machines`,
  `w13_7_automated_e2e`;
- org-изоляция/tenant: `regression_gap082_org_fk_isolation`,
  `regression_storage_isolation`;
- конверт/контракт: `w14_block_b_api` (B4 OpenAPI-drift), `tests/smoke`;
- безопасность: `w14_block_g_security`, `e2e_p1_7_security`;
- AI gate: `w14_block_d_ai` D7 (gate PASS обязателен).

## 3. Отчёт о релизе (фиксируется в worklog/доке)

Дата, коммит-состояние (без git-команд в автоматике), полный список наборов со
статусами (PASSED/FAILED + число проверок), отклонения/известные дефекты,
решение go/no-go.

## 4. Честный статус автоматизации

- Процедура и наборы — РЕАЛЬНЫЕ и воспроизводимые (протоколы в artifacts);
- автоматического «кнопки release» с блокировкой пайплайна НЕТ: стадия 1 и
  go/no-go выполняются вручную; CI-конфигов в репозитории нет
  (`docs/dev/STACK.md` R-03-084) — gate = дисциплина по этому чеклисту;
- волновая практика: после КАЖДОГО backend-блока — свежий прогон своего набора +
  смежных (W14_PLAN принцип), что и есть фактическая защита регрессий.

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-03-050 (unit+integration+E2E+AI eval+security перед release) | PARTIAL | чеклист/стадии/крит-список — DONE; автоматический блокер пайплайна — нет (CI отсутствует) |
| W13-7 регрессия | VERIFIED | `tests/w13_7_automated_e2e.py` 15 переходов, обязателен после backend-блоков |
| изолированность прогонов | VERIFIED | tests/run_isolated.py (SIH-1/SIH-2, артефакты summary.json) |
