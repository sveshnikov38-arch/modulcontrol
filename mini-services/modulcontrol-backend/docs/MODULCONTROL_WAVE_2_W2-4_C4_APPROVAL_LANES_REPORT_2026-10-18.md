# MODULCONTROL — ОТЧЁТ W2-4: ПОЛОСЫ СОГЛАСОВАНИЯ КОММЕРЧЕСКИХ ПРЕДЛОЖЕНИЙ (ROADMAP C-4)

**Дата:** 2026-10-18 (UTC)
**Трассировка:** 1a1507701e08d93d
**Основание:** задание владельца «WAVE 2 / W2-4: C-4 — полосы согласования коммерческих предложений» (ориентиры REQ-196/205); W2-3 (roadmap C-5, коммит `7edc7a8`, docs `ac4514f`, checkpoint `wave2-wc-W2-3-complete-20261018-185335.tar.gz`); W2-2 (`080417b`); W2-1 (`0fea82f`); backlog R6; дорожная карта C-4/B-4; первоначальное ТЗ 10.24, 10.26, 10.52–10.56, 5.20, 13.62, 14.95, 9.46, 25 ч.2, 24 ч.2.
**Статус:** срез W2-4 реализован в изолированном рабочем дереве, протестирован, закоммичен (`c606633`), checkpoint создан, backlog R7 опубликован. Production не изменялся; релиз не выполнялся; `repo.tar` не тронут.

---

## А. Исходное состояние

### А.1. Адресно проверено (полный аудит не запускался)

1. **Рабочее дерево Wave 2.** Факт: `/home/z/wave2-wc/` существует; git — в
   `mini-services/modulcontrol-backend/`: ветка `main`, HEAD `ac4514f` (W2-3 docs),
   родитель `7edc7a8` (W2-3), далее `080417b` (W2-2), `0fea82f` (W2-1), `a3c54d0`
   (базовый); рабочее дерево чистое (0 незакоммиченных изменений). W2-1/W2-2/W2-3
   не утрачены; восстановление из checkpoint не потребовалось.
2. **Checkpoint W2-3** в durable-хранилище подтверждён: SHA-256
   `147df563…d10e14` совпадает с MANIFEST (2 707 439 Б, 783 членов).
3. **Документы:** backlog R6, отчёт W2-3, дополнение к отчёту W2-2, дорожная карта
   (`/home/sync/modulcontrol-master-recovery-20261016/reports/MODULCONTROL_IMPLEMENTATION_ROADMAP_2026-10-17.md`),
   первоначальное ТЗ (`/home/z/my-project/upload/TZ_MODULCONTROL.txt`, 29 177 строк).
4. **Production:** backend `:3010` не запущен (health — connection refused); живая БД
   отсутствует как сервис. Сервисы не запускались.

### А.2. Идентификация среза (сверка подтвердила кандидата)

Дорожная карта: **C-4 «Полосы согласования: полный вертикальный срез согласований»**
(REQ-196, REQ-205, REQ-058 [в части], REQ-A029 [опора]) поверх **B-4 «Модель полос
согласования КП (пороги → роли)»** (REQ-196, REQ-205). GAP-062 (биллинг) — не C-4,
остаётся заблокированным решением владельца (не выбирался). Предложение отчёта W2-3
(§И) подтверждено зависимостями.

---

## Б. Трассировка требований (формулировки первоисточников)

**ТЗ 10.26 «Quote Approval» (строки 19789–19807):**
```
Margin >= 25%  → no approval
18–25%         → manager approval
10–18%         → director approval
<10%           → blocked
```
«Диапазоны являются настройками организации.» — значения 25/18/10 документированы
ТЗ (не выдуманы); реализованы как дефолты org-настройки (roadmap B-4 кр.1).

**ТЗ 10.24 Quote Workflow:** DRAFT → CALCULATED → MARGIN_CHECK → APPROVAL_REQUIRED
→ APPROVED → SENT → NEGOTIATION → WON/LOST.

**ТЗ 10.52–10.56 Approval Engine:** Entity → Policy → Approvers → Approval Request →
Decision; Sequential (10.54) и Parallel (10.55); при rejection — статус сущности
REJECTED + Audit Log с причиной (10.56).

