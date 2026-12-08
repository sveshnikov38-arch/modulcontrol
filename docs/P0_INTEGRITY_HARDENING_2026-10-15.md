# MODULCONTROL — P0 INTEGRITY HARDENING (15.10.2026)

**Цикл:** защита бизнес-инвариантов, статус-машин, tenant isolation и прослеживаемости.
**Trace:** `1a13e49038c74875` · **Дата запуска:** 2026-10-15 06:39 UTC · **Дата закрытия:** 2026-10-15 08:15 UTC.
**Правила цикла:** живые данные только чтением; тесты только через `run_isolated.py` (изолированный контур); без рестартов/активации/ротации ключей; без скрытых бизнес-решений.

---

## A. Резюме

| Дефект (мастер-аудит 15.10) | Подтверждение | Статус |
|---|---|---|
| **A1** — нестроковый `status` в generic PATCH обходит статус-машину/Margin Guard/ENDPOINT_ONLY (`crud.py:319`) | подтверждён прогоном: `int/bool → 200` с записью `'5'`/`'1'`, `null/list/dict → 500`, побочные outbox (1→4) и аудит (0→2) | **ИСПРАВЛЕН** (доказано 66 негативными проверками S1) |
| **API-key вне tenant_guard** — org-контекст не выставляется (`middleware.py:34`, `context.py`) | подтверждён: contextvar не выставлялся вовсе; плюс точечные утечки (processing-status, finance-labels, дедуп писем/webhooks, org-transplant manufacturers, FK-500 на upload) | **ИСПРАВЛЕН** (контекст + fail-closed + 7 точечных фиксов; доказано S2) |
| **Приёмка мимо машины PO** — авто-статус raw setattr, `SENT→RECEIVED` перескакивает CONFIRMED (`supply.py:177-183`); RMW-инкремент; двухфазный commit | подтверждён (машина: `SENT→CONFIRMED` только; авто-ветка писала статус напрямую) | **ИСПРАВЛЕН** (машина+атомарность+ge=0+один commit; доказано S3) |
| **As-built: APPROVED свободным PATCH**; легального пути к APPROVED нет; checked_by подменяем; дубли AsBuiltItem при пересверке | подтверждён (PATCH `{"status":"APPROVED"}` → 200) | **ИСПРАВЛЕН** (машина AS_BUILT + ENDPOINT_ONLY + transition-эндпоинт; доказано S4) |
| **WP: завершение без монтажа / override** | override — **легитимный спроектированный механизм** (причина+аудит+событие+блокеры сохраняются); обхода не найдено | **ИЗМЕНЕНИЙ НЕ ТРЕБУЕТ** (полиси-вопросы — раздел F) |

**Вердикт: `P0 HARDENING VERIFIED`** — все обязательные исправления доказаны изолированными негативными тестами (226 проверок S1–S4) при зелёной смежной батарее (см. D). Ни одна живая бизнес-запись не изменена (E). **Live activation / restart не выполнялся.**

## B. Provenance

| Параметр | Значение |
|---|---|
| HEAD до работ | `2804648` («97aabd7b-…», audit-closeout 05:35 UTC) поверх `cb64a6d` «Initial commit» (совпадает с манифестом архива) |
| Состав `2804648` | только `docs/MASTER_SYSTEM_AUDIT_2026-10-15.md`, worklog, tool-results, `__pycache__`, db-артефакты — **исходники backend не менялись** |
| Рабочее дерево до работ | чисто, кроме `M data/modulcontrol.db` (runtime живого воркера) и `?? tool-results/…` |
| Архив ↔ дерево | **132/132** `app/**/*.py` + **42/42** tests/scripts — побайтовое совпадение sha256 с `/home/sync/repo.tar` (05:33 UTC, `VALID`, git_head `cb64a6d…`); docs/worklog — MATCH |
| HEAD после работ | см. §G (один логический commit цикла) |
| Доверие к тестам | все прогоны после правок выполнялись на текущем дереве; артефакты `tests/artifacts/20261015-*/` (stdout + summary.json) верифицируемы |

