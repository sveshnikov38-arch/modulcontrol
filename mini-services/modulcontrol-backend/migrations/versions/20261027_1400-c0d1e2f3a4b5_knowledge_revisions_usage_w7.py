"""MASTER SPEC W7: версии знаний + аудит использования.

Таблицы создаются create_all на свежих БД; для существующих — CREATE TABLE
идемпотентно здесь и в alembic-ревизии c0d1e2f3a4b5. Append-only, каноническая
БД в lockdown не мигрируется.

Revision ID: c0d1e2f3a4b5
Revises: b9c0d1e2f3a4
Create Date: 2026-10-27
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'c0d1e2f3a4b5'
down_revision: Union[str, Sequence[str], None] = 'b9c0d1e2f3a4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("knowledge_revisions", "knowledge_usage_log")


def _table_exists(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def upgrade() -> None:
    bind = op.get_bind()
    if not _table_exists(bind, "knowledge_revisions"):
        op.create_table(
            "knowledge_revisions",
            sa.Column('id', sa.String(length=36), primary_key=True),
            sa.Column('organization_id', sa.String(length=36), nullable=False),
            sa.Column('entry_id', sa.String(length=36), nullable=False),
            sa.Column('version_number', sa.Integer(), nullable=False),
            sa.Column('action', sa.String(length=24), nullable=False),
            sa.Column('title', sa.String(length=255), nullable=False),
            sa.Column('content', sa.Text(), nullable=False),
            sa.Column('status', sa.String(length=16), nullable=False),
            sa.Column('reason', sa.Text(), nullable=True),
            sa.Column('changed_by', sa.String(length=64), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(['entry_id'], ['knowledge_entries.id'],
                                    ondelete='CASCADE'),
        )
        op.create_index('ix_knowledge_revisions_entry_id', 'knowledge_revisions',
                        ['entry_id'])
        op.create_index('ix_knowledge_revisions_organization_id', 'knowledge_revisions',
                        ['organization_id'])
    if not _table_exists(bind, "knowledge_usage_log"):
        op.create_table(
            "knowledge_usage_log",
            sa.Column('id', sa.String(length=36), primary_key=True),
            sa.Column('organization_id', sa.String(length=36), nullable=False),
            sa.Column('entry_id', sa.String(length=36), nullable=False),
            sa.Column('used_by_type', sa.String(length=16), nullable=False),
            sa.Column('user_id', sa.String(length=64), nullable=True),
            sa.Column('agent_code', sa.String(length=64), nullable=True),
            sa.Column('context_entity_type', sa.String(length=32), nullable=True),
            sa.Column('context_entity_id', sa.String(length=64), nullable=True),
            sa.Column('query', sa.String(length=512), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(['entry_id'], ['knowledge_entries.id'],
                                    ondelete='CASCADE'),
        )
        op.create_index('ix_knowledge_usage_log_entry_id', 'knowledge_usage_log',
                        ['entry_id'])
        op.create_index('ix_knowledge_usage_log_organization_id', 'knowledge_usage_log',
                        ['organization_id'])


def downgrade() -> None:
    bind = op.get_bind()
    for table in TABLES:
        if _table_exists(bind, table):
            op.drop_table(table)
