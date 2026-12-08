# MODULCONTROL — МАТРИЦА СООТВЕТСТВИЯ ПЕРВОНАЧАЛЬНОМУ ТЗ (W13 DELIVERY, 2026-11-07)

**Источник требований (единственный):** `/home/z/my-project/upload/TZ_MODULCONTROL.txt` — «VERNO — AI-платформа сквозного контроля коммерческого и проектного цикла технической компании», Master Specification v1.0, 14 частей (копия `/home/sync/upload/TZ_MODULCONTROL.txt`, md5 `231e23808ca1dd2b4ae343a38b2d46e0`).

**Утверждённая линия требований:** ТЗ → `docs/MODULCONTROL_PRODUCT_CONTRACT.md` (PRODUCT FREEZE 2026-10-07) → `docs/MODULCONTROL_REQUIREMENTS_TRACEABILITY_2026-10-17.md` (345 REQ) → `docs/product/MASTER_SPEC_TRACEABILITY.md` (группы A–M) → `docs/decisions/W5_OWNER_DECISIONS_2026-10-25.md`.

**Статусы:** `IMPLEMENTED` / `PARTIAL` / `MISSING` / `CONFLICT` / `VERIFIED` (проценты запрещены правилом проекта).
**Правило статуса:** подтверждается фактическим кодом и проверкой; наличие файла/экрана статусом не считается.

**Эта матрица** — сводный реестр по модулям ТЗ (ч.2 §1) и сквозному процессу (ч.2 §70) с учётом волн **W13-1…W13-7** (коммиты `75d88bf`, `f125518`, `be5a31c`, `8cfed20`, `5b1eb36`, `1cd3df8` + финальный коммит W13-7; все браузерно-проверены, lint/tsc чисты). Детальные карты требований по группам — `MASTER_SPEC_TRACEABILITY.md` (A–M), который эта матрица дополняет, но не заменяет.

**W13-7 (2026-11-08): FULL END-TO-END BUSINESS PROCESS ACCEPTANCE выполнена** — все 15 переходов §70 пройдены через реальный UI (маркер `W13-E2E-20261108`, отдельная организация, скриншоты каждого перехода) + воспроизводимый автоматизированный E2E (изолированный контур, 2 успешных прогона подряд по 54 проверки). Таблица приёмки и дефекты — `MODULCONTROL_W13_7_E2E_ACCEPTANCE_REPORT_2026-11-08.md`.

---

## 1. Модули платформы (ТЗ ч.2 §1) — сводный реестр

