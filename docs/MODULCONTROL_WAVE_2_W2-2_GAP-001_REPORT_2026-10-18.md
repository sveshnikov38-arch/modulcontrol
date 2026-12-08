# MODULCONTROL — ОТЧЁТ W2-2: GAP-001 — QUALIFICATION RFQ

**Дата:** 2026-10-18 (UTC)
**Трассировка:** 1a14fc14495b7dcd
**Основание:** задание владельца «W2-2: GAP-001 — Qualification RFQ»; W2-1 (GAP-016, коммит `0fea82f`, checkpoint `wave2-wc-W2-1-complete-20261018-131304.tar.gz`); backlog R4; дорожная карта C-1; ТЗ «VERNO» §10.20–10.23.
**Статус:** срез W2-2 реализован в изолированном рабочем дереве, протестирован, закоммичен (`080417b`), checkpoint создан, backlog R5 опубликован. Production не изменялся; релиз не выполнялся.

---

## А. Исходное состояние

### А.1. Адресно проверено (повторный аудит не запускался)

1. **Рабочее дерево Wave 2.** Факт: `/home/z/wave2-wc` отсутствовал (среда пересоздавалась в течение 18.10; `/home/z` очищен — также отсутствовали `wave1-wc` и worklog-записи после WAVE1-FINAL-HARDENING). Восстановление выполнено **из durable-точки W2-1**: `wave2-checkpoints/wave2-wc-W2-1-complete-20261018-131304.tar.gz` — SHA-256 совпал с MANIFEST (`f50c21c3…`), извлечение в чистый каталог, git: HEAD `0fea82f` (W2-1), baseline `a3c54d0`, ветка `main`, рабочее дерево чистое. W2-1 не перезаписывался и не пересоздавался.
2. **Границы GAP-001** — по первоисточникам, не по названию GAP:
   - ТЗ §10.22 «RFQ Qualification Rules»: `deadline < minimum_preparation_time → CREATE_WARNING`; `required_equipment_count = 0 → CREATE_ISSUE(INCOMPLETE_RFQ)`; `client_blacklist = true → BLOCK_RFQ`;
   - ТЗ §10.20 (машина RFQ NEW→…→WON/LOST) и §10.21 (автоматизация: «данных достаточно → QUOTATION, нет → CLARIFICATION»), §10.23 (Clarification Workflow);
   - backlog R3 §GAP-001 + R4 (статусы); roadmap C-1 (4 критерия приёмки, регрессии `regression_rfq_traceability`, `regression_rfq_hardening2`, smoke 1).
3. **Текущая реализация** (что повторно делать не нужно): машина RFQ (`app/domain/workflows.py`), Rules Engine — домен (`app/domain/rules.py`: операторы ТЗ 10.8, `run_rule`, приоритезация) + рантайм (`app/services/rule_engine.py`: факты, `business_rules` — единый источник, засеивание builtin per-org P1.5/P1.6, исполнители действий, RuleExecution), событийный автозапуск правил (`app/events/rule_runner.py`: RFQ_CREATED/REQUIREMENT_EXTRACTED), пер-org настройки (`Organization.settings`, шаблон `quote_readiness_service` с WARN-дефолтом), RBAC (`auth.require`, `admin.settings`), уведомления (`notify`/`Notification`), clarification-контур (append-only ответы).

### А.2. Зафиксированные расхождения среды (не устранялись, в рамках задания)

1. **`/home/sync/repo.tar` изменён не в этой задаче:** факт SHA-256 `04801813…` (209 110 710 Б) при MANIFEST от 2026-10-17T22:22:39Z: `2a8f50ca…` (361 082 880 Б, git_head `50eee50c`). Файл заменён после публикации Wave 2 Start Report (подтверждавшей `2a8f50ca…` 18.10 ~12:21 UTC). Мной не трогался; происхождение текущего содержимого не устанавливалось (вне объёма W2-2) — требует отдельного разбора владельцем.
2. **Production-контур backend :3010 не запущен**, живая БД `my-project/…/data/modulcontrol.db` отсутствует (следствие пересоздания среды). Перезапуск запрещён заданием — не выполнялся; изоляция тестов от этого не зависит (свой контур на случайном порту).
3. **worklog.md** в `/home/z/my-project` откатился к состоянию до 18.10 (секции SCRATCH-CLEANUP-EXEC/WAVE1-PRODUCTION-RELEASE/WAVE2-START утрачены вместе со средой); durable-копии отчётов в `/home/sync` сохранились. Восстановление worklog-истории не выполнялось (дописана только секция W2-2).

---

## Б. Реализованная функциональность

