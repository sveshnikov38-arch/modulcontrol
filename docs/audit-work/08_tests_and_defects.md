# MODULCONTROL — ТЕСТЫ И ИЗВЕСТНЫЕ ДЕФЕКТЫ (Task ID: 2-c, мастер-аудит 17.10.2026)

**trace:** 1a149bb5e527a2b1 · **Режим:** READ-ONLY. Тесты НЕ запускались; код/конфиги/БД не изменялись (БД — только ro-замеры, помечены «ro-SQL 17.10»).
**Метод:** инвентаризация `mini-services/modulcontrol-backend/tests/` по шапкам файлов; сверка последних прогонов по worklog.md, docs/ и `tests/artifacts/*/summary.json`; дефекты — из MASTER_SYSTEM_AUDIT (D.8–D.10), P0_INTEGRITY_HARDENING, ROADMAP_RECONCILIATION (§12–19), PILOT_LIMITATIONS, durable-отчётов G-1 в `/home/sync/modulcontrol-master-recovery-20261016/reports/`.
**Правила выводов:** наличие тест-файла ≠ покрытие; «зелёный общий результат» ≠ подтверждение всех сценариев; каждый статус теста привязан к дате/версии кода (STALE-анализ после P0-1 15.10 и G-1 16–17.10 — §5).

---

## §1. Инвентаризация тестов

### 1.1. Состав каталога

`tests/` содержит **32 исполняемых набора** (18 `regression_*`, 8 `e2e_*`, 3 пилотных `p15_*/p1_6_*`, 2 selftest, smoke-suite `run_smoke.py` 2333 строки / 16 сценариев) и **5 инфраструктурных файлов** (`run_isolated.py` — арбитр изоляции, `isolated_backend.py` — отдельный uvicorn+tempdir-SQLite, `storage_isolation.py` — SIH-контракт, `_snapshot_race_worker.py` — воркер межпроцессной гонки, `smoke/smoke_common.py` — каркас smoke). Инвентаризация совпадает с AUD-7 (worklog:3298, «27 исполняемых наборов» на 15.10 утра — с тех пор добавлены `regression_p0_integrity`, `regression_storage_isolation`).

**Изоляция (фактическая):** все зачётные прогоны с 14.10 идут через `tests/run_isolated.py` → `isolated_backend.py:1-25` (отдельный uvicorn на случайном порту, tempdir-SQLite/storage/offsite, `MC_SEED_DEMO_ON_START=false`; живой :3010, рабочая БД и SMOKE-орг 6bc26831 не используются ни чтением, ни записью). `run_isolated.py:64-76` — SIH-2 fail-closed пре-диспетч-скан: файл, затрагивающий backup/maintenance-поверхности без гарда, получает `[REFUSED]`. `smoke_common.py:32-43` — прямой прогон против живого :3010 запрещён (RuntimeError). Старый стиль «SMOKE-организация на живом контуре» (`register_or_login`) остался только в шапках p15_*/e2e_p1_5/p1_6/p07, но фактически эти наборы с 15.10 запускаются внутри изолированного контура.

**Артефакты:** `tests/artifacts/<stamp>-isolated/` — stdout + `summary.json` каждого прогона (верифицируемые доказательства). Последняя большая батарея — штампы `20261015-072024Z…20261015-080601Z` (15.10, 07:20–08:06 UTC, цикл P0-1).

### 1.2. Таблица наборов

Статусы: **PASS** = подтверждённый результат (где зафиксирован); **FAIL** = подтверждённый провал (частичный); **STALE** = результат относится к другой версии кода/теста; **NOT VERIFIED** = записи о прогоне не найдено. «15.10 батарея» = P0-1 PHASE 3, worklog:3579 + `docs/P0_INTEGRITY_HARDENING_2026-10-15.md` §D (строки 68–99) + artifacts.

