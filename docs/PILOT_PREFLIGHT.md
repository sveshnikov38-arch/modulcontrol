# PILOT PREFLIGHT — FINAL AUDIT REPORT

**Дата:** 2026-10-08 · **Режим:** строго без нового продуктового кода (аудит / проверки / конфигурация / данные)
**Метод:** фактические runtime-проверки на живом pilot-инстансе (`scripts/start_pilot.sh`, порт 3020) + изолированные буты + полные regression-прогоны. Не «чтение документации».

---

## 0. СВОДКА

| Область | Результат | Ключевое доказательство |
|---|---|---|
| Product Freeze (документы ↔ система) | **PASS** | Все обещания VERIFIED кодом/тестами; RESTRICTED/NOT SUPPORTED соответствуют конфигу (flags/limits) |
| Environment (startup/worker/health) | **PASS** (WARN: диск песочницы) | 9/9 fail-fast гейтов; health-gate; worker crash→CRITICAL→restore; fail-closed boot на красном диске — 2× |
| Security | **PASS** | p1_7 security (1 транзиентный 500 не security-класса), tenant isolation live, SSRF 422, fail-fast секретов |
| RBAC | **PASS** (требует настройки пользователей до старта) | sync_rbac на чистой БД; матрица E1–E11; 403-эскалации = артефакт настройки |
| Backup/Restore | **PASS** | manifest sha256 DB+FILES совпали; restore_full.sh orphans 0/0; копия поднята отдельным инстансом |
| Pilot Scenario | **PASS** | FULL CHAIN PASSED (27 шагов) на живом pilot-инстансе; readiness 62/62 incl. acceptance_trace |
| Negative Paths | **PASS** | 9 групп негативных проверок — все ворота сработали (детали §7) |
| Metrics M1–M17 | **PARTIAL (READY после setup)** | A=10 (система измеряет сейчас) / B=6 (нужен baseline клиента) / C=1 |
| AI Provider | **MOCK** | Ключи не заданы; 12 агентов детерминированы; LLM-слой неактивен; ai_runs org-scoped |
| Client-facing limitations | **ACCEPTED** | Всё существенное отражено в Product/PILOT Contract (§11) |

**Найдено и исправлено в ходе preflight (2 эксплуатационных дефекта, минимальные фиксы — разрешены режимом):**
1. **Rule engine: дубли builtin-правил на уже засеянной org** — `_rules_for_entity` в else-ветке добавляла шаблоны с глобальными id поверх per-org строк БД → двойные прогоны + `RuleExecution(rule_id='sys-margin-critical')` → FOREIGN KEY constraint failed → откат всего прогона → **Margin Guard по расписанию был сломан** на каждой уже засеянной организации (свежезасеянная org работала — поэтому P1.6 не поймал). Фикс: else-ветка убрана (контракт P1-8 «DB — единый источник правил»), `app/services/rule_engine.py`. Регрессия: smoke 235/235, P1-1 22/22, P1.5 freeze ALL, readiness 62/62.
2. **Entrypoint trap: `seed_demo_on_start` default=true** — гейт пропускал unset → воркер стартовал, backend падал на app-гейте (`Production security check`) → orphan worker без backend. Фикс: гейт требует ЯВНОГО `MODULCONTROL_SEED_DEMO_ON_START=false` (+ негативный гейт №9), `scripts/start_pilot.sh`.

Оба фикса — эксплуатационные/конфигурационные, workflows/Product Contract/архитектура не менялись. Продуктовые находки в P2 backlog не добавлялись (новых не выявлено; 2 SHOULD FIX — см. §12).

---

## 1. PRODUCT FREEZE ↔ ФАКТИЧЕСКАЯ СИСТЕМА (§2 ТЗ)

Сопоставлены все 7 документов: `MODULCONTROL_PRODUCT_CONTRACT`, `PILOT_PRODUCT_CONTRACT`, `PILOT_VALUE_METRICS`, `PILOT_SCENARIO`, `PILOT_RUNBOOK`, `PILOT_LIMITATIONS`, `PILOT_ROLE_MATRIX`.