**Коммит W2-2: `080417b911c50710230ccd98b26082e8a22de162`** (родитель `0fea82f` W2-1; 10 файлов, +4776/−11).

| Файл | Изменение |
|---|---|
| `app/services/rfq_qualification_service.py` (**новый**) | Единая точка квалификации: разрешение конфигурации (`resolve_config` — чистая функция, состояния NOT_CONFIGURED/DISABLED/INVALID/VALID), факты (`compute_facts`: `deadline_below_min_prep`, `required_equipment_count`, `client_blacklisted`, `qualification_active/mode`), определения 3 системных правил (данные Rules Engine), `sync_rules` (business_rules — единый источник; VALID→ACTIVE, иначе INACTIVE; паттерн builtin P1.5/P1.6 — per-org id, дедуп по имени), `evaluate_rfq` (read-only оценка), `gate_transition` (ворота) |
| `app/api/v1/rfqs.py` | Ворота в `POST /{rfq_id}/transition` (409 BUSINESS_RULE_BLOCKED с кодами/детали); **новый** `GET /{rfq_id}/qualification` (rfq.read, честное состояние); эмиссия `RFQ_CLARIFICATION_ANSWERED` при ANSWER |
| `app/services/lifecycle_service.py` | RFQ-ветка в `enforce_patch_status` — те же ворота для generic PATCH статуса (единая точка с /transition, обхода нет) |
| `app/services/rule_engine.py` | Факты квалификации в `_rfq_facts`; синхронизация правил при прогоне по RFQ; `SEND_NOTIFICATION`: opt-in `include_owner` (владелец сущности) и opt-in `dedup_hours` (дедуп 24ч; без флага поведение существующих правил не меняется); per-user отказоустойчивость сохранена |
| `app/events/rule_runner.py` | `RFQ_STATUS_CHANGED` добавлен в RULED_EVENTS (перепрогон правил квалификации на переходах обоих путей) |
| `app/events/rfq_qualification.py` (**новый**) + регистрация в `subscribers.py` | Подписчик `RFQ_CLARIFICATION_ANSWERED` → AI-задача `RFQ_ANALYZER` (дедуп активных задач по RFQ; бюджет AI контролирует gateway — W1-4); паттерн W2-1 (demand_recalc) |
| `tests/regression_rfq_qualification.py` (**новый**) | Целевой набор: 72 проверки / 9 сцен (см. Г) |
| `patches/frontend/0001-commercial-rfq-qualification.patch` + reference | UI-индикация квалификации в RFQ Workspace (commercial.tsx): карточка с честным состоянием («не настроена — правила неактивны» / режим WARN/BLOCK / бейджи находок). TSX-parse OK (Bun.Transpiler), применяется к production-фронтенду при релизе — прецедент W1-6 |

**Миграции БД:** схема не менялась (конфигурация — JSON `Organization.settings`; правила — существующая `business_rules`); ревизия Alembic не требуется (совместимость доказана create_all-контуром изоляции).

**Связанные REQ/GAP:** GAP-001 (частично), REQ-195 (в части qualification rules), REQ-047/117 (использована существующая модель RFQ), REQ-A003 (ворота — существующий механизм), roadmap C-1 (критерии 1, 3, 4).

---

## В. Поведение квалификации