| # | Файл | Назначение (что фиксирует) | Тип | Домен | Последний зафиксированный прогон | Статус |
|---|---|---|---|---|---|---|
| 1 | `regression_p0_integrity.py` (727 стр.) | S1 нестроковый status (9 сущностей × 8 форм, 422 до setattr, состояние/финансы/аудит/outbox не меняются); S2 API-key/tenant (fail-closed 401, чужое 404, org_id-подмена, аудит source=API); S3 приёмка через машину PO (422 на SENT→RECEIVED, атомарность, ге=0, повтор 422); S4 as-built (ENDPOINT_ONLY 409, CHECKED→APPROVED единственный путь, checked_by сервер) — 226 проверок | regression/negative | права, статус-машины, tenant, приёмка | 15.10 07:46: **226/226** (P0-1 §D №1; до фиксов 140 FAIL — воспроизведение) | PASS 15.10 (код S1–S4 не менялся после; харнесс заменён G-1 16.10 — см. §5) |
| 2 | `regression_rfq_traceability.py` (683) | 20 сценариев ТЗ §9: lineage требований, цикл уточнений append-only, покрытие КП по доказанной связи, pre-send checklist, P1-5 версия-согласование, сквозная трасса, «закупка ≠ исполнение», tenant 404, чистота GET | regression | RFQ/КП, трассировка | 15.10 07:52 ALL PASSED (P0-1 §D №19; ранее 60/60 13.10 — RR:275) | PASS 15.10 |
| 3 | `regression_rfq_hardening2.py` (710) | 18+4 сценариев: re-extraction без потери связей (ARTICLE_EXACT/фрагмент/SUPERSEDED), NEEDS_MANUAL_MATCH, политика готовности WARN/BLOCK/CONTROLLED_OVERRIDE, override привязан к версии | regression | RFQ/КП | 15.10 07:52 PASSED (артефакт 20261015-075240Z; ранее 64/64 13.10 — RR:307) | PASS 15.10 |
| 4 | `regression_financial_canon.py` (903) | 16 сценариев + R1–R3 воспроизведения (82 000/167 160/249 160): ручные ACTUAL не теряются, нет двойного счёта, D-10 расхождение PO детектируется, аванс ≠ выручка, канон не читает projects.actual_*, D-7 корректировки, Margin Guard, согласованность truth=finance=closure=analytics | regression | финансы/канон | 15.10 07:47 **82/82** (P0-1 §D №6) | PASS 15.10 |
| 5 | `regression_po_transitions.py` (454) | Машина PURCHASE_ORDER: данные UI-карточки, легальные/нелегальные переходы (422), RBAC (VIEWER/PM 403, динамическое право APPROVAL→SENT), чужая org 404, повтор/self-loop без дубля COMMITTED, аудит TRANSITION, PR→PO→поставка | regression | закупки | 15.10 07:47 **49/49** (P0-1 §D №2; создан 14.10 po-ui — RR:405) | PASS 15.10 |
| 6 | `regression_acts_lifecycle.py` (349) | Машина ACT DRAFT→SUBMITTED→APPROVED/REJECTED, SUBMITTED→APPROVED требует amount>0, синхронизация Revenue(ACT), 403/404, аудит+outbox, GET-чистота | regression | закрытие/акты | 15.10 07:48 **34/34** (P0-1 §D №10; создан 14.10 — RR:338) | PASS 15.10 |
| 7 | `regression_delivery_acceptance.py` (678) | Машина DELIVERY (EXPECTED→…→ACCEPTED/PARTIALLY/REJECTED), результаты осмотра по позициям, ACTUAL = принятое×цена, lineage SPEC→PO→DELIVERY, supply-trace, дефициты, права/404 | regression | поставки/приёмка | 15.10 07:47 **71/71** (P0-1 §D №3; создан 14.10 dac — RR:366) | PASS 15.10 |
| 8 | `regression_spec_linking.py` (471) | Ручное сопоставление link-spec: EXPLICIT-связь, отказы без изменения (чужая org/проект/поставка), запрет молчаливой перезаписи, заморозка терминала, идемпотентность, аудит old→new, VIEWER 403 | regression | спецификации/поставки | 15.10 07:47 **30/30** (P0-1 §D №5; создан 14.10 msl — RR:387) | PASS 15.10 |
| 9 | `regression_shortage_resolution.py` (555) | Resolve-контракт: AUTO_CLOSE/PARTIALLY/CANCEL_NEED, отмена без фиктивного покрытия, 422 терминалы, Idempotency-Key, RBAC 403/200, чужая org 404, Closure Gate следует за фактом | regression | поставки/дефициты | 15.10 07:47 **47/47** (P0-1 §D №4; создан 14.10 — RR:423) | PASS 15.10 |
| 10 | `regression_attention_center.py` (532) | 15 сценариев ТЗ: 8 категорий, дедуп dedup_key, stale-согласования, Margin Guard BLOCKED, Closure Gate, tech_health ≠ бизнес-проблема, фильтры, tenant, GET-чистота | regression | центр внимания | 15.10: 1-й прогон FAIL (wait_quiescent 60с после 66с smoke), повтор **PASSED** (artifacts 20261015-074744Z→075131Z; P0-1 §C.5/§D №8) | PASS 15.10 (известная нестабильность тестового слоя) |
| 11 | `regression_truth_persistence.py` (461) | 17 сценариев FINALIZATION: POST snapshots идемпотентность, append-only версии, per-project lock, tenant 404, 403, RESOLVED_BY_USER только явно, baseline v1/v2, UNMATCHED, D-10 по живой БД ro | regression | Project Truth | 15.10 07:52 PASSED (P0-1 §D №16; ранее 39/39 12.10 — RR:51) | PASS 15.10 |
| 12 | `regression_truth_matching_strictness.py` (297) | A: одинаковые описания/цены не склеиваются, DESCRIPTION_FALLBACK удалён; B: PART_NUMBER; C: межпроцессная уникальность снимков (UNIQUE-индекс, 2 процесса) | regression | Project Truth | 15.10 07:52 PASSED (P0-1 §D №17; ранее 15/15 12.10 — RR:51) | PASS 15.10 |
| 13 | `regression_p1_1_outbox.py` (298) | Multi-org контекст событий, nested emit, отказ одного события не блокирует очередь, head-of-line, retry/dead-letter, идемпотентность уведомлений, дренирование backlog, сброс job-context | regression | события/воркер | 15.10 07:52 **22/22** (P0-1 §D №20) | PASS 15.10 |
| 14 | `regression_p1_3_truth_conflicts.py` (219) | Source Priority: RESOLVED/CONFLICT, ранги (APPROVED_SPECIFICATION>CONTRACT>USER>AI), AI не решает конфликт, нет ложных конфликтов, детерминированность | regression (unit-стиль, tempdir-БД) | Project Truth | 15.10 07:52 **22/22** (P0-1 §D №21) | PASS 15.10 |
| 15 | `regression_p1_4_finance.py` (225) | PO→COMMITTED идемпотентно, Accepted→ACTUAL, CURRENT=actual+max(committed−actual,0), сводка из авторитетных источников, rule budget_overrun, projects.actual_* не пишутся | regression (unit-стиль) | финансы | 15.10 07:52 **82/82** (P0-1 §D №22) | PASS 15.10 |
| 16 | `regression_demo_stabilization.py` (241) | T-02 shortages open-статусы, T-03 аналитика исключает soft-deleted, T-04 versions.cost — parity список↔аналитика, tenant-граница | regression (unit-стиль) | демо-данные/аналитика | 15.10 07:48 **24/24** (P0-1 §D №9) | PASS 15.10 |
| 17 | `regression_demo_seed_canon.py` (160) | Пересоздание seed на изолированной БД: D-9 маржа вычисляется (14,95%, не «11,4%»), D-8 кэш согласован, F-07 Σ позиций PO = total | regression (unit-стиль) | демо-seed/канон | 15.10 07:54 **15/15** (P0-1 §D №26) | PASS 15.10 |
| 18 | `regression_storage_isolation.py` (1107) | SIH-контракт: S1–S17 — отказ до файловых операций при отсутствии/склейке путей, symlink, retention только в своём корне, G-1 live-mode (S14–S17: REFUSED_NO_LIVE_PERMISSION, санитизация bootstrap_test) | regression/selftest | тест-инфраструктура/бэкапы | **16.10: 79/79 PASSED (GREEN)** — MASTER_RECOVERY_REPORT:102-103 (RED 49/79 до фиксов); файл после реактивации 17.10 байт-идентичен (SHA eb8ece55…, G1_REACTIVATION:150) | PASS 16.10 (валиден по побайтовой идентичности кода G-1) |
| 19 | `e2e_financial_write_guards.py` (303) | D-3/D-7: основание обязательно, дедуп source_type+source_id, CORRECTION со сторнированием, производные записи защищены 422, DELETE PO/акт снимает производные без сирот | e2e | финансы | 15.10 07:48 ALL PASSED (P0-1 §D №11) | PASS 15.10 |
| 20 | `e2e_p07_apply_chain.py` (409) | CR APPROVED→APPLY: новая версия спеки, Demand/impact/Truth актуальны, Baseline неизменен, события+аудит | e2e | спецификации/changes | 15.10 08:00 PASSED (artifacts 20261015-080017Z; P0-1 §D №28) | PASS 15.10 |
| 21 | `e2e_p1_5_quote_approval_version.py` (140) | Одобрение привязано к версии КП: v1 APPROVED→v2 SUPERSEDED→КП DRAFT→DRAFT→SENT 422→повторное согласование v2→PENDING отменяется | e2e | КП/согласования | 15.10 07:52 PASSED (P0-1 §D №23) | PASS 15.10 |
| 22 | `e2e_p1_6_material_gates.py` (149) | Монтаж без поставки 422; монтаж ≤ принятого; 409 OVERRIDE_REQUIRED без причины; WP→COMPLETED под материальными воротами | e2e | исполнение | 15.10 07:52 PASSED (P0-1 §D №14) | PASS 15.10 |
| 23 | `e2e_p1_7_security.py` (190) | Production fail-fast (дефолтный JWT/без Fernet/seed on/CORS *→RuntimeError); Fernet ≠ JWT; token в query 401; revocation refresh; SSE-тикет одноразовый; SSRF 422 (127.0.0.1/169.254.169.254); object-level 404; MIME-магия .pdf 422 | e2e/negative | безопасность | 15.10 07:52 PASSED (P0-1 §D №15) | PASS 15.10 |
| 24 | `e2e_p1_8_foreign_keys.py` (184) | FK enforcement (IntegrityError на несуществующего родителя), PRAGMA foreign_key_check=0, санация сирот, API-пути без orphan'ов, CASCADE/SET NULL по схеме | e2e | целостность данных | 15.10 07:54 PASSED (P0-1 §D №24) | PASS 15.10 |
| 25 | `e2e_p1_9_handover_dedup.py` (107) | HANDOVER NOT_READY→CRITICAL (не NOT_HEALTHY); ручной дедуп: RESOLVED→новый Issue NEW, история сохранена | e2e | handover/issues | 15.10 07:54 PASSED (P0-1 §D №25) | PASS 15.10 |
| 26 | `e2e_p1_10_backup_restore.py` (211) | Backup-консистентность, retention, offsite, restore (integrity→replace→verify), log-rotation, расписание; SIH-1 require_isolated_storage до импортов | e2e | бэкапы | 15.10: после инцидента изоляции **10/12** — 2 FAIL (retention/offsite со schema-only изолированной БД, валидатор «< 10 МБ») — P0-1 §D №29, artifacts 20261015-080601Z; **файл заменён G-1-версией 16.10** (SHA 25d54c84→259630a8) | FAIL 2/12 + STALE |
| 27 | `p15_contract_freeze.py` (256) | place-order = единственный производный путь APPROVED PR→PO SENT (+структурные маркеры аудита, bypass 422); Act→Revenue контракт; финансовая семантика без смешивания | e2e | закупки/финансы | 15.10 07:52 PASSED (P0-1 §D №12) | PASS 15.10 |
| 28 | `p15_pilot_trace.py` (469) | Полная цепочка «Техническая поставка» (27 шагов: клиент→RFQ→КП→договор→проект→спека→закупка→поставка→монтаж→акт→handover→закрытие) + 4 контрольных отказа | e2e/selftest | сквозной сценарий | 15.10 07:52 FULL CHAIN PASSED (P0-1 §D №13) | PASS 15.10 |
| 29 | `p1_6_pilot_readiness.py` (707) | 11 частей: production fail-fast, гейты start_pilot.sh, fresh env, restart, worker crash→health, backlog+tenant, single-instance, pilot trace, DISK PRESSURE, FULL BACKUP+RESTORE, security negative (expired token, wrong tenant, invalid/oversized file) | e2e/selftest | эксплуатация/DR | 15.10 **60/62**: 2 FAIL дискового pressure-сценария (порог 85% недостижим заполнением 420 МБ при диске 36–40%) — P0-1 §D №27, worklog:3579; **файл заменён G-1-версией 16.10** (SHA 15f03d00→57cf879e) | FAIL 2/62 (pre-existing) + STALE |
| 30 | `backup_selftest.py` (308) | B1–B14: offsite/retention/verifier на синтетических sqlite-фикстурах, STALE/INVALID/битый sha, отказ без удаления, регресс инцидента schema-only | selftest | бэкапы | **25/25 PASS — 11.10** (worklog:2583); после этого файл переработан 15.10 (SIH-1, SHA d49c6d17) и заменён G-1 16.10; прогонов после — не найдено | STALE (PASS 11.10 относится к прежней версии файла) |
| 31 | `bootstrap_selftest.sh` (160) | T1–T10 bootstrap: self-heal venv, pip fail→FATAL, БД missing/0-byte, симлинк, flock параллельного запуска, wiring | selftest | запуск | **17/17 PASS — 11.10** (worklog:2581); затем bootstrap v3.1 (14.10, bootv3-activation: bench 54/54 — worklog:2942) и G-1 (16.10) заменили bootstrap.sh; сам selftest после — не прогонялся | STALE |
| 32 | `smoke/run_smoke.py` (2333) + `smoke.sh` | 16 сценариев × 235 проверок: КП/маржа/Margin Guard/approvals/проект/demand/delivery audit/issues/closure ворота/override/P0-8 workflow guard/send checklist/closure override/demand coverage/инварианты | smoke | широкий бизнес-слой | 15.10 07:47 **235/235** (66.4s, P0-1 §D №7; artifacts 20261015-074744Z). Внимание: `tests/smoke/last_report.json` — от старого прогона SMOKE-20261009-180512 (09.10), т.е. сам файл-отчёт STALE | PASS 15.10 |

