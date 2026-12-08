"""as_built_documents.approved_by/approved_at — W1-6/GAP-047 (DEF-025)

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-10-17 17:26:00.000000

Расширяющая ревизия (конвенция ADR-0001): 2 nullable-колонки, backfill не
требуется (существующие APPROVED-записи в живой БД отсутствуют — as_built
APPROVED = 0 по аудиту 17.10; новые APPROVED получают атрибуцию серверно).
Живая БД: apply в окне владельца при релизе Wave 1.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c3d4e5f6a7b8'
down_revision: Union[str, Sequence[str], None] = 'b2c3d4e5f6a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('as_built_documents', schema=None) as batch_op:
        batch_op.add_column(sa.Column(
            'approved_by', sa.String(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True))
        batch_op.add_column(sa.Column('approved_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('as_built_documents', schema=None) as batch_op:
        batch_op.drop_column('approved_at')
        batch_op.drop_column('approved_by')