**ТЗ 5.20 Quote Approval API:** `POST /quotes/{id}/submit-approval`,
`POST /approval-requests/{id}/approve|reject`; «AI не может обходить approval workflow».

**ТЗ 13.62 Approval Security:** approve — с повторной проверкой user/tenant/permission/
entity state/workflow state/approval policy. **ТЗ 13.63:** конкурентные approve.

**ТЗ 14.95 Reliability of Human Approval:** approval timeout подлежит отслеживанию.

**ТЗ 9.46 Change Workflow + 24 ч.2:** DRAFT → SUBMITTED → ANALYSIS → APPROVAL_REQUIRED
→ APPROVED/REJECTED → IMPLEMENTED; CR содержит согласующих. **ТЗ 25 ч.2:** «Система
должна поддерживать последовательное и параллельное согласование».

**Roadmap C-4 кр. 1–4:** очередь «Мои согласования» (КП/CR) с полосой, дедлайном SLA
и кнопками approve/reject + reason; пиннинг версии сохранён; CR-согласование через
Approval Engine (sequential/parallel согласно настройке); эскалация SLA и повторное
уведомление. **B-4 кр. 1–4:** пороги — настройки организации (25/18/10 как дефолт);
расчёт полосы детерминирован и журналится (margin_checks: band=…); машина QUOTE
учитывает полосу в APPROVED-путях (Margin Guard не ослаблен); тест 26/20/15/9%.

**Открытые вопросы владельца, учтённые без выдумывания:** В3 (подтверждение полос
25/18/10; BLOCK-режим send-readiness) — BLOCK-режим НЕ реализован (send-readiness
остался WARN, поведение не менялось); В15 (матрица прав 114 vs 108) — новые роли
НЕ вводились, привязка ролей к полосам — org-настройка с прежним дефолтом.

---

## В. Реализация

**Коммит W2-4: `c606633`** (родитель `ac4514f`; 15 файлов, +5122/−52).

