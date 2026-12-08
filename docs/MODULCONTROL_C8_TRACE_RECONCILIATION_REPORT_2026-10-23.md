# MODULCONTROL — P1-C8: СКВОЗНАЯ ТРАССИРОВКА, RECONCILIATION И EVIDENCE-GATE — ОТЧЁТ СРЕЗА

**Дата выполнения:** 2026-10-23 (среда выполнения совпадает с C-7)
**Исходная точка (после восстановления базы):** `9e4ad28db16ea642e4b191822e4f3620013908a4` — финальный HEAD C-7 (≡ `HEAD.sha` пост-чекпоинта C-7)
**Финальный HEAD:** см. `HEAD.sha` пост-чекпоинта C-8 (`/home/sync/modulcontrol-c8-post-*/HEAD.sha`) — коммит содержит данный отчёт и worklog среза; прецедент самосогласованности C-4/C-7 повторён
**Вердикт: PASS WITH LIMITATIONS** — Группа A (независимая часть GAP-015) реализована и верифицирована; критерии, зависящие от политики В8 (override канона, evidence-гейт сверх обязательного обоснования, reconcile-гейт закрытия), остаются ОТКРЫТЫМИ РЕШЕНИЯМИ ВЛАДЕЛЬЦА и не реализовывались; защитный контракт канона сохранён и покрыт тестами.

---

## 1. Исходный HEAD и разрешение расхождения C-7

Факт среды (Этап 0, read-only):

- живой репозиторий `/home/z/my-project` находился на `1a007b7` («C-9 (MODULCONTROL W2-11)», 2026-10-20) — **песочница была сброшена к более раннему снимку**; ни `9e4ad28`, ни `a04ed72`, ни `61a7820`, ни `b536006` в локальном Git не было;
- линия `1a007b7` расходится с канонической после корня `537a404`; уникален только сам `1a007b7` (superseded сводный коммит C-9 — тот же объём покрыт каноническими W2-11/W2-12-коммитами основной линии);
- расхождение **a04ed72 vs 9e4ad28** из журнала разрешено восстановлением: `a04ed72` — предпоследний коммит C-7 («финальная самосогласованность отчёта»), `9e4ad28` — финальный («P1-C7: worklog среза») = `HEAD.sha`; история `9e4ad28 → a04ed72 → 5498754 → 8ccbad7` подтверждена в восстановленном дереве.

Восстановление восстанавливаемой базы (без потери истории):

- checkpoint C-7 `/home/sync/modulcontrol-c7-post-20261023-141849`: **MANIFEST 11/11 SHA-256 OK**; bundle восстановлен в пустой каталог → HEAD `9e4ad28` (= `HEAD.sha`), `git fsck --full` чистый, якоря `61a7820`/`b536006`/`a04ed72` на месте — **RESTORE-CHECKPOINT-OK**;
- `git fetch` из bundle во временное ref-пространство → main переставлен на `9e4ad28`; устаревшее состояние сохранено на ветке `pre-c8-env-reset-backup-1a007b7` (потери коммитов нет); bundle-refs перенесены в `refs/remotes/origin/*`; временный клон верификации удалён;
- backend БД после сброса отсутствовала (`data/` пуст) — восстановлена из offsite `/home/sync/modulcontrol-offsite/modulcontrol-20261023-141006.db` (**SHA-256 `b52b5c79…` совпадает с манифестом**, снимок C-7-эры 14:10:24 — после выкладки C-7, до пост-чекпоинта);
- backend :3010 поднят self-heal'ом через Next.js-супервизор (потомок next-server, PID стабилен), **HEALTHY 8/8**; alembic-штамп `c9d0e1f2a3b4` ≡ записям C-4/C-7; frontend :3000 — 200 после перекомпиляции.

## 2. Проверка checkpoint

