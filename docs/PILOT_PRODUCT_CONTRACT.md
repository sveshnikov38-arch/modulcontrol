# MODULCONTROL — PILOT PRODUCT CONTRACT (FINAL FREEZE)

**Статус:** PRODUCT FREEZE (принят) · **Дата:** 2026-10-07
**Основание:** P0 + P1 + P1.5 VERIFIED → P1.6 VERIFIED → **MODULCONTROL = PILOT READY**
**Важно:** PILOT READY ≠ PRODUCTION READY. Готовность — к ограниченному контролируемому пилоту строго в рамках `docs/PILOT_LIMITATIONS.md`. **P2 не начат.**

Сопутствующие контракты: `docs/MODULCONTROL_PRODUCT_CONTRACT.md` (промис/данные/автоматизация/AI), `docs/PILOT_VALUE_METRICS.md` (M1–M17), `docs/PILOT_SCENARIO.md` (прогон), `docs/PILOT_LIMITATIONS.md`, `docs/PILOT_ROLE_MATRIX.md`, `docs/PILOT_RUNBOOK.md`.

---

## 1. PILOT CORE — что уже готово (VERIFIED)

То, что подтверждено доказательствами (не намерениями) и обещается в пилоте:

| Область | Состав | Доказательство |
|---|---|---|
| **Workflow integrity** | Полная цепочка клиент→лид→RFQ→документ→требования→подбор→КП→договор→проект→базлайн→спецификация→закупка→PO→поставка→приёмка→исполнение→финансы→handover→закрытие; state machine без байпасов | acceptance trace FULL CHAIN PASSED; smoke 235/235; P0-8 place-order контракт |
| **Quote / margin control** | Margin Guard (порог + override с причиной), pre-send checklist, версионирование КП (approve пиннит версию) | P1-5, smoke |
| **Procurement** | Demand → PR → procurement.approve → place-order (единственный путь PO), статусные машины PR/PO, бюджетные правила | P0-8 контракт, P1.5 freeze 27/27 |
| **Demand** | Генерация потребности из спецификации и утверждённых изменений, покрытие поставками | smoke, trace |
| **Delivery audit** | Приёмка против потребности/спецификации, фиксация несоответствий | P1, trace |
| **Change impact** | CR → ANALYZE → approve → APPLY → новая спецификация → demand → влияние на стоимость/маржу до применения | P1, trace |
| **Execution material gates** | Монтаж не начинается без подтверждённого материала; верификация; акт → системный REVENUE | P1-6 gates ALL PASSED |
| **Closure** | Closure gates, override с причинами по каждому блокеру, handover, COMPLETED | trace (gate 409 → override) |
| **Project Truth** | RESOLVED/CONFLICT/UNKNOWN по ключевым значениям с источниками; конфликты видны и блокируют закрытие | P1-3 22/22, trace (договор 1 040 000 vs спецификация 1 120 000) |
| **RBAC** | Права считаются по коду: 109 на 24.10 (D-6 baseline), 111 после D-6 (25.10: + `execution.submit`/`execution.approve` раздельно; историческое «114» устарело), 10 ролей EXECUTION-контура (+3 вспомогательные), approve/override-права и осознанные эскалации E1–E11 | `PILOT_ROLE_MATRIX.md`, `docs/PERMISSION_MATRIX_GENERATED.md` (генерация из кода), негативные security-тесты |
| **Tenant isolation** | Орг-скоуп на объектах; wrong tenant → данные не видны | P1-7 security, P1.6 |
| **Outbox (события)** | EVENT → PICK → tenant context → PROCESS → DELIVERED/RETRY/FAILED+LAST_ERROR; события не теряются молча; изоляция тенантов; 1 backend + 1 worker (flock) | P1-1 22/22, P1.6 crash/restart тесты |
| **Backup / restore** | DB + FILES вместе (manifest sha256, integrity, orphans), изолированный restore, ретенция, offsite | P1-10 12/12, P1.6-4 (восстановленная копия поднята и проверена) |
| **Pilot startup / operations** | `scripts/start_pilot.sh` (start/stop/restart/status), fail-fast гейты, fresh-env + restart тесты, honest `/health` (HEALTHY/DEGRADED/CRITICAL), дисковая защита 80/90/95, runbook | P1.6-1/5/7/8, 62/62 |

## 2. PILOT RESTRICTED — работает с явными ограничениями