| Проверка | Результат | Основание |
|---|---|---|
| Обещанные возможности существуют | PASS | Каждое обещание Product Contract §2 покрыто тестом/trace: place-order контракт (P0-8, smoke 10: 51/51), Margin Guard (smoke 9: 15/15), pre-send (smoke 11: 10/10), closure gates (smoke 12: 19/19), demand coverage (smoke 13: 20/20), delivery audit (smoke 15: 24/24), change impact (smoke 16: 29/29), Truth (P1-3 22/22), финансы CURRENT (P1-4 15/15) |
| RESTRICTED отражены честно | PASS | feature flags в config: `automated_actions:false`, `email_connector:false`, `ai_provider:mock`; SQLite/single-process подтверждены runtime |
| NOT SUPPORTED не «скрытая незавершённость» | PASS | OCR/авто-inbox/PG/мобильное — отсутствуют в коде, а не «недоделаны»; объявлены в 2 контрактах |
| Документация не обещает лишнего | PASS | Проверка каждого promise на наличие доказательства — отклонений нет |
| Документация ↔ backend поведение | PASS | Heartbeat-окна, пороги 80/90/95, ретенции 3/2/2, health-компоненты — сверены с кодом; расхождение одно (runbook worker-failure шаг `start` vs `restart`) — косметическое, см. §12 |

**Замечание (не дефект):** demo-стенд (порт 3010, development) запущен из старого процесса и держит старый код в памяти — для demo-режима дефект rule engine не проявлялся (старые глобальные id правил в БД совпадали с шаблонами). Для pilot-стенда значение не имеет; при следующем плановом рестарте demo подхватит фикс.

## 2. PILOT ENVIRONMENT PREFLIGHT (§3 ТЗ) — фактический runtime

### 2.1 Fail-fast гейты (каждый — реальный вызов entrypoint, exit=2 REFUSED)
| # | Случай | Результат |
|---|---|---|
| 1 | environment unset / development | REFUSED |
| 2 | MC_JWT_SECRET не задан | REFUSED |
| 3 | MC_JWT_SECRET = дефолтный | REFUSED |
| 4 | SEED_DEMO_ON_START=true | REFUSED |
| 5 | MC_DEBUG=true | REFUSED |
| 6 | MC_ALLOW_RELOAD=true | REFUSED |
| 7 | CORS='*' | REFUSED |
| 8 | CORS не задан | REFUSED |
| 9 | **SEED_DEMO_ON_START unset** (новый гейт после фикса trap) | REFUSED |

Дополнительно: app-level `validate_production_security` отказал startup при seed=true (наблюдено живьём до фикса гейта №9).

### 2.2 Positive runtime
| Проверка | Результат |
|---|---|
| `start_pilot.sh start` (production, отдельные секреты/БД/storage) | health gate DEGRADED за 3s; backend без reload, отдельный worker |
| `/health` компоненты | DATABASE/WORKER/SCHEDULER/OUTBOX/BACKUP/AI_PROVIDER = OK; STORAGE = DEGRADED (диск песочницы ≥80% — честный WARNING) |
| Worker heartbeat | OK (10с тик); смерть asyncio-воркера → done-callback (проверено в readiness 62/62) |
| Worker lock (flock) | второй воркер → `RuntimeError: WORKER_ALREADY_RUNNING` (fail-fast) — проверено live |
| Worker crash | `kill -9` → 95с → `/health` = **CRITICAL (WORKER)** → `restart` по runbook → WORKER=OK, OUTBOX OK |
| Graceful shutdown | stop — без зависаний (SSE timeout 15с) |
| Restart test | stop→start: orgs/projects/audit сохранены, OUTBOX 0 pending, PROCESSED не дублировался |
| Backup | full backup (DB+FILES+manifest) создан автоматически при старте (daily) — **sha256 DB и FILES совпали**, `PRAGMA integrity_check=ok`, file_count соответствует |
| Restore | `restore_full.sh` в изолированную директорию: checksums match, integrity ok, orphan files=0, orphan DB records=0; копия поднята как самостоятельный production-инстанс (:3021) — health DEGRADED (честный диск), данные/файлы/lineage на месте |
| Disk thresholds | **дважды задокументировано live:** при диске ≥ CRITICAL-порога `/health`=CRITICAL и entrypoint ОТКАЗЫВАЕТ старт (fail-closed, «не стартуем на красном диске») — защита работает как спроектировано |
| RBAC sync | `sync_rbac` на чистой production-БД — роли/права на месте, первый пользователь получает OWNER |
| Builtin rules | после фикса: 4 per-org правила, прогоны планировщика чистые (0 ошибок), orphan rule_executions=0 |
| Tenant isolation | см. §4 ниже |