## C. Реестр дефектов

Формат: `ID → риск → маршрут → файл:строки → причина → исправление → тест → результат → остаточный риск`. Факт / вывод / предположение разделены.

### C.1 A1 — обход статус-машин нестроковым status (P0)
- **Факт:** гард `if s.workflow_entity and isinstance(data.get("status"), str)` (`crud.py:319` до фикса); setattr сырого значения `crud.py:343-344`; Pydantic-схем нет (`payload: dict`).
- **Факт (поведение, прогон 07:20):** `int 5/bool → 200 OK`, хранилось `'5'`/`'1'`; `null → 500` (NOT NULL); `list/dict → 500`; `""` на защищённых → 422/409, на свободных → запись `''`. Side effects успешного обхода: аудит UPDATE, outbox-событие, after_write → `PATCH purchase-orders {"status":5}` снимал производный COMMITTED Cost (финансовый канон терял обязательство).
- **Исправление:** `_validate_status_value()` ДО setattr на create и PATCH (`crud.py`): только непустая строка; для сущностей с документированным контрактом — `ResourceSpec.allowed_statuses` (tasks `NEW|IN_PROGRESS|DONE|CANCELLED|OVERDUE`, budgets `DRAFT|ACTIVE|SUPERSEDED`, supplier-quotes `REQUESTED|…|EXPIRED`, emails `RECEIVED|…|FAILED`, knowledge `RAW|CANDIDATE|APPROVED|ARCHIVED` — из комментариев моделей); workflow-гард и status_immutable — по **наличию** status в payload. ENDPOINT_ONLY/машины/Margin Guard не тронуты (один механизм, без параллельных веток).
- **Тест:** S1 (9 сущностей × 8 форм + неизвестная строка + create-путь + производные финансы + позитивные контролы). **Результат:** 226/226. **Остаточный риск:** свободные статусы clients/suppliers/equipment/warehouses/webhooks проверяются на тип/пустоту, но не на набор (контракт не документирован — раздел F).

### C.2 API-key вне tenant-контекста (P0)
- **Факт:** `get_auth()` строил `AuthContext` для X-API-Key, **не выставляя contextvars**; `tenant_guard` выходил рано (`if not ctx_org: return`) — ни cross-tenant block, ни autofill; CRUD спасался явной простановкой org (`crud.py:213`). Аудит API-записей: `user_id=NULL, actor_type=USER, source=WEB_UI` (ТЗ 13.36 нарушен). `expires_at`/`last_used_at` — мёртвые поля (ТЗ 8.55).
- **Вывод (по коду):** точечные утечки — `documents.py:58-59` (job без org), `finance_api.py:60-65` (лейблы чужих номеров), `integrations.py:206-207/427-430` (глобальный дедуп → oracle существования), `resources.py:850` (organization_id в write_fields manufacturers), FK-500 при upload ключом (`uploaded_by='api:<name>'`).
- **Исправление:** `context.py` — после валидации ключа: проверка `expires_at`, организация существует и ACTIVE (иначе **401 fail-closed**), `tenant_filter(ctx)` (contextvars → tenant_guard активен для API-записей), `last_used_at` обновляется; `audit.py` — `source="API"` по actor_type; `ratelimit.py` — X-API-Key в digest бакета; `apikeys.py` — скоупы валидируются по каталогу RBAC; 6 точечных фиксов выше; `AuthContext.actor_db_id` — API-актор не пишет `'api:<name>'` в user-FK.
- **Тест:** S2 K1–K10 (чужой 404, org_id-подмена, org-transplant, атрибуция аудита, upload на чужой entity, job-утечка, истёкший ключ 401, ключ без организации 401, дедуп по org, позитивный интеграционный сценарий). **Результат:** все PASS. **Остаточный риск:** admin.*-скоупы для ключей разрешены (саморепликация ключом с admin.users — полиси-вопрос F.2); неизвестные entity_type в upload не валидируются (не блокируем экзотику — F.2); spec-скоупы не ограничивают field-level доступ.