**Сводка по статусам (32 набора):** PASS с зафиксированным прогоном 15.10 — **28** (из них у 2 — частичный FAIL: №26 p1_10 10/12, №29 p1_6 60/62; у №10 attention_center — транзиентный FAIL с PASS-повтором); PASS 16.10 — **1** (№18 storage_isolation 79/79); STALE — **2** (№30, №31; №26/№29 дополнительно STALE по версии файла); NOT RUN — 0; NOT VERIFIED — 0.

**Дополнительные свидетельства 16.10 (G-1 активация):** bench-регрессия bootstrap v3.1 54/54 (worklog:2942), GREEN 79/79 storage-isolation (MASTER_RECOVERY_REPORT:103), 6 post-start проверок + 8 бизнес-инвариантов (G1_ACTIVATION_REPORT §5–6). **17.10 (реактивация):** тесты НЕ запускались — «повторение полной регрессии/smoke/pilot» явно исключено; обоснование — побайтовая идентичность 14 файлов G-1 (SHA 14/14 ×3 сверки) (G1_REACTIVATION_REPORT:146,150).

---

## §2. Что НЕ покрыто тестами

### 2.1. Покрытие по доменам

| Домен | Тесты | Наборы / комментарий |
|---|---|---|
| CRM/лиды | **частично** | Нет выделенного набора: конверсия лида при WON — только внутри smoke P0-8 workflow-матрицы (run_smoke.py:30-34); аналитика лидов — demo_stabilization T-03; lifecycle лида (NEW→QUALIFIED→…, источники, дубль-детект CRM-синхронизации §12 ТЗ) не покрыт |
| RFQ/КП | **да (лучшее покрытие)** | rfq_traceability (20 сцен.), rfq_hardening2 (18+4), p1_5 (версия-согласование), smoke 1/2/3/9/11 (маржа, guard, approvals, send-checklist), demo_stab T-04 |
| Финансы/маржа | **да** | financial_canon (16+3), p1_4, write_guards (D-3/D-7), contract_freeze C, demo_seed_canon; Margin Guard — smoke 2/9 |
| Проекты (карточка, baseline, WP, as-built) | **частично** | as-built — p0_integrity S4; WP-ворота — e2e_p1_6; apply chain — p07; creation — smoke 4. Нет выделенного набора жизненного цикла проекта (PLANNING→ACTIVE→COMPLETED), бюджетов, задач |
| Договоры | **нет** | Договор создаётся только в smoke 4 и p15_pilot_trace как транзитный шаг; статус-машина договора, расторжение/изменение — не тестируются |
| Закупки/PO | **да** | po_transitions (49), p0_integrity S3, contract_freeze A (place-order), smoke 5/13/14 (demand coverage) |
| Поставки/приёмка | **да** | delivery_acceptance (71), spec_linking (30), p0_integrity S3, e2e_p1_6 |
| Спецификации/Truth | **да** | truth_persistence (17), p1_3, truth_matching_strictness, p07 apply chain, spec_linking |
| Закрытие/акты | **да** | acts_lifecycle (34), closure-ворота — smoke 8/12, shortage_resolution №13 (Closure Gate), p1_6 WP-гейт |
| AI-агенты | **нет (0)** | В tests/ нет ни одного обращения к ai_runs/агентам/`/ai/` (rg по tests/ — 0 файлов). 18 агентов AGENT_SPECS, orchestrator, RAG, confidence — без единого автотеста; TЗ §11.47–11.49 (evaluation/golden dataset/regression gate) не реализовано |
| Права/tenant isolation | **да** | Повсеместно в regression_* (404 чужая org, 403) + p0_integrity S2 (API-key) + p1_7 №7 (object-level). Но нет формального Permission Regression по §13.92 (матрица роль×право×ресурс) — проверки точечные |
| Уведомления | **почти нет** | Только идемпотентность уведомлений в p1_1 №6 и disk-уведомление в p1_6 №9; доставка/каналы/prefs/APPROVAL_* события не тестируются |
| Интеграции (email, webhooks, CRM, 1С) | **нет** | Единственное — SSRF-тест webhook URL (p1_7 №6). Коннекторы, HMAC, входящие письма, Excel-импорт — 0 тестов |
| Экспорт | **нет** | 0 упоминаний в tests/ (в UI export.run тоже отсутствует — аудит frontend 1-c, §12) |
| Бэкапы/DR | **да, с оговорками** | p1_10 (10/12, fixtures), backup_selftest (STALE), storage_isolation (PASS 16.10); полный DR-цикл пересоздания контейнера — NOT VERIFIED (MA D.8 №22) |
| Health/наблюдаемость | **частично** | p1_6 №5 (worker crash→health), attention tech_health, p1_1 (DLQ/retry); /live /ready, метрики, SLO — нет |