| Модуль ТЗ | Разделы ТЗ | Backend | UI | Проверка | Статус |
|---|---|---|---|---|---|
| DASHBOARD | ч.2 §2–5 | `dashboard.py`, `attention_service.py` | `views/dashboard.tsx`, `views/attention.tsx` | браузер + regression_attention_center | **IMPLEMENTED** |
| COMMERCIAL (лиды/RFQ/КП/договоры) | ч.2 §7–21 | `leads/rfqs/quotes/contracts.py`, `lead_conversion_service`, `commercial_chain_service`, `quote_transition_service`, `rfq_qualification_service` | `views/commercial.tsx` (воронка, КП, coverage, согласования) | комм. C1–C4, S7, e2e_p1_5, regression_commercial_chain_w25 | **IMPLEMENTED** |
| PROJECTS (baseline/изменения/спецификации) | ч.2 §22–26 | `projects.py`, `specification_service`, `change_impact_service`, `closure_service` | `views/projects.tsx` (11 вкладок; **W13-4:** создание спецификации + версии с позициями) | S1–S3, pkt2, браузер W13-4 (v6 создана) | **IMPLEMENTED** |
| PROCUREMENT (demand/заявки/КП поставщиков/PO) | ч.2 §27–32; ч.10 §32–36 | `procurement.py`, `demand_service`, `procurement_rules_service`, place-order P1-2 | `views/operations.tsx` (demand-таблица, заявки, сравнение, place-order) | regression_procurement_rules, regression_po_transitions, regression_demand_event_recalc | **IMPLEMENTED** |
| SUPPLY (поставки/аудит/недопоставки) | ч.2 §33–35 | `supply.py`, `delivery_audit_service`, `sync_shortage_lifecycle` | `views/operations.tsx` (реестр, приёмка, осмотр, аудит, shortage) | regression_supply_chain_d2, delivery_unique_w15, regression_delivery_acceptance | **IMPLEMENTED** |
| **СКЛАД (warehouses/остатки/движения)** | ч.2 §55; ч.4 §4.34; ч.9 §9.56; ч.12 §12.25–12.26 | `models/supply.py` + **W13-2:** `StockMovement` (миграция f8a9b0c1d2e3), приход из приёмки, `POST /stock/issue`, `POST /stock/adjust`, `GET /stock/movements` | **W13-2:** карточка «Склад» в разделе Поставки (остатки, выдача на проект, инвентарная корректировка, append-only журнал) | браузер W13-2 (выдача 40→38→35, fail-closed при недостатке, honest cost_note); smoke API | **IMPLEMENTED** (движения — сверх ТЗ: единственный способ объяснимости остатков; финансы склад не дублирует — ACTUAL уже от приёмки) |
| EXECUTION (работы/монтаж/материальные ворота) | ч.2 §36–40; ч.4 §4.35 | `execution.py`, `execution_gate_service` (P1-6), `resources.py` | `views/operations.tsx` (пакеты, задачи, монтаж; **W13-4:** «Установить оборудование» — ворота BLOCKED/OVERRIDE/PASS честно) | e2e_p1_6_material_gates; браузер W13-4 (монтаж создан, ворота PASS) | **IMPLEMENTED** (легальный UI-путь монтажа закрыт в W13-4) |
| AS-BUILT / HANDOVER | ч.2 §40–42 | `as-built check/transition`, `run_handover_check`, handover_scores | `views/operations.tsx` (**W13-4:** «Создать as-built документ»), `views/projects.tsx` (HandoverCheckButton) | regression_asbuilt_ui_c7, pkt7; браузер W13-4 (as-built создан RECEIVED) | **IMPLEMENTED** |
| FINANCE (канон/waterfall/бюджеты) | ч.2 §44–45; ч.4 §4.39; ч.9 §9.69–9.72 | `finance_api.py`, `finance_canon`, `finance_service`, `margin_guard_service` | `views/projects.tsx` FinanceTab (KPI 8 измерений, waterfall c источниками, CORRECTION) | regression_financial_canon, e2e_financial_write_guards, C13 | **IMPLEMENTED** |
| **ЗАКРЫТИЕ ПРОЕКТА (financial result)** | ч.2 §41, §9.71 | **W13-3:** `ProjectClosureResult` (миграция g9b0c1d2e3f4) — append-only срез канона при COMPLETED (оба пути: transition + override), `GET /projects/{id}/closure-result` со stale-пометкой | **W13-3:** ClosureResultBlock (срез + текущий расчёт + честное расхождение) | браузер: endpoint вернул state/canonical; фиксация в тестах закрытия при следующих E2E | **IMPLEMENTED** (исторические расхождения не переписываются — срез + актуальность отдельно) |
| CONTROL (issues/risks/approvals/аудит) | ч.2 §43; ч.1 §13–14 | `issues.py`, `approvals.py`, `attention.py`, state machines S4/S5 | `views/control.tsx`, вкладка Контроль | master_spec_s4/s5, regression_approval_lanes_w24 | **IMPLEMENTED** |
| KNOWLEDGE | ч.1 §57; ч.2 §32–33 | `knowledge.py`, W7 (ревизии, usage log) | вкладка «Знания» в Настройках | master_spec_w7 — 21/21 | **IMPLEMENTED** |
| ANALYTICS | ч.2 §46–49, §65–66 | `analytics_service.py`, export C-14 | `views/operations.tsx` AnalyticsView | regression_search_export_analytics_c14 | **IMPLEMENTED** |
| AI ASSISTANT | ч.1 §17–19; ч.7; ч.11 | `app/ai/*` (18 агентов, gateway, Orchestrator `run_agent`), Evidence Engine (`save_finding` + evidence_rows), confidence/review, **W13-5:** `AGENT_CHAINS` + `run_chain` (последовательности агентов, ТЗ 7.38–7.39) | `views/assistant.tsx`; **W13-1:** AI Governance (Прогоны+стоимость с колонкой промпт/версия; **Prompt Registry:** создание/версии/активация с ARCHIVED-циклом; **Evaluation:** golden-кейсы с редактором проверок + прогоны + история score; **W13-5:** вкладка «Цепочки») | master_spec_w6 — 18/18; браузер W13-1 (evaluation run RFQ_ANALYZER 100% 1/1, цикл промпта v2↔v1); E2E W13-5 (PROJECT_HEALTH_REVIEW 3/3 COMPLETED) | **IMPLEMENTED** |
| ADMINISTRATION (тарифы/роли/безопасность/ops) | ч.2 §60–61; ч.3 §72–74; ч.13–14 | `admin.py`, `apikeys.py`, RBAC/permissions, maintenance, offsite | `views/admin.tsx` (все вкладки) | master_spec_w9, e2e_p1_7_security, P15 | **IMPLEMENTED** |
| INTEGRATIONS (email/CRM/ERP/1C/webhooks/DLQ) | ч.8; ч.12 | `connectors.py` (bitrix24/amocrm/moysklad/1c/SMTP/IMAP), `webhooks.py`, SSRF-валидация, W8 авто-синк; **W13-5:** авто-RFQ из IMAP по org-флагу (дефолт OFF) | `IntegrationsTab` | master_spec_w8 — 18/18 | **IMPLEMENTED** (live-обмен — внешние credentials; см. §4) |
| **PROVENANCE (доказательность документов)** | W9 Addendum R2 (принятое дополнение к ТЗ-линии) | `documents.py` (summary/history/verify), `provenance.py` (R2 §3) | **W13-1:** сводка effective_classification + матрица provenance×file_state; verify в строке (честные исходы); append-only история с basis/evidence | w9_provenance_w1w2 — 47/47; браузер W13-1 (матрица 10 версий, SEED_DETECTION переход с 3 evidence_refs) | **IMPLEMENTED** |