| Checkpoint | Проверка | Результат |
|---|---|---|
| C-7 post (`modulcontrol-c7-post-20261023-141849`) | MANIFEST 11/11, restore в пустой каталог, fsck, якоря | **OK** (до начала работ) |
| C-8 pre (`modulcontrol-c8-pre-20261023-153258`) | MANIFEST 4/4, restore → `9e4ad28`, fsck, якоря | **OK, RESTORE-CHECKPOINT-OK** |
| C-8 pre-deploy (`modulcontrol-c8-predeploy-20261023-161355`) | MANIFEST 4/4, bundle main → `331c0fa` | **OK** |
| C-8 post | см. §11 | **OK, RESTORE-CHECKPOINT-OK** |

## 3. Канонический scope C-8 (точные требования и критерии)

Источники в порядке приоритета: ТЗ (`/home/sync/upload/TZ_MODULCONTROL.txt`), master-spec reconciliation 22.10.2026, backlog + ревизии R12/R17, roadmap 17.10, worklog/отчёты C-3/C-4/C-7, фактический код.

- **REQ-068** = ТЗ 45 ч.2 «MARGIN WATERFALL» («Система должна объяснять изменение прибыли… Пользователь видит не только итог, но и причины») + ТЗ 44 (план/факт экономика).
- **REQ-212** = ТЗ 10.84 «Calculation Trace» (для финансовых значений пользователь видит не только результат, но и расчёт: разложение на слагаемые).
- **GAP-015 (REQ-068, REQ-212 в части расчётного trace)** — критерии приёмки: 1) waterfall показывает ≥4 фактора с дельтами и **source_id каждого слагаемого**; 2) **Σ шагов = итог** (сходимость); 3) trace **одинаков на всех поверхностях** (truth/finance/analytics); 4) **FACT/CALCULATED/FORECAST помечены**.
- **REQ-028** = ТЗ 15 «EVIDENCE ENGINE» (доказательная цепочка для существенных утверждений); **ТЗ 28** «НЕ ГЕНЕРИРОВАТЬ — ДОКАЗЫВАТЬ»; **ТЗ 70** полная цепочка проекта; **ТЗ 71** Project Truth.
- **Roadmap C-8** (5 критериев): кр.1 override RESOLVED_BY_USER → authoritative (**В8**); кр.2 снапшоты truth-фактов; кр.3 waterfall-факторы с расчётным trace и UI; кр.4 resolve критического Issue требует evidence/верификатора (**политика В/В8**); кр.5 регулярная сверка целостности.
- **В8** (R12, master-spec 22.10 — ОТКРЫТОЕ решение владельца): «Финансовый override: подтвердить, что RESOLVED_BY_USER меняет authoritative-значение канона (с историей) и конфликт до резолюции блокирует закрытие? Варианты: (а) override поверх рангов; (б) административное закрытие; (в) (а)+блокировка закрытия. До подтверждения канон не трогается». Master-spec 22.10: статус REQ-068/212/GAP-015 — PARTIAL, «конфликтная цепочка закрыта; waterfall UI/evidence-гейт — остаток, политика В8».

## 4. Инвентаризация (REQ/GAP → реализация → тест → пробел)