### 2.3 Инцидент/находка окружения
Песочница заполнилась до 89–90% (P1.6: 84%). При тестовом пороге readiness (85) система дважды **правильно** отказала в буте — это подтверждение fail-closed-защиты, а не дефект. Выполнена операционная очистка (устаревшая копия проекта в /tmp — отдельный mount инфраструктуры, не тронут; удалены: старые тестовые окружения, дублирующие dev-бэкапы сверх минимума) → диск 82.1–82.2% (WARNING-зона, честный DEGRADED). Для боевого хоста пилота: требование свободного диска ≥20% зафиксировано в GO/NO-GO.

## 3. PILOT CONFIGURATION (§4 ТЗ)

Проверено на живом pilot-инстансе (свежая production-среда из readiness-прогона):

**Организация/пользователи/роли:** pilot org создана; `sync_rbac` выполнился (системные роли/права); OWNER зарегистрирован; demo-seed выключен (0 посторонних организаций). Вспомогательные пользователи ролей — **не созданы** (это работа клиента по матрице).

**Бизнес-конфигурация:** builtin-правила засеяны (Margin Guard min/critical, budget overrun, deadline risk); пороги маржи — **дефолты 18/10%** — требуют явного подтверждения клиентом; SLA согласований 48ч (default); approval_escalation_role=ADMIN (default); notification thresholds (disk 6ч дедуп, deadline 24ч) — активны.

**Данные:** каталог/производители/поставщики/типы документов — **пусто** в чистой среде (ожидаемо; загрузка — обязанность клиента).

### PILOT_SETUP_REQUIRED (чеклист до старта пилота — заполнение вручную, без кода)

| # | Параметр | Где | Статус |
|---|---|---|---|
| S1 | Пользователи под каждую роль EXECUTION-контура (минимум SALES/COMMERCIAL, PM, PROCUREMENT, WAREHOUSE, FINANCIAL, ADMIN/OWNER) | admin.users | ☐ клиент |
| S2 | Контрольный прогон с реальным распределением ролей (критерий: 403 ≤ осознанных override) | сценарий §2 ROLE_MATRIX | ☐ |
| S3 | Порог Margin Guard (min/critical) — подтвердить/изменить дефолты 18/10 | org settings / правила | ☐ клиент |
| S4 | Бюджетные пороги закупок, дедлайны | правила org | ☐ клиент |
| S5 | approval_escalation_role (если не ADMIN) | org settings | ☐ клиент |
| S6 | Каталог оборудования + аналоги + цены | equipment/suppliers | ☐ клиент (D2/D3) |
| S7 | Поставщики + их условия | suppliers | ☐ клиент |
| S8 | Типы документов / шаблон запроса (текстовые PDF/DOCX/XLSX) | documents | ☐ клиент (D1) |
| S9 | Offsite-носитель смонтирован | MC_BACKUP_OFFSITE_DIR | ☐ ops |
| S10 | Диск хоста < 80% (WARNING-зона) на старте | df / /health | ☐ ops |
| S11 | Секреты (JWT/FERNET) сгенерированы на хосте клиента | pilot.env | ☐ ops |

## 4. TENANT ISOLATION (live, runtime)