| Файл | Изменение |
|---|---|
| `app/services/approval_lane_service.py` (**новый**) | Единая точка полос (ТЗ 10.26): `parse_lane_config` (отсутствие настройки → документированные дефолты ТЗ 25/18/10; структурно неверная → fail-closed ValidationFailed — не «тихий» дефолт и не проход «без согласования»), `resolve_lane` (детерминированная полоса NO_APPROVAL/MANAGER/DIRECTOR/BLOCKED), `parse_lane_roles` (привязка ролей полос — org-настройка `approval_lane_roles`, дефолт ADMIN/OWNER — прежний состав, права ролей не расширены, В15), `enforce_approval_lane` (гейт прямого пути к APPROVED: MANAGER/DIRECTOR требуют решения движка, привязанного к АКТУАЛЬНОЙ версии КП — P1-5; путь с легализованным override — мимо гейта) |
| `app/api/v1/quotes.py` | `_create_quote_approval`: полоса журналируется в payload (band + пороги), тип LOW_MARGIN для полос MANAGER/DIRECTOR (совместимо с дедупом seeded-правила Margin Guard) / OTHER для NO_APPROVAL; согласующие — роли полосы через единую `_users_with_role` (ACTIVE, как во всём движке; прежний fallback сохранён); **`due_at`** из org-настройки `approval_sla_hours` (дефолт 48ч — константа планировщика; нечисловое/отрицательное → 422); BLOCKED-полоса запрещает submit-approval (409); `margin-check` — ответ дополнен `lane` (band + approval_required + пороги), полоса журналируется в `MarginCheck.band`; margin-override — journal band=BLOCKED |
| `app/services/quote_transition_service.py` | Гейт полос в ЕДИНОМ сервисе смены статуса КП (transition + generic PATCH): выполняется ПОСЛЕ Margin Guard (Guard остаётся единственной защитой критической зоны — контракт P0-2 не ослаблен); при действующем override гейт не применяется |
| `app/api/v1/approvals.py` | `GET /approval-requests/my` — очередь «Мои согласования» (текущие шаги, назначенные пользователю ИЛИ его роли; band, due_at, mode); `decide()`: **PARALLEL-режим** (все шаги CURRENT; заявка утверждается, когда одобрены все; один REJECT отклоняет — ТЗ 10.55/10.56), **ролевые шаги** (решение доступно любому носителю роли шага), **повторная проверка статуса заявки** (решение вне PENDING → 409 — дыра «CANCELLED-заявка дожимается до APPROVED» закрыта), **`SELECT … FOR UPDATE`** заявки (PG-совместимая сериализация конкурентных решений, ТЗ 13.63), контракт P1-5 сохранён 1:1 (422 «Согласование устарело» — проверка версии вынесена ДО статусного гейта); `_apply_decision_to_entity`: ветка **change** — решение применяется к CR (APPROVED + approved_by + событие CHANGE_APPROVED — тот же контракт, что у прямого эндпоинта; REJECTED → CR REJECTED); ответ list дополнен due_at/band/mode |
| `app/api/v1/projects.py` | `submit_change`: подача CR создаёт заявку Approval Engine (entity_type=change, approval_type=CHANGE; режим — org-настройка `approval_default_mode` SEQUENTIAL/PARALLEL, невалид → 422; согласующие — org-настройка `change_approval_roles`, дефолт ADMIN/OWNER; due_at по SLA; APPROVAL_REQUESTED атомарно с подачей; идемпотентность повторной подачи); `approve_change`/`reject_change`: при активной заявке движка — 409 (обход обязательного этапа через альтернативный API закрыт); legacy-путь (CR без заявки) сохранён для исторических данных |
| `app/api/v1/resources.py` | `before_delete` для change-requests: активные PENDING-заявки гасятся (CANCELLED) при удалении CR — «вечных» заявок по несуществующей сущности нет (завершённые сохраняются — история решений, ТЗ 10.56) |
| `app/workers/scheduler.py` | `approval_sla_check`: эскалация по **фактическому `due_at`** заявки (org-настройка `approval_sla_hours`; legacy-заявки без due_at — прежнее правило по created_at/SLA организации); дедуп 24ч сохранён |
| `app/models/finance.py` + ревизия `f6a7b8c9d0e1` | `approval_requests.due_at` (nullable, индекс; ТЗ 14.95) |
| `app/models/quotes.py` + та же ревизия | `margin_checks.band` (nullable; журнал полосы — B-4 кр.2; legacy-строки не переписываются) |
| `migrations/versions/20261018_2000-f6a7b8c9d0e1_…py` | Расширяющая миграция по ADR-0001 (две nullable-колонки + индекс; PG-совместимо, batch для SQLite; down-скрипт; существующие строки не трогаются) |
| `app/services/attention_service.py` | Починен **латентный дефект**, активированный срезом: `_collect_changes` обращался `pending_set[c.id]` к set (TypeError → 500 `/attention/center`) — ветка стала достижимой, т.к. CR с W2-4 имеет заявки движка; фикс: дедуп-ключ сохраняет прежний контракт `change:{id}` (зафиксирован регрессией), факт активного согласования — в `evidence.pending_approval` |
| `patches/frontend/0003-approvals-my-queue.patch` + reference | Очередь «Мои согласования» в ApprovalsTab (commercial.tsx): band-метка (ТЗ 10.26), SLA-дедлайн с подсветкой просрочки (ТЗ 14.95), режим PARALLEL, кнопки Согласовать/Отклонить с обязательной причиной при отклонении (ТЗ 10.56), ролевое назначение шагов; применяется к production-фронтенду при релизе (прецеденты W1-6/W2-2/W2-3) |
| `tests/regression_approval_lanes_w24.py` (**новый**) | 73 проверки, 10 сцен (см. §Г) |
| `tests/smoke/run_smoke.py` | 2 сценария приведены к документированному поведению ТЗ 10.26: сценарий 11 — маржа 13%/20% (полосы DIRECTOR/MANAGER) заменена на 28.6% (NO_APPROVAL) в проверках ВОРОТ ОТПРАВКИ (чеклист от маржи не зависит; смысл проверки сохранён); сценарий 16 — одобрение CR через Approval Engine (submit → решение движка) вместо прямого /approve, который теперь 409 (обход закрыт) |

**Связанные REQ/GAP:** roadmap C-4 (кр. 1–4) + B-4 (кр. 1–4), REQ-196, REQ-205 [в
части], REQ-058 [в части], REQ-A029 [опора]; ТЗ 10.24/10.26/10.52–10.56/5.20/13.62/
13.63/14.95/9.46/25 ч.2/24 ч.2.

