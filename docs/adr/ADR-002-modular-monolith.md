# ADR-002: Модульный монолит FastAPI + Next.js (не микросервисы)

REQ: R-03-055 (ТЗ §55 «ADR-002 Why Modular Monolith»), ТЗ §83 «что мы не делаем».

## Context

ТЗ явно запрещает «десятки микросервисов» на старте (ч.3 §83) и требует
монолитной структуры с модульными границами (ч.3 §7-8: api/services/domain/
workers/repositories/models/schemas + migrations). Одновременно продукт —
Next.js SPA с серверным прокси, а деплой — один контур (пилот).

## Decision

1. Backend — один FastAPI-монолит (`mini-services/modulcontrol-backend/app`):
   - `api/v1/*` — 34 модуля-роутера по бизнес-областям (см. `docs/modules.md`);
   - `services/*` — бизнес-сервисы (truth, finance, closure, rule_engine, …);
   - `domain/*` — чистые правила: `workflows.py` (17 статус-машин), `rules.py`,
     `finance.py`, `matching.py`, `source_priority.py`;
   - `workers/*` — фоновой runner + scheduler (отдельный процесс возможен);
   - `repositories` — не выделены формально (решение зафиксировано в
     `docs/dev/REPOSITORY_LAYER.md`).
2. Frontend — Next.js/React/TS (`src/`), доступ к API только через серверный
   прокси `/api/mc/** → 127.0.0.1:3010` (`src/app/api/mc/[...path]/route.ts`),
   формат ответов backend сохраняется как есть.
3. Модульные границы держатся конвенциями, не процессами: API-слой не ходит в
   модели мимо сервисов/workflow; события — через `app/core/events.py`
   (ADR-006), а не прямые вызовы между областями.
4. Выделение мини-сервисов — не сейчас. Путь роста: вынос worker-процесса уже
   поддержан (`python -m app.workers.runner`, flock single-instance guard,
   `app/workers/runner.py:56-90, 245-264`); очередь — таблица jobs (ADR-006).

## Consequences

- (+) Одна транзакция/одна БД — целостность цепочки «контракт→спецификация→
  закупка→поставка→акт» без саг; быстрая разработка; один деплой.
- (+) Пакет `mini-services/` — готовая точка дробления, но без преждевременных
  сетевых границ.
- (−) Регрессия любого модуля влияет на весь деплой — компенсируется release
  gate (docs/dev/RELEASE_GATE.md) и изолированными прогонами.
- (−) Горизонтальное масштабирование API ограничено SQLite-писателем (ADR-001);
  полный путь роста — docs/dev/SCALABILITY.md.

## Status

accepted — 2026-11-08.

## Evidence

- `app/main.py` — одно приложение, подключение роутеров v1.
- `app/workers/runner.py` — отдельный воркер-процесс, flock-гард, heartbeat.
- `src/app/api/mc/[...path]/route.ts` — серверный прокси к :3010.