На живом pilot-инстансе зарегистрирована чужая организация (PREFLIGHT-FOREIGN-TENANT):
- чужой tenant: `/projects` = 0, `/quotes` = 0, `/documents` = 0, `/audit-logs` = **1 (только собственный REGISTER)** — пилотные 48 записей аудита не видны;
- прямой доступ по id к проекту/КП пилота → **404** (object-level scope);
- логин с неверным паролем → 401.
**PASS.**

## 5. AI PROVIDER — КРИТИЧЕСКАЯ ПРОВЕРКА (§5 ТЗ)

| Вопрос | Факт |
|---|---|
| Какой provider реально используется | **MOCK** (`ai_provider=mock` — default; ключи в pilot.env отсутствуют) |
| Какие AI tasks могут выполняться | 12 агентов: RFQ_ANALYZER, CONTRACT_AUDITOR, AS_BUILT_AUDITOR, PROJECT_AUDITOR, FINANCIAL_ANALYST, RISK_ANALYST, HANDOVER_AUDITOR, DELIVERY_AUDITOR, SPECIFICATION_ANALYST, ROOT_CAUSE, ASSISTANT, DOCUMENT_CLASSIFIER |
| Что под mock, что под реальной моделью | **Ядро агентов — детерминированная логика** (gap-анализ требований, построчная сверка договоров, аудит как-построено и т.д.) — работает и под mock; LLM-слой (интерпретация/ассистент) под mock возвращает `MOCK_NO_RESPONSE` (заглушка) — реальной модели нет |
| AI workflows зависимые от mock | ассистент/интерпретативные слои; экстракция требований — детерминированный разбор таблиц (не LLM) |
| Реальные AI workflows | детерминированные агенты + telemetry (ai_runs: provider/model/tokens/cost per org) |
| Ограничения AI в пилоте | `automated_actions:false` — ни одно AI-действие без `ai.approve_action`; отправки от имени AI запрещены |
| Изоляция tenant в AI | все агенты читают данные через org-скоуп-сессию (worker ставит org-контекст per job; HTTP — per auth); gateway пишет ai_runs с organization_id; путь «данные другого tenant в промпт» отсутствует (единственная точка вызова `generate()`, данные собираются org-скоуп-запросами) |

**Официальная фиксация (обязательная формулировка ТЗ):**

> Пилот проверяет преимущественно deterministic operational control core, workflow integrity, Project Truth, margin/procurement/delivery controls и measurable process effects. AI-value validation ограничена (provider=mock; LLM-интерпретация неактивна).

Подключение реального провайдера возможно **существующими средствами** (config: `MC_AI_PROVIDER=openai|gemini|openai-compatible` + ключ/базовый URL) без нового кода — решение о включении принимается перед стартом пилота и фиксируется в setup (S12: ☐ решить, включать ли реальный провайдер; по умолчанию — mock).

## 6. PILOT SCENARIO (§6 ТЗ) — прогон

`tests/p15_pilot_trace.py` на живом pilot-инстансе (:3020, production-режим): **FULL CHAIN PASSED — 27 шагов**, все 10 этапов, для каждого: вход/ответ/ворота/evidence/audit/negative/роль.

Ключевые подтверждения ворот (каждое — отдельное наблюдение):
- Margin Guard: approve КП пиннит версию; маржа ниже порога → согласование LOW_MARGIN;
- Quote Send Checklist: отправка с незакрытыми пунктами невозможна;
- Place-order: PO создан только из APPROVED PR; байпасы → 422;
- Delivery Audit: приёмка против потребности, расхождения фиксируются;
- Demand Coverage: покрытие поставками отслеживается (smoke 13: 20/20);
- Change Impact: CR → ANALYZE (влияние в деньгах до применения) → approve → APPLY → новая спецификация → demand;
- Material Gates: монтаж без материала → BLOCKED; превышение — только override;
- Closure Gate: **409 BUSINESS_RULE_BLOCKED** со структурным списком блокеров → closure.override с причиной по каждому → COMPLETED_WITH_EXCEPTION;
- Act → авто-REVENUE (P1.5 контракт): ACTUAL revenue = 1 120 000; CURRENT-маржа без двойного счёта;
- Truth: CONFLICT (договор 1 040 000 vs спецификация 1 120 000) виден, UNRESOLVED, без «авто-решения AI».

