"""MASTER SPEC W2 (группа H, H-5): журнал доставок уведомлений по внешним
каналам — notification_deliveries.

Таблица создаётся create_all на свежих БД; для существующих — CREATE TABLE
идемпотентно здесь и в alembic-ревизии a8b9c0d1e2f3. Журнал не удаляет и не
изменяет существующие данные (append-only), каноническая БД в lockdown не
мигрируется — ревизия применяется только на изолированных БД и при штатном
контролируемом перезапуске.

Revision ID: a8b9c0d1e2f3
Revises: f7a8b9c0d1e2
Create Date: 2026-10-27
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a8b9c0d1e2f3'
down_revision: Union[str, Sequence[str], None] = 'f7a8b9c0d1e2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = 'notification_deliveries'


def _table_exists(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def upgrade() -> None:
    bind = op.get_bind()
    if _table_exists(bind, TABLE):
        return  # create_all уже создал (или повторный прогон)
    op.create_table(
        TABLE,
        sa.Column('id', sa.String(length=36), primary_key=True),
        sa.Column('organization_id', sa.String(length=36), nullable=False),
        sa.Column('channel_id', sa.String(length=36), nullable=False),
        sa.Column('notification_type', sa.String(length=48), nullable=False),
        sa.Column('severity', sa.String(length=16), nullable=False),
        sa.Column('title', sa.String(length=255), nullable=False),
        sa.Column('entity_type', sa.String(length=32), nullable=True),
        sa.Column('entity_id', sa.String(length=64), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['channel_id'], ['notification_channels.id'],
                                ondelete='CASCADE'),
    )
    op.create_index('ix_notification_deliveries_channel_id', TABLE, ['channel_id'])
    op.create_index('ix_notification_deliveries_notification_type', TABLE,
                    ['notification_type'])
    op.create_index('ix_notification_deliveries_entity_type', TABLE, ['entity_type'])
    op.create_index('ix_notification_deliveries_entity_id', TABLE, ['entity_id'])
    op.create_index('ix_notification_deliveries_status', TABLE, ['status'])
    op.create_index('ix_notification_deliveries_organization_id', TABLE,
                    ['organization_id'])


def downgrade() -> None:
    bind = op.get_bind()
    if not _table_exists(bind, TABLE):
        return
    op.drop_table(TABLE)
