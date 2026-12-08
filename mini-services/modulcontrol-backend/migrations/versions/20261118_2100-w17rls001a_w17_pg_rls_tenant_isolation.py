"""W17 security (R-13-004): DB-level RLS tenant isolation на PostgreSQL.

Генерирует row-level-security политики для ВСЕХ tenant-таблиц (колонка
organization_id): текущая организация берётся из session variable
``app.current_org`` (SET LOCAL при каждом запросе — см. app/core/db.py
PG-диалект). Политики: tenant-isolated SELECT/INSERT/UPDATE/DELETE,
superuser/таблицы без organization_id не затрагиваются.

На SQLite — no-op (изоляция на уровне приложения: app/core/tenant_guard.py,
VERIFIED в W14-G/W16).

Revision ID: w17rls001a
Revises: w5x6y7z8a9b0
"""
from __future__ import annotations

from alembic import op

revision = "w17rls001a"
down_revision = "w5x6y7z8a9b0"
branch_labels = None
depends_on = None


def _is_pg() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_pg():
        return
    bind = op.get_bind()
    tables = [r[0] for r in bind.execute(sa_text(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind = 'r'")).fetchall()]
    tenant_tables = []
    for t in tables:
        cols = bind.execute(sa_text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=:t AND column_name='organization_id'"
        ), {"t": t}).fetchall()
        if cols:
            tenant_tables.append(t)
    for t in tenant_tables:
        bind.execute(sa_text(
            f'ALTER TABLE public."{t}" ENABLE ROW LEVEL SECURITY'))
        bind.execute(sa_text(
            f'ALTER TABLE public."{t}" FORCE ROW LEVEL SECURITY'))
        for action in ("SELECT", "INSERT", "UPDATE", "DELETE"):
            bind.execute(sa_text(f'DROP POLICY IF EXISTS "tenant_isolation_{action.lower()}" '
                                 f'ON public."{t}"'))
            using = (f"USING (organization_id = current_setting('app.current_org', true))"
                     if action in ("SELECT", "UPDATE", "DELETE") else "")
            check = ("WITH CHECK (organization_id = current_setting('app.current_org', true))"
                     if action in ("INSERT", "UPDATE") else "")
            bind.execute(sa_text(
                f'CREATE POLICY "tenant_isolation_{action.lower()}" ON public."{t}" '
                f'FOR {action} TO public {using} {check}'))


def downgrade() -> None:
    if not _is_pg():
        return
    bind = op.get_bind()
    rows = bind.execute(sa_text(
        "SELECT tablename, policyname FROM pg_policies WHERE schemaname='public' "
        "AND policyname LIKE 'tenant_isolation_%'")).fetchall()
    for tablename, policyname in rows:
        bind.execute(sa_text(f'DROP POLICY IF EXISTS "{policyname}" ON public."{tablename}"'))
        bind.execute(sa_text(f'ALTER TABLE public."{tablename}" NO FORCE ROW LEVEL SECURITY'))
        bind.execute(sa_text(f'ALTER TABLE public."{tablename}" DISABLE ROW LEVEL SECURITY'))


def sa_text(sql: str):
    from sqlalchemy import text

    return text(sql)