---

## Г. Тестирование

Изоляция: `tests/run_isolated.py` — uvicorn на случайном порту + tempdir SQLite
(+ `require_isolated_storage` для сцены SLA); живой `:3010`, production-БД и
SMOKE-организация не использовались (гарды SIH-1/SIH-2; mc.db_path только
read-only-чтения журналов).

| Набор | Результат |
|---|---|
| `tests/regression_approval_lanes_w24.py` (целевой W2-4) | **73/73 PASS; 2 прогона подряд PASSED** |
| `tests/migrations_apply_from_zero.py` | PASSED — ревизия `f6a7b8c9d0e1`: from-zero upgrade, autogenerate-diff пуст, downgrade −1 → upgrade → diff пуст |
| `tests/regression_financial_canon.py` | PASSED — 82/82 (инварианты канона, §Е) |
| `tests/e2e_p1_5_quote_approval_version.py` | PASSED — пиннинг версии, устаревшие согласования (контракт P1-5 сохранён 1:1) |
| `tests/approval_events_w13.py` | PASSED — APPROVAL_REQUESTED/DECIDED, дедупы, SLA-структура |
| `tests/p15_pilot_trace.py` | PASSED — сквозной пилотный след (RBAC согласующего сохранён: не-OWNER → 403) |
| `tests/regression_attention_center.py` | PASSED (3 прогона подряд в финале; см. ниже про pre-existing флаки) |
| `tests/regression_rfq_qualification.py` | PASSED — 72/72 (W2-2) |
| `tests/regression_demand_event_recalc.py` | PASSED — 30/30 (W2-1) |
| `tests/regression_procurement_rules.py` | PASSED — 46/46 (W2-3) |
| `tests/regression_po_transitions.py` / `regression_shortage_resolution.py` | PASSED |
| `tests/regression_delivery_acceptance.py` | PASSED — 71/71 |
| `tests/smoke/run_smoke.py` | **235/235 PASSED** (2 сценария адаптированы к документированному поведению ТЗ 10.26 — §В; ожидаемые бизнес-результаты проверок не менялись) |

**Сцены целевого набора (73 проверки):** 1) полосы по умолчанию ТЗ 10.26 —
28.6%→NO_APPROVAL (прямой путь легален), 23.1%→MANAGER и 13.0%→DIRECTOR (прямой
переход и generic PATCH → 409), 4.8%→BLOCKED (Guard 409 + submit 409); журнал
`margin_checks.band`; submit журналирует band/тип/режим; due_at≈48ч; 2) машина
QUOTE учитывает полосу: решение движка → APPROVED; повторное решение → 409; новая
версия → DRAFT и прямой путь снова 409 (решение по прежней версии не считается
одобрением изменённой); повторный submit по v2 → решение → APPROVED; 3) кастомные
пороги 30/20/12 (детерминированный пересчёт) и `approval_sla_hours=24` → due_at≈24ч;
4) неверная конфигурация полос — fail-closed: margin-check/submit → 422, прямой
APPROVED не проходит (без «тихих» дефолтов); нечисловой `approval_sla_hours` → 422;
5) RBAC: подача — с quote.update; решение — только назначенный согласующий (403;
REJECT тоже 403); очереди без quote.read → 403; в «Мои согласования» — только свои
шаги (band + due_at в ответе); 6) межорганизационная изоляция: чужая заявка → 404,
очередь org B пуста, конфигурация полос org A не протекает в org B; 7) CR через
движок: submit → заявка (entity_type=change), прямой /approve и /reject → 409,
решение движка → CR APPROVED + approved_by + CHANGE_APPROVED + audit; REJECT →
CR REJECTED + audit с причиной; повторное решение → 409; удаление CR гасит
PENDING-заявку; 8) PARALLEL: все шаги CURRENT; одно одобрение оставляет PENDING;
одобрение всеми → APPROVED + CR APPROVED; один REJECT отклоняет заявку и CR;
9) SLA: `approval_sla_check` по фактическому due_at создаёт CRITICAL-уведомление
роли эскалации; повторный прогон не дублирует (дедуп 24ч); 10) гигиена: 0 FAILED
в outbox; 0 «вечных» PENDING-заявок по удалённым CR.