Каждый пункт объявлен клиенту до старта (полный список — `PILOT_LIMITATIONS.md`):

1. **Single-process backend** — SSE-тикиеты in-memory; ровно 1 backend + 1 worker; второй воркер fail-fast. Масштабирование горизонтально невозможно.
2. **SQLite** — один файл БД; ограничение на конкурентную запись; длинные транзакции недопустимы (уже обеспечено).
3. **Финансовые источники** — только системные Cost/Revenue (акты + закупки); сверка с бухгалтерией — вручную.
4. **AI-слой** — провайдер mock/локальный; распознавание ограничено **текстовыми** PDF/DOCX/XLSX; без OCR.
5. **Clarification loop** — вопросы фиксируются; автоматического диалога с клиентом нет.
6. **Интеграции** — email-коннектор и авто-inbox выключены (`email_connector:false`); отправка КП — фиксация, без SMTP.
7. **Offsite backup** — локальная директория/смонтированный носитель (не внешний bucket).
8. **Роли** — требуют настройки пользователей до старта (17 эскалаций контрольного прогона = артефакт настройки).

## 3. PILOT NOT SUPPORTED — нельзя обещать клиенту

1. **OCR** — сканы/фото документов не распознаются.
2. **Автономный AI** — решения без человека запрещены (`automated_actions:false`); это принцип, не дефицит.
3. **Авто-приём заявок** (email/inbox) — заявки вводятся вручную.
4. **PostgreSQL / масштабирование / HA** — только SQLite + single-process.
5. **Мобильное приложение** — только адаптивный веб.
6. Также не обещаются: замена CRM/ERP/бухгалтерии, SLA по времени отклика integrations, гарантии точности экстракции без подтверждения человеком.

---

## 4. P2 CANDIDATES (каталог; ни один не начат)

Формулировка каждого кандидата — через проблему клиента и метрику (Feature Gate, Product Contract §9). Оценки — **pre-pilot гипотеза** (1–5; 5 = лучше; Risk: L/M/H — риск реализации). Пересчитываются по данным пилота.

| ID | Кандидат | Проблема клиента | Метрики-мишени | CV | PI | RI | AG | Risk | Σ |
|---|---|---|---|---|---|---|---|---|---|
| **P2-A** | **Clarification loop**: ANSWER → REQUIREMENT → REANALYZE | Уточнения по запросу — ручные письма вне системы; ответ не превращается в требование автоматически | M1, M5, M3 | 5 | 5 | 4 | 4 | M | **18** |
| **P2-B** | **Requirement → Quote Coverage** | Нет явной гарантии, что КП покрывает все требования запроса | M4, M2 | 4 | 4 | 4 | 4 | L | **16** |
| **P2-C** | **Requirement lifecycle**: REQUIRED / OPTIONAL / UNKNOWN / CONFIRMED / CONFLICT / REJECTED | Требования неравноценны; статус жизни требования не выражен явно | M1, M4, M5 | 3 | 4 | 3 | 4 | L | **14** |
| **P2-D** | **Document intelligence**: OCR, версии, confidence, review queue | Реальные запросы приходят сканами/фото — сегодня NOT SUPPORTED | M3, M1 | 5 | 5 | 4 | 5 | **M–H** | **19*** |
| **P2-E** | **AI Governance**: model/prompt registry, structured validation, evidence, telemetry, evaluation history, correction feedback | Нет управляемого контура качества AI при расширении AI-функций | доверие (кач.), M3 | 3 | 4 | 3 | 2 | M | **12** (enabler) |
| **P2-F** | **Knowledge**: RAW → CANDIDATE → APPROVED + approval endpoint + потребление в workflow | Накопленные решения (аналоги, параметры) не переиспользуются | M3, M1 | 4 | 3 | 3 | 4 | M | **14** |
| **P2-G** | **Finance automation**: полный PO → Cost → Act → Revenue, операционный финансовый результат | Финансовая картина требует ручных операций; результат виден с задержкой | M14–M17 | 5 | 5 | 5 | 4 | M | **19** |
| **P2-H** | **Baseline**: цены/даты/маржа + полный current vs baseline view | Нет полной картины отклонений проекта от базлайна в одном виде | M14–M16, M13 | 5 | 5 | 5 | 3 | L | **18** |

\* P2-D — наивысший потенциал, но высокий риск реализации (OCR-сервис, качество распознавания); берётся только с реальным AI-провайдером и eval-контуром (в связке с P2-E).

