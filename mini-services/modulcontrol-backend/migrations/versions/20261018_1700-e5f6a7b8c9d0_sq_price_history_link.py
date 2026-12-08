"""W2-3 (roadmap C-5): supplier_price_history.supplier_quote_id — ссылка на источник цены.

Расширяющая миграция (ADR-0001, п.3):
- nullable-колонка supplier_quote_id (FK supplier_quotes.id, ondelete SET NULL) —
  трассировка «история цен → принятое КП поставщика» и идемпотентность записи
  (КП фиксируется в истории не более одного раза);
- индекс ix_supplier_price_history_supplier_quote_id для dedup-проверки;
- history-таблица append-only (ТЗ 9.26, 12.30) — существующие строки не
  трогаются (backfill невозможен: цены прошлых КП без ссылки не восстанавливаются);
- PG-совместимо (FK/SET NULL — стандартный SQL), batch-режим для SQLite (env.py).

Down-скрипт обязателен (ADR-0001): удаляет индекс и колонку.

Revision ID: e5f6a7b8c9d0
Revises: d0e1f2a3b4c5
Create Date: 2026-10-18
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'e5f6a7b8c9d0'
down_revision: Union[str, Sequence[str], None] = 'd0e1f2a3b4c5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = 'supplier_price_history'
COLUMN = 'supplier_quote_id'
INDEX = 'ix_supplier_price_history_supplier_quote_id'


def upgrade() -> None:
    cols = {row['name'] for row in sa.inspect(op.get_bind()).get_columns(TABLE)}
    if COLUMN not in cols:  # идемпотентность (легаси-путь create_all мог создать раньше)
        with op.batch_alter_table(TABLE) as batch_op:
            batch_op.add_column(sa.Column(COLUMN, sa.String(length=36), nullable=True))
    idx = {row['name'] for row in sa.inspect(op.get_bind()).get_indexes(TABLE)}
    if INDEX not in idx:
        with op.batch_alter_table(TABLE) as batch_op:
            batch_op.create_index(INDEX, [COLUMN], unique=False)
    # FK отдельно: на легаси-БД колонка могла существовать без FK (create_all даёт FK
    # вместе с колонкой; ручное добавление FK идемпотентно по имени)
    fks = {fk['name'] for fk in sa.inspect(op.get_bind()).get_foreign_keys(TABLE)}
    fk_name = f'fk_{TABLE}_{COLUMN}_supplier_quotes'
    if fk_name not in fks:
        with op.batch_alter_table(TABLE) as batch_op:
            batch_op.create_foreign_key(
                fk_name, 'supplier_quotes', [COLUMN], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    fks = {fk['name'] for fk in sa.inspect(op.get_bind()).get_foreign_keys(TABLE)}
    fk_name = f'fk_{TABLE}_{COLUMN}_supplier_quotes'
    if fk_name in fks:
        with op.batch_alter_table(TABLE) as batch_op:
            batch_op.drop_constraint(fk_name, type_='foreignkey')
    idx = {row['name'] for row in sa.inspect(op.get_bind()).get_indexes(TABLE)}
    if INDEX in idx:
        with op.batch_alter_table(TABLE) as batch_op:
            batch_op.drop_index(INDEX)
    cols = {row['name'] for row in sa.inspect(op.get_bind()).get_columns(TABLE)}
    if COLUMN in cols:
        with op.batch_alter_table(TABLE) as batch_op:
            batch_op.drop_column(COLUMN)
