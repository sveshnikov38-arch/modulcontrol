"""Tenant Guard: RLS-замена для SQLite — контроль cross-tenant записей на flush (ТЗ Part 13).

SQLAlchemy before_flush listener на уровне sync Session (aiosqlite работает через
sync Session под greenlet'ом, поэтому один listener покрывает все сессии):

- session.new: объект с колонкой organization_id
    * org объекта ≠ контекст организации → IntegrityError "Cross-tenant write blocked";
    * org объекта пустая (None/"") и таблица не глобальная → автозаполнение из контекста.
- session.dirty: только проверка mismatch (без автозаполнения).

Глобальные таблицы определены по app/seed/bootstrap.py и моделям
(organization_id=None в seed либо колонка отсутствует вовсе).
"""
from __future__ import annotations

import logging

from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import db

logger = logging.getLogger("modulcontrol.security")

# Глобальные записи без организации (seed: Role/Manufacturer/AiAgent с organization_id=None).
# Таблицы вовсе без колонки organization_id (permissions, ai_prompts, ai_prompt_versions,
# tariff_plans, users, organizations, role_permissions, workflow_transitions, auth_rate_limits)
# отсекаются проверкой наличия колонки.
GLOBAL_TABLES = frozenset({
    "roles",             # organization_id NULL = системная роль
    "manufacturers",     # NULL = глобальный справочник производителей
    "ai_agents",         # реестр агентов глобальный (seed: organization_id=None)
    "security_logs",     # системные security-события, организация опциональна
    "auth_rate_limits",  # счётчики rate limit без организации
    "idempotency_keys",  # записи middleware, org хэшируется в key_hash
})

_registered = False


def _before_flush(session, flush_context, instances) -> None:
    ctx_org = db.current_organization_id.get()
    if not ctx_org:
        return
    for obj in list(session.new):
        _check(obj, ctx_org, autofill=True)
    for obj in list(session.dirty):
        _check(obj, ctx_org, autofill=False)


def _check(obj, ctx_org: str, *, autofill: bool) -> None:
    table = getattr(obj, "__table__", None)
    if table is None or "organization_id" not in table.columns:
        return
    org = getattr(obj, "organization_id", None)
    if org:
        if str(org) != str(ctx_org):
            logger.error(
                "security_event",
                extra={"props": {
                    "event": "cross_tenant_write_blocked",
                    "table": table.name,
                    "object_organization_id": str(org),
                    "context_organization_id": str(ctx_org),
                }},
            )
            raise IntegrityError(
                f"TENANT_GUARD: cross-tenant write blocked on {table.name}",
                None,
                ValueError("Cross-tenant write blocked"),
            )
    elif autofill and table.name not in GLOBAL_TABLES:
        obj.organization_id = ctx_org


def register_tenant_guard() -> None:
    """Идемпотентная регистрация before_flush listener на все сессии приложения."""
    global _registered
    if _registered:
        return
    event.listen(Session, "before_flush", _before_flush)
    _registered = True
    logger.info("tenant_guard_registered", extra={"props": {"global_tables": sorted(GLOBAL_TABLES)}})
