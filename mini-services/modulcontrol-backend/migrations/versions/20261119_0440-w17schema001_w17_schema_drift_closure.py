"""W17-FINAL S5 (§9-1): закрытие schema-drift моделей ↔ миграции.

Автогенерируемый diff после `upgrade head` на from-zero-БД был НЕ пуст:
  1. document_types.created_by / document_types.updated_by — таблица создана
     ревизией l4m5n6o7p8q0 (W16 industry holding) ПОСЛЕ metadata-driven
     ревизии k3l4m5n6o7p8 (W15 Block D R-09-006), поэтому общий миксин
     Timestamps (app/core/db.py) не догнал новую таблицу. Модель колонки
     объявляет (центральный стамповщик _stamp_audit_by заполняет их), БД —
     нет. На SQLite дрейф маскировался boot-path PRAGMA (app/core/migrations.py),
     на PostgreSQL колонок не было вообще (см. W17-FINAL §9-1).
  2. industry_profiles.updated_by — та же причина (created_by добавлен
     явно в l4m5n6o7p8q0, updated_by пропущен).
  3. fk_organizations_parent_org_id_organizations — l4m5n6o7p8q0 добавил
     КОЛОНКУ organizations.parent_org_id, но не объявил FK CONSTRAINT
     (модель: ForeignKey("organizations.id", ondelete="SET NULL"), R-02-061
     холдинг Holding→Company). На SQLite FK-констрейнт не существовал,
     на PostgreSQL отсутствовал ссылочный констрейнт.

Ревизия идемпотентна (inspector-проверки), dialect-нейтральна:
  - колонки: ADD COLUMN (SQLite дёшево, PG штатно);
  - FK: SQLite — batch_alter_table (recreate organizations, таблица
    справочная и малая), PG — ALTER TABLE ADD CONSTRAINT.

Revision ID: w17schema001
Revises: w17rls001a
Create Date: 2026-11-19 04:40
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "w17schema001"
down_revision: Union[str, Sequence[str], None] = "w17rls001a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_AUDIT_TABLES = ("document_types", "industry_profiles")
_FK_NAME = "fk_organizations_parent_org_id_organizations"


def _existing_columns(conn, table: str) -> set[str]:
    insp = sa.inspect(conn)
    if table not in insp.get_table_names():
        return set()
    return {col["name"] for col in insp.get_columns(table)}


def _fk_exists(conn, table: str, fk_name: str) -> bool:
    insp = sa.inspect(conn)
    if table not in insp.get_table_names():
        return False
    return any(fk.get("name") == fk_name for fk in insp.get_foreign_keys(table))


def upgrade() -> None:
    conn = op.get_bind()
    # 1/2: audit-колонки метаданных моделей (только фактически отсутствующие)
    for table in _AUDIT_TABLES:
        cols = _existing_columns(conn, table)
        if not cols:
            continue  # таблицы нет (не должно) — skip
        if "created_by" not in cols:
            op.add_column(table, sa.Column("created_by", sa.String(64), nullable=True))
        if "updated_by" not in cols:
            op.add_column(table, sa.Column("updated_by", sa.String(64), nullable=True))

    # 3: FK organizations.parent_org_id → organizations.id (SET NULL)
    if _fk_exists(conn, "organizations", _FK_NAME):
        return  # идемпотентность
    parent_col = _existing_columns(conn, "organizations")
    if "parent_org_id" not in parent_col:
        return  # колонки нет — нечего связывать (ревизия-предшественник обязана)
    if conn.dialect.name == "sqlite":
        with op.batch_alter_table("organizations", recreate="always") as batch:
            batch.create_foreign_key(
                _FK_NAME, "organizations", ["parent_org_id"], ["id"],
                ondelete="SET NULL")
    else:
        op.create_foreign_key(
            _FK_NAME, "organizations", "organizations",
            ["parent_org_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    conn = op.get_bind()
    if _fk_exists(conn, "organizations", _FK_NAME):
        if conn.dialect.name == "sqlite":
            with op.batch_alter_table("organizations", recreate="always") as batch:
                batch.drop_constraint(_FK_NAME, type_="foreignkey")
        else:
            op.drop_constraint(_FK_NAME, "organizations", type_="foreignkey")
    for table in _AUDIT_TABLES:
        cols = _existing_columns(conn, table)
        if "updated_by" in cols:
            op.drop_column(table, "updated_by")
        if "created_by" in cols:
            op.drop_column(table, "created_by")