**Зарегистрированный pre-existing дефект (не внесён срезом):** флаки
`regression_attention_center` (`wait_quiescent` 60с против retry-backoff outbox
60с при SQLite-конкурентности). Доказательство независимости: на базовом коммите
`ac4514f` (изменения W2-4 убраны git stash) тест падает 2 из 3 прогонов с
идентичной сигнатурой. Зарегистрирован в backlog R7 (DEF-W24-1); в срез не входит.
Срезом исправлен ДРУГОЙ дефект, который этот же тест вскрыл: 500
`/attention/center` (TypeError на set-подписке в `_collect_changes`) — латентный,
активировался появлением заявок у CR (§В).

Ограничения: (а) конкурентный сценарий покрыт детерминированно — двойное решение
одного шага (409) и последовательные решения двух согласующих в PARALLEL; потоковая
гонка двух HTTP-одобрений на SQLite не воспроизводит PG-блокировки (FOR UPDATE
no-op на SQLite) — защита сериализации проверена структурно; (б) полный E2E и
системный аудит не запускались — не требовались заданием; (в) UI-патч проверен
синтаксически (TSX-parse Bun.Transpiler OK) и dry-run применением к production-
исходнику; визуальная интеграция не проверялась (прецедент W2-2/W2-3 — проверка
при релизе).

---

## Д. Статусы требований и GAP

| Позиция | Было | Стало | Основание |
|---|---|---|---|
| Roadmap C-4 | READY-срез этапа C | **ЧАСТИЧНО ЗАКРЫТ** (механизм + тесты, изолированный контур); НЕ «ЗАКРЫТ» | Кр. 1–4 реализованы; UI — патч к релизу; активация — V-W3-3; роли полос — V-W4-2 |
| Roadmap B-4 (модель полос) | READY-срез этапа B | **ЧАСТИЧНО ЗАКРЫТ** (независимая часть, реализована в составе W2-4) | Пороги/журнал/гейт/тест — §В; привязка ролей — настройка владельца |
| REQ-196 / REQ-205 | PARTIAL | PARTIAL (существенно продвинуты; полная матрица — вне среза) | Полосы/движок/очередь/SLA — реализованы; релиз и роли — у владельца |
| REQ-058 (CR-многоступенчатое) | PARTIAL | PARTIAL (в части привязки к ApprovalRequest/Steps — закрыто) | §В, сценарии 7–8 |
| GAP-001 (W2-2) | ЧАСТИЧНО ЗАКРЫТ | БЕЗ ИЗМЕНЕНИЙ (V-G1-1..4 у владельца) | R6 §2 |
| В3 (BLOCK-режим send-readiness) | Открытый вопрос владельца | БЕЗ ИЗМЕНЕНИЙ — BLOCK-режим не реализован (send-readiness остался WARN) | §Б |

Статусы `VERIFIED на production` не заявляются (релиз — отдельное решение
владельца, V-W3-3). Подробная ревизия — backlog **R7**
(`docs/MODULCONTROL_MISSING_FUNCTIONALITY_BACKLOG_2026-10-18_R7-w2-4-approval-lanes.md`
+ копия в durable reports; R6 не перезаписывалась).

## Е. Бизнес-инварианты

`regression_financial_canon` PASSED на read-only канон-копии (82/82; без изменений
данных): ACTUAL 82 000 ₽; канонический committed по позициям `PO-2025-0192` =
**763 340 ₽** (6 позиций); заголовок PO **753 340 ₽**; знаковое расхождение
D-10 (−10 000 ₽) не «исправлялось» (Cost-строка 753 340); LOGISTICS 52 000 ₽ и
LABOR 30 000 ₽ в составе факта; выручка по APPROVED-акту **502 250 ₽**;
`PO-2025-0192` — `PARTIALLY_RECEIVED`, предупреждение `PO_TOTAL_MISMATCH` живо.
Тестовые данные W2-4 создавались ТОЛЬКО в изолированных tempdir-контурах; канон-БД
не использовалась как фикстура.

---

## Ж. Инцидент `repo.tar` (зафиксирован, не блокирует разработку)