Σ = Customer Value + Pilot Impact + Revenue Impact + Automation Gain (Implementation Risk — отдельно, не в сумме).

---

## 5. P2 PRIORITY CRITERIA (постоянное правило)

Каждый будущий P2 оценивается по пяти критериям и обязан пройти Feature Gate (Product Contract §9):

**Customer Value + Pilot Impact + Revenue Impact + Automation Gain − Implementation Risk**

- Не выбирать задачу только потому, что она архитектурно интересна.
- Финальный отбор — только после встречи результатов пилота (§6) и в терминах метрик M1–M17.
- Порядок в §4 — гипотеза до данных пилота, не решение.

**Pre-pilot гипотеза приоритета (для обсуждения, не для старта):** P2-G (финансы — прямой бизнес-эффект) ≈ P2-D (снимает главное NOT SUPPORTED, но высокорисковый) > P2-A (главная боль pre-sale) ≈ P2-H (дешёвый по риску, сильный эффект наблюдаемости) > P2-B > P2-C ≈ P2-F > P2-E (enabler для AI-ветки).

## 6. ВСТРЕЧА РЕЗУЛЬТАТОВ ПОСЛЕ FREEZE (формат)

Провести до формирования P2 roadmap. Классификация текущих кандидатов:

| Корзина | Состав сейчас | Правило попадания |
|---|---|---|
| **MUST FIX BEFORE PILOT** | **Пусто.** Продуктовых блокеров нет (12/12 критериев P1.6 VERIFIED). Остались только операционные предусловия запуска (не код): пользователи/роли по матрице, пороги правил, offsite-носитель, контрольный прогон с реальным распределением ролей | Только если реально мешает пилоту — доказанно, не гипотетически |
| **MUST HAVE FOR PILOT** | Подготовка данных по Data Assumptions D1–D8 (текстовые форматы, каталог с ценами, прайсы поставщиков, роли, пороги) — мероприятия клиента, не код | Нужно для конкретного клиента этого пилота |
| **NICE TO HAVE** | P2-B (coverage), P2-C (requirement lifecycle) — снижают трение, но пилот не блокируют | Не блокирует; берётся только по Feature Gate |
| **POST-PILOT** | Все P2-A…P2-H + техдолг P1.6 (alembic-ревизии, PostgreSQL-перенос с 6 известными блокерами, Redis-тикеты при выходе из single-process, offsite bucket, `rotate_logs` env) | После получения реальных данных пилота |

---

## 7. ИТОГ (FINAL OUTPUT)

### PILOT CORE
Полная цепочка проектной поставки с воротами (margin/pre-send/place-order/delivery/material/closure), Truth, аудитом, RBAC, tenant isolation, outbox, backup/restore DB+FILES, production startup, honest health, дисковой защитой — всё VERIFIED.

### PILOT RESTRICTED
Single-process (SSE in-memory), SQLite, системные финансовые источники, AI на текстовых форматах (mock-провайдер), clarification loop без авто-диалога, интеграции выключены, отдельный worker обязателен, offsite = локальный носитель, роли настраиваются до старта.

### PILOT NOT SUPPORTED
OCR-сканы, автономный AI, авто-inbox/email-приём, PostgreSQL/масштабирование/HA, мобильное приложение; замена CRM/ERP/бухгалтерии.

### P2 CANDIDATES
P2-A Clarification loop · P2-B Quote Coverage · P2-C Requirement lifecycle · P2-D Document intelligence (OCR) · P2-E AI Governance · P2-F Knowledge · P2-G Finance automation · P2-H Baseline view. Ни один не начат.

### P2 PRIORITY
Гипотеза по критериям CV/PI/RI/AG/Risk: **P2-G ≈ P2-D > P2-A ≈ P2-H > P2-B > P2-C ≈ P2-F > P2-E (enabler)**. Финальное решение — после данных пилота и встречи §6; каждая задача обязана указать метрики M1–M17, которые она улучшает.

---

## 8. ЗАПРЕТ (действует с этой даты)

**Новый продуктовый код не пишется.** Разрешено только: аудит, документация, фиксация контрактов, приоритизация, подготовка пилота (операционные предусловия по runbook).

> **MODULCONTROL зафиксирован как стабильный пилотный продукт: запускаемый → наблюдаемый → восстанавливаемый → безопасный → предсказуемый. Следующая фаза — реальный пилот и данные из него, а не расширение кодовой базы.**
