# MODULCONTROL — PILOT TEST REPORT (реальные прогоны W16-PILOT-READINESS)

Дата: 2026-11-12. Код: `integration/w16-pilot-candidate` @ `ff7d48dc828ca427a5347569266b2e14a8cc86f5`.
Каждый набор — изолированный контур `tests/run_isolated.py` (uvicorn на случайном порту,
временная SQLite-БД, изолированный storage: SIH-1/SIH-2; постоянная БД и боевой backend
не используются). Сохранённые исторические отчёты подтверждением не служат — все
результаты ниже из фактических запусков этой сессии с exit code и артефактами.

## 1. W16 (86 проверок)

| # | Команда | Exit | Результат | Артефакт |
|---|---|---|---|---|
| 1 | `/home/z/.venv/bin/python3 tests/run_isolated.py tests/w16_block_a_industry_holding.py` | 0 | **42/42 PASS** (5.7s) | tests/artifacts/20261112-190221Z-isolated/01_….out |
| 2 | `… run_isolated.py tests/w16_block_b_documents_integrations.py` | 0 | **28/28 PASS** | tests/artifacts/20261112-190230Z-isolated/01_….out |
| 3 | `… run_isolated.py tests/w16_block_c_security.py` | 0 | **16/16 PASS** | tests/artifacts/20261112-190241Z-isolated/01_….out |

Итого W16: **86/86 PASS** (42+28+16).

## 2. D-SI-500

| # | Команда | Exit | Результат | Артефакт |
|---|---|---|---|---|
| 4 | `… run_isolated.py tests/w16_dsi500_stock_in_retry.py` | 0 | **14/14 PASS** (9.1s): U1-U4 контракт retry, E1-E3 индуцированные гонки (200@+1484ms, 1 IN-движение, 0 дублей, остаток=5, идемпотентность) | tests/artifacts/20261112-190204Z-isolated/01_….out |
| 5 | Повторные конкурентные stock-in (живой смоук, восстановленная БД) | — | авто-приход в точке приёмки + явный stock-in → 200, movements_created=0 (prior-проверка), дублей нет | /home/z/pilot-restore/runtime-api-smoke-20261112.log |
| 6 | Rollback при ошибках / поведение при временной блокировке | — | покрыто U2/U2b (rollback+backoff) и E1b/E3b (работа под исчерпанным busy_timeout) | там же |

## 3. Регрессия

| # | Команда | Exit | Результат | Артефакт |
|---|---|---|---|---|
| 7 | `… run_isolated.py tests/master_spec_w5_documents_ocr.py tests/master_spec_w8_integrations.py tests/w14_block_e_integrations.py tests/e2e_p1_10_backup_restore.py` | 0 | **4/4 PASSED** (w5; w8 252.2s; w14e 73.5s; p1_10 7.8s) | tests/artifacts/20261112-190252Z-isolated/01..04_….out |

## 4. W13-7 E2E — три последовательных прогона на исправленной линии

| # | Команда | Exit | Результат | Артефакт |
|---|---|---|---|---|
| 8 | `… run_isolated.py tests/w13_7_automated_e2e.py` (прогон 1) | 0 | **ALL 15 TRANSITIONS PASS, 54 checks** (7.0s), run W13-E2E-AUTO-20261112-190847 | tests/artifacts/20261112-190842Z-isolated/01_….out |
| 9 | (прогон 2) | 0 | **ALL 15 TRANSITIONS PASS, 54 checks**, run …-190850 | tests/artifacts/20261112-190853Z-isolated/01_….out |
| 10 | (прогон 3) | 0 | **ALL 15 TRANSITIONS PASS, 54 checks** (54 [PASS] в транскрипте), run …-190858 | tests/artifacts/20261112-190904Z-isolated/01_….out |

Требование «не менее трёх последовательных запусков» выполнено: 3/3 PASS.

## 5. security_w12 (известный legacy drift — сигнатура зафиксирована, не исправлялась)

| # | Команда | Exit | Результат | Артефакт |
|---|---|---|---|---|
| 11 | `… run_isolated.py tests/security_w12_def015_def023.py` | 1 | **9 PASS / 5 FAIL** — та же сигнатура, что при приёмке (pre-existing на W15 c3c2160): FAIL-ы все в блоке выдачи download-ссылки (403 DOCUMENT_PROVENANCE_UNKNOWN на непроверенном происхождении загрузки смоука). Ожидания НЕ изменялись, исправление не выполнялось (по ограничению задачи дрейф не чинить искусственно) | tests/artifacts/20261112-190916Z-isolated/01_….out |

## 6. Runtime-смоук (восстановленная БД, изолированные порты :3110/:3100)

Скрипт: `/home/z/pilot-restore/pilot_runtime_api_smoke.py`; транскрипт:
`/home/z/pilot-restore/runtime-api-smoke-20261112.log`. Итог: **49/50 PASS** —
единственный «FAIL» — завышенное ожидание скрипта (ожидал movements≥1 от явного
stock-in после того, как авто-приход уже создал движение в точке приёмки; система
вернула 200 и 0 движений — корректная идемпотентность, остаток=5 подтверждён).
Покрыто: health/PRAGMA(wal,5000)/auth/401/разделы/tenant-isolation(0 утечек, 404 на
чужой проект)/живой сценарий/финансы/404-ошибки API. UI-обход: скриншоты
/home/z/pilot-restore/ui-shots/01–15, консоль и page errors — 0.

## 7. Сводка

- Реально выполнено проверок этой сессией: 14 (D-SI-500) + 86 (W16) + 4 набора регрессии
  + 3×54 (w13_7) + 14 (security_w12, из них 9 PASS) + runtime-смоук 50 чек-пунктов + UI-обход.
- Все обязательные батареи зелёные на коде `ff7d48d` (пилотная линия); известный
  security_w12 drift сохраняет прежнюю сигнатуру 9/5 и вне батареи 17/17.