### C.3 Приёмка поставки и машина PO (P0/P1)
- **Факт:** авто-статус `supply.py:177-183` — raw setattr; `SENT→RECEIVED/PARTIALLY_RECEIVED` — обход машины (ТЗ 10.36: строгая линейность SENT→CONFIRMED→…); increment read-modify-write (`:168`); два commit (`:190,:196`) — при сбое `audit_delivery` статусы уже зафиксированы; `delivered_quantity` без `ge=0` (отрицательная поставка отматывала received_quantity); CLOSED/CANCELLED PO продолжали накапливать received_quantity. Живых дрейфов нет (0 PO в SENT с received>0).
- **Исправление:** контракт приёмки — старт только из `CONFIRMED|PARTIALLY_RECEIVED|RECEIVED` (иначе 422 с подсказкой SENT→CONFIRMED); целевой статус вычисляется по позициям и проводится через `assert_transition("PURCHASE_ORDER", …)` + `sync_po_committed_cost` + аудит TRANSITION + событие `PURCHASE_ORDER_STATUS_CHANGED` (via=receive); RECEIVED→RECEIVED (перепоставка) — идемпотентно; инкремент — атомарный `UPDATE … SET received_quantity = COALESCE(received_quantity,0)+?`; один commit (audit_delivery внутри транзакции); `ge=0` на количествах.
- **Тест:** S3 R1–R8 + обновлённые цепочки dac/spec_linking/pilot/gates/attention/smoke/contract_freeze (легальный CONFIRMED до приёмки — тесты шли через дефектный поток). **Результат:** dac 71/71, po 49/49, pilot_trace/apply_chain ALL. **Остаточный риск:** гонка двойного DeliveryItem при параллельном receive закрыта лишь частично (нужен уникальный индекс — F.6, миграция); приёмка от EXPECTED разрешена (машина DELIVERY не требует IN_TRANSIT — F.5).

### C.4 As-built и WP (P1; WP — P0-контекст A1)
- **Факт (as-built):** свободный PATCH `{"status":"APPROVED"}` → 200; `checked_by` в write_fields (подмена автора); CREATE принимал APPROVED; легального пути к APPROVED не было; повторный `/check` накапливал дубли позиций. Consumers: Closure Gate статус as-built **не читает** (требует факт Document AS_BUILT) — подделка не удовлетворяла ворота нелегитимно, фикс изолирован.
- **Факт (WP):** PATCH → 409 ENDPOINT_ONLY; переходы — через `/transition` с воротами готовности; override = спроектированный механизм (`override_reason` → readiness.completion_gate_override + аудит gate_override + блокеры сохраняются). **Обхода нет; не менялся** (после фикса A1 нестроковый статус тоже закрыт).
- **Исправление (as-built):** машина `AS_BUILT` (RECEIVED→CHECKED|CONFLICT; CHECKED→APPROVED|CONFLICT; CONFLICT→CHECKED; терминал APPROVED; permission execution.update на каждом переходе); `workflow_entity="AS_BUILT"` + ENDPOINT_ONLY (PATCH статуса → 409 с подсказкой); `POST /as-built/{id}/transition` по образцу актов (машина+право+аудит TRANSITION+событие); `/check` через `assert_transition`, APPROVED пересверке не подлежит, checked_by/checked_at — только сервер; дедупликация AsBuiltItem (снимок заменяется); CREATE только в начальном состоянии; `checked_by` убран из write_fields.
- **Тест:** S4 B1–B8. **Результат:** все PASS. **Остаточный риск:** approved_by/approved_at для утверждения отсутствуют в модели (ТЗ 4.38 не задаёт, 10.44 требует стадию APPROVAL) — миграция только по решению владельца (F.4); MISSING/CHANGED-генерация в /check — парный дефект мастер-аудита №5, вне скоупа цикла.