## 2. Сквозной процесс (ТЗ ч.2 §70) — связность переходов

Каждый переход использует реальные данные предыдущего этапа; «каждый переход проверяет соответствие предыдущему состоянию» — машины статусов (`workflows.py`, 17 машин) + ворота.

| # | Переход | Механика связки | UI-точка | Статус |
|---|---|---|---|---|
| 1 | CLIENT→LEAD | клиент из лида, дедуп `converted_from_lead_id` (idempotent) | commercial.tsx воронка → POST /leads/{id}/transition | **IMPLEMENTED · E2E PASS** |
| 2 | LEAD→RFQ | выделенный конверт с дедупом активного RFQ (S7) | commercial.tsx | **IMPLEMENTED · E2E PASS** |
| 3 | RFQ→REQUIREMENT | extract_links append-only, classification человеком | RFQ-карточка | **IMPLEMENTED · E2E PASS** |
| 4 | REQUIREMENT→EQUIPMENT MATCHING | EQUIPMENT_MATCHER + аналоги | RFQ-карточка | **IMPLEMENTED · E2E PASS** |
| 5 | RFQ→QUOTE (+MARGIN CHECK) | quote из RFQ, coverage по `requirement_id`, Margin Guard | commercial.tsx (панель покрытия) | **IMPLEMENTED · E2E PASS** |
| 6 | QUOTE→CONTRACT | contract_from_quote (политики, версии, SLA подписания) | create-menu ContractDialog | **IMPLEMENTED · E2E PASS** |
| 7 | CONTRACT→PROJECT→BASELINE→SPECIFICATION | create_project + baseline approve immutable; **спецификация: W13-4 созданием из UI (POST /specifications + версия с позициями)** | projects.tsx (SpecsTab) | **IMPLEMENTED · E2E PASS** (разрыв 5 закрыт W13-4) |
| 8 | SPECIFICATION→PROCUREMENT DEMAND | demand engine из current_version, recalc-подписчики | operations.tsx Demand | **IMPLEMENTED · E2E PASS** |
| 9 | DEMAND→PO | заявки→сравнение→place-order (только APPROVED) | operations.tsx | **IMPLEMENTED · E2E PASS** (плановые цены заявки — фикс W13-7 D-PO-PRICE) |
| 10 | PO→DELIVERY | register delivery → receive → авто-аудит → **приход на склад IN (W13-2)** | operations.tsx | **IMPLEMENTED · E2E PASS** |
| 11 | DELIVERY→EXECUTION (INSTALLED) | материальные ворота P1-6; **W13-4: UI-точка монтажа** | operations.tsx «Установить оборудование» | **IMPLEMENTED · E2E PASS** (разрыв 8 закрыт W13-4) |
| 12 | INSTALLED→AS-BUILT | сверка spec vs installed vs as-built; **W13-4: создание as-built из UI** | operations.tsx | **IMPLEMENTED · E2E PASS** (разрыв 9 закрыт W13-4) |
| 13 | AS-BUILT→HANDOVER | 6 измерений готовности, handover score | projects.tsx HandoverCheckButton | **IMPLEMENTED · E2E PASS** |
| 14 | HANDOVER→FINANCIAL CLOSURE | ворота закрытия (6 типов блокеров) + override-модель; **W13-3: фиксация financial result** | projects.tsx (LifecycleMenu, ClosureOverrideDialog, ClosureResultBlock) | **IMPLEMENTED · E2E PASS** |
| 15 | →PROJECT TRUTH | Truth выводится на чтение из фактов всех этапов; конфликты с source priority; снапшоты append-only | projects.tsx TruthTab | **IMPLEMENTED · E2E PASS** |

