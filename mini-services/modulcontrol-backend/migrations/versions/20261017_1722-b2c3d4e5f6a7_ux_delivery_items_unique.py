"""ux_delivery_items: UNIQUE(delivery_id, purchase_order_item_id) — W1-5/GAP-049

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-10-17 17:22:00.000000

GAP-049 (DEF-027): гонка двойного DeliveryItem при параллельном receive.
Уникальность обеспечивается на уровне БД (частичная приёмка не страдает:
повторный receive блокирован статус-машиной; NULL purchase_order_item_id —
поставки без заказа — не ограничиваются, SQLite считает NULLы различными).

Дедуп-проверка на живых данных (ro, 17.10): 0 дублей среди 1019 позиций —
создание индекса на существующих данных безопасно. Живая БД: apply в окне
владельца при релизе Wave 1 (сейчас — только ревизия в следе).
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'b2c3d4e5f6a7'
down_revision: Union[str, Sequence[str], None] = 'a1b2c3d4e5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index('ux_delivery_items_delivery_po_item', 'delivery_items',
                    ['delivery_id', 'purchase_order_item_id'], unique=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ux_delivery_items_delivery_po_item', table_name='delivery_items')