### 2.2. Статус-машины: покрытость

16 workflow-машин backend (аудит 1-b). Покрыты негативными тестами переходов: QUOTE (p1_5, smoke), PURCHASE_ORDER (po_transitions, p0_integrity S3), DELIVERY (delivery_acceptance), ACT (acts_lifecycle), AS_BUILT (p0_integrity S4), REQUIREMENT (rfq_hardening2), WORK_PACKAGE/материальные ворота (e2e_p1_6), CONTRACT (частично, транзитом). **Не покрыты выделенными тестами:** LEAD, RFQ (сама машина — покрывается косвенно в traceability), CONTRACT (свободные переходы), PROJECT, CHANGE_REQUEST (только apply-ветка), ISSUE, TASK, BUDGET, EMAIL и проч. generic-CRUD статусы (allowed_statuses tasks/budgets/supplier-quotes/emails/knowledge покрывает только тип-валидация S1, не порядок переходов).

### 2.3. Отрицательные сценарии

Сильная сторона: большая часть наборов — именно негативные регрессии (422/403/409/404, идемпотентность, GET-чистота, отказы до записи). Ключевые лакун: параллельные гонки (только truth_matching_strictness C для снимков; гонка двойного DeliveryItem при параллельном receive — признана закрытой «лишь частично», P0_INTEGRITY:51/F.6), нагрузочные/объёмные (1397 проектов, 32.5k аудит — MA D.10), UI (автотестов нет вообще — только браузерные проходы в worklog).

