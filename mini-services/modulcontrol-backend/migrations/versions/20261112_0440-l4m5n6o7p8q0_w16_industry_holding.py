"""W16 Module A (R-01-043, R-02-061): отраслевая конфигурация + холдинговая иерархия.

R-01-043 (ТЗ ч.1 §29): industry_profiles — единый механизм
Industry→Rules→Document Types→Equipment Types→Workflows→Validation Rules;
document_types — справочник типов документов (ранее свободная строка).
R-02-061 (ТЗ ч.2 §61): organizations.parent_org_id — холдинг Holding→Company
A/B/C (данные изолированы как прежде, наследуются только настройки).

SQLite: новые таблицы — create_table; новая колонка — batch ADD COLUMN
(render_as_batch). Идемпотентно по inspector (ADR-0001).

Revision ID: l4m5n6o7p8q0
Revises: k4m5n6o7p8q9
Create Date: 2026-11-12 04:40
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "l4m5n6o7p8q0"
down_revision: Union[str, Sequence[str], None] = "k4m5n6o7p8q9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(conn, name: str) -> bool:
    insp = sa.inspect(conn)
    return bool(insp.dialect.has_table(conn, name)) if hasattr(insp.dialect, "has_table") \
        else name in insp.get_table_names()


def _has_column(conn, table: str, column: str) -> bool:
    return column in [c["name"] for c in sa.inspect(conn).get_columns(table)]


def upgrade() -> None:
    conn = op.get_bind()

    if not _has_table(conn, "industry_profiles"):
        op.create_table(
            "industry_profiles",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("organization_id", sa.String(36), nullable=False, index=True),
            sa.Column("code", sa.String(64), nullable=False, index=True),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("description", sa.String(1024), nullable=False, server_default=""),
            sa.Column("status", sa.String(32), nullable=False, server_default="DRAFT",
                      index=True),
            sa.Column("config", sa.JSON(), nullable=False),
            sa.Column("created_by", sa.String(64)),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("organization_id", "code", name="uq_industry_profile_org_code"),
            sa.CheckConstraint("status IN ('DRAFT','ACTIVE','ARCHIVED')",
                               name="industry_status_allowed"),
        )

    if not _has_table(conn, "document_types"):
        op.create_table(
            "document_types",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("organization_id", sa.String(36), nullable=False, index=True),
            sa.Column("code", sa.String(64), nullable=False, index=True),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("status", sa.String(32), nullable=False, server_default="ACTIVE",
                      index=True),
            sa.Column("default_classification", sa.String(64), nullable=False,
                      server_default=""),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("organization_id", "code", name="uq_document_type_org_code"),
            sa.CheckConstraint("status IN ('ACTIVE','ARCHIVED')",
                               name="doc_type_status_allowed"),
        )

    if not _has_column(conn, "organizations", "parent_org_id"):
        with op.batch_alter_table("organizations") as batch:
            batch.add_column(sa.Column("parent_org_id", sa.String(36), nullable=True))
            batch.create_index("ix_organizations_parent_org_id", ["parent_org_id"])


def downgrade() -> None:
    """Downgrade: снять колонку и таблицы (порядок зависимостей)."""
    conn = op.get_bind()
    if _has_table(conn, "organizations") and _has_column(conn, "organizations", "parent_org_id"):
        with op.batch_alter_table("organizations") as batch:
            batch.drop_index("ix_organizations_parent_org_id")
            batch.drop_column("parent_org_id")
    for table in ("document_types", "industry_profiles"):
        if _has_table(conn, table):
            op.drop_table(table)
