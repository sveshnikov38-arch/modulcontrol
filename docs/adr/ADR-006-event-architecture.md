# ADR-006: Event Architecture — events + outbox атомарно с транзакцией, worker-доставка

REQ: R-03-055 (ТЗ §55 «ADR-006 Event Architecture»), R-04-057, ТЗ Part 8/14; P1-1 конвейер.

## Context

Доменные события (RFQ_ANALYZED, SPECIFICATION_CHANGED, DELIVERY_ACCEPTED, …)
нужны трем потребителям: подписчики-правила (rule_runner), метрики/аудит,
UI-realtime (SSE). Внешняя шина (Redis/Kafka) — внешний блокер (R-09-002),
а потеря события недопустима (правила/уведомления строятся на них).

## Decision

1. Запись события — атомарна с бизнес-транзакцией: `events.emit_event` пишет
   строку в `events` (org-scope, schema_version) + `outbox_events` (P1-1) в той
   же транзакции, что и бизнес-изменение. Откат транзакции → события не существует.
2. Доставка — outbox-паттерн без внешней шины: `process_outbox`
   (`app/core/events.py:124+`) выбирает батч PENDING (batch_size=50) по
   `next_retry_at`, обрабатывает снимками (plain-структуры, Core-UPDATE
   bookkeeping — не зависит от ORM-состояния), статусы PENDING→PROCESSED/FAILED.
3. Retry/backoff/DLQ: экспоненциальный backoff с jitter, отмена и DLQ-ручки
   (Block A, R-14-031/032, R-10-066); FAILED не ретенятся retention-политикой
   (whitelist чистит только PROCESSED — R-09-095).
4. Подписчики — in-process (`app/events/subscribers.py`, `rule_runner.py`,
   `demand_recalc.py`, `rfq_qualification.py`), выполняются воркером; тяжёлые
   операции — через jobs (202-паттерн API).
5. Realtime UI — SSE (`app/api/v1/realtime.py`): одноразовый ticket (TTL 60с)
   против JWT, стрим кадров доменных событий; WebSocket не используется (SSE
   достаточно, ТЗ 8.13 допускает «WebSocket / SSE»).
6. Идемпотентность операций — `idempotency_keys` (TTL 24ч) + `Idempotency-Key`
   middleware (R-05-0xx), чтобы дубликаты событий/запросов не дублировали эффект.

## Consequences

- (+) At-least-once доставка без внешней шины; полная история событий в БД
  (аудит/trace waterfall C8).
- (+) Единый механизм для правил, пересчёта спроса и SSE — меньше движущихся частей.
- (−) Пропускная способность огрена записью в SQLite (ADR-001); при росте —
  вынос шины (Redis Streams/Kafka) за интерфейс emit_event.
- (−) In-process подписчики = та же зона отказа, что и API; выделенные очереди —
  путь роста (docs/dev/SCALABILITY.md).

## Status

accepted — 2026-11-08 (конвейер действует с P1-1; backoff/DLQ — Block A).

## Evidence

- `app/core/events.py:1-30,124-141` — emit_event/process_outbox(batch 50).
- `tests/master_spec_s6_events_outbox.py`; `tests/w14_block_a_rules.py` (backoff/DLQ).
- `app/api/v1/realtime.py:1-64` — SSE ticket + стрим.