### 2.4. 13 обязательных security-тестов §13.90 ТЗ (upload/TZ_MODULCONTROL.txt:26679–26696)

| # | Тест из ТЗ | Реально присутствует? | Где |
|---|---|---|---|
| 1 | authentication tests | **да** | e2e_p1_7 №3–5 (token в query 401, revocation, SSE-тикет), p1_6 №11 (expired/revoked) |
| 2 | authorization tests | **да** | p1_7 №7 (object-level 404), p0_integrity S1/S3/S4 (403/409), RBAC в po/dac/shortage/acts, p1_6 №11 |
| 3 | tenant isolation tests | **да** (широко, но не как единый постоянный Tenant Isolation Test §13.91) | p0_integrity S2, rfq_traceability №15, rfq_hardening2 №14, attention №11, truth_persistence №6, dac E, po F, shortage №10, p1_6 №6 |
| 4 | RLS tests | **нет** | SQLite без RLS; org-фильтрация на уровне приложения (1-a2: RLS — рекомендация при SQLite-стеке) |
| 5 | API security tests | **частично** | p0_integrity S2 (API-key fail-closed, expires, скоупы); нет bulk/optimistic concurrency/export-security из §13.83–13.85 |
| 6 | file upload tests | **частично** | p1_7 №8 (MIME-магия), p1_6 №11 (invalid/oversized); нет document ACL/immutable versions |
| 7 | SSRF tests | **да** | p1_7 №6 (webhook на 127.0.0.1/169.254.169.254 → 422) |
| 8 | XSS tests | **нет** | 0 (rg по tests/ — нет) |
| 9 | CSRF tests | **нет** | 0 (JWT в Authorization снижает риск, но теста нет) |
| 10 | rate limit tests | **нет** | ratelimit.py существует (X-API-Key в digest — P0-1 C.2), тестов нет |
| 11 | AI permission tests | **нет** | automated_actions:false заявлено (PILOT_LIMITATIONS:24), тестов границ AI нет |
| 12 | prompt injection tests | **нет** | 0 |
| 13 | integration security tests | **нет** | HMAC/webhook-подписи, ключи коннекторов — 0 |

**Итог: из 13 категорий полноценно покрыты 4 (№1–3, №7), частично 2 (№5, №6); отсутствуют 7 (RLS, XSS, CSRF, rate limit, AI permission, prompt injection, integration security).** Постоянный автоматический Tenant Isolation Test §13.91 («должен существовать постоянно») как отдельный вечно-зелёный тест не выделен — изоляция проверяется внутри наборов на изолированных контурах. Permission Regression §13.92 не автоматизирован.

### 2.5. Расчёты маржи/канона

Покрыты плотно: financial_canon (16 сценариев + 3 воспроизведения реальных инцидентов), p1_4 (формула CURRENT без двойного счёта), demo_seed_canon (seed-маржа D-9), truth_persistence №16 (D-10 по живой БД ro). Лакунa: бухгалтерская сверка/внешние источники (PILOT_LIMITATIONS:18 — RESTRICTED по контракту) и waterfall-методики «три маржи» — подписаны честно (T-01), но не унифицированы (RR:128).

---

## §3. Реестр известных дефектов и ограничений

Источники: MA D.8 (22 позиции, docs/MASTER_SYSTEM_AUDIT_2026-10-15.md:204-232), D.9 (устранённые, :233), D.10 (неподтверждённые, :234-238); P0_INTEGRITY §F (9 вопросов владельцу, :122-132); PILOT_LIMITATIONS (документированные ограничения, docs/PILOT_LIMITATIONS.md:5-27); G-1/harness-исключения (worklog:3579-3580). Нумерация DEF-NNN новая (сквозная, для удобства ссылок); привязка к источнику в каждой строке. Ссылки «файл:строки» — на момент исходного аудита, до фиксов P0-1.

### 3.1. OPEN (подтверждённые, не устранённые)