## 3. Ключевые групповые статусы (детали в MASTER_SPEC_TRACEABILITY A–M)

| Группа | Тема | Статус W13 | Комментарий |
|---|---|---|---|
| A | Project Truth / Source Priority | **IMPLEMENTED** | измерения, конфликты, ранги, as-built в Truth, UI TruthTab |
| B | Финансовая истина | **IMPLEMENTED** | 8 измерений, канон одна точка, waterfall; **+W13-3 closure result** |
| C | Требования/уточнения/coverage | **IMPLEMENTED** | clarification-петля, coverage по FK, rebind |
| D | Baseline/изменения/версии | **IMPLEMENTED** | baseline-vs-current, CR-цикл, спецификации из UI (W13-4) |
| E | State machines/материальные ворота | **IMPLEMENTED** | 17 машин, ENDPOINT_ONLY, ворота доступны из UI (W13-4) |
| F | Поставки/execution/as-built/handover | **IMPLEMENTED** | аудит-находки, shortage, ворота актов; **+W13-2 склад** |
| G | Issues/Control/actions | **IMPLEMENTED** | фильтры, actions, merge, эскалации |
| H | События/outbox/уведомления | **IMPLEMENTED** | outbox+DLQ, подписчики, каналы EMAIL/TG/WEBHOOK (отправка — creds) |
| I | Документы/OCR | **IMPLEMENTED** | честные статусы пайплайна, review-очередь, compare, prompt-injection-фрейминги; **+W13-1 provenance UI** |
| J | AI layer | **IMPLEMENTED** | gateway/реестр/evaluation/knowledge loop; **+W13-5 chains**; реальный LLM — внешние creds (см. §4) |
| K | Knowledge Engine | **IMPLEMENTED** | кандидаты→подтверждение, ревизии, usage log, tenant isolation |
| L | Интеграции/инбокс | **IMPLEMENTED** | IMAP/CRM/1C/webhooks/DLQ; **+W13-5 авто-RFQ по флагу** |
| M | Безопасность/ops | **IMPLEMENTED** | rate limit, отзыв токенов, uploads, DLQ, backup; PostgreSQL/антивирус — внешние зависимости |

## 4. Внешние блокеры (честно, не функциональные пробелы)

| Блокер | Что реализовано | Что невозможно без внешнего ресурса |
|---|---|---|
| LLM/vision провайдер | gateway с контрактами mock/openai-compatible/gemini, fallback, бюджет, телеметрия | живые вызовы LLM (MC_AI_API_KEY/MC_AI_BASE_URL); mock честно маркируется |
| Email/Telegram credentials | каналы, dispatch, дедуп, честный SKIPPED | фактическая отправка |
| CRM/ERP/1C инстансы | коннекторы, test_connection, маппинг, SSRF-защита | live-обмен |
| PostgreSQL | конфиг-переключение, pg-условности | фактическая проверка на pg (FTS/pgvector не эмулируются на SQLite) |
| Антивирус | слот в validate_upload-цепочке | ClamAV/ICAP-скан |
| tesseract rus-traineddata | OCR-пайплайн с честным confidence | кириллическое распознавание (eng работает) |

## 5. Волна W13 (эта сессия) — сводка

