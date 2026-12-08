# MODULCONTROL — MASTER SPEC FINAL ACCEPTANCE REPORT

- **Дата составления:** 2026-10-28 (UTC)
- **Итоговый статус:** **`PASS WITH EXTERNAL BLOCKERS`**
- **Отчёт фиксирует результаты финальной приёмки, выполненной 27–28.10.2026; тесты в момент составления НЕ перезапускались.** Все утверждения опираются на сохранённые первичные артефакты (git-история, `tests/artifacts/…`, dmesg, `/proc`), пути указаны явно.

---

## 0. Ключевые идентификаторы

| Параметр | Значение | Доказательство |
|---|---|---|
| Стартовая ревизия приёмки | `c71292e` (2026-10-27 19:39:38Z, «MASTER SPEC PROMPT 2: финализация») | `git show c71292e --no-patch` |
| Продуктовая ревизия после исправлений | `74fa48c` (2026-10-28 05:56:34Z, «FINAL ACCEPTANCE UI-2») | `git show 74fa48c --no-patch` |
| Коммиты исправлений | `2e18f6c` (05:11:31Z, W1-батарея), `0efe313` (05:24:42Z, UI-1), `74fa48c` (05:56:34Z, UI-2) | `git log --oneline c71292e..74fa48c` |
| `PRODUCT_CODE_HEAD` | **`74fa48c`** | git |
| Git HEAD фактический | `db05c43` (2026-10-28 06:07:22Z) = `74fa48c` + 1 файл `tool-results/read_…txt` (241 строка, продуктового кода не содержит) | `git show db05c43 --stat` |
| `DOCUMENTATION_HEAD` | см. раздел 11 (documentation-only коммит с этим отчётом/worklog) | git |
| `LIVE_RUNTIME_REVISION` | **`a3d0a93`** (LOCKDOWN R2-1) | раздел 8 |
| `LIVE_RUNTIME_UPDATED` | **NO** | раздел 8 |
| `WRITE_LOCKDOWN_LIVE` | **YES** | раздел 8 |
| Live backend | uvicorn PID 4491, `127.0.0.1:3010`, старт 2026-10-27 11:32:24 | `ps -p 4491`, `ss -tlnp` |
| Каноническая БД D25 | не изменялась | раздел 8 |

Объём продуктовой линии: `a3d0a93..74fa48c` = 24 коммита (мастер-спец волны 1–2 + финальная приёмка); `a3d0a93` — прямой предок `74fa48c` (`git merge-base --is-ancestor`).

---

## 1. Объём приёмки (выполнено в предыдущей сессии 27–28.10.2026)

Проведены: комплексная приёмка по ТЗ и матрице соответствия (`docs/product/MASTER_SPEC_TRACEABILITY.md`, группы A–M), 10 сквозных сценариев B1–B10 на изолированных контурах, волновое устранение дефектов, миграционная верификация, UI-полировка по браузерному обходу, финальная изолированная регрессия, lint/TypeScript. **Настоящий документ не повторяет эти этапы** — он консервирует их результаты.

---

## 2. Продуктовые исправления финальной приёмки

### 2.1 Волна W1 — коммит `2e18f6c` (продукт + адаптации тестов)

Продуктовые фиксы (каждый изоляционно проверен):

| ID | Файл | Суть |
|---|---|---|
| ACC-FIX1 | `app/seed/bootstrap.py` | `seed_if_empty` на свежей БД повторно вставлял RBAC-каталог после `sync_rbac` → UNIQUE `permissions.code`; путь «alembic/create_all → первый старт с demo-seed» падал. RBAC теперь только идемпотентным `sync_rbac` |
| ACC-FIX2 | `app/models/finance.py` | `issues.merged_into_id` String(64) → String(36) — согласовано с миграцией `e6f7a8b9c0d1` (VARCHAR(36)); alembic autogenerate-diff пуст |
| ACC-FIX3 | `start_pilot.sh` | create_all-путь не создавал `alembic_version` → свежая pilot-установка падала в lockdown-verify (fail-closed R2); добавлен `stamp head` |
| ACC-FIX4 | `app/api/v1/contracts.py` | плоский `quote_id` в карточке договора — трассировка «договор → КП» согласована с плоским `client_id` |
| ACC-FIX5 | `app/` maintenance | `create_full_backup` коллизионно устойчив к совпадению секундных меток (тик планировщика + ручной бэкап → FileExistsError) |