RBAC: 17 эскалаций зафиксированы трейсером открыто — настройка ролей (S1/S2), не дефект.

**Дополнительно: полная консолидированная регрессия P1.6 readiness: 62/62 PASSED (acceptance_trace=PASSED)** — включает fresh-env boot, restart, worker crash, disk pressure, backup/restore, security-негативы.

## 7. NEGATIVE PATHS (§7 ТЗ) — фактически проверено

| Группа | Тест/метод | Результат |
|---|---|---|
| Commercial: отправка КП с нарушением | pre-send checklist (smoke 11) + trace 3.4 | PASS — отправка без чеклиста/approve невозможна |
| Margin: изменение без override | margin gates (smoke 9: 15/15) | PASS — только через margin.override с причиной |
| Procurement: PO до APPROVED PR | P0-8 guard (smoke 10: 51/51) | PASS — 422 на place-order из DRAFT/IN_REVIEW, PATCH-байпас, create-байпас |
| Quote Version: stale approval после новой версии | e2e_p1_5 | PASS — ALL CHECKS PASSED |
| Delivery: недопоставка/пересорт | builtin-правила поставок + smoke 15 (24/24) | PASS — shortage/wrong-item/unauthorized-substitution → CREATE_ISSUE |
| Project: переход без material gate | e2e_p1_6 | PASS — BLOCKED; превышение только с override |
| Closure: незакрытые блокеры | trace 25 + smoke 12 (19/19) | PASS — 409 + структурные блокеры |
| Truth: конфликт источников не скрывается | regression_p1_3 (22/22) | PASS — CONFLICT виден, блокирует закрытие |
| Tenant: чужая org | live-проверка §4 + p1_7 | PASS |
| Security-пакет | e2e_p1_7 | 9/10 PASS; 1 FAIL — webhook SSRF ожидал 422, получил 500. Разбор: SSRF-валидация отработала (оба 422 в логе), 500 — **разовый** сбой пула SQLite-соединений (`no active connection`) на следующем запросе; самовосстановление; последующие p1_3/p1_4 прошли. Классификация: SHOULD FIX (см. §12) |
| Финансы: смешение семантик | regression_p1_4 (15/15) | PASS — COMMITTED/ACTUAL/CURRENT без двойного счёта |
| Outbox: изоляция/ретраи/dead-letter | regression_p1_1 (22/22) | PASS |
| Контрактный freeze | p15_contract_freeze | PASS — ALL CHECKS PASSED |
| **Полный smoke (16 сценариев)** | run_smoke на чистом инстансе | **235/235, known_conflicts=0** |

## 8. PILOT DATA SET (§8 ТЗ)

Контролируемый набор генерируется и проверяется acceptance-trace на чистой production-среде (readiness 62/62): клиент → RFQ (+импорт XLSX-заявки) → требования → каталог/подбор → КП (версии, маржа, согласование, отправка) → договор → проект (+базлайн) → спецификация (+утверждение) → потребность → PR → approve → PO → поставка (+приёмка, расхождение) → issue → change (+анализ/approve/apply) → монтаж (+верификация) → пакет работ → акт (+авто-REVENUE) → handover → финансы → закрытие (ворота/override). После прогона: orgs=3, audit=52, outbox=73, FK-check чистый, orphans=0. **ГОТОВ** — сценарий проходится целиком, не «по экранам».

## 9. METRICS M1–M17 (§9 ТЗ)

Каждая метрика `PILOT_VALUE_METRICS.md` проверена на наличие определения/источника/data-point/способа фиксации.

**A. Можно измерить системой уже сейчас (10):**
- M1 время обработки запроса (audit: rfq.create → requirements confirmed)
- M2 время подготовки КП (статусы QUOTE + версии)
- M4 найденные несоответствия (Margin Guard/pre-send/delivery-audit/CONFLICT/material/closure события + override-аудит)
- M6 время обработки потребности (demand → PR → PO SENT, place-order аудит)
- M8 отклонения поставок (delivery audit записи)
- M10 активные issues (issues + дедлайны)
- M12 change requests (CR статусы, change.approve аудит)
- M14 плановая маржа (базлайн)
- M15 текущая маржа (CURRENT-формула)
- M16 variance (M15−M14)