| ID | Дефект/ограничение | Источник (путь/строки) | Влияние |
|---|---|---|---|
| DEF-004 | SPEC→PO→DELIVERY связность в живых данных пуста (0/1109 позиций заказов; 1/1019 позиций поставок) — процесс не использует link-spec | MA:207 (D.8 №4, живая БД) | Сквозная трассировка до спецификации недоказуема на реальных данных |
| DEF-006 | WP→COMPLETED без монтажа (без связанного монтажа свободно; с монтажом — override). Override признан легитимным механизмом | MA:209 (D.8 №6); P0_INTEGRITY:17 | Закрытие этапов без физического подтверждения (полиси-вопрос) |
| DEF-007 | Нет OCR сканов; извлечение — правила; CLARIFICATION_AGENT/CONTRACT_AUDITOR/SUBSTITUTION не встроены | MA:210 (D.8 №7) | Входная цепочка документов ограничена текстовыми PDF/DOCX/XLSX |
| DEF-008 | Интеграции: нет расписаний; входящие webhooks без обработчика; внешние уведомления — заглушки | MA:211 (D.8 №8) | «Интеграции» только ручные; email-коннектор выключен флагом |
| DEF-009 | Retention audit/outbox/events отсутствует (audit_logs ≈47% БД) | MA:212 (D.8 №9); P0_INTEGRITY F.9 (:132) | Неограниченный рост, замедление БД |
| DEF-010 | Demand recalc не событийный (кнопка/UI-открытие вкладки); shortage-статусы синхронизируются только там | MA:213 (D.8 №10) | Устаревание GAP между приёмкой и пересчётом |
| DEF-012 | PARTIALLY_CLOSED не блокирует Closure Gate (только OPEN); reopen ручных shortage-статусов не предусмотрен | MA:215 (D.8 №12) | Семантика закрытия — требуется решение владельца |
| DEF-013 | Смешение entity_type ед./мн. в audit_logs, нет конвенции | MA:216 (D.8 №13) | Аналитика аудита |
| DEF-014 | Уведомления: read/prefs не аудируются; APPROVAL_* события не эмитятся; уведомлений о resolve нет | MA:217 (D.8 №14) | Дыры контура уведомлений |
| DEF-015 | Files: подпись ссылки ключом jwt_secret; ссылка не привязана к org/user | MA:218 (D.8 №15) | Держатель ссылки в TTL читает файл |
| DEF-017 | Health: AI_PROVIDER=конфиг-флаг; вебхуки/интеграции не проверяются; /live, /ready — заглушки | MA:220 (D.8 №17) | Пропуски деградации |
| DEF-019 | Демо-артефакты в живой БД (SMOKE-хвосты, непиннутые PENDING, legacy ORDERED, уведомления с мёртвыми ссылками); план очистки не исполнен | MA:222 (D.8 №19); DEMO_CLEANUP_PLAN (не исполнен) — подтверждено ro-SQL 17.10 (§4) | Шум в демонстрации/отчётности |
| DEF-020 | UI: page-гейт только project.read; /auth/refresh не используется; серверный logout не вызывается; модалки не адресуемы; поиск ведёт только к разделу | MA:223 (D.8 №20) | UX-шероховатости |
| DEF-021 | Postgres-старт заблокирован (Б1–Б6); 89–92 FK без индексов; WAL выключен | MA:224 (D.8 №21) | Production-масштаб |
| DEF-022 | Lifecycle-тест пересоздания контейнера NOT VERIFIED; внешняя копия ключей отсутствует | MA:225 (D.8 №22) | DR-риск (частично смягчён durable-checkpoint G-1 17.10: repo.tar=634585cb VALID, но полный DR-цикл не прогонялся) |
| DEF-023 | admin.*-скоупы разрешены для API-ключей (саморепликация ключом с admin.users) | P0_INTEGRITY F.2 (:125) | Полиси-риск эскалации через интеграционный ключ |
| DEF-024 | Не разделены права подачи/утверждения (acts/as-built/WP-override — одно право execution.update) | P0_INTEGRITY F.3 (:126) | Риск самоутверждения |
| DEF-025 | As-built: нет approved_by/approved_at (миграция); APPROVED-карта аннулирования не определена | P0_INTEGRITY F.4 (:127) | Аудит утверждения as-built неполный |
| DEF-026 | Приёмка возможна от EXPECTED (машина DELIVERY не требует IN_TRANSIT) — расхождение с ТЗ 10.37 | P0_INTEGRITY F.5 (:128); ТЗ:20049-20060 | Операционный контракт приёмки отличается от ТЗ |
| DEF-027 | Гонка двойного DeliveryItem при параллельном receive — нужен UNIQUE(delivery_id, purchase_order_item_id) (миграция) | P0_INTEGRITY F.6 (:129) | Потеря целостности при конкурентной приёмке |
| DEF-028 | Pre-existing modulcontrol-fake-8/9.db в живом data/backups | P0_INTEGRITY F.7 (:130); ro-осмотр 17.10: оба файла на месте | Мусор в каталоге бэкапов |
| DEF-029 | Два известных исключения тестового харнеса (pre-existing): (а) p1_6 DISK PRESSURE — порог 85% недостижим (420 МБ при диске 36–40%); (б) p1_10 retention/offsite — валидатор 11.10 отбраковывает schema-only изолированную БД (2.8 МБ < min_reasonable 10 МБ). Оба набора исключены из зачётной батареи до адаптации фикстур | worklog:3579-3580; P0_INTEGRITY §D №27/№29 (:96,98), F.8 (:131) | 2 набора не дают зачётного результата; остальная батарея зелёная |
| DEF-030 | ai_monthly_budget_limit не enforced (AI-бюджет только учёт, без блокировки) | worklog секция 1-b (Task ID: 1-b, 17.10) | Перерасход AI-бюджета не останавливается |
| DEF-031 | 17 таблиц БД с 0 строк (workflow_instances, truth_snapshots, tariff_plans, webhook_* и др.) — заявленные подсистемы не введены в действие | worklog секция 1-b (17.10) | Разрыв «модель есть — функция не живёт» |