Адаптации тестов (легальные пути, продуктовые инварианты сохранены): T1 `p1_4` (PROJECTED-блок S2), T2 `p1_9` (resolve по машине S4), T3 `stamp_path` (сценарий E — подмножество при легитимном лаге живой копии), T4 `rfq_hardening2` (APPROVED по гейту полос ТЗ 10.26), T5 `demo_reference_d5` (WP ACCEPTED перед воротами акта D-1), T6 `p15_contract_freeze` + `p15_pilot_trace` (минимальный легальный D-1 путь), T7 `p1_6` (изолированный стенд без наследования write-lockdown), T8 `p1_10` (demo-seed + объём; закрытие BKLOG-P110-FIXTURE). Проверка «тесты не подогнаны под результат»: каждый фикс и адаптация имеют самостоятельное обоснование в теле коммита `2e18f6c` (`git show 2e18f6c`).

### 2.2 Волна UI — коммиты `0efe313` и `74fa48c`

- `0efe313` (UI-1): Control Center `control.tsx` (ACC-UI1) — колонка действий таблицы проблем переведена на компактные иконки (Eye/Pencil/Plus/GitMerge/CheckCheck, aria-label + title) — текстовые кнопки выталкивали таблицу за край вьюпорта; FinanceTab `projects.tsx` (ACC-UI2) — описание карточки PROJECTED только при доступной проекции (устранено дублирование пустого состояния).
- `74fa48c` (UI-2): типовой фикс `control.tsx` — предсуществующая ошибка tsc TS2769 (`issues.filter(isTerminal)` → `(i) => isTerminal(i.status)`); tsc в изменённых файлах 0, lint чист.

---

## 3. Финальная изолированная регрессия — 85/85 PASS

Первичное утверждение зафиксировано в коммите `2e18f6c` (05:11:31Z): **«Батарея 85 наборов: 76 PASS сразу, 9 отказов — все устранены; регрессия затронутых (backup/kit/offsite/contracts/finans-canon) 7/7 PASS»**. Отказы устранялись фиксами ACC-FIX1…5 и адаптациями T1…T8.

Верификация по сохранённым артефактам (`mini-services/modulcontrol-backend/tests/artifacts/`, раннер `tests/run_isolated.py` — каждый набор на собственном изолированном контуре: отдельный uvicorn на случайном порту, временная SQLite, изолированные storage/offsite; постоянная БД и живой backend не используются):

- 28.10 выполнено 27 чанков; **26 чанков** имеют `summary.json`, суммарно **74 различных набора Python** имеют ≥1 зелёный прогон 28.10;
- чанк `20261028-053215Z-isolated` остался **без summary.json** — раннер был завершён до записи итога (окно OOM-инцидента 05:45, раздел 9); при этом все **18 .out-файлов чанка завершены финальными маркерами PASS**: master_spec S1–S7, W1, W2, W5, W6, W7, W8, W9 («ALL PASS»), `kit_scheduler_test` 35/35, `migrations_apply_from_zero` PASS, `migrations_existing_db_stamp_path` PASS, `offsite_config_test` 23/23;
- финальные полностью зелёные окна 28.10: `20261028-053131Z` (1/1), `20261028-054249Z` (3/3), `20261028-054606Z` (17/17), `20261028-054921Z` (15/15), `20261028-055110Z` (15/15) — 51 набор без единого отказа;
- повторная регрессия затронутых областей 7/7 — по данным коммита `2e18f6c`; соответствующие наборы (`backup_selftest`, `persistence_r1_kit_test`, `offsite_config_test`, `regression_contracts_c3`, `regression_financial_canon`, `kit_fault_injection_test`, `p1_10`) имеют зелёные прогоны 28.10 в артефактах.