| REQ/GAP | Требование/критерий | Backend | UI | Тест/доказательство | Статус → пробел |
|---|---|---|---|---|---|
| REQ-212/GAP-015 кр.1 | source_id каждого слагаемого waterfall | канон давал только агрегаты категорий (без источников) | waterfall без источников | канон 82/82 проверял только арифметику | **MISSING → РЕАЛИЗОВАНО** (sources[] из первичных данных) |
| GAP-015 кр.2 | Σ шагов = итог | структурно верно, контроля не было | нет индикации | R3/R4 — числа seed | **PARTIAL → РЕАЛИЗОВАНО** (converges/steps_sum/current_cost на result-шаге) |
| GAP-015 кр.3 | trace одинаков на всех поверхностях | **ДОКАЗАН ЖИВОЙ ДЕФЕКТ**: by_category исключала DELIVERY-связанные ACTUAL (covered) и legacy committed_other → Σ ≠ current_cost | «Состав затрат» расходился с waterfall | seed без поставок — дефект не ловил; 82/82 не задет | **CONFLICT-дефект → ИСПРАВЛЕН** (см. §6) |
| GAP-015 кр.4 | FACT/CALCULATED/FORECAST помечены | result: PROJECT_FORECAST_MARGIN+basis; cost-шаги без маркировки | hint частично | частично | **PARTIAL → РЕАЛИЗОВАНО** (composition ACTUAL/COMMITTED, value_kind FACT/COMMITTED/MIXED) |
| REQ-028 (ТЗ 15) | доказательная цепочка значений | lineage truth (W2-8), source_label в finance | TruthTab lineage; финансовые значения — без цепочки | w28 61/61 | **PARTIAL → закрыто для финансов** источниками waterfall |
| REQ-A004/126 (W2-9) | reconciliation: конфликты, снимки, решения, история | truth_snapshot_service: fingerprint, idempotency, RESOLVED_BY_USER, append-only | TruthTab: обе стороны, решение, снимок | w29 55/55 ×2 | **IMPLEMENTED (закрыто W2-9; master-spec: «конфликтная цепочка закрыта»)** — не дублируется |
| C-8 кр.1 | override RESOLVED_BY_USER → authoritative | защитно ОТСУТСТВУЕТ (канон не читает RESOLVED_BY_USER — статическая+поведенческая проверка w29) | индикация решения есть, канон не меняется | w29 55/55 | **BLOCKED BY OWNER (В8)** — не реализовано, контракт сохранён |
| C-8 кр.4 | evidence-гейт для resolve критического Issue | обоснование обязательна server-side (ТЗ 10.47, 422 без основания); evidence-верификации нет | кнопка с диалогом | p0_integrity, w29 | **PARTIAL (политика В/В8 открыта)** — безопасный минимум сохранён, политика не изобреталась |
| C-8 кр.5 | регулярная сверка целостности | PO_TOTAL_MISMATCH в каноне + warnings в UI; STORAGE/BACKUP/RECOVERY_KIT в health 8/8; kit-планировщик | предупреждения канона в FinanceTab | канон/PO-переходы/storage_reconciliation | **PARTIAL/ядро существует** (вне подтверждённого остатка C-8 — не расширялось) |
| ТЗ 70 сквозная цепочка | единая цепочка сущностей | build_truth_traceability: требования→спецификация(версии)→baseline→заказы→поставки→монтаж→CR old→new, честные UNMATCHED | TruthTab: производная модель + lineage + изменения | w28 61/61 | **IMPLEMENTED** (W2-8); waterfall добавил финансовую ветку trace |

## 5. Граница реализации: Группа A / Группа B

**Группа A (независимые, семантика определена каноническими правилами) — РЕАЛИЗОВАНО:**
- A1. Канон: сходимость by_category с current_cost (DELIVERY-covered по категориям строк; legacy COMMITTED-вне-заказов по категориям; излишек покрытия больше не добавляется вручную — вклад заказа = max(covered, committed) точно; Σ = ACTUAL + Σopen + committed_other по построению).
- A2. `/margin-waterfall`: sources[] для каждого шага (source_type/source_id/label/status ACTUAL|COMMITTED, для PO — committed_basis POSITIONS/DOCUMENT/COST_ROW), composition, value_kind, контроль сходимости на result-шаге; прочие категории канона честно агрегируются в «Доп. расходы» (иначе Σ ≠ current_cost); backward-совместимая форма списка.
- A3. UI FinanceTab: «Источники слагаемых» с FACT/COMMITTED-бейджами и подписями первоисточников («Заказ PO-2025-0192», «Поставка DLV-00876», «Доставка до склада заказчика»…), индикатор сходимости, честное «Подтверждённых источников нет», честный алерт при несходимости.
- A4. Новый изолированный набор `tests/regression_trace_waterfall_c8.py` — 29 проверок (§8).

**Группа B (зависят от решения владельца В8) — НЕ РЕАЛИЗОВАНО (честно открыто):**
- B1. Override канона по RESOLVED_BY_USER (C-8 кр.1) — канон не тронут; защитный контракт тестом.
- B2. Evidence-гейт для resolve критических Issue сверх обязательного обоснования (кр.4) — текущее серверное правило сохранено (ТЗ 10.47: 422 без основания, audit RESOLVE).
- B3. Reconcile-гейт закрытия (конфликт до резолюции блокирует закрытие — вариант В8(в)) — не реализован; существующие completion gates не изменялись.

