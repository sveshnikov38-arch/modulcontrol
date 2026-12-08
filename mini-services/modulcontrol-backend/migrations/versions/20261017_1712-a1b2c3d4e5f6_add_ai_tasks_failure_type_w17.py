"""add ai_tasks.failure_type (W1-7/GAP-057: структурный класс отказа)

Revision ID: a1b2c3d4e5f6
Revises: 5ee41f8ac436
Create Date: 2026-10-17 17:12:00.000000

WAVE-1: первая расширяющая ревизия по конвенции ADR-0001 (add column nullable,
down-скрипт обязателен). Живая БД: apply — только в окне владельца при релизе
Wave 1 (живая БД сейчас штампуется head при подготовке; колонка без DEFAULT
безопасна для SQLite-приложения, пишущего NULL по умолчанию).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, Sequence[str], None] = '5ee41f8ac436'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('ai_tasks', schema=None) as batch_op:
        batch_op.add_column(sa.Column('failure_type', sa.String(length=32), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('ai_tasks', schema=None) as batch_op:
        batch_op.drop_column('failure_type')
