"""W15 Block D (R-09-006 + R-06-049): общие поля created_by/updated_by и
visibility сохранённых представлений.

R-09-006 (ТЗ 9.6 «общие поля»): колонки created_by/updated_by (String(64),
nullable) добавляются КО ВСЕМ таблицам-наследникам общего миксина Timestamps
(app/core/db.py) — централизованно, по метаданным моделей: таблица объявляет
колонку (mixin или явное объявление), физическая таблица её не имеет →
ALTER TABLE ADD COLUMN (SQLite — дёшево, без пересоздания). Старые строки
остаются NULL (обратная совместимость без падений); заполнение новых записей —
централизованный before_flush-стамповщик в app/core/db.py (contextvar
current_user_id), явные записи в коде имеют приоритет.

R-06-049 (ТЗ 6.48, хвост W15-D): saved_views.visibility VARCHAR(16)
NOT NULL DEFAULT 'MY' — MY/TEAM/COMPANY (API-фильтрация и права записи в
app/api/v1/saved_views.py; UI-селектор готов от B1).

SQLite: ADD COLUMN идемпотентен по inspector (повторный запуск — no-op);
существующие колонки (tags/custom_field_*/ai_evaluation_runs — созданы ранними
ревизиями) не затрагиваются.

Revision ID: k3l4m5n6o7p8
Revises: j2k3l4m5n6o7
Create Date: 2026-11-09 10:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "k3l4m5n6o7p8"
down_revision: Union[str, Sequence[str], None] = "j2k3l4m5n6o7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Таблицы, где created_by/updated_by существовали ДО этой ревизии
# (downgrade их не снимает — они не её продукт).
_PRE_EXISTING = {"tags", "custom_field_definitions", "custom_field_values",
                 "ai_evaluation_runs"}


def _metadata_tables():
    from app.core.db import Base
    import app.models  # noqa: F401 — регистрация всех моделей

    return Base.metadata.tables


def _existing_columns(conn, table: str) -> set[str]:
    insp = sa.inspect(conn)
    if table not in insp.get_table_names():
        return set()
    return {col["name"] for col in insp.get_columns(table)}


def upgrade() -> None:
    conn = op.get_bind()
    added: list[tuple[str, str]] = []

    # --- R-09-006: created_by/updated_by всем наследникам общего миксина ---
    for name, table in _metadata_tables().items():
        cols = _existing_columns(conn, name)
        if not cols:
            continue  # физической таблицы ещё нет (создаётся create_all/ревизией) — skip
        for column in ("created_by", "updated_by"):
            if column in {c.name for c in table.columns} and column not in cols:
                op.add_column(name, sa.Column(column, sa.String(64), nullable=True))
                added.append((name, column))

    # --- R-06-049: saved_views.visibility ---
    if _existing_columns(conn, "saved_views") and "visibility" not in _existing_columns(conn, "saved_views"):
        op.add_column("saved_views",
                      sa.Column("visibility", sa.String(16), nullable=False,
                                server_default="MY"))
        added.append(("saved_views", "visibility"))


def downgrade() -> None:
    """Downgrade: снять visibility и колонки, добавленные этой ревизией
    (кроме pre-existing tags/custom_field_*/ai_evaluation_runs)."""
    conn = op.get_bind()
    for name, table in _metadata_tables().items():
        if name in _PRE_EXISTING:
            continue
        cols = _existing_columns(conn, name)
        for column in ("created_by", "updated_by"):
            if column in {c.name for c in table.columns} and column in cols:
                op.drop_column(name, column)
    if "visibility" in _existing_columns(conn, "saved_views"):
        op.drop_column("saved_views", "visibility")