1. **Настройки отсутствуют / DISABLED / INVALID** (NOT_CONFIGURED / DISABLED / INVALID): правила неактивны и не засеяны (при возврате из INVALID — переводятся в INACTIVE); находок нет; переходы RFQ не блокируются и не меняются; уведомления не создаются; `GET /qualification` честно отвечает `state`, `active=false`; `/rules` не показывает активную квалификацию. Отсутствие настройки **не** трактуется как нулевой порог и **не** подменяется дефолтами.
2. **Корректная конфигурация (WARN)** — `{enabled: true, min_prep_days: N, blacklist_clients: [id…], mode: "WARN"}`: три правила исполняются Rule Engine по событиям (RFQ_CREATED / REQUIREMENT_EXTRACTED / RFQ_STATUS_CHANGED) и контрольному прогону: дедлайн < min_prep → предупреждение (уведомление RFQ_QUALIFICATION владельцу RFQ + роли COMMERCIAL, дедуп 24ч); нет привязанного оборудования → Issue `INCOMPLETE_RFQ` (severity HIGH, дедуп по fingerprint); клиент в blacklist → CRITICAL-уведомление RFQ_QUALIFICATION_BLOCK. **Переходы не блокируются** (WARN — находки без блокировок). Частичная конфигурация активирует только независимые правила (без min_prep_days правило дедлайна неактивно — выдуманный порог не устанавливается).
3. **Режим BLOCK** (механизм реализован; активация в production — отдельное решение владельца, V-G1-3): те же находки + ворота переходов — `CLIENT_BLACKLISTED` блокирует продвижение RFQ (LOST/ARCHIVED открыты — заблокированный RFQ закрываем; remediation — вывод клиента из blacklist открывает продвижение), `INCOMPLETE_RFQ` блокирует переход в QUOTATION. Единые точки: POST /transition **и** generic PATCH (409 BUSINESS_RULE_BLOCKED, коды находок, подсказка). `DEADLINE_BELOW_MIN_PREP` — предупреждение, не блокер (по ТЗ 10.22 CREATE_WARNING).
4. **Clarification-цикл (ТЗ 10.23, C-1 критерий 3):** ANSWER уточнения эмитит `RFQ_CLARIFICATION_ANSWERED` → дедуплицированная AI-задача RFQ_ANALYZER (повторный анализ после ответа). Прежнее поведение (возврат требования из CLARIFICATION в EXTRACTED, append-only история) сохранено.
5. **Интерпретации, зафиксированные кодом и отчётом** (не выдуманы сверх данных): `required_equipment_count` = число требований RFQ со связанным оборудованием (`requirements.matched_equipment_id` — единственная существенная связь, шаг Match Equipment ТЗ 10.21); `blacklist_clients` — id клиентов организации; BLOCK_RFQ не запирает запись (выходы LOST/ARCHIVED + soft-delete + remediation через конфигурацию).
6. **Не реализовано (зависит от владельца):** авто-переход «данных достаточно → QUOTATION» (критерий достаточности не формализован в доступных документах — V-G1-4); активация BLOCK со значениями владельца (V-G1-1/2/3).

---

## Г. Тесты

Изоляция: `tests/run_isolated.py` — uvicorn на случайном порту + tempdir SQLite; живой :3010, production-БД и SMOKE-организация не использовались (guard'ы `MC_SMOKE_BASE`/`MC_DB_PATH`/sentinels).

| Набор | Результат |
|---|---|
| `tests/regression_rfq_qualification.py` (целевой W2-2) | **72/72 PASS; 2 прогона подряд PASSED** (стабильность) |
| `tests/regression_rfq_traceability.py` (регрессия C-1 по roadmap) | PASSED — все проверки, вкл. вложенный truth_persistence |
| `tests/regression_rfq_hardening2.py` (регрессия C-1 по roadmap) | PASSED |
| `tests/regression_demand_event_recalc.py` (W2-1, общие пути rule_engine/subscribers) | PASSED (30/30) |
| `tests/regression_po_transitions.py` | PASSED (49/49) |
| `tests/smoke/run_smoke.py` | **235/235** PASSED |

Сцены целевого набора (группы задания §6): 1) отсутствие настроек — дефолт неактивности; 2) WARN-конфигурация — 3 находки (уведомления + Issue), без блокировок; 3) дедуп уведомлений (24ч) и Issue (fingerprint); 4) INVALID/DISABLED/пустая/частичная конфигурация — без скрытой активации; 5) RBAC: 403 без admin.settings / rfq.read / rfq.update; 6) BLOCK: 409 на продвижении blacklist-RFQ (и через PATCH), remediation, LOST открыт, 409 INCOMPLETE_RFQ→QUOTATION, полный путь квалифицированного RFQ до QUOTATION; 7) межорганизационная изоляция (404 на чужой RFQ, конфигурация не протекает); 8) clarification-цикл → AI-задача RFQ_ANALYZER; 9) гигиена (0 FAILED вне AI-контура).

Известные ограничения прогонов: (а) для read-only канон-проверок вложенных RFQ-наборов в `wave2-wc/data/modulcontrol.db` установлена read-only копия (444) из верифицированного `wave1-DEPLOY-CANDIDATE-full-20261017-2050.tar` (SHA члена `94a6f8b4…d5dfe`; integrity ok; канон PO-2025-0192: 753 340 / 6 позиций / 763 340 / −10 000 — совпал); в checkpoint не входит. (б) AI-задачи исключены из гигиены FAILED (жизненный цикл AI-контура вне критериев среза); событие уточнения — 0 FAILED. (в) Полный E2E и системный аудит не запускались — не требовались заданием.

---

## Д. Статус требований и GAP (обновлены только по новым доказательствам)