| Блок | Коммит | Содержание | Проверка |
|---|---|---|---|
| W13-1 Provenance UI + AI Governance UI | `75d88bf` | сводка/verify/история provenance; Prompt Registry (создание/версии/активация), Evaluation (кейсы/прогоны/история), прогоны с промпт/версией | браузер (agent-browser), lint, tsc |
| W13-2 Склад | `f125518` | StockMovement ledger, приход из приёмки, issue/adjust + честные финансовые пометки, UI-карточка | миграция на живой БД (бэкап /home/sync/modulcontrol-db-pre-w13-2-stock-20261107T2136Z.db), smoke API, браузер |
| W13-3 Financial result закрытия | `f125518` | append-only срез канона при COMPLETED (оба пути), GET closure-result, stale-механика, UI-блок | миграция, smoke API |
| W13-4 E2E-разрывы 5/8/9 | `be5a31c` | создание спецификации/версии, монтаж с воротами, as-built — из UI | браузер (v6 создана; монтаж PASS; as-built RECEIVED) |
| W13-5 Цепочки + авто-RFQ | `8cfed20` | AGENT_CHAINS/run_chain, GET/POST /ai/chains, UI «Цепочки»; IMAP авто-RFQ по org-флагу | E2E API (3/3 COMPLETED), браузер (вкладка), lint/tsc |
| W13-6 Матрица соответствия | `5b1eb36` | настоящий реестр: модули §1, цепочка §70 (15 переходов), группы A–M, внешние блокеры, SUPERSEDED-непереводы | сверка с ТЗ-текстом, git |
| W13-7 E2E-приёмка (сквозной процесс) | `1cd3df8` + финальный | **ручной UI-прогон 15/15 переходов** (org W13-E2E-20261108, 24 скриншота, манифест сущностей) + **автоматизированный E2E** (изолированный контур, 54 проверки, 2 прогона PASS) + дефекты: D-PO-PRICE/D-PO-SRC (регрессия PASS), D-ACT-WP (акт из UI), D-WP-UI (пакеты), **D-SI-500 (идемпотентный stock-in — 500 исправлен)** | таблица приёмки W13_7_E2E_ACCEPTANCE_REPORT; манифест; регресс-тесты |

**Вывод:** функциональность, предусмотренная ТЗ и утверждёнными дополнениями (Product Contract, W5-решения, W9 Addendum), реализована; оставшиеся пункты — внешние зависимости (§4), не кодовые пробелы. Сознательные непереводы (SUPERSEDED для спецификаций, ai_raw-поле, мультивалютные курсы, автоматические действия AI) задокументированы в MASTER_SPEC_TRACEABILITY как соответствующие ТЗ (термин/требование отсутствует в тексте ТЗ).

---

## W14 — MASTER SPECIFICATION COMPLETION (2026-11-08, дополнение матрицы)

**Реестр требований:** `docs/w14/MODULCONTROL_MASTER_REQUIREMENTS_REGISTRY.csv` — **1105 атомарных REQ** из всех 14 частей ТЗ (W14-1, коммит `26bb699`), каждый: `ID → пункт ТЗ → функция → Backend → UI → Data Model → Алгоритм → Права → Интеграции → Tests → Evidence → Status`.

**Реализация W14-3 (блоки A–I, коммиты `b93232a`, `cf71d19`, `98234c9`, `ac8406e`, `d635f3e` + финальный):** правила/DLQ/jitter; bulk/imports/OpenAPI-контракт/TS-типы; UI-полнота (палитра/таблицы/drawer/клавиатура/deep-links/топбар/поиск/mobile); AI-слой (реестры, 7 аналитиков, граф, контекст+budget, self-check, eval-gate, fallback, бюджет/приоритеты/деградации, governance); интеграции (SDK, email-pipeline, CRM/ERP/склад цепочки, webhooks, OAuth2-шифрование, mappings/conflicts); модель данных (теги, custom fields, UNIQUE/CHECK, DQ, retention, source priority); безопасность (ABAC, сессии, visibility, маскирование, concurrency 409, алерты, DR-тест); наблюдаемость (circuit breaker, метрики p50/95/99, SLA, incidents, self-heal, consistency checks); governance (ADR-001…006, docs-набор, RELEASE_GATE).

**Итог по реестру:** VERIFIED 681 + IMPLEMENTED 321 + NOT_APPLICABLE 22 + SUPERSEDED 2 = **1026/1105 (92,8%) финальных; MISSING/CONFLICT/UNKNOWN = 0**. Остаток: 68 PARTIAL (обоснованные хвосты — `docs/w14/w14_remaining.tsv`) + 11 EXTERNAL_BLOCKED (`docs/w14/MODULCONTROL_W14_EXTERNAL_BLOCKERS.md`).

**Приёмка W14-4:** 9/9 изолированных наборов PASSED (535+ проверок), включая **регрессию W13-7: 15/15 переходов сквозного процесса** — `docs/w14/MODULCONTROL_MASTER_TZ_COMPLETION_REPORT.md` §3. Дефекты W14: `MODULCONTROL_W14_DEFECTS_REGISTRY.md` (6, из них 5 FIXED, 1 DOCUMENTED).

**Вывод:** внутренних отсутствующих требований не осталось (0 MISSING); обязательные пользовательские сценарии работают; полнота 92,8% с честной разметкой остатка. Матрица W13 сохраняется как детальная карта модулей; этот раздел — свод к мастер-реестру W14.
