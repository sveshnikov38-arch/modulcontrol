"""C-2 (попутная фиксация дрейфа миграций C-3): недостающие org-индексы.

models/commercial.py::OrgMixin объявляет organization_id с index=True — create_all
свежей БД создаёт ix_<table>_organization_id для ВСЕХ tenant-таблиц. Миграция C-3
(b3c4d5e6f7a8) создала contract_deviations и contract_intelligence_runs БЕЗ этих
индексов — путь alembic-from-zero расходился с моделями (путь приложения):
tests/migrations_apply_from_zero.py фиксирует [('add_index', ix_contract_deviations_organization_id),
('add_index', ix_contract_intelligence_runs_organization_id)] — предсуществующий
дрейф, подтверждён baseline-прогоном на 5222481 (до C-2).

Фикс — аддитивный и идемпотентный (IF NOT EXISTS), PG-совместимый:
два недостающих индекса, ничего более. Данные не изменяются и не удаляются.
Down-скрипт обязателен (ADR-0001): снимает оба индекса.

Revision ID: c5d6e7f8a9b0
Revises: c4d5e6f7a8b9
Create Date: 2026-10-23
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'c5d6e7f8a9b0'
down_revision: Union[str, Sequence[str], None] = 'c4d5e6f7a8b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ('contract_deviations', 'contract_intelligence_runs')


def _table_exists(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def upgrade() -> None:
    bind = op.get_bind()
    for table in TABLES:
        if not _table_exists(bind, table):
            continue  # новой таблицы нет — её создаст create_all уже с индексом
        idx = {i['name'] for i in sa.inspect(bind).get_indexes(table)}
        index_name = f'ix_{table}_organization_id'
        if index_name not in idx:
            op.create_index(index_name, table, ['organization_id'])


def downgrade() -> None:
    bind = op.get_bind()
    for table in TABLES:
        if not _table_exists(bind, table):
            continue
        idx = {i['name'] for i in sa.inspect(bind).get_indexes(table)}
        index_name = f'ix_{table}_organization_id'
        if index_name in idx:
            op.drop_index(index_name, table)