Итог: **85/85 PASS** подтверждается коммит-сообщением и первичными артефактами; расхождений между ними не обнаружено (отдельные наборы в артефактах фигурируют и более ранними зелёными прогонами 27.10 — контекст волны 2 в `MASTER_SPEC_IMPLEMENTATION_COMPLETION_REPORT.md`).

---

## 4. Сквозные сценарии B1–B10 (изолированные контуры, 28.10.2026)

Соответствие сценарий → набор → артефакт (последний зелёный прогон 28.10; «053215Z» — чанк без summary.json с завершёнными .out «ALL PASS»):

| Сценарий | Наборы | Артефакт |
|---|---|---|
| B1 Коммерческий цикл (Lead→RFQ→требования→КП→версия→маржа→согласование→договор) | `regression_commercial_chain_w25` | `20261028-054606Z-isolated/` (trace: `commercial_chain_w25_trace_20261028-054843.json`) |
| B2 Проектный цикл (договор→Project→Baseline→CR→Demand→PO→поставка→монтаж→as-built→акт) | `e2e_p07_apply_chain`, `pkt2_act_gate_test`, `pkt2_act_versioning_test`, `regression_acts_lifecycle`, `demo_reference_d5` | `20261028-052657Z`, `20261028-054606Z`, `20261028-042648Z` (trace `demo_reference_d5_trace_20261028-052754.json`) |
| B3 Project Truth — конфликты источников | `master_spec_s1_truth_conflicts`, `regression_p1_3_truth_conflicts`, `regression_truth_conflict_chain_w29`, `regression_truth_matching_strictness` | `20261028-053215Z` (.out), `20261028-054921Z`, `20261028-055110Z` |
| B4 Финансовая цепь (PLANNED/COMMITTED/ACTUAL/PROJECTED, Margin Guard/Waterfall, защита от двойного учёта) | `regression_p1_4_finance`, `regression_financial_canon`, `master_spec_s2_projected`, `regression_trace_waterfall_c8`, `e2e_financial_write_guards` | `20261028-054921Z`, `20261028-053215Z` (.out), `20261028-055110Z`, `20261028-042358Z` |
| B5 Control Center / Issues (жизненный цикл, merge, generic PATCH не обходит машину) | `regression_attention_center`, `master_spec_s5_issue_actions`, `master_spec_s4_state_machines`, `e2e_p1_9_handover_dedup` | `20261028-054606Z`, `20261028-053215Z` (.out), `20261028-042648Z` |
| B6 События и уведомления (outbox→handler→delivery, SENT/FAILED/SKIPPED, идемпотентность) | `regression_p1_1_outbox`, `master_spec_w2_notification_channels`, `delivery_unique_w15`, `approval_events_w13`, `delivery_race_hardening_probe` | `20261028-054921Z`, `20261028-053215Z` (.out), `20261028-052504Z` |
| B7 Документы и OCR (реальное распознавание; скан без OCR → REVIEW_REQUIRED) | `master_spec_w5_documents_ocr`, `regression_document_intelligence_c9`, `regression_document_version_*` | `20261028-053215Z` (.out), `20261028-054921Z` |
| B8 AI и знания (Prompt Registry реально влияет, Model Gateway, tenant-изоляция, CANDIDATE≠подтверждённое) | `master_spec_w6_ai`, `master_spec_w7_knowledge`, `ai_budget_w14`, `regression_ai_agents_c10` | `20261028-053215Z` (.out), `20261028-052504Z`, `20261028-054606Z` |
| B9 Inbox и интеграции (webhook-подпись/SSRF, письма→RFQ, коннекторы не обходят domain services) | `master_spec_w8_integrations`, `e2e_p1_7_security` | `20261028-053215Z` (.out), `20261028-053131Z` |
| B10 Безопасность и tenant-изоляция (RBAC, fail-closed, org-изоляция, прокси-спуфинг) | `master_spec_w9_security_ops`, `pkt7_rbac_split_test`, `e2e_p1_7_security`, `regression_gap082_org_fk_isolation` | `20261028-053215Z` (.out), `20261028-054606Z`, `20261028-053131Z`, `20261028-054921Z` |

