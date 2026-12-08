"""W15 Block D (R-09-033 + R-03-072): новые таблицы project_health_findings и invoices.

R-09-033 (ТЗ 9.35): персистентные находки health проекта — каждая причина
(reason) компонента ProjectHealthComponent дублируется в отдельную строку
при пересчёте health; актуальность через resolved_at (NULL = активна).
API: GET /projects/{id}/health-findings (+lazy-бэкфилл исторических компонентов).

R-03-072 (ТЗ 3.72-3.76 контур счетов): invoices — счёт организации за
подписку/услуги: number уникален в организации, машина статусов
DRAFT → ISSUED → PAID/VOID, план — снимок тарифа, период, сумма/валюта,
срок оплаты. Биллинг-контур: финансовый канон проекта (costs/revenues/acts)
НЕ затрагивается.

SQLite: create_table guarded по inspector (идемпотентно для существующих БД,
где таблицы уже созданы create_all boot-пути).

Revision ID: k4m5n6o7p8q9
Revises: k3l4m5n6o7p8
Create Date: 2026-11-09 10:10
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "k4m5n6o7p8q9"
down_revision: Union[str, Sequence[str], None] = "k3l4m5n6o7p8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(conn, name: str) -> bool:
    insp = sa.inspect(conn)
    return name in insp.get_table_names()


def _has_index(conn, table: str, name: str) -> bool:
    return any(ix["name"] == name for ix in sa.inspect(conn).get_indexes(table))


def upgrade() -> None:
    conn = op.get_bind()

    # --- R-09-033: персистентные находки health ---
    if not _has_table(conn, "project_health_findings"):
        op.create_table(
            "project_health_findings",
            sa.Column("project_id", sa.String(36),
                      sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("category", sa.String(32), nullable=False),
            sa.Column("severity", sa.String(16), nullable=False),
            sa.Column("reason", sa.Text(), nullable=False),
            sa.Column("evidence", sa.JSON(), nullable=False),
            sa.Column("source_type", sa.String(32), nullable=True),
            sa.Column("source_id", sa.String(64), nullable=True),
            sa.Column("detected_at", sa.DateTime(), nullable=False),
            sa.Column("resolved_at", sa.DateTime(), nullable=True),
            sa.Column("id", sa.String(36), nullable=False),
            sa.Column("organization_id", sa.String(36), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Column("created_by", sa.String(64), nullable=True),
            sa.Column("updated_by", sa.String(64), nullable=True),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_project_health_findings")),
        )
        for index_name, columns in (
            ("ix_project_health_findings_project_id", ["project_id"]),
            ("ix_project_health_findings_category", ["category"]),
            ("ix_project_health_findings_severity", ["severity"]),
            ("ix_project_health_findings_resolved_at", ["resolved_at"]),
            ("ix_project_health_findings_organization_id", ["organization_id"]),
            ("ix_health_findings_org_project_active",
             ["organization_id", "project_id", "resolved_at"]),
        ):
            if not _has_index(conn, "project_health_findings", index_name):
                op.create_index(index_name, "project_health_findings", columns)

    # --- R-03-072: счета организации ---
    if not _has_table(conn, "invoices"):
        op.create_table(
            "invoices",
            sa.Column("client_id", sa.String(36),
                      sa.ForeignKey("clients.id", ondelete="SET NULL"), nullable=True),
            sa.Column("number", sa.String(64), nullable=False),
            sa.Column("plan", sa.String(32), nullable=True),
            sa.Column("subscription_id", sa.String(64), nullable=True),
            sa.Column("period_start", sa.DateTime(), nullable=True),
            sa.Column("period_end", sa.DateTime(), nullable=True),
            sa.Column("amount", sa.Numeric(18, 2), nullable=True),
            sa.Column("currency", sa.String(8), nullable=False),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("issued_at", sa.DateTime(), nullable=True),
            sa.Column("paid_at", sa.DateTime(), nullable=True),
            sa.Column("due_date", sa.DateTime(), nullable=True),
            sa.Column("void_reason", sa.Text(), nullable=True),
            sa.Column("meta", sa.JSON(), nullable=False),
            sa.Column("id", sa.String(36), nullable=False),
            sa.Column("organization_id", sa.String(36), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Column("created_by", sa.String(64), nullable=True),
            sa.Column("updated_by", sa.String(64), nullable=True),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_invoices")),
            sa.UniqueConstraint("organization_id", "number", name="uq_invoice_org_number"),
        )
        for index_name, columns in (
            ("ix_invoices_client_id", ["client_id"]),
            ("ix_invoices_status", ["status"]),
            ("ix_invoices_organization_id", ["organization_id"]),
            ("ix_invoices_org_status", ["organization_id", "status"]),
        ):
            if not _has_index(conn, "invoices", index_name):
                op.create_index(index_name, "invoices", columns)


def downgrade() -> None:
    conn = op.get_bind()
    if _has_table(conn, "invoices"):
        op.drop_table("invoices")
    if _has_table(conn, "project_health_findings"):
        op.drop_table("project_health_findings")