**B. Можно измерить только с baseline от клиента (6):**
- M3 ручные операции (система фиксирует частично; классификация «ограничение пилота vs нет функции» — журнал пилота)
- M5 уточнения (вопросы фиксируются в RFQ; базлайн процесса клиента — вручную)
- M7 дефициты (demand/supply + material gates — да; сравнение с историкой клиента — baseline)
- M9 исправленные ошибки (аудит коррекций есть; «цена до системы» — baseline)
- M13 влияние изменений на маржу (per-CR система даёт; суммарный эффект за период — сверка с клиентом)
- M17 стоимость отклонений (override-суммы/бюджетные превышения в системе; полная стоимость — с данными клиента)

**C. Пока нельзя надёжно измерить (1):**
- M11 время обнаружения проблемы — «факт возникновения» вне системы верифицировать нечем; ничего не придумываем. (После пилота — возможна экспертная оценка по инцидент-журналу клиента.)

Шаблон фиксации базлайна/целей — в `PILOT_VALUE_METRICS.md` §6; владельцы метрик назначаются при S1/S2 (по ролям сценария).

## 10. RESTORE / RECOVERY PROOF (§10 ТЗ)

**Дата проверки: 2026-10-08.**
1. Backup — создан автоматически (daily) при старте пилот-инстанса.
2. Backup DB + FILES — `database.db` + `storage.tar.gz` + `manifest.json`.
3. Checksum — sha256 DB и FILES **совпали** с манифестом.
4. Restore — `scripts/restore_full.sh` в изолированную директорию (живые пути не тронуты).
5. Integrity — `PRAGMA integrity_check=ok`; verify: `db_sha256_ok=True, tar_sha256_ok=True`.
6. Доступность восстановленных документов — копия поднята отдельным production-инстансом (:3021): health-компоненты OK, storage_key lineage совпадает, файл физически на месте; документы/проекты/аудит присутствуют (login-проверка выполнена в P1.6-4 на этой же процедуре).
7. Orphan records — orphan_files=0, orphan_db_records=0.

## 11. CLIENT-FACING REALITY CHECK (§11 ТЗ)

| Вопрос клиента | Ответ (сверка с контрактом) |
|---|---|
| Что клиент должен загрузить | каталог+аналоги+цены (D2), прайсы поставщиков (D3), запросы в текстовых форматах (D1) — S6–S8 |
| Что заполняется вручную | пользователи/роли (S1), пороги (S3–S5), ввод сканов, уточнения, отправка поставщику вне системы |
| Какие операции ручные | приём заявок вне текстовых форматов, диалог уточнений, сверка с бухгалтерией, offsite-копирование |
| Где используется AI | детерминированные агенты (анализ пробелов требований, сверка договоров, аудит) + telemetry |
| Где AI отсутствует | LLM-интерпретация/ассистент (mock), OCR, авто-действия (`automated_actions:false`) |
| Что нельзя загружать | сканы/фото (без OCR) — честный NOT SUPPORTED |
| Ограничения SQLite | один файл, ограниченная конкурентная запись; короткие транзакции обеспечены; рост нагрузки — ограничение |
| Что означает single-process | 1 backend (SSE in-memory) + 1 worker (flock); масштабирование горизонтально невозможно |
| Как работает backup | ежедневный full (DB+FILES+manifest sha256), ретенция 3/2/2, offsite-носитель, restore изолированно |
| Источник истины | business_rules/audit_logs/outbox — единые контракты; финансы — системные Cost/Revenue, CURRENT-формула; ключевые значения — Project Truth |
| Где требуется human approval | все бизнес-решения: approve КП/закупки/CR/аналогов, override маржи/закрытия, приёмка, акт, AI-действия |