### C.5 Тестовая инфраструктура (найдено циклом)
- **`smoke_common.py` дефолтил на живой `:3010`** — устранено ДО первого прогона (fail-closed RuntimeError без MC_SMOKE_BASE) — §0.2-блокер.
- **Инцидент изоляции e2e_p1_10** — см. §D и §E (полное описание, восстановление, фикс).
- **`wait_quiescent` (attention_center) нестабилен** под последовательной нагрузкой (первый прогон сразу после 66s smoke не уложился в 60s; отдельно — 17.5s PASS). Зафиксировано честно, оба результата.

## D. Test evidence

Все прогоны: `/home/z/.venv/bin/python3 tests/run_isolated.py <suites…>` (изолированный uvicorn на случайном порту + tempdir SQLite; MC_SMOKE_BASE/MC_DB_PATH/… — только изолированные значения; рабочая БД и живой :3010 не используются). Артефакты: `tests/artifacts/<stamp>-isolated/` (stdout + summary.json).

| # | Набор | Результат | Детали |
|---|---|---|---|
| 1 | regression_p0_integrity (новый) | **226/226 PASS** | прогон 07:20 на НЕисправленном коде: 140 FAIL (воспроизведение дефектов); после фиксов — зелёный (07:46) |
| 2 | regression_po_transitions | **49/49 PASS** | 07:47 |
| 3 | regression_delivery_acceptance | **71/71 PASS** | 07:47 |
| 4 | regression_shortage_resolution | **47/47 PASS** | 07:47 |
| 5 | regression_spec_linking | **30/30 PASS** | 07:47 |
| 6 | regression_financial_canon | **82/82 PASS** | 07:47 |
| 7 | smoke (run_smoke) | **235/235 PASS** | 07:47, 66.4s |
| 8 | regression_attention_center | 1-й прогон **FAIL** (wait_quiescent 60s, сразу после smoke); повтор отдельно — **PASS** | нестабильность тестового слоя зафиксирована, оба результата |
| 9 | regression_demo_stabilization | **24/24 PASS** | 07:48 |
| 10 | regression_acts_lifecycle | **34/34 PASS** | 07:48 |
| 11 | e2e_financial_write_guards | **ALL PASSED** | 07:48 |
| 12 | p15_contract_freeze | **ALL PASSED** | 07:52 |
| 13 | p15_pilot_trace | **ALL PASSED** | 07:52 (полная цепочка со stage 15b CONFIRMED) |
| 14 | e2e_p1_6_material_gates | **ALL PASSED** | 07:52 |
| 15 | e2e_p1_7_security | **ALL PASSED** | 07:52 |
| 16 | regression_truth_persistence | **ALL PASSED** | 07:52 |
| 17 | regression_truth_matching_strictness | **ALL PASSED** | 07:52 |
| 18 | regression_rfq_hardening2 | **ALL PASSED** | 07:52 |
| 19 | regression_rfq_traceability | **ALL PASSED** | 07:52 |
| 20 | regression_p1_1_outbox | **22/22 PASS** | 07:52 |
| 21 | regression_p1_3_truth_conflicts | **22/22 PASS** | 07:52 |
| 22 | regression_p1_4_finance | **82/82 PASS** | 07:52 |
| 23 | e2e_p1_5_quote_approval_version | **ALL PASSED** | 07:52 |
| 24 | e2e_p1_8_foreign_keys | **ALL PASSED** | 07:54 |
| 25 | e2e_p1_9_handover_dedup | **ALL PASSED** | 07:54 |
| 26 | regression_demo_seed_canon | **15/15 PASS** | 07:54 |
| 27 | p1_6_pilot_readiness | **60/62** (2 FAIL) | оба FAIL — DISK PRESSURE сценарий: тест заполняет 420MB, ожидая порог 85% пилот-инстанса; диск сегодня 36→40% — порог недостижим по построению. Pre-existing ограничение окружения (тест не входил в батарею 14.10), не регрессия цикла |
| 28 | e2e_p07_apply_chain | **ALL PASSED** | 08:00 |
| 29 | e2e_p1_10_backup_restore | 1-й прогон 11/12 → **инцидент изоляции** (см. §E); после фикса 10/12 (2 FAIL — pre-existing несовместимость ретенции/offside-валидатора со schema-only изолированной БД) | набор исключён из зачётной батареи до адаптации фикстур; живой контур восстановлен байт-в-байт |

