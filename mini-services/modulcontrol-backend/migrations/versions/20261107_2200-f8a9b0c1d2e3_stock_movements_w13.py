"""W13-2 складской контур: append-only журнал складских движений.

ТЗ 4.34/55 ч.2: приход из приёмки поставки (IN), выдача материалов на проект
(OUT, с Cost-проводкой), корректировка ADJUST (инвентаризация/списание).
Движения неизменяемы — доказательная цепочка прихода/расхода.

Revision ID: f8a9b0c1d2e3
Revises: e7f8a9b0c1d2
Create Date: 2026-11-07 22:00
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "f8a9b0c1d2e3"
down_revision = "e7f8a9b0c1d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "stock_movements",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("organization_id", sa.String(length=36), nullable=False, index=True),
        sa.Column("stock_item_id", sa.String(length=36), nullable=False),
        sa.Column("warehouse_id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("balance_after", sa.Numeric(18, 3), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=True),
        sa.Column("delivery_id", sa.String(length=36), nullable=True),
        sa.Column("cost_id", sa.String(length=36), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=36), nullable=True),
        # W14-E сверка с моделями (Timestamps: NOT NULL)
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["stock_item_id"], ["stock_items.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["warehouse_id"], ["warehouses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["delivery_id"], ["deliveries.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["cost_id"], ["costs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_stock_movements_org_created", "stock_movements", ["organization_id", "created_at"])
    op.create_index(
        "ix_stock_movements_stock_item_id", "stock_movements", ["stock_item_id"])
    op.create_index(
        "ix_stock_movements_warehouse_id", "stock_movements", ["warehouse_id"])
    op.create_index(
        "ix_stock_movements_kind", "stock_movements", ["kind"])
    op.create_index(
        "ix_stock_movements_project_id", "stock_movements", ["project_id"])
    op.create_index(
        "ix_stock_movements_delivery_id", "stock_movements", ["delivery_id"])


def downgrade() -> None:
    op.drop_table("stock_movements")
