"""W13-3 финансовый результат закрытия: append-only фиксация среза канона.

ТЗ 9.71/44-45 ч.2: при закрытии проекта (PROJECT → COMPLETED, включая
закрытие с override) финансовый результат фиксируется отдельным артефактом —
срез единого канона на момент закрытия. История не переписывается.

Revision ID: g9b0c1d2e3f4
Revises: f8a9b0c1d2e3
Create Date: 2026-11-07 22:30
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "g9b0c1d2e3f4"
down_revision = "f8a9b0c1d2e3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_closure_results",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("organization_id", sa.String(length=36), nullable=False, index=True),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("effective_state", sa.String(length=48), nullable=False),
        sa.Column("gate_status", sa.String(length=32), nullable=False),
        sa.Column("override_used", sa.Boolean(), nullable=False),
        sa.Column("revenue_recognized", sa.Numeric(18, 2), nullable=False),
        sa.Column("revenue_prepayments", sa.Numeric(18, 2), nullable=False),
        sa.Column("cost_actual", sa.Numeric(18, 2), nullable=False),
        sa.Column("cost_committed_open", sa.Numeric(18, 2), nullable=False),
        sa.Column("cost_current", sa.Numeric(18, 2), nullable=False),
        sa.Column("margin_current", sa.Numeric(18, 2), nullable=False),
        sa.Column("margin_percent", sa.Numeric(9, 4), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_by", sa.String(length=36), nullable=True),
        # W14-E сверка с моделями (Timestamps: NOT NULL; индекса created_at в
        # модели нет — remove из from-zero диффа tests/migrations_apply_from_zero)
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_closure_results_project_id", "project_closure_results", ["project_id"])


def downgrade() -> None:
    op.drop_table("project_closure_results")