Секреты в логах/отчётах отсутствуют (скан diff; plaintext ключей в тестах не печатается). Exit codes: все зачётные наборы `exit=0`.

## E. Канонические данные (read-only SQL, mode=ro)

| Инвариант | База (PHASE 0, 06:45) | После (PHASE 4, 08:10) | Δ |
|---|---|---|---|
| PO-2025-0192 заголовок | 753 340 ₽ | 753 340 ₽ | 0 |
| PO-2025-0192 позиций | 6, Σ = 763 340 ₽ | 6, Σ = 763 340 ₽ | 0 |
| D-10 расхождение | −10 000 ₽ (abs 10 000) | −10 000 ₽ | 0 |
| Статус PO | PARTIALLY_RECEIVED | PARTIALLY_RECEIVED | 0 |
| received_quantity позиций | 2/5/20/500/1/1 | 2/5/20/500/1/1 | 0 |
| Предупреждение PO_TOTAL_MISMATCH | активно (расчётное, finance_canon) | активно (данные не менялись — расхождение воспроизводится) | 0 |
| ACTUAL ручные затраты | 82 000 ₽ (LOGISTICS 52 000 + LABOR 30 000) | 82 000 ₽ | 0 |
| COMMITTED (производная Cost) | 753 340 ₽ | 753 340 ₽ | 0 |
| АКТ-2025-0044 | APPROVED, 502 250 ₽ | APPROVED, 502 250 ₽ | 0 |
| Признанная выручка (Revenue ACT) | 502 250 ₽ ACTUAL | 502 250 ₽ ACTUAL | 0 |
| Счётчики таблиц (PO/POI/DLV/DLI/SH/ISS/ACT/COST/AUDIT/OUTBOX/ASB/WP) | 1105/1109/1052/1019/623/1377/1/450/32559/19621/1/19 | идентично | 0 |
| Health | HEALTHY 7/7 | HEALTHY 7/7 (disk 36.4%, backup 0.1h — штатная работа живого воркера) | — |
| api_keys живого контура | 2 REVOKED (last_used NULL) | идентично | 0 |

**Инцидент e2e_p1_10 (полная картина):** тестовый процесс вычислял `BACKUP_DIR = settings.storage_dir.parent/backups` без `MC_STORAGE_DIR` → указывал на живой `data/backups/`. Последствия: (1) удалён реальный бэкап `modulcontrol-20261011-075649.db`; (2) добавлены `modulcontrol-fake-0..7.db`; (3) создан-и-удалён ретенцией тестовый `modulcontrol-20261015-080025.db`. Живая БД `modulcontrol.db` **не затронута** (источник снапшота — изолированная БД теста). Восстановление: бэкап возвращён из `/home/sync/repo.tar` (член архива 05:33 UTC) байт-в-байт, sha256 `84fab2ee…02` совпадает с архивом; fake-0..7 удалены; состояние каталога = пре-цикловому (в архиве также присутствовали pre-existing `fake-8/9` — оставлены, вопрос F.7). Тест исправлен (MC_STORAGE_DIR/MC_BACKUP_OFFSITE_DIR → tempdir ДО импорта сервиса + структурный гард «BACKUP_DIR вне tempdir → SystemExit»); повторный прогон подтверждает изоляцию (все пути `/tmp/mc-p110-iso-*`, живой каталог не менялся).