| Позиция | Было | Стало | Основание |
|---|---|---|---|
| GAP-001 | А, READY | **ЧАСТИЧНО ЗАКРЫТ** (механизм + тесты, изолированный контур); НЕ «ЗАКРЫТ» | Реализованы правила/конфигурация/ворота/API/событие; активация в production требует V-G1-1/2/3; UI — патч применяется при релизе; авто-переход — V-G1-4 |
| REQ-195 | PARTIAL | PARTIAL (покрытие расширено qualification-частью) | RFQ-машина была; правила добавлены; полное соответствие REQ не заявляется |
| Roadmap C-1 критерии | — | (1) выполнен; (2) НЕ выполнен (V-G1-4); (3) выполнен; (4) выполнен | Тесты Г |
| REGRESSION-наборы C-1 | — | rfq_traceability PASS; rfq_hardening2 PASS; smoke 235/235 | Прогоны Г |

Статусы `VERIFIED на production` не заявляются (релиз W2-2 — отдельное решение владельца). Подробная ревизия — backlog **R5** (`reports/MODULCONTROL_MISSING_FUNCTIONALITY_BACKLOG_2026-10-17_R5-w2-2-gap-001.md`; R4 не перезаписывалась).

---

## Е. Решения владельца (блокирующие активацию)

| # | Решение | Зависимость |
|---|---|---|
| V-G1-1 | Утвердить `min_prep_days` (минимальное время подготовки RFQ) — per-org | Правило 1 ТЗ 10.22 (deadline warning) остаётся неактивным без значения; дефолт намеренно отсутствует |
| V-G1-2 | Утвердить состав blacklist (`blacklist_clients`, id клиентов) — per-org | Правило 3 (BLOCK_RFQ) остаётся неактивным с пустым/отсутствующим списком |
| V-G1-3 | Санкционировать режим BLOCK (реальные блокировки переходов RFQ) | Ворота реализованы и протестированы; в production действуют только после санкции (риск ложных блокировок legacy-RFQ, 65 WON без квалификации) |
| V-G1-4 | Формализовать критерий «данных достаточно» для авто-перехода → QUOTATION (ТЗ 10.21 / C-1 критерий 2) | Без формализации реализация означала бы выдумывание бизнес-семантики |

---

## Ж. Следующий функциональный срез

**W2-3 (предложение): B-1-остаток → C-4 (полосы согласования)** — по зависимостям дорожной карты (B-1 → C-4 → D-1): очередь «Мои согласования» с полосами/SLA опирается на готовый Approval Engine (P1-5, W1-3) и не зависит от решений владельца по GAP-001. Альтернатива при приоритете коммерческой цепочки: **GAP-062/C-5 (закупочные правила)** — expired supplier quote → запрос нового КП, price > historical average + threshold → warning (порог — аналогичный per-org параметр с безопасным неактивным дефолтом, прецедент W2-2). Offsite-перенос (раздел В Start-отчёта, шаги 2–5) условием разработки не является; разбор изменённого `repo.tar` (А.2.1) рекомендуется владельцем в первую очередь.

---

## З. Границы результата

- Production **не изменялся**: `repo.tar` не тронут (зафиксировано стороннее изменение до начала задачи — А.2.1), живая БД не писалась (backend не запущен в среде), production-конфигурация Qualification RFQ не менялась, сервисы не перезапускались.
- Релиз W2-2 (код в production, применение UI-патча, включение правил) **не выполнялся** — требует отдельного решения владельца.
- Изменена только изолированная среда: `/home/z/wave2-wc` (восстановлен из checkpoint W2-1 + коммит `080417b`), tempdir-контуры тестов, долговечные артефакты в `/home/sync` (новые уникальные пути, ничего не перезаписано).
- Честные ограничения: заявление о полном соответствии ТЗ по GAP-001 не делается (частичное закрытие; см. Д/Е); квалификация в production неактивна (безопасный дефолт) до решений владельца.

## Сохранность

- **Checkpoint W2-2:** `/home/sync/modulcontrol-master-recovery-20261016/wave2-checkpoints/wave2-wc-W2-2-complete-20261018-165328.tar.gz` — SHA-256 `4abf7a40138559c427d9d56c7e2ec4dcfef5fa758503fcaef2cf96785308212d`, 2 518 604 Б, 827 членов; MANIFEST.json рядом; код сверён с коммитом `080417b` (потоковое извлечение + byte-compare 9 ключевых файлов — идентичны; git-история включена). W2-1 checkpoint и все прежние артефакты не перезаписывались.
- **Backlog R5:** `reports/MODULCONTROL_MISSING_FUNCTIONALITY_BACKLOG_2026-10-17_R5-w2-2-gap-001.md` (новый файл).
- **Отчёт:** `docs/MODULCONTROL_WAVE_2_W2-2_GAP-001_REPORT_2026-10-18.md` + идентичная копия в `/home/sync/…/reports/`.