- Контроль на старте W2-4: SHA-256 `0480181338bfc52d4d97f090b4a3dbba25511065ffb3dbdae08343d227ee7f40`
  (209 110 710 Б, mtime 2026-10-18 15:21:48 UTC, owner root) — совпадает со
  значением из отчётов W2-2/W2-3 (стабильно с ~16:53 UTC 18.10).
- MANIFEST рядом: `2a8f50ca…` (361 082 880 Б, 641 членов, git_head `50eee50c`) —
  расхождение без изменений; новое свидетельство происхождения в рамках W2-4
  НЕ найдено (адресная проверка, без полного аудита). Необходимое доказательство —
  журналы root за окно 12:21–16:53 UTC 18.10 (дополнение к отчёту W2-2 §2).
- Контроль после задачи: SHA-256/mtime/owner идентичны стартовым — архив НЕ
  изменялся, НЕ объявлялся безопасным/восстановленным; простое совпадение SHA и
  результат VALID не считаются доказательством происхождения.

## З. Производственное состояние

- Релиз W2-4 (как и W2-2/W2-3) **не выполнялся**; сервисы не запускались и не
  перезапускались; production-БД не создавалась и не писалась; production-
  конфигурация (настройки организаций, включая новые `quote_approval_lanes`/
  `approval_lane_roles`/`approval_sla_hours`/`approval_default_mode`/
  `change_approval_roles`) не менялась; `/home/sync/repo.tar` не тронут.
- Утверждения «production работает/доступен» НЕ делаются: backend `:3010` не
  запущен, живая БД отсутствует — состояние действующего контура не проверяемо
  в текущей среде. Отсутствие runtime-проверки не отменяет результатов
  изолированных тестов.
- Изменена только изолированная среда: `/home/z/wave2-wc/…` (коммит `c606633`
  + docs-коммит), tempdir-контуры тестов, новые уникальные файлы в durable-
  хранилище (ничего не перезаписано).

## И. Остаточные вопросы и следующий срез

**Решения владельца (без них полная активация невозможна):** V-W4-1 (подтверждение
полос 25/18/10 «как есть» — В3), V-W4-2 (привязка ролей к полосам; пересмотр матрицы
прав 114 vs 108 — В15), V-W4-3 (состав согласующих CR и режим по умолчанию),
V-W3-3 (перенесена: релиз W2-2+W2-3+W2-4 в production, UI-патчи 0001/0002/0003),
V-G1-1..4 (GAP-001, W2-2). Зарегистрирован pre-existing DEF-W24-1 (flaky
`wait_quiescent` attention-регрессии; доказан на базовом коде).

**Следующий срез** (по дорожной карте и зависимостям, без повторного аудита) —
**D-1: коммерческая E2E-цепочка** (lead → RFQ → КП (полосы) → договор → проект;
объём L; зависимости B-1/C-4 — закрыты) либо — при приоритете снабженческой ветки —
**B-2-остаток/D-2 (снабженческая E2E)** после решения владельца по политике В19
(place-order/link-spec). GAP-062 (биллинг) остаётся заблокированным решением
владельца. Полный системный регрессионный аудит соответствия первоначальному ТЗ —
после реализации основного функционального объёма Wave 2 (главное правило задания).

---

## Сохранность

- **Checkpoint W2-4:** `wave2-checkpoints/wave2-wc-W2-4-complete-<штамп>.tar.gz` в
  durable-хранилище (`/home/sync/modulcontrol-master-recovery-20261016/wave2-checkpoints/`);
  **авторитетные значения штампа, SHA-256, размера и состава — в MANIFEST.json рядом**
  (включая git_head коммитов W2-4). Внутри checkpoint'а — git-история; код сверен с
  коммитом `c606633` потоковым byte-compare ключевых файлов. W2-1/W2-2/W2-3
  checkpoint'ы и все прежние артефакты не перезаписывались.
- **Backlog R7:** `docs/MODULCONTROL_MISSING_FUNCTIONALITY_BACKLOG_2026-10-18_R7-w2-4-approval-lanes.md` + копия в durable reports (R6 не изменялась).
- **Отчёт:** `docs/MODULCONTROL_WAVE_2_W2-4_C4_APPROVAL_LANES_REPORT_2026-10-18.md` + идентичная копия в durable reports.
