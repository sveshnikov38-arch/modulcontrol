# ADR-004: Multi-tenant стратегия — org_id сквозной, изоляция на app-слое, RLS = план PG

REQ: R-03-055 (ТЗ §55 «ADR-004 Multi-Tenant Strategy»), R-04-070/R-13-004 (RLS — PG-only).

## Context

Модель SaaS: несколько организаций в одной БД. ТЗ требует RLS (Row-Level
Security PostgreSQL, ч.13 13.x), но в песочнице SQLite (ADR-001) RLS физически
недоступен. Нельзя оставить изоляцию только на добросовестности SQL-запросов:
ошибка одного списка = утечка между организациями.

## Decision

1. Сквозной `organization_id`: каждая бизнес-таблица несёт org-колонку
   (OrgMixin), уникальные ключи — по (organization_id, ...) (uq_suppliers_org_name
   и др., миграция 0046).
2. Изоляция на app-слое (действующее решение):
   - `AuthContext.organization_id` из JWT — единственный источник org-контекста;
     клиентский `org_id` в теле полномочием не является (`app/api/v1/crud.py`);
   - каждый SELECT фильтруется по org; чужой id → `404 NOT_FOUND`, не 403
     (не раскрывать существование, ТЗ 13.50);
   - `app/core/tenant_guard.py` — SQLAlchemy before_flush listener: cross-tenant
     запись → IntegrityError «Cross-tenant write blocked», пустой org
     автозаполняется из контекста; whitelisted глобальные таблицы
     (roles/manufacturers/ai_agents/security_logs/auth_rate_limits/idempotency_keys).
3. RLS — план при live-PG (ADR-001): политики по `current_setting('app.org_id')`
   на транзакционном уровне; tenant_guard остаётся как вторая линия
   (fail-closed предохранитель и защита от забытых политик).
4. Доказательная изоляция в тестах: org-изоляция — обязательная секция
   регрессий (например `tests/regression_gap082_org_fk_isolation.py`,
   `tests/regression_storage_isolation.py`, секции 404-на-чужой-org в w14_*).

## Consequences

- (+) Изоляция верифицируема в тестах уже сейчас; одно правило «org из JWT»
  проще, чем per-запрос SET ROLE.
- (+) Миграция на RLS — additive: запросы не меняются.
- (−) Одна забытая фильтрация = риск утечки; компенсации — tenant_guard,
  404-семантика, security_logs/ABAC_DENIED, контрактные тесты списков.
- (−) API-принципалы (service accounts) не получают обход изоляции — видят
  только ORGANIZATION-visibility (Block G, fail-closed).

## Status

accepted — 2026-11-08 (app-слой действует с GAP-082; RLS — план на live-PG).

## Evidence

- `app/core/tenant_guard.py:1-45` — before_flush, глобальные таблицы.
- `app/core/context.py` / middleware — org-контекст сессии.
- `tests/regression_gap082_org_fk_isolation.py`; `tests/w14_block_g_security.py` G4-G5.