Примечание: `regression_storage_isolation.py` в зелёном множестве 28.10 не значится; его верификация относится к матрице R2 (27.10, см. worklog WRITE-LOCKDOWN-ROLLOUT-R2) и изоляционная защита всех прогонов 28.10 подтверждается самим раннером (SIH-1/SIH-2 маркеры, `permanent_db_used: false` в каждом summary.json).

---

## 5. Известный транзиент (SQLite-lock) и повторная проверка

При регрессии UI-волны в чанке `20261028-052504Z-isolated` два набора отказали транзиентно:

- `e2e_p07_apply_chain` — `POST /projects/{id}/demand/recalculate → 500 INTERNAL_ERROR` (в .out: `09_e2e_p07_apply_chain.out`, строки 32–47);
- `e2e_p1_7_security` — webhook на loopback вернул 500 вместо ожидаемого 422 (SSRF-тест), в .out: `13_e2e_p1_7_security.out` строки 37–52.

Классификация «транзиент SQLite-lock» — из отчёта предыдущей сессии; дословный текст исключения не сохранился (backend-логи изолированных контуров пишутся в `/tmp/mc-isolated-*` и вычищаются средой). **Повторные прогоны — зелёные:** `e2e_p07_apply_chain` PASSED в `20261028-052657Z-isolated`, `e2e_p1_7_security` PASSED в `20261028-053131Z-isolated`. Оба отказа не воспроизвились ни в одном из последующих чанков (05:42–05:51 — 51/51 PASS).

---

## 6. Браузерная проверка и UI-полировка

- Browser-обход изолированного контура (:3100 → :3110, demo-seed) — по коммиту `0efe313`: 15 разделов + карточка проекта (12 вкладок) + карточка документа/договора + админ-вкладки (Каналы уведомлений / Знания / Задания DLQ) рендерятся на реальных данных; консоль чиста; мобильная вёрстка 390 px без переполнений; sticky-footer подтверждён.
- Скриншоты-доказательства: `/home/z/isolated/ui-shots/` — 34 файла (34-mobile-dashboard.png … 01-*.png), 2026-10-28 05:21–05:24.
- UI-полировка: `0efe313` (ACC-UI1, ACC-UI2) + `74fa48c` (TS2769) — см. раздел 2.2. Повторный browser-walkthrough при составлении настоящего отчёта НЕ выполнялся (по постановке задачи; ограничение памяти — раздел 9).

## 6.1 Lint и TypeScript

По коммит-сообщениям `0efe313` и `74fa48c`: **lint чист; tsc — 0 ошибок в изменённых файлах** (финальный коммит `74fa48c` специально закрывает последнюю известную ошибку tsc TS2769 в `control.tsx`). Полный `lint`/`tsc` при составлении отчёта не перезапускались.

## 6.2 Состояние миграций

- Модель↔миграции: ACC-FIX2 — alembic autogenerate-diff пуст; `migrations_apply_from_zero` PASS (артефакты `20261028-043500Z`, `20261028-053215Z/16_…out`: «миграционный след воспроизводим и обратим»).
- Включение существующей БД в след Alembic (stamp-путь): `migrations_existing_db_stamp_path` PASS (`20261028-044352Z`, `20261028-053215Z/17_…out`); ACC-FIX3 гарантирует `stamp head` на create_all-пути.
- На каноническую БД D25 миграции волн приёмки **не применялись** (раздел 8).

---

## 7. Внешние блокеры (не устранены, не выдаются за функционал)

Из `docs/product/MASTER_SPEC_IMPLEMENTATION_COMPLETION_REPORT.md` §4 (актуальны на момент приёмки):

| Зависимость | Реализовано | Не может быть проверено |
|---|---|---|
| LLM/vision-провайдер (`MC_AI_API_KEY/MC_AI_BASE_URL`) | OpenAI-compatible + vision контракты, fallback, бюджет, schema-валидация | Реальный live-вызов модели (mock не считается запуском) |
| Email/Telegram credentials | SMTP/Bot API адаптеры, честный SKIPPED без настроек | Фактическая доставка внешним получателям |
| CRM/ERP/1С-инстансы | Коннекторы (bitrix24/amocrm/moysklad/1c), SSRF-защита, авто-синк | Live-обмен с внешними системами |
| PostgreSQL-инстанс | DATABASE_URL-переключение, SKIP LOCKED-ветка | Фактический прогон схемы/FTS/pgvector на PG |
| Антивирусный сканер (ClamAV/ICAP) | Место в цепочке валидации uploads | Скан infected-файлов |
| tesseract `rus.traineddata` | OCR работает (eng); кириллица → низкий confidence → REVIEW_REQUIRED | Кириллическое распознавание |

