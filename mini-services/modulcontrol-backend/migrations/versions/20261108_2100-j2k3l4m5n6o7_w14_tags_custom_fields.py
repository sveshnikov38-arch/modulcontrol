"""W14 Block F (R-09-084/085, R-04-007/R-04-065): теги, пользовательские поля,
DB-уникальности users.email и suppliers.(org, name).

Требования реестра W14:
  R-09-084 (ТЗ 9.92): tags + entity_tags — org-scoped таксономия;
    UNIQUE(organization_id, name) на тегах, UNIQUE(org, tag, entity) на привязках.
  R-09-085 (ТЗ 9.93): custom_field_definitions (entity_type/key/label/type/
    required/options) + custom_field_values (value JSON, одно значение на
    (field, entity)); CHECK по типу поля.
  R-04-007 (ТЗ 4.5): UNIQUE на users.email. Пользователи глобальны (R-04-006),
    org-scoped вариант неприменим — создаётся уникальный индекс uq_users_email,
    фиксирующий фактическое приложение-поведение (409 USER_EXISTS) на уровне БД.
    Дубликаты email НЕ переименовываются (недеструктивно): при их наличии
    индекс не создаётся, в вывод миграции пишется предупреждение.
  R-04-065 (ТЗ 4.56): UNIQUE(organization_id, name) на suppliers —
    uq_suppliers_org_name. Дубликаты имён детерминированно разгоняются
    суффиксом « (дубль N)» (остаётся самая ранняя запись по created_at),
    после чего индекс создаётся.

SQLite: новые таблицы — batch-семантика (create_table); уникальности —
CREATE UNIQUE INDEX (без пересоздания таблиц), идемпотентно по inspector.

Revision ID: j2k3l4m5n6o7
Revises: i1j2k3l4m5n6
Create Date: 2026-11-08 21:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "j2k3l4m5n6o7"
down_revision: Union[str, Sequence[str], None] = "i1j2k3l4m5n6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(conn, name: str) -> bool:
    insp = sa.inspect(conn)
    return bool(insp.dialect.has_table(conn, name)) if hasattr(insp.dialect, "has_table") \
        else name in insp.get_table_names()


def _has_index(conn, table: str, name: str) -> bool:
    return any(ix["name"] == name for ix in sa.inspect(conn).get_indexes(table))


def _index_columns(conn, table: str, name: str) -> list[str]:
    for ix in sa.inspect(conn).get_indexes(table):
        if ix["name"] == name:
            return list(ix["column_names"])
    return []


def _ensure_unique_index(conn, table: str, name: str, columns: list[str],
                         name_column: str | None = None) -> str:
    """CREATE UNIQUE INDEX с guard'ами: индекс не дублируется; при наличии
    дубликатов (org, name) — недеструктивная развязка суффиксом « (дубль N)»
    (остаётся самая ранняя запись по created_at); для таблиц без name_column
    (users.email) дубликаты НЕ переименовываются — индекс пропускается
    с предупреждением (честно, не «успех»)."""
    if _has_index(conn, table, name) and _index_columns(conn, table, name) == columns:
        return f"exists:{name}"
    dupes = conn.execute(sa.text(
        f"SELECT {', '.join(columns)}, COUNT(*) AS n FROM {table} "
        f"GROUP BY {', '.join(columns)} HAVING COUNT(*) > 1")).fetchall()
    if dupes:
        if not name_column:
            print(f"[0046] WARNING: в {table} есть дубликаты по {columns} "
                  f"({len(dupes)} групп) — уникальный индекс {name} НЕ создан")
            return f"skipped-duplicates:{name}"
        for row in dupes:
            key_vals = list(row[:-1])
            where = " AND ".join(f"{col} IS ?" for col in columns)
            rows = conn.execute(sa.text(
                f"SELECT id, {name_column} FROM {table} WHERE {where} "
                f"ORDER BY created_at ASC, id ASC").bindparams(*key_vals)).fetchall()
            for stale, old_name in rows[1:]:
                suffix = 0
                taken = {r[1] for r in rows}
                while True:
                    suffix += 1
                    candidate = f"{old_name} (дубль {suffix})"
                    clash = conn.execute(sa.text(
                        f"SELECT COUNT(*) FROM {table} WHERE {where} AND {name_column} = ?"
                    ).bindparams(*key_vals, candidate)).scalar()
                    if not int(clash or 0) and candidate not in taken:
                        break
                conn.execute(sa.text(
                    f"UPDATE {table} SET {name_column} = ? WHERE id = ?"
                ).bindparams(candidate, stale))
        # после развязки повторная проверка — fail-closed
        remaining = conn.execute(sa.text(
            f"SELECT COUNT(*) FROM (SELECT {', '.join(columns)} FROM {table} "
            f"GROUP BY {', '.join(columns)} HAVING COUNT(*) > 1)")).scalar()
        if remaining:
            print(f"[0046] WARNING: развязка дубликатов {table} не завершена — "
                  f"индекс {name} НЕ создан")
            return f"skipped-duplicates:{name}"
    op.create_index(name, table, columns, unique=True)
    return f"created:{name}"


def upgrade() -> None:
    conn = op.get_bind()

    if not _has_table(conn, "tags"):
        op.create_table(
            "tags",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("organization_id", sa.String(36), nullable=False, index=True),
            sa.Column("name", sa.String(128), nullable=False, index=True),
            sa.Column("color", sa.String(16)),
            sa.Column("description", sa.Text()),
            sa.Column("created_by", sa.String(64)),
            sa.Column("updated_by", sa.String(64)),
            sa.Column("deleted_at", sa.DateTime()),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("organization_id", "name", name="uq_tags_org_name"),
        )
        # SoftDelete.deleted_at объявлен index=True в модели (R-09-006) —
        # create_table индексы из mapped_column не переносит
        if not _has_index(conn, "tags", "ix_tags_deleted_at"):
            op.create_index("ix_tags_deleted_at", "tags", ["deleted_at"])

    if not _has_table(conn, "entity_tags"):
        op.create_table(
            "entity_tags",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("organization_id", sa.String(36), nullable=False, index=True),
            sa.Column("tag_id", sa.String(36),
                      sa.ForeignKey("tags.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("entity_type", sa.String(32), nullable=False),
            sa.Column("entity_id", sa.String(64), nullable=False),
            sa.Column("tagged_by", sa.String(64)),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("organization_id", "tag_id", "entity_type", "entity_id",
                                name="uq_entity_tags"),
        )
        op.create_index("ix_entity_tags_org_entity", "entity_tags",
                        ["organization_id", "entity_type", "entity_id"])

    if not _has_table(conn, "custom_field_definitions"):
        op.create_table(
            "custom_field_definitions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("organization_id", sa.String(36), nullable=False, index=True),
            sa.Column("entity_type", sa.String(32), nullable=False, index=True),
            sa.Column("key", sa.String(64), nullable=False),
            sa.Column("label", sa.String(255), nullable=False),
            sa.Column("field_type", sa.String(16), nullable=False, server_default="TEXT"),
            sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("options", sa.JSON(), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_by", sa.String(64)),
            sa.Column("updated_by", sa.String(64)),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("organization_id", "entity_type", "key",
                                name="uq_custom_field_definitions_key"),
            sa.CheckConstraint(
                "field_type IN ('TEXT','NUMBER','DATE','BOOLEAN','SELECT','MULTISELECT')",
                name="custom_field_type_allowed"),
        )

    if not _has_table(conn, "custom_field_values"):
        op.create_table(
            "custom_field_values",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("organization_id", sa.String(36), nullable=False, index=True),
            sa.Column("field_id", sa.String(36),
                      sa.ForeignKey("custom_field_definitions.id", ondelete="CASCADE"),
                      nullable=False, index=True),
            sa.Column("entity_type", sa.String(32), nullable=False, index=True),
            sa.Column("entity_id", sa.String(64), nullable=False, index=True),
            sa.Column("value", sa.JSON()),
            sa.Column("created_by", sa.String(64)),
            sa.Column("updated_by", sa.String(64)),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("organization_id", "field_id", "entity_type", "entity_id",
                                name="uq_custom_field_values"),
        )
        op.create_index("ix_custom_field_values_org_entity", "custom_field_values",
                        ["organization_id", "entity_type", "entity_id"])

    # --- R-04-007: уникальный email пользователей (глобальный, без переименований)
    _ensure_unique_index(conn, "users", "uq_users_email", ["email"])

    # --- R-04-065: UNIQUE(organization_id, name) на поставщиках; дубликаты имён
    # разгоняются детерминированным суффиксом (остаётся самая ранняя запись).
    _ensure_unique_index(conn, "suppliers", "uq_suppliers_org_name",
                         ["organization_id", "name"], name_column="name")


def downgrade() -> None:
    """Downgrade: снять уникальные индексы и таблицы Block F."""
    for table, index in (("users", "uq_users_email"), ("suppliers", "uq_suppliers_org_name")):
        conn = op.get_bind()
        if _has_table(conn, table) and _has_index(conn, table, index):
            op.drop_index(index, table_name=table)
    for table in ("custom_field_values", "custom_field_definitions",
                  "entity_tags", "tags"):
        conn = op.get_bind()
        if _has_table(conn, table):
            op.drop_table(table)
