# PERFORMANCE — фактические механизмы и границы (ТЗ ч.3 §64-65, R-03-064)

## 1. Что реализовано (VERIFIED по коду)

| Принцип ТЗ | Реализация |
|---|---|
| Async API | FastAPI + async SQLAlchemy (aiosqlite), async-эндпоинты повсеместно (`app/core/db.py`) |
| Background processing | jobs-очередь (202-паттерн) + воркер: обработка документов/OCR, экспорт, уведомления, AI-анализ, demand recalc, интеграции (`app/workers/*`); scheduler — daily maintenance |
| Pagination | generic CRUD `page ge=1`, `page_size` 25…100 (`app/api/v1/crud.py:296-319`); UI-таблицы — серверная пагинация |
| Database indexes | систематичные ix по org/FK/status/created_at + составные org+status/org+project (миграция 0044, R-09-092); UNIQUE 0046 |
| Batch processing | outbox batch_size=50 (`app/core/events.py:124`), батчи demand recalc |
| Lazy loading | списки отдают карточные поля; тяжёлые связи — по требованию карточки (контур API) |
| Ограничение тяжёлых запросов | PDF/файлы обрабатываются воркером (ТЗ §65): upload ≤100МБ, OCR/чанки — job DOCUMENT_PROCESSING |
| Concurrency guard | optimistic concurrency expected_updated_at (409 VERSION_CONFLICT), flock single-instance воркера |

## 2. Честные отсутствия

- **Кэш-слой отсутствует** (кроме `lru_cache` конфига/справочников в памяти) —
  Redis как кэш не заведён (внешний блокер R-09-002); дашборды считают по БД;
- **streaming uploads нет**: файл читается целиком в память с лимитом 100 МБ
  (`config.upload_max_bytes`) — компромисс пилота;
- **замеры производительности не проводились**: load-инструмента в контуре нет
  (k6/locust/jmeter отсутствуют); с W14 Block H фактические перцентили латентности
  считаются: in-memory ring buffer (middleware, 6000 сэмплов) → p50/p95/p99 в
  `/admin/observability/metrics` (APPLICATION.http) и окно-к-окну регрессия
  `/admin/observability/regression`; честно: ring сбрасывается при рестарте,
  экспорт в Prometheus-бэкенд не подключён (форматы отдаются);
  единственные косвенные данные — время изолированных прогонов (97+ наборов)
  и health-метрики очередей;
- rate limit только на auth (`app/core/ratelimit.py`), глобального — нет.

## 3. План (порядок работ)

1. ~~Метрики латентности per-route (p50/p95)~~ — ВЫПОЛНЕНО (W14 Block H:
   ring buffer в middleware + `/admin/observability/metrics`, R-14-009/010/014);
   перцентили p99 + регрессия — тоже; остаётся подключение внешнего экспортёра
   (Prometheus/Grafana в песочнице нет — честно);
2. load-профиль «10 одновременных пользователей пилота» на изолированном контуре
   (инструмент — k6; скрипт в `tests/perf/`) + фиксация базлайна;
3. индексы по фактическим slow-запросам (EXPLAIN QUERY PLAN SQLite → PG EXPLAIN
   после live-PG);
4. кэш: сначала in-process TTL-кэш дашборда, затем Redis (при появлении стека);
5. streaming uploads (multipart → диск) — вместе с S3-адаптером (ADR-005).

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-03-064 (async/background/caching/pagination/indexes/lazy/streaming/batch) | PARTIAL | 6/8 принципов VERIFIED; кэш и streaming uploads отсутствуют |
| R-03-065 (тяжёлый PDF не в request) | VERIFIED | воркер DOCUMENT_PROCESSING, upload ≤100МБ |
| замеры/SLO | PARTIAL | p50/p95/p99 (ring, in-memory) + SLO-цели config/slo.json + `/admin/observability/slo` — Block H; load-инструмента нет (честно) |