### 3.2. FIXED-заявлено (устранены циклом P0-1 15.10, доказаны изолированными тестами; самостоятельного перезапуска после G-1 не было — см. §5)

| ID | Дефект (исходный) | Доказательство FIX |
|---|---|---|
| DEF-001 | A1: нестроковый status в generic PATCH минует статус-машину/Margin Guard (crud.py:316-344) | S1 — 66 негативных проверок в regression_p0_integrity 226/226 (P0_INTEGRITY:13,36-40) |
| DEF-002 | API-key вне tenant_guard (middleware.py:34, context.py) | S2 K1–K10 PASS (P0_INTEGRITY:14,42-46) |
| DEF-003 | Receive мимо машины PO (supply.py:171-183) | S3 R1–R8 + dac 71/71 (P0_INTEGRITY:15,48-51) |
| DEF-005 | As-built: APPROVED свободным PATCH (resources.py:791-796) | S4 B1–B8 PASS (P0_INTEGRITY:16,53-57). ЧАСТИЧНО: генерация MISSING/CHANGED в /check — НЕ устранена (парный дефект, вне скоупа) → остаток учтён как OPEN |
| DEF-011 | Неатомарный инкремент received_quantity (supply.py:167-168) | Атомарный UPDATE …+x (P0_INTEGRITY:50); гонка двойного item осталась → DEF-027 |
| DEF-016 | Точечные межtenant-утечки: processing-status, finance-labels, дедуп писем/webhooks, manufacturers org-transplant, FK-500 upload | 7 точечных фиксов + S2 (P0_INTEGRITY:44-46) |
| DEF-018 | smoke_common default BASE :3010 (процедурный гард); e2e_p1_7 писал в SMOKE-org живой БД | Fail-closed RuntimeError (smoke_common.py:32-43); p1_7 с 15.10 запускается изолированно (P0_INTEGRITY:60; §D №15) |

### 3.3. D.9 — устранённые ранее (до 15.10, по worklog/docs; MA:233)

Outbox tenant-утечка → конвейер чистый; place-order вне машины → контракт+enforcement (R2 VERIFIED); финансы вне цепочки → канон 11.10; FK-сироты → PRAGMA ON + санация 701; HANDOVER NOT_HEALTHY → P1-9; дедуп RESOLVED → P1-9; offsite-дефект → A3; демо T-02/03/04 → 24/24; секреты → ротация 13.10 + PFS + bootstrap v3.1 fail-closed; инцидент dac-acc-1 → ISOLATED_BASE-гарды; schema-only offsite-инцидент 11.10 → verifier; сбой харнесса rfq_traceability 14.10 → фикс PRAGMA-детекта (повтор 60/60); отсутствие ручных решений дефицитов → реализованы 14.10 (47/47).

### 3.4. D.10 / UNCONFIRMED — не подтверждено проверкой (MA:234-238)

Живой OWNER-сценарий ручного закрытия дефицитов (RESOLVE-аудитов в живой БД 0); поведение под одновременной нагрузкой (гонки receive/recalc — только код-анализ); рендер UI на 390px в последней сессии; производительность на объёме; фактическое поведение LLM-провайдера (ключ не проверялся, режим mock); полный DR-цикл контейнера.

### 3.5. Документированные продуктовые ограничения (не дефекты — часть контракта пилота)

docs/PILOT_LIMITATIONS.md:5-27 — PILOT RESTRICTED: single-process SSE, SQLite, финансовые источники без бухгалтерии, AI mock/без OCR, clarification loop без авто-диалога, email-коннектор выключен, 1 backend + 1 worker; PILOT NOT SUPPORTED: OCR-сканы, автономный AI, авто-приём email, PostgreSQL/HA, мобильное приложение. Эти ограничения сознательно не «чинились» — фиксировать как границы обещаний пилота.

---

## §4. Демонстрационные / фиктивные данные

**Источники:** docs/DEMO_CLEANUP_PLAN.md (план точечной очистки, НЕ исполнен), docs/DEMO_MODULE_AUDIT.md (аудит модулей на демо), docs/DEMO_READINESS_TRIAGE.md (разбор находок, §5 принадлежность записей).

**Канон demo seed:** генератор `app/seed/bootstrap.py` проверен набором `regression_demo_seed_canon.py` (15/15, 15.10): маржа v1 КП вычисляется из позиций (14,95%; жёсткое «11,4%» удалено — D-9), кэш projects.actual_* согласован с каноном (D-8), Σ позиций PO-2025-0192 = total (F-07). То есть **сам seed-канон зелёный**, но живая БД — это seed 03–05.10 + накопленные тестовые хвосты.

**Организации (ro-SQL 17.10, полный список):**

| org | is_demo | роль | проектов |
|---|---|---|---|
| 6bc26831 «SMOKE Контур MODULCONTROL» | 0 | smoke-тенант | **1374** |
| 259c4ce0 «ООО МодульИнжиниринг (демо)» | **1** | демо-сценарий | 21 (20 soft-deleted, живой 1 — PRJ-2025-0031) |
| db91b07e «Байкальская Виза» | 0 | реальные/пилотные данные | 2 |
| 5 × P17-20261007-* | 0 | тенанты тестов изоляции | 0 |

**Доля демо/тестовых записей в ключевых таблицах (ro-SQL 17.10):** SMOKE-орг доминирует в бизнес-таблицах — quotes 654/658, purchase_orders 1104/1105, deliveries 1051/1052, clients 142/153, issues 1354/1377, leads 83/97, rfqs 124/133. В демо-орг: клиенты 11 (7 живых, из них 4 тестовых «E2E»), RFQ 8 (2 живых, одна — тестовая RFQ-2026-0002), КП 3 (2 живых, KP-00004 — тест Margin Guard), договоры 11 (3 живых, CTR-00004/5 — тест rules engine). Approval PENDING: SMOKE 401, демо 3. Итого: **«живая» демонстрационная сущность — ровно одна цепочка** (PRJ-2025-0031 / RFQ-2025-0141 / KP-2025-0087 / 47-ПО/2025 / PO-2025-0192 / DLV-2025-0031), всё остальное — seed-хвосты, smoke-хвосты или тестовые артефакты.