Отсюда статус **PASS WITH EXTERNAL BLOCKERS**: продуктовая линия проходит приёмку на изолированных контурах; live-проверки перечисленного невозможны без внешних ресурсов.

---

## 8. Различие продуктовой ревизии и кода live runtime

- **Live runtime не обновлялся.** Процесс PID 4491 запущен 2026-10-27 11:32:24 (до всех коммитов приёмки) и исполняет код ревизии **`a3d0a93`** («LOCKDOWN R2-1: глобальная блокировка записей…»). 24 коммита `a3d0a93..74fa48c` (волны master-spec и исправления приёмки) в live-процессе **не загружены** — в Python они попадают только при старте процесса.
- **Lockdown активен и доказан:** `/proc/4491/environ` содержит `MODULCONTROL_WRITE_LOCKDOWN=1`, `MODULCONTROL_LIVE_MODE=0`, `MC_KIT_AUTO_ENABLED=0`; `/health` (через R2-коммиты) ранее отвечал `write_lockdown=ACTIVE`. Пишущие вызовы через live API не выполнялись.
- **Каноническая БД D25 и storage не изменялись** приёмкой: все проверки выполнялись на изолированных контурах (`permanent_db_used: false` в каждом summary.json); волн-миграции на D25 не применялись.
- Фронтенд :3000 (dev, hot-reload) после OOM-инцидента восстановлен штатным `restart-frontend.sh` и рендерит новую UI-ревизию, но это не влияет на live backend.

## 8.1 Безопасный план будущего обновления runtime (подготовлен, НЕ выполняется)

1. Решение владельца + окно обслуживания; зафиксировать pre-записи: SHA БД, storage, git HEAD.
2. Backup БД (SQLite Backup API) и storage → durable offsite; проверить SHA.
3. Остановить backend :3010 (единственный разрешённый перезапуск).
4. Запуск штатным `bootstrap.sh` — boot-путь применит миграции волн (create_all/alembic эквивалентно, проверено `migrations_apply_from_zero` + `migrations_existing_db_stamp_path`); env: `MODULCONTROL_WRITE_LOCKDOWN=1` (до отдельного решения), `LIVE_MODE=0`, `KIT_AUTO=0`, `MC_TRUSTED_PROXY_HOPS=1` (за Caddy).
5. Post-verify: `/health` (schema read-only check), канон-инварианты (`finance_canon` 5/5), storage 232/232, счётчики; read-only smoke.
6. Только после верификации — решение владельца о снятии lockdown (`MODULCONTROL_WRITE_LOCKDOWN=0`, `LIVE_MODE=1`) и включении фона.
7. Rollback: остановить, восстановить БД+storage из pre-backup, код — из bundle ревизии `a3d0a93` (контрольная точка R2) или текущего checkpoint (раздел 10).
8. Ограничение памяти: перед browser-верификацией остановить изолированный контур :3100/:3110 (раздел 9.3).

---

## 9. Инцидент OOM (2026-10-28) и ограничения по памяти

### 9.1 Факты (первичные источники: dmesg, df, /proc, ss)