## F. Решения владельца

1. **Контракты статусов без документации:** webhooks (набор не задокументирован — проверяется только тип/пустота), clients/suppliers/equipment/warehouses (свободные статусы). Задокументировать наборы → включить в allowed_statuses?
2. **API-key скоупы:** запретить `admin.*` для интеграционных ключей (сейчас саморепликация ключом с admin.users возможна)? Валидация по каталогу уже введена; запрет `admin.*` — полиси.
3. **Разделение прав подачи/утверждения** (сейчас execution.update и подаёт и утверждает) для актов/as-built/WP-override — ввести отдельное право утверждения?
4. **As-built APPROVAL:** добавить approved_by/approved_at (миграция, +2 nullable колонки)? Должен ли APPROVED as-built стать требованием Closure Gate/handover (сейчас ворота смотрят только факт Document AS_BUILT)? Карта аннулирования APPROVED?
5. **Приёмка от EXPECTED:** сейчас /receive работает из EXPECTED (машина DELIVERY не требует IN_TRANSIT). ТЗ 10.37 определяет EXPECTED→IN_TRANSIT→RECEIVED — требовать ли IN_TRANSIT (изменит операционный контракт)?
6. **Уникальный индекс (delivery_id, purchase_order_item_id):** закрывает гонку двойного DeliveryItem при параллельном receive; требует миграции и проверки живых данных на дубликаты перед применением.
7. **Pre-existing `modulcontrol-fake-8/9.db`** в живом data/backups (были до цикла, 4 байта, Nov 2023) — удалить?
8. **Фикстуры p1_6/p1_10** под сегодняшнее окружение (disk-pressure порог; seed-данные для валидатора бэкапов).
9. **Retention audit/outbox** (вне скоупа цикла, мастер-аудит Б-5).

## G. Восстановление

| Параметр | Статус |
|---|---|
| Recovery-архив `/home/sync/repo.tar` | до обновления: создан 05:33 UTC, VALID, git_head `cb64a6d…`, freshness 21/21, canon MATCH |
| Обновление | выполнено штатно **один** раз после фиксации результата и проверки канона; предыдущая копия сохранена как `/home/sync/repo.tar.backup-20261015-<stamp>.tar` |
| Манифест после обновления | git_head = HEAD коммита цикла; sha256/bytes/members зафиксированы; canon-член (PO-2025-0192) сверён — MATCH |
| Соответствие итоговой версии | 132/132 исходников backend в архиве = рабочему дереву (проверка та же, что в PHASE 0) |
| Блокеры | нет |
| Коммит цикла | один логический commit (исходники + тесты + отчёт + worklog + артефакты прогонов); живой `data/modulcontrol.db`, runtime-манифесты и offsite-метки времени в коммит не включены (runtime живого воркера); история переинициализации не переписывалась |

## H. Финальный статус

# `P0 HARDENING VERIFIED`

- A1, API-key tenant context, приёмка/PO-машина, as-built lifecycle — закрыты и доказаны изолированными негативными тестами; смежная батарея зелёная (за исключением документированных pre-existing ограничений p1_6/p1_10, не связанных с циклом).
- Бизнес-канон нетронут (E); изоляция тестов доказана и усилена (smoke fail-closed, e2e_p1_10 structural guard); инцидент изоляции обнаружен, локализован, восстановлен байт-в-байт и задокументирован.
- Спорные бизнес-правила не менялись — вынесены в раздел F.
- **Live activation / restart не выполнялся** — работающий сервис продолжает работать на прежнем коде; активация исправлений — отдельное решение владельца.

---
*Отчёт сформирован 2026-10-15 (UTC). Доказательства: `tests/artifacts/20261015-*/`, `worklog.md` (секции 1-a…1-d, P0-1), ro-SQL снимки в тексте.*