**Разделение:** демо-данные изолированы org-границей (is_demo=1 у 259c4ce0); SMOKE-хвосты в отдельной org; изолированные тесты с 14.10 в живую БД не пишут вовсе (run_isolated). Статус: **DEMO_CLEANUP_PLAN.md не исполнен** (тестовые клиенты/RFQ/КП/CTR всё ещё живые — ro-SQL выше; совпадает с DEF-019). Смягчающий сценарий демонстрации с оговорками — DEMO_READINESS_TRIAGE §7/RR:180 (вариант «осознанно демонстрировать с оговорками»).

---

## §5. Оговорки достоверности

1. **Ни один тест не запускался в рамках этого аудита** (запрещено контекстом). Все статусы — из зафиксированных доказательств (worklog, docs, artifacts). «Зелёная батарея 15.10» подтверждает сценарии, перечисленные в шапках наборов, но не эквивалентна полному соответствию ТЗ (например, 13 security-тестов §13.90 — §2.4: 7 категорий отсутствуют).
2. **STALE-фактор после изменений 15–17.10:**
   - Батарея 15.10 прогнана **pre-G-1 харнессом**; 16.10 заменены `run_isolated.py`, `isolated_backend.py`, `storage_isolation.py` + 3 app-файла (storage_guard — новый, maintenance_service, storage_monitor, scheduler) и 4 тест-файла (G1_ACTIVATION_REPORT:55-92). Бизнес-код доменов RFQ/КП/PO/поставки/акты/Truth/финансы после батареи **не менялся** — результаты остаются релевантными; но для бэкап/maintenance-домена (p1_10, backup_selftest, p1_6 №9–10) и самого харнесса результаты относятся к другой версии файлов.
   - `regression_storage_isolation` (79/79, 16.10) валиден по побайтовой идентичности G-1-кода (SHA 14/14 ×3, G1_REACTIVATION:150) — но это аргумент идентичности, а не свежий прогон.
   - `backup_selftest` (25/25, 11.10) и `bootstrap_selftest` (17/17, 11.10) — STALE: их целевые файлы (maintenance/verifier; bootstrap v3.1 14.10) менялись после прогонов.
   - `e2e_p1_10` и `p1_6_pilot_readiness` — тест-файлы заменены G-1-версиями после последнего прогона: результаты 15.10 относятся к прежним версиям тестов.
   - `smoke/last_report.json` — STALE-файл (прогон 09.10); свежие smoke-доказательства — только artifacts 15.10.
3. **Что нельзя подтвердить без запуска тестов:** фактическое поведение текущего дерева (G-1 + P0-1) под всей батареей; отсутствие регрессий харнесса после замены файлов 16.10/17.10; поведение под нагрузкой/параллельностью (D.10); работоспособность AI-провайдеров; DR-цикл пересоздания.
4. **Минимальный рекомендуемый набор перезапуска (при следующем authorised-окне, БЕЗ запуска сейчас):**
   1. `regression_storage_isolation` — контроль SIH-контракта на текущем харнессе (канареечный);
   2. `e2e_p1_10_backup_restore` + `backup_selftest` — домен, код которого заменён G-1 (maintenance_service/storage_monitor/scheduler);
   3. `regression_p0_integrity` (226) + `smoke` (235) — ядро инвариантов и широкий бизнес-слой;
   4. `p1_6_pilot_readiness` (части 1–8, 11 — вне дискового pressure) — G-1-версия файла ни разу не прогонялась;
   5. канареечно для бизнес-домена — одна пара `regression_financial_canon` + `regression_po_transitions` (подтверждение, что замена харнесса не изменила изоляцию).
   Не требуют перезапуска по критерию идентичности кода: rfq_*, acts, dac, spec_linking, shortage, attention, truth_*, p1_1/3/4, write_guards, p07, p1_5/7/8/9, p15_* — их тестируемый app-код не менялся после 15.10 (изменение харнесса всё же делает перепрогон желательным при любом случае).
5. **Известная нестабильность тестового слоя:** `wait_quiescent` в attention_center (транзиентный FAIL при последовательной нагрузке, PASS отдельно — P0_INTEGRITY:62); транзиентные таймауты outbox в батареях 14.10 (RR:405, RR:423). Не бизнес-дефекты, но ухудшают воспроизводимость батареи.
6. Два исключения харнеса (DEF-029) — единственные подтверждённые FAIL; оба классифицированы как pre-existing ограничения окружения/фикстур, не регрессии цикла P0-1.
7. Этот документ не повторяет полную регрессию и не запускает тесты; при сборке финального мастер-аудита статусы тестов следует брать отсюда, а вердикты «реализовано» — сверять с требованиями-каталогом (01/01b/01c).

---
*Составлено 17.10.2026, Task ID: 2-c (субагент мастер-аудита). Источники: tests/ (37 файлов), worklog.md (секции AUD-0..8, P0-1, bootv3, recovery, G1-*, D1, 1-a2/1-b/1-c), docs/MASTER_SYSTEM_AUDIT_2026-10-15.md, docs/P0_INTEGRITY_HARDENING_2026-10-15.md, docs/ROADMAP_RECONCILIATION.md §12–19, docs/PILOT_LIMITATIONS.md, docs/DEMO_*.md, /home/sync/modulcontrol-master-recovery-20261016/reports/*, tests/artifacts/*/summary.json, ro-SQL замеры БД 17.10.*
