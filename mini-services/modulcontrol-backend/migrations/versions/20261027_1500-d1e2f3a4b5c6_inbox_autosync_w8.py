"""MASTER SPEC W8: инбокс-обработчик + авто-синхронизация интеграций.

Колонки: inbox_events.error (причина FAILED), integrations.auto_sync_minutes
(расписание авто-синхронизации; NULL = выкл). create_all на свежих БД;
для существующих — идемпотентно здесь и в alembic-ревизии d1e2f3a4b5c6.

Revision ID: d1e2f3a4b5c6
Revises: c0d1e2f3a4b5
Create Date: 2026-10-27
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'd1e2f3a4b5c6'
down_revision: Union[str, Sequence[str], None] = 'c0d1e2f3a4b5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(bind, name: str) -> set[str]:
    return {c['name'] for c in sa.inspect(bind).get_columns(name)}


def _table_exists(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def upgrade() -> None:
    bind = op.get_bind()
    if _table_exists(bind, "inbox_events") and "error" not in _columns(bind, "inbox_events"):
        with op.batch_alter_table("inbox_events") as batch_op:
            batch_op.add_column(sa.Column('error', sa.Text(), nullable=True))
    if _table_exists(bind, "integrations") and "auto_sync_minutes" not in _columns(bind, "integrations"):
        with op.batch_alter_table("integrations") as batch_op:
            batch_op.add_column(sa.Column('auto_sync_minutes', sa.Integer(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if _table_exists(bind, "integrations") and "auto_sync_minutes" in _columns(bind, "integrations"):
        with op.batch_alter_table("integrations") as batch_op:
            batch_op.drop_column('auto_sync_minutes')
    if _table_exists(bind, "inbox_events") and "error" in _columns(bind, "inbox_events"):
        with op.batch_alter_table("inbox_events") as batch_op:
            batch_op.drop_column('error')
