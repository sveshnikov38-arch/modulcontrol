# architecture.md — структура системы (ТЗ ч.3 §54/§7-8, R-03-054)

## 1. Состав системы

| Компонент | Технология | Где | Примечание |
|---|---|---|---|
| Frontend | Next.js + React + TypeScript | `src/` | SPA + серверный прокси; порт :3000 |
| Backend | Python + FastAPI (модульный монолит) | `mini-services/modulcontrol-backend/app/` | порт :3010 |
| БД | SQLite (aiosqlite) → целевая PostgreSQL | `data/modulcontrol.db` | ADR-001 |
| Worker | тот же процесс или `python -m app.workers.runner` | `app/workers/` | flock single-instance, heartbeat |
| Storage | локальный каталог + S3-интерфейс | `app/services/storage.py` | ADR-005 |
| Очереди/события | таблицы `jobs`/`outbox_events` в БД | `app/core/events.py`, `app/core/jobs.py` | ADR-006 (без Redis — честно) |
| Обратный прокси | Caddy | `Caddyfile` | TLS на границе |

Связка: браузер → Next.js `/api/mc/**` (серверный прокси, `src/app/api/mc/[...path]/route.ts`)
→ FastAPI `/api/v1/**`. Формат ответов backend сохраняется как есть.

## 2. Слои backend (модульный монолит, ADR-002)

- `api/v1/*` — 34 роутера по бизнес-областям → `docs/modules.md`;
- `services/*` — бизнес-сервисы (truth_service, finance_canon, closure_service, rule_engine, …);
- `domain/*` — чистые правила: `workflows.py` (17 статус-машин), `rules.py`, `finance.py`, `matching.py`;
- `ai/*` — gateway/agents/tools/graph/analysts → `docs/ai.md`;
- `workers/*` — runner + scheduler + handlers (documents/exports/notifications/integrations/ai_analysis/demand);
- `models/*` — SQLAlchemy-модели, 13+1 групп таблиц → `docs/database.md`;
- `core/*` — инфраструктура: db, config, security, errors, envelope, middleware, events, jobs,
  billing, permissions, tenant_guard, metrics, ratelimit, idempotency, audit, offsite, migrations.

## 3. Ключевые архитектурные решения

- ADR-001 PostgreSQL-цель / SQLite-адаптер песочницы (live-PG — план).
- ADR-002 модульный монолит; вынос worker-процесса уже поддержан.
- ADR-003 AI provider gateway: mock-детерминированный контур, fallback, бюджет.
- ADR-004 multi-tenant: org_id сквозной, tenant_guard на app-слое, RLS = план PG.
- ADR-005 storage: приватный каталог + подписанные URL, S3-интерфейс.
- ADR-006 события: events+outbox атомарно с транзакцией, батч 50, backoff/DLQ.

## 4. Сквозные контуры

- **Truth / evidence-first**: Project Truth — канон фактов проекта
  (`services/truth_service.py`, `truth_snapshot_service.py`), source_priority
  разрешение конфликтов источников, provenance-маркеры W9; AI и UI обязаны
  показывать происхождение (`src/components/mc/provenance-badge.tsx`).
- **Финансовый канон**: Revenue/Cost/_margin — только из контролируемых
  операций (ACT APPROVED → Revenue ACTUAL; PO → COMMITTED);
  `services/finance_canon.py`, `docs/FINANCIAL_CANON_IMPLEMENTATION.md`.
- **Workflow**: все переходы статусов — через статус-машины
  `app/domain/workflows.py` (edge-permissions, endpoint-only ограничения) →
  `docs/workflows.md`.
- **Правила**: BusinessRule (org-level, condition/action, versioning, DRY_RUN) →
  `docs/dev/WORKFLOW_CUSTOMIZATION.md`.

## 5. Наблюдаемость и эксплуатация

- Логи — структурные JSON (`app/core/middleware.py`), request_id (X-Request-ID)
  сквозной; метрики — in-memory gauges + `GET /metrics` (Prometheus-текст,
  вне production — P1-7); health — `/live /ready /health` (реальные компоненты).
- Дашборды/AI-observability — Block H (в плане, эндпоинтов ещё нет — честно).
- Backup/DR — `docs/dev/DISASTER_RECOVERY.md`; инциденты —
  `docs/dev/INCIDENT_RESPONSE.md`; релиз — `docs/dev/RELEASE_GATE.md`.

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-03-054 (ТЗ §54: architecture.md) | DONE | этот файл |
| R-03-008 (PostgreSQL) | PARTIAL | ADR-001: SQLite-адаптер, live-PG EXTERNAL_BLOCKED |
| R-03-068 (топология) | PARTIAL | docs/dev/SCALABILITY.md: 1×всё VERIFIED, путь роста — план |
