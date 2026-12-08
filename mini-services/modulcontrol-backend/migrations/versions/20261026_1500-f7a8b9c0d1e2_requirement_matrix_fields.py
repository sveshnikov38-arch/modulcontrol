"""MASTER SPEC S7 (группа C, ТЗ 12 ч.2): матрица требований — приоритет и
комментарий ответственного.

1) requirements — аддитивные ручные колонки:
   priority INTEGER — приоритет требования (1..5, валидация на API-урове);
     NULL = не задано человеком. AI не заполняет.
   owner_comment TEXT — комментарий ответственного (основание/допущение).
     NULL = не задано. AI не заполняет.
   Писатель — только PATCH /rfqs/{id}/requirements/{rid} (аудит old→new);
   в write_fields generic API требования не входят (требования управляются
   специализированным контуром RFQ).

2) Совпадение с моделью (create_all) и boot-путём (app/core/migrations.py):
   имена колонок идентичны, DDL SQLite-совместим.

Down-скрипт обязателен (ADR-0001): удаляет колонки (batch).

Revision ID: f7a8b9c0d1e2
Revises: e6f7a8b9c0d1
Create Date: 2026-10-26
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'f7a8b9c0d1e2'
down_revision: Union[str, Sequence[str], None] = 'e6f7a8b9c0d1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

REQUIREMENTS = 'requirements'
NEW_COLUMNS = (
    ('priority', sa.Integer(), 'INTEGER'),
    ('owner_comment', sa.Text(), 'TEXT'),
)


def _columns(bind, name: str) -> set[str]:
    return {c['name'] for c in sa.inspect(bind).get_columns(name)}


def _table_exists(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def upgrade() -> None:
    bind = op.get_bind()
    if not _table_exists(bind, REQUIREMENTS):
        return  # свежая БД: схему создаст create_all уже со всеми колонками
    cols = _columns(bind, REQUIREMENTS)
    for name, col, _ddl in NEW_COLUMNS:
        if name in cols:
            continue
        with op.batch_alter_table(REQUIREMENTS) as batch_op:  # SQLite: copy-and-move
            batch_op.add_column(sa.Column(name, col, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if not _table_exists(bind, REQUIREMENTS):
        return
    cols = _columns(bind, REQUIREMENTS)
    with op.batch_alter_table(REQUIREMENTS) as batch_op:
        for name, _col, _ddl in reversed(NEW_COLUMNS):
            if name in cols:
                batch_op.drop_column(name)