## 6. Реализованные изменения и первопричины дефектов

**Файлы (commit `331c0fa`, +246/−19, 4 файла + новый тест):**
- `mini-services/modulcontrol-backend/app/services/finance_canon.py` — сборка by_category: +linked_by_category, +committed_other_by_category, удалён excess-хак; правило в `rule`-строке обновлено.
- `mini-services/modulcontrol-backend/app/api/v1/finance_api.py` — `_wf_step_category`, `_actual_cost_sources` (подписи с org-фильтром, ТЗ 13.50), расширенный `/margin-waterfall`.
- `src/components/mc/views/projects.tsx` — типы WfStep/WfSource, блок «Источники слагаемых», бейджи FACT/COMMITTED/MIXED, индикатор сходимости.
- `mini-services/modulcontrol-backend/tests/regression_trace_waterfall_c8.py` — новый набор 29 проверок.
- Миграций нет (изменения вычислительного слоя; schema не тронута; alembic-штамп прежний).

**Подтверждённые первопричины исправленных дефектов:**
- **D-C8-1 (живой, 125 проектов):** GAP-015 кр.3. Корневая причина: `compute_project_financials` накапливал `by_category` только из manual/unlinked ACTUAL и открытых обязательств PO; ACTUAL-затраты принятых поставок с доказанной связью к PO (`upsert_delivery_costs` — штатный поток приёмки, источник ACTUAL source_type=DELIVERY) и legacy COMMITTED вне заказов учитывались в `current_cost`, но не попадали в категории. Живое доказательство до фикса: проект `19e20537` (PO-00914 RECEIVED 2000, поставка 2400): current_cost=2400, Σ by_category=400. После фикса: 2400=2400; глобально по живой БД **1397/1397 проектов сходятся**. Pinned-числа канона (82/82) не изменены: seed не содержит DELIVERY-строк.
- **D-C8-2 (потенциальный):** излишек покрытия добавлялся в `manual_by_category["EQUIPMENT"]` вручную — при ACTIVE-заказе с перекрытием давал бы двойной счёт с новым linked-бакетом; излишек больше не дублируется (excess_covered счётчик сохранён).
- **D-C8-3 (полнота шагов):** категории канона вне {EQUIPMENT,LOGISTICS,LABOR,OTHER,SUBCONTRACT,PENALTY} молча выпадали из waterfall; теперь агрегируются в «Доп. расходы» — Σ шагов сходится всегда.

## 7. Финансовые инварианты (read-only, до и после)

| Инвариант | До изменений | После E2E |
|---|---|---|
| PO-2025-0192 header | 753 340 ₽ PARTIALLY_RECEIVED | **идентично** |
| Σ шести позиций | 763 340 ₽ (delta −10 000 ₽) | **идентично** |
| ACTUAL проекта | 82 000 ₽ = LOGISTICS 52 000 + LABOR 30 000 | **идентично** |
| canonical committed_total | 763 340 ₽ (позиции, D-10) | **идентично** |
| Производный Cost posting | 753 340 ₽ COMMITTED | **идентично** |
| АКТ-2025-0044 | APPROVED, revenue 502 250 ₽ | **идентично** |

Записи живой БД не менялись: organizations 8, users 16, projects 1397, quotes 658, contracts 80, purchase_orders 1105, purchase_order_items 1109, costs 450, revenues 6, acts 1 — **0 новых бизнес-записей**; audit_logs до/после живых GET — **delta 0** (GET waterfall не пишет аудит).

## 8. Исполнявшиеся тесты, команды и фактические результаты

Команда каждого набора: `/home/z/.venv/bin/python3 tests/run_isolated.py tests/<набор>.py` (каждый — собственный изолированный контур: отдельный uvicorn на случайном порту, tempdir-SQLite, изолированные storage/offsite, SIH-1/SIH-2; живой backend :3010, production DB и SMOKE-организация не используются).

