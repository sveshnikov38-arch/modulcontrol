"""W2-4 (roadmap C-4/B-4): полосы согласования КП — журнал полосы и SLA-дедлайн.

Расширяющая миграция (ADR-0001, п.3), две nullable-колонки:

- margin_checks.band (String(16)) — вычисленная полоса согласования КП
  (NO_APPROVAL | MANAGER | DIRECTOR | BLOCKED) в журнале маржинальных проверок
  (ТЗ 10.26: «Диапазоны являются настройками организации»; roadmap B-4 кр.2:
  «расчёт полосы детерминирован и журналится»). История (legacy-строки) не
  переписывается — band остаётся NULL у проверок, выполненных до W2-4.

- approval_requests.due_at (DateTime) — дедлайн SLA согласования (ТЗ 14.95:
  approval timeout подлежит отслеживанию). Заполняется при создании заявки из
  org-настройки approval_sla_hours (дефолт — константа планировщика 48 ч);
  планировщик approval_sla_check эскалирует по фактическому дедлайну, legacy
  заявки без due_at — по прежнему fallback-правилу. Индекс для выборки
  просроченных заявок.

Обе колонки nullable: существующие строки не трогаются; PG-совместимо,
batch-режим для SQLite (env.py). Down-скрипт обязателен (ADR-0001): удаляет
индекс и колонки.

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-10-18
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'f6a7b8c9d0e1'
down_revision: Union[str, Sequence[str], None] = 'e5f6a7b8c9d0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BAND_TABLE = 'margin_checks'
BAND_COLUMN = 'band'
DUE_TABLE = 'approval_requests'
DUE_COLUMN = 'due_at'
DUE_INDEX = 'ix_approval_requests_due_at'


def upgrade() -> None:
    cols = {row['name'] for row in sa.inspect(op.get_bind()).get_columns(BAND_TABLE)}
    if BAND_COLUMN not in cols:  # идемпотентность (легаси-путь create_all мог создать раньше)
        with op.batch_alter_table(BAND_TABLE) as batch_op:
            batch_op.add_column(sa.Column(BAND_COLUMN, sa.String(length=16), nullable=True))
    cols_due = {row['name'] for row in sa.inspect(op.get_bind()).get_columns(DUE_TABLE)}
    if DUE_COLUMN not in cols_due:
        with op.batch_alter_table(DUE_TABLE) as batch_op:
            batch_op.add_column(sa.Column(DUE_COLUMN, sa.DateTime(), nullable=True))
    idx = {row['name'] for row in sa.inspect(op.get_bind()).get_indexes(DUE_TABLE)}
    if DUE_INDEX not in idx:
        with op.batch_alter_table(DUE_TABLE) as batch_op:
            batch_op.create_index(DUE_INDEX, [DUE_COLUMN], unique=False)


def downgrade() -> None:
    idx = {row['name'] for row in sa.inspect(op.get_bind()).get_indexes(DUE_TABLE)}
    if DUE_INDEX in idx:
        with op.batch_alter_table(DUE_TABLE) as batch_op:
            batch_op.drop_index(DUE_INDEX)
    cols_due = {row['name'] for row in sa.inspect(op.get_bind()).get_columns(DUE_TABLE)}
    if DUE_COLUMN in cols_due:
        with op.batch_alter_table(DUE_TABLE) as batch_op:
            batch_op.drop_column(DUE_COLUMN)
    cols = {row['name'] for row in sa.inspect(op.get_bind()).get_columns(BAND_TABLE)}
    if BAND_COLUMN in cols:
        with op.batch_alter_table(BAND_TABLE) as batch_op:
            batch_op.drop_column(BAND_COLUMN)
