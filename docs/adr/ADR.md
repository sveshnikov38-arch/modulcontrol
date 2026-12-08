# Architecture Decision Records — индекс (ТЗ ч.3 §55, R-03-055)

Формат: каждый ADR — отдельный файл `ADR-00N-*.md` с секциями
**Context / Decision / Consequences / Status / Evidence**. Статус `accepted`
означает «решение реализовано в коде и зафиксировано здесь»; отклонения от
буквального ТЗ помечены явно (честно, без переписывания истории).

| ADR | Тема | Файл | Статус |
|---|---|---|---|
| ADR-001 | Почему PostgreSQL и почему сейчас SQLite-адаптер | ADR-001-postgresql-sqlite-adapter.md | accepted (с планом live-PG) |
| ADR-002 | Почему модульный монолит (FastAPI + Next.js) | ADR-002-modular-monolith.md | accepted |
| ADR-003 | AI Provider Abstraction (gateway, mock, fallback) | ADR-003-ai-provider-abstraction.md | accepted |
| ADR-004 | Multi-tenant стратегия (org_id + app-слой, RLS = план) | ADR-004-multi-tenant.md | accepted (RLS — план) |
| ADR-005 | Document Storage (local-адаптер + S3-интерфейс) | ADR-005-document-storage.md | accepted (S3 — интерфейс) |
| ADR-006 | Event Architecture (events + outbox, P1-1) | ADR-006-event-architecture.md | accepted |

Предшественники (до появления формата ADR): `docs/decisions/W5_OWNER_DECISIONS_2026-10-25.md`
(D-1 закрывающий акт, D-6 права переходов, D-9), решения P0-x/P1-x/D-x в worklog.
Эти решения не переписываются; новые архитектурные решения — только через ADR.

## Требование → Статус → Evidence

| Требование | Статус | Evidence |
|---|---|---|
| R-03-055 (ТЗ §55: ADR-001…006) | DONE | этот каталог: 6 ADR с Context/Decision/Consequences/Status + факты кода |