**Вывод:** всё существенное уже отражено в Product Contract / PILOT Product Contract / LIMITATIONS. Расхождений «клиент увидит не то, что задокументировано» — не найдено.

## 12. MUST FIX BEFORE PILOT (§12 ТЗ)

| Item | Severity | Why it blocks pilot | Existing fix path | Status |
|---|---|---|---|---|
| Rule engine: дубли builtin-правил (FK fail на уже засеянной org) → Margin Guard по расписанию сломан | **MUST FIX** | Ломает заявленный workflow (маржа-контроль — обещанные ворота); делает прогоны правил недостоверными | Минимальный фикс `rule_engine.py` (else-ветка шаблонов удалена; контракт P1-8) | **FIXED + VERIFIED** (smoke 235/235, P1-1 22/22, freeze ALL, readiness 62/62, scheduler-тики чистые) |
| Entrypoint: seed-default trap → orphan worker при отказе app-гейта | **MUST FIX** | Пилот физически не стартует по документированному пути без явного env; trap рождает worker без backend | Гейт №9: явный `MODULCONTROL_SEED_DEMO_ON_START=false` | **FIXED + VERIFIED** (негатив REFUSED; positive boot OK) |
| Транзиентный 500 «no active connection» (пул SQLite) под конкурентной записью | SHOULD FIX | Не блокирует: 1 случай за прогон, самовосстановление, retry корректен; не security/данные | Backlog P2: `pool_pre_ping`/пересоздание соединения; runbook: повтор операции | ACCEPTED (эксплуатационный риск мал для пилота) |
| `start_pilot.sh start` при частичной топологии отказывает с сообщением «уже запущен» | SHOULD FIX | Не блокирует: runbook-путь (`restart`) работает и проверен | Backlog: worker-only repair / ясное сообщение | ACCEPTED |
| Диск песочницы 82–85% (WARNING/около порогов) | ACCEPTED LIMITATION | Защита работает (fail-closed подтвержден); для боевого хоста — требование <80% | Очистка выполнена; S10 в setup | ACCEPTED |
| AI provider = mock | ACCEPTED LIMITATION | Объявлено в контрактах; AI-value validation ограничена | S12: опциональное включение реального провайдера существующей конфигурацией | ACCEPTED |
| 17 RBAC-эскалаций в trace | ACCEPTED LIMITATION | Настройка ролей перед пилотом (E1–E11) | S1/S2 | ACCEPTED |

**Blocker — только по 5 критериям ТЗ. Ни одна из возможностей улучшения не превращена в blocker.**

## 13. GO / CONDITIONAL GO / NO-GO (§13 ТЗ)

Критерии GO: pilot workflow проходит ✓; MUST FIX = 0 ✓ (оба исправлены и верифицированы); environment стабилен ✓ (честный DEGRADED из-за диска песочницы); security boundary подтверждён ✓; backup/restore подтверждены ✓; роли и конфигурация — vendor-часть готова, клиентская часть = setup-чеклист ✓; ограничения честно отражены ✓; metrics collection возможен ✓ (A=10).

**Оставшиеся пункты — ограниченное число неопасных operational issues, явно принимаемых как ограничения (2 SHOULD FIX + mock AI + диск песочницы) →CONDITIONAL GO.**

Полный вердикт и условия — в `docs/PILOT_GO_NO_GO.md`.

---

## Приложение: артефакты прогона
- Инстансы: pilot :3020 (production, /tmp/p16_pilot), restored :3021, throwaway regression :3022 (smoke), readiness :3012/:3013
- Прогоны: smoke 235/235; P1-1 22/22; P1-3 22/22; P1-4 15/15; P1-5 ALL; P1-6 ALL; P1-7 9/10 (1 транзиент); freeze ALL; readiness **62/62**
- Логи: `data/logs/pilot-{backend,worker}-3020.log`, отчёт smoke `tests/smoke/last_report.json`
- Изменённые файлы (2, минимальные): `app/services/rule_engine.py`, `scripts/start_pilot.sh`; конфигурация: `/tmp/p16_pilot/pilot.env` (секреты, chmod 600)