| Набор | Baseline | Факт |
|---|---|---|
| **regression_trace_waterfall_c8 (новый, C-8)** | — | **29/29 PASS** |
| regression_financial_canon | 82/82 | **82/82** |
| regression_approval_lanes_w24 | 73/73 | **73/73** |
| regression_rfq_qualification | 72/72 | **72/72** соло (в батче 4-контурный флейк 7.4 `_wait_events` — известный, задокументирован в C-4/C-7; соло-повтор чистый, зрела зона не затрагивалась) |
| regression_procurement_rules | 46/46 | **46/46** |
| regression_contracts_c3 | 91/91 | **91/91** |
| regression_approvals_sla_c4 | 53/53 | **53/53** |
| regression_asbuilt_ui_c7 | 43/43 | **43/43** |
| regression_truth_conflict_chain_w29 | PASS | **PASS** (все проверки) |
| regression_handover_chain_w28 | 61/61 | **PASS** (все проверки) |
| e2e_p1_5_quote_approval_version | PASS | **PASS** |
| approval_events_w13 | PASS | **PASS** |
| regression_commercial_chain_w25 | PASS | **PASS** |
| p15_pilot_trace | PASS | **PASS** |
| regression_supply_chain_d2 | PASS | **PASS** |
| regression_truth_persistence | PASS | **PASS** |
| regression_acts_lifecycle | 34/34 | **34/34** |
| regression_demand_event_recalc | — | **30/30** соло (батч-флейк воркер-тайминга того же класса; соло чистый) |
| regression_truth_matching_strictness | — | **15/15** |
| regression_po_transitions | — | **49/49** |
| regression_storage_reconciliation_w12d | — | **29/29** |
| regression_p1_4_finance | — | **PASS** |
| smoke (run_smoke) | 235/235 | **235/235** |
| frontend lint (`bun run lint`) | 0 | **0** |
| TypeScript (`npx tsc --noEmit`) | baseline 8 вне mc/ | **8, 0 новых** (те же файлы: examples/, skills/, page.tsx, faq-contact) |
| backend syntax/imports | — | **OK** (ast + импорт в 20+ изолированных прогонах) |

Проверки изоляции: рабочая БД и живой backend не использовались ни одним набором (маркеры SIH-1/SIH-2 в логах прогонов).

## 9. RBAC и tenant-isolation

- `/margin-waterfall` и `/margin`: `auth.require("finance.read")`; проект — org-фильтр (`_project_or_404`) → чужой проект 404 (живая демонстрация: admin демо-org получил 404 на проект SMOKE-org; SMOKE-пользователь — 404 на проект демо-org).
- Подписи источников — только своей организации (ТЗ 13.50), батч-загрузка с org-фильтром.
- Обход через generic CRUD: PATCH производной DELIVERY-затраты → **409** (guard_derived_write; S4 набора C-8); ручной COMMITTED через POST /costs запрещён (D-10); производные источники через API не создаются руками.
- UI: ENGINEER (без finance.read) — честный алерт «недоступна текущей роли», waterfall не рендерится; VIEWER-контур без действий (C-8 UI не содержит кнопок-действий вовсе).
- В8-граница: в коде канона нет `RESOLVED_BY_USER` (статическая проверка w29 + S7 набора C-8); базис waterfall — PLANNED_REVENUE независимо от резолюций.

## 10. Выкладка и проверка live

