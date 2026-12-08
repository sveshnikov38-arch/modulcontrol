# MODULCONTROL — МАСТЕР-АУДИТ 17.10.2026: ОБЩИЙ КОНТЕКСТ ДЛЯ ВСЕХ АГЕНТОВ

**trace:** 1a149bb5e527a2b1 · **режим:** READ-ONLY аудит + создание отчётов. **Язык всех материалов: русский.**

## ЖЁСТКИЕ ЗАПРЕТЫ (для всех агентов, без исключений)

1. НЕ активировать G-1, НЕ перезапускать backend/frontend, НЕ рестартить процессы.
2. НЕ выполнять миграции, НЕ менять схему и бизнес-данные БД.
3. НЕ изменять `/home/sync/repo.tar`, recovery candidate, rollback-наборы.
4. НЕ менять код, конфиги, `.env`, supervisor, cron, ключи.
5. НЕ запускать backup/retention/cleanup.
6. НЕ проводить бизнес-записи в production ради проверки.
7. БД читать ТОЛЬКО ro: `sqlite3 "file:/home/z/my-project/mini-services/modulcontrol-backend/data/modulcontrol.db?mode=ro" "..."`.
8. Разрешено: чтение файлов/кода/БД(ro)/логов, `GET /health` на 127.0.0.1:3010, запись ТОЛЬКО в `docs/audit-work/` (свой файл) и append в `/home/z/my-project/worklog.md` в конце работы.
9. НЕ выводить секреты (значения из .env, ключи) в отчёты — только имена переменных.

## ФАКТИЧЕСКОЕ СОСТОЯНИЕ (проверено 17.10, не перепроверять)

- Backend: FastAPI, uvicorn PID 3445 (старт 08:24:45 UTC), 127.0.0.1:3010, health HEALTHY 7/7.
- Git HEAD ~a979265 (17.10); **G-1 ACTIVE** (реактивация 17.10 08:24, отчёт `docs/MODULCONTROL_G1_REACTIVATION_AND_DURABLE_CHECKPOINT_2026-10-17.md`), checkpoint продвинут в `/home/sync/repo.tar` (SHA 634585cb…, VALID).
- БД: SQLite `mini-services/modulcontrol-backend/data/modulcontrol.db`, ~262 МБ, целостность ok.
- Диск: / = 52–56%, уровень OK.

## КЛЮЧЕВЫЕ ПУТИ

- **ТЗ (первоначальное)**: `/home/z/my-project/upload/TZ_MODULCONTROL.txt` — платформа «VERNO — AI-платформа сквозного контроля коммерческого и проектного цикла технической компании», 29 177 строк, 31 раздел. Структура: §1 философия, §3 границы продукта (9 контуров: коммерческий, договорной, проектный, закупочный, поставок, исполнения, сдачи, финансовый, аналитический), §5 CORE DATA MODEL, §7 трассировка, §8 Document Intelligence, §9 «не доверять AI слепо», §10 Matching Engine, §11 Confidence Model, §12 Rules Engine, §13 Issue Model, §14 Risk Engine, §15 Evidence Engine, §16 Workflow Engine, §17 10 AI-агентов, §18 AI Orchestrator, §19 Human-in-the-loop, §20 Audit Log, §21 права, §22 multi-tenant, §23 API-first, §24 event-driven, §25 проектная карточка, §26 главная панель, §27 AI Assistant, §28 «не генерировать — доказывать», §29 масштабируемость, §31 критерий успешной архитектуры.
- **Исходная поставка кода (03.10)**: `/home/z/my-project/upload/extracted/default/modulcontrol/` (backend/frontend) — исторический референс.
- **Backend (живой)**: `/home/z/my-project/mini-services/modulcontrol-backend/` — `app/` (ai, api/v1, core, domain, events, models, repositories, schemas, services, workers, seed), `migrations/`, `tests/` (~30 regression/e2e/selftest), `scripts/`, `data/` (БД, storage/, backups/).
- **Frontend (живой)**: `/home/z/my-project/src/` (app, components, hooks, lib), Next.js 16.
- **Документация**: `/home/z/my-project/docs/` — 35 документов. Важнейшие: `MODULCONTROL_PRODUCT_CONTRACT.md`, `PILOT_*` (серия), `MASTER_SYSTEM_AUDIT_2026-10-15.md` (полная матрица B.1–B.7, сквозные C, дефекты D.1–D.10, roadmap E, вопросы владельцу F), `ROADMAP_RECONCILIATION.md` (159K, секции 12–19 = реализации 12–14.10: Attention Center, RFQ traceability, Act Lifecycle, Delivery Acceptance, Spec Linking UI, PO Lifecycle UI, Shortage Resolution), `FINANCIAL_CANON_IMPLEMENTATION.md`, `FINANCIAL_TRUTH_AUDIT.md`, `P0_INTEGRITY_HARDENING_2026-10-15.md`, G1-отчёты 16–17.10.
- **История**: `/home/z/my-project/worklog.md` (1.1 МБ, секции Task ID; последние: P0-1, DISK-FREE-ANALYSIS-1, G1-POST-RECREATION-CHECK-1, G1-REACTIVATION-DURABLE-CP-1, D1; ранее AUD-0..AUD-8 — аудит 15.10).
- **Долговечное**: `/home/sync/modulcontrol-master-recovery-20261016/` (reports/, workspace/base/).

## ПРАВИЛА ВЫВОДОВ

1. Наличие файла/класса/эндпоинта/кнопки ≠ реализованная функция. Нужна связка: UI → API → логика → БД → статус/переход.
2. Статусы: `IMPLEMENTED` (есть достаточные доказательства), `PARTIAL`, `MISSING`, `CONFLICT`, `NOT VERIFIED` (доказательств недостаточно).
3. Статусы тестов: `PASS` / `FAIL` / `NOT RUN` / `STALE` (результат относится к другой версии кода) / `NOT VERIFIED`.
4. Различать: наблюдение (факт с путём/строками) vs вывод vs предположение.
5. Не выдумывать требования и критерии приёмки. Реконструкцию помечать отдельно от оригинала.
6. Для каждого существенного утверждения — путь к файлу, класс, функция, API, модель, тест; где известно — диапазон строк.
7. Приоритеты только из источников либо с отдельным обоснованием.

## ВЕДЕНИЕ WORKLOG (обязательно для каждого субагента)

Перед работой: прочитать хвост `/home/z/my-project/worklog.md` (последние ~150 строк).
После работы: APPEND (никогда не перезаписывать) секции строго в формате:

```
---
Task ID: <выданный ID>
Agent: <имя агента>
Task: <задача одной строкой>

Work Log:
- <шаг>
- <шаг>

Stage Summary:
- <ключевые результаты>
```

## ВЫХОДНЫЕ ФАЙЛЫ ЭТОГО АУДИТА (финальные, собираются main-агентом)

- `docs/MODULCONTROL_MASTER_PRODUCT_AUDIT_2026-10-17.md` (сводный)
- `docs/MODULCONTROL_REQUIREMENTS_TRACEABILITY_2026-10-17.md` (матрица REQ → статус)
- `docs/MODULCONTROL_MISSING_FUNCTIONALITY_BACKLOG_2026-10-17.md`
- `docs/MODULCONTROL_IMPLEMENTATION_ROADMAP_2026-10-17.md`
- Долговечные копии: `/home/sync/modulcontrol-master-recovery-20261016/reports/`
