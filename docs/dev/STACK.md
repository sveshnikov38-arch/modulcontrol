# STACK — технический стек: ТЗ §82 ↔ фактическое состояние (R-03-084/085)

| Слой | ТЗ §82 | Факт | Статус |
|---|---|---|---|
| Frontend | Next.js + React + TypeScript | Next.js 15/React/TS, `src/`, прокси `/api/mc` | VERIFIED |
| Backend | Python + FastAPI | FastAPI монолит `mini-services/modulcontrol-backend` | VERIFIED |
| Database | PostgreSQL | SQLite (aiosqlite) через адаптер; live-PG — план (ADR-001) | PARTIAL |
| Vector | pgvector | эмбеддинги в JSON-колонках document_chunks; pgvector недоступен | PARTIAL |
| Cache/Queue | Redis | нет: очередь = таблицы jobs/outbox_events в БД | PARTIAL (внешний блокер R-09-002) |
| Background Jobs | Celery/Arq/RQ | собственный runner+scheduler на БД-очереди (flock single-instance, heartbeat) — сознательно без внешнего брокера | VERIFIED (deviation) |
| Storage | S3-compatible | local-адаптер + StorageAdapter с S3-интерфейсом, подписанные URL (ADR-005) | PARTIAL |
| OCR | абстрагированный provider | document_extractor + worker DOCUMENT_PROCESSING (tesseract в контуре) | VERIFIED |
| AI | Model Gateway + несколько LLM | gateway (mock/OpenAI-compatible/Gemini), fallback-каскад; живые ключи — внешний блокер | PARTIAL |
| API | REST + WebSocket/SSE | REST `/api/v1` + SSE realtime (ticket-авторизация) | VERIFIED |
| Auth | JWT/session + RBAC | JWT access/refresh + ротация/отзыв, RBAC 165 прав, MFA, API-ключи, ABAC | VERIFIED |
| Containers | Docker | compose production-like топология создана (W14 Block H): `scripts/deploy/docker-compose.yml` (api+worker+healthchecks; PG — profile postgres с statement_timeout) — АРТЕФАКТ, в песочнице Docker-демона нет, прогон не выполнялся; Dockerfile отсутствует (образы — python:3.12-slim + pip install); runtime-деплой — скрипты+Caddy | PARTIAL (артефакт есть) |
| CI/CD | Git-based pipeline | CI-runner внешний (в песочнице нет); ЛОКАЛЬНЫЙ гейт реализован (W14 Block H): `scripts/checks.sh` — compileall → изолированные наборы w14_block_a/b/d/e/f/g/h + w13_7 → migrations from zero; стадии выполняются по чеклисту docs/dev/RELEASE_GATE.md + docs/dev/DEPLOYMENT.md (run_isolated протоколы) | PARTIAL (локальный гейт есть) |
| Search | PostgreSQL FTS → OpenSearch | SQL LIKE + FTS SQLite (`app/services/search_service.py`); OpenSearch — рост | PARTIAL |
| Monitoring | logs + metrics + tracing | logs: структурные JSON + request_id (middleware); metrics: in-memory gauges + `GET /metrics` (Prometheus-текст, вне prod — P1-7) + таксономия SYSTEM/APPLICATION/BUSINESS/AI/INTEGRATION/SECURITY + p50/p95/p99 — `/admin/observability/metrics` (W14 Block H, ring in-memory — честно); tracing: корреляция X-Request-ID + trace стадий пайплайнов (RFQ→OCR→AI→Quote) — `/admin/observability/trace/{correlation_id}` (in-memory, explicit instrumentation; OpenTelemetry-экспортёра нет — честно) | PARTIAL (существенно расширен Block H) |

## Наблюдаемость — детали (R-03-085)

- логи: `app/core/middleware.py` — access-лог JSON (метод/путь/статус/latency/
  request_id), сквозной request_id в конверте ошибок; log-archive — внешняя ротация;
- метрики: `app/core/metrics.py` (in-memory gauges, render_prometheus);
  `/metrics` вне production без auth, в production — auth (P1-7);
  health: `/live /ready /health` (реальные компоненты: БД/очереди/worker/storage);
- AI-observability дашборды, SLA-метрики, очередь-перцентили — **созданы (W14 Block H)**:
  `/admin/observability/{metrics,trace,sla,slo,regression,capacity,dashboard,
  consistency-check,analysis,ai/observability,ai/cost,circuit-breakers,incidents,
  synthetic-probe,self-heal}` + `/admin/maintenance` (права: admin.monitoring /
  admin.infrastructure / admin.ai — ТЗ 14.89);
- tracing: OpenTelemetry/экспортёров нет — ЧЕСТНО; есть in-memory trace стадий
  (observability.trace_stage: jobs/documents пайплайны + reconstruct_trace из
  audit/ai_runs) — R-03-085 честно PARTIAL (формат отдаётся, экспортёр не подключён);

## Окружения (ТЗ §56)

- development (локальный контур, живой :3010), тестовый изолированный контур
  (run_isolated: случайный порт, временная БД/storage), production-сборка
  (validate_production_security fail-fast на дефолтных секретах);
  staging как отдельный контур не выделен.

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-03-084 (Docker, CI/CD Git-based) | PARTIAL | compose создан (scripts/deploy/docker-compose.yml — артефакт, без прогона в песочнице); локальный CI-гейт scripts/checks.sh есть; внешний CI-runner — внешний блокер; release-процедура (RELEASE_GATE.md + DEPLOYMENT.md) |
| R-03-085 (logs+metrics+tracing) | PARTIAL | JSON-логи+request_id VERIFIED; /metrics VERIFIED; p50/p95/p99+таксономия+trace стадий — /admin/observability/* (Block H, in-memory честно); OpenTelemetry-экспортёр не подключён (нет бэкенда в песочнице) |
| R-03-075/076 (env/deploy) | PARTIAL | см. W14 реестр: development/prod есть, staging не выделен |