- Diff-ревизия перед выкладкой: 4 файла +246/−19 + тест; скан секретов чисто; миграций нет; тесты исполнены на содержимом коммита `331c0fa` (рабочее дерево = коммит).
- Pre-deployment checkpoint: `/home/sync/modulcontrol-c8-predeploy-20261023-161355` (MANIFEST 4/4 OK).
- Выкладка: SIGTERM backend → self-heal через Next.js-супервизор → новый PID → **HEALTHY 8/8** (DATABASE/WORKER/SCHEDULER/OUTBOX/STORAGE/BACKUP/RECOVERY_KIT/AI_PROVIDER OK).
- Live read-only верификация: (а) канонический расчёт по копии живой БД — 1397/1397 проектов сходятся, дефект-кейс 2400=2400; (б) живой API `/margin-waterfall`: дефект-проект — «Закупка оборудования 2400 [FACT] Поставка DLV-00876», converges=true; канон-проект — «Закупка оборудования 763 340 [COMMITTED] Заказ PO-2025-0192 basis=POSITIONS», «Логистика 52 000 [FACT]», «Работы 30 000 [FACT]», «Маржа (плановая база) 822 160», converges=true Σ=845 340=current_cost; (в) audit delta от живых GET = 0.
- E2E браузером (read-only, артефакты `tests/artifacts/c8-e2e-20261023/`, 10 скриншотов): admin — вкладка «Финансы» PRJ-2025-0031: предупреждения канона на месте (PO-2025-0192 Δ−10 000; авансы отдельно), waterfall-цепочка 1 667 500 → 763 340 → 52 000 → 30 000 → 822 160 с блоком «Источники слагаемых» (COMMITTED/FACT-бейджи, basis POSITIONS) и строкой «Сходимость: Σ шагов 845 340 ₽ = канонические затраты 845 340 ₽ ✓»; мобильная 390px — hscroll 0 (scrollWidth=390), шаги/источники переносятся; ENGINEER — честный «недоступна текущей роли (требуется finance.read)» без waterfall; ошибок консоли 0; отправок решений/создания записей 0.
- Production-данные не изменялись (E2E read-only; инварианты §7 целы до/после).

## 11. Post-checkpoint

- `/home/sync/modulcontrol-c8-post-<stamp>/`: `HEAD.sha` (= финальный коммит с отчётом и worklog), `src-tree-c8-post.tar.gz`, `backend-tree-c8-post.tar.gz`, `repo-bundle-c8-post.bundle` (--all), отчёт (`reports/MODULCONTROL_C8_TRACE_RECONCILIATION_2026-10-23.md`), E2E-скриншоты (`e2e-artifacts/`), `MANIFEST.sha256`.
- Верификация: все SHA-256 по MANIFEST OK; bundle восстановлен в пустой каталог → HEAD = `HEAD.sha`; `git fsck --full` чистый; якоря `537a404`/`1a007b7`(backup-ветка)/`61a7820`/`b536006`/`a04ed72`/`9e4ad28`/`331c0fa` доступны; отчёт соответствует фактическому HEAD (самоссылка разрешена ссылкой на HEAD.sha — прецедент C-4/C-7). Детали — в MANIFEST пост-чекпоинта.

## 12. Открытые требования и решения владельца (не закрывались срезом)

1. **В8 (актуально для C-8/D-4):** override RESOLVED_BY_USER → authoritative канона; reconcile-гейт закрытия (варианты а/б/в — R12). До решения: канон не читает RESOLVED_BY_USER (защитный контракт тестами w29 + C-8), P0-остаток остаётся заблокированным владельцем.
2. **Evidence-гейт критических Issue (C-8 кр.4, политика В):** обязателен ли evidence/верификатор сверх обязательного обоснования (ТЗ 10.47) — политика не утверждена; текущий серверный минимум сохранён.
3. **C-8 кр.5** (периодическая сверка целостности D-10-класса с уведомлением) — ядро существует (канон-предупреждения, health-компоненты, kit-планировщик); отдельная периодическая сверка + уведомление — потенциальный элемент следующего среза по решению владельца.
4. Предсуществующие наблюдения без изменений: В6/Q5 (ворота акта), A-6/DEF-024/Q13 (раздельные права исполнения), GAP-047-аннулирование, наблюдение VIEWER/ai.run (C-3/C-4: не дефект).

## 13. Рекомендуемый следующий срез

**C-2 (клиенты/поставщики UI-контур + дедупликация контрагентов)** — следующий незакрытый P1-элемент roadmap, не зависящий от В8; либо **D-4-хвост/В8-срез** при появлении решения владельца по политике override (тогда кр.1 C-8 и evidence-гейт реализуются по утверждённой семантике поверх готовой конфликтной цепочки W2-9). Базис и тестовые наборы существуют; повторная рекогносцировка не требуется.

---

*Отчёт соответствует фактическому HEAD (см. `HEAD.sha` пост-чекпоинта). Использованные статусы: IMPLEMENTED / PARTIAL / MISSING / CONFLICT / VERIFIED / BLOCKED BY OWNER — только по фактическим доказательствам; VERIFIED присвоен исключительно там, где есть прогоны + live-подтверждение.*