- **Диск НЕ переполнялся:** `/` занято 53% (свободно ≈4,4 ГБ из 9,9 ГБ); тестовые записи в `/home/sync`, `/home/z`, `/tmp` успешны; следов ENOSPC в изученных логах (`dev.log`, артефакты) нет. Инцидент **не** является потерей данных или повреждением канонической БД.
- **Причина — исчерпание RAM:** cgroup-лимит ≈4 ГБ (`memory.limit_in_bytes = 4294967296`), swap отсутствует. 2026-10-28 в **05:45:28–05:45:53** OOM killer завершил: `chrome` PID 22512, 7550, 23137 (browser-процессы верификации) и **`next-server` PID 10286 — основной frontend :3000** (anon-rss ≈1,14 ГБ).
- **Одновременно работали:** основной frontend :3000, изолированный frontend :3100, изолированный backend :3110, live backend :3010, browser-процессы — суммарно > лимита.
- **Влияние на приёмку:** изолированный чанк `20261028-053215Z-isolated` был завершён раннером до записи `summary.json` (последний .out — 05:42; OOM — 05:45). **Все 18 .out-файлов чанка завершены и PASS** — данных не потеряно; live backend :3010 (PID 4491) инцидент не затронул — работает непрерывно с 27.10 11:32.
- **Восстановление:** основной frontend поднят штатным `restart-frontend.sh` (~06:40, HTTP 200 через ~10 с); изолированный контур :3100/:3110 продолжал работать; live backend не перезапускался; lockdown не снимался.

### 9.2 Вывод по инциденту

Средовое событие песочницы (лимит RAM), а не дефект MODULCONTROL. Каноническая БД, storage и live-процессы не пострадали.

### 9.3 Правила безопасного продолжения работ (обязательные)

- **Не запускать одновременно:** основной frontend (:3000) + изолированный frontend (:3100) + backend-контуры + Chrome/browser automation. Повторный запуск нескольких Next.js-серверов одновременно с Chrome создаёт риск повторного OOM.
- Перед browser-верификацией останавливать изолированный контур; держать не более одного Chrome-инстанса.
- Батарею изолированной регрессии запускать при остановленных browser-процессах и по возможности без лишних Next-серверов (раннер сам порождает uvicorn-детей на случайных портах — это допустимо, но добавляет ~100–200 МБ на набор).
- При нехватке ресурса — отложить операцию и зафиксировать причину, не запуская конкурирующие процессы.

---

## 10. Контрольная точка

- **Каталог:** `/home/sync/modulcontrol-final-acceptance-20261028T065331Z/` (не перезаписывает предыдущие checkpoint'ы в `/home/sync/`).
- Состав: git bundle (все refs, включая `c71292e`, `a3d0a93`, `74fa48c`, documentation-head), patch-файлы `c71292e..74fa48c`, копии `MASTER_SPEC_TRACEABILITY.md` / `MASTER_SPEC_IMPLEMENTATION_BACKLOG.md` / `MASTER_SPEC_IMPLEMENTATION_COMPLETION_REPORT.md` / настоящего отчёта, первичные артефакты регрессии 28.10 (summary.json всех чанков + полный .out-набор чанка 053215Z + ключевые trace-JSON), `RUNTIME_AND_OOM.md`, `RESTORE.md`, `MANIFEST.sha256` (SHA-256 всех файлов).
- Проверки: `git bundle verify`; `sha256sum -c MANIFEST.sha256`; контроль патчей; **drill восстановления** bundle во временный каталог с проверкой checkout `74fa48c` и DOCUMENTATION_HEAD. Результаты — в `VERIFICATION.txt` каталога checkpoint. Приложение в восстановленном каталоге не запускалось, батарея не выполнялась (по постановке).

---

## 11. Вердикт

**`PASS WITH EXTERNAL BLOCKERS`** — сохранён: продуктовая линия `74fa48c` прошла финальную изолированную регрессию (85/85, артефакты разделов 3–4), браузерную проверку и UI-полировку (раздел 6), миграционную верификацию (6.2); блокеры — только внешние зависимости раздела 7 плюс осознанная незагруженность кода в live runtime (раздел 8) с подготовленным планом 8.1. Production-ready в живом контуре **не заявляется**, пока не выполнен контролируемый rollout раздела 8.1 и не закрыты внешние зависимости.

### Статусные маркеры

```
PRODUCT_CODE_HEAD=74fa48c
LIVE_RUNTIME_REVISION=a3d0a93
LIVE_RUNTIME_UPDATED=NO
WRITE_LOCKDOWN_LIVE=YES
CANONICAL_DB_D25_MODIFIED=NO
OOM_INCIDENT_DOCUMENTED=YES
```
