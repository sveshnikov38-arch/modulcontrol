"""MASTER SPEC W6: история прогонов golden dataset — ai_evaluation_runs.

Таблица создаётся create_all на свежих БД; для существующих — CREATE TABLE
идемпотентно здесь и в alembic-ревизии b9c0d1e2f3a4. Регрессионная защита
(ТЗ 50 ч.2) получает персистентную историю прогонов для сравнения.

Revision ID: b9c0d1e2f3a4
Revises: a8b9c0d1e2f3
Create Date: 2026-10-27
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'b9c0d1e2f3a4'
down_revision: Union[str, Sequence[str], None] = 'a8b9c0d1e2f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = 'ai_evaluation_runs'


def _table_exists(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def upgrade() -> None:
    bind = op.get_bind()
    if _table_exists(bind, TABLE):
        return
    op.create_table(
        TABLE,
        sa.Column('id', sa.String(length=36), primary_key=True),
        sa.Column('organization_id', sa.String(length=36), nullable=False),
        sa.Column('agent_code', sa.String(length=64), nullable=False),
        sa.Column('cases_total', sa.Integer(), nullable=False),
        sa.Column('cases_passed', sa.Integer(), nullable=False),
        sa.Column('score_percent', sa.Float(), nullable=False),
        sa.Column('details', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.String(length=64), nullable=True),
        sa.Column('trigger', sa.String(length=32), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_ai_evaluation_runs_agent_code', TABLE, ['agent_code'])
    op.create_index('ix_ai_evaluation_runs_organization_id', TABLE, ['organization_id'])


def downgrade() -> None:
    bind = op.get_bind()
    if not _table_exists(bind, TABLE):
        return
    op.drop_table(TABLE)
