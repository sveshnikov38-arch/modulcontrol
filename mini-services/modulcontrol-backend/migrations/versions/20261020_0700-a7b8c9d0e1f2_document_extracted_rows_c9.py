"""W2-11 (roadmap C-9): document_extracted_rows — извлечённые строки документов.

Расширяющая миграция (ADR-0001, п.3): новая таблица document_extracted_rows —
типизированный результат табличного извлечения pipeline документов
(артикул/наименование/количество/единица/цена по версии документа).

Обоснование изменения схемы (roadmap §C-9, кр.2 и 3): Compare View и Viewer
сравнивают/показывают ИЗВЛЕЧЁННЫЕ ДАННЫЕ. Типизированные строки сегодня
сохраняются только для RFQ-канала (requirements с lineage); для произвольных
документов (КП поставщика, счета, накладные, версии) извлечённые позиции
воркером НЕ сохранялись — сравнение «как произвольных строк» по тексту
страниц нарушает требование типизированного сравнения (ТЗ 55, roadmap §C-9:
«Число, цена, количество, единица измерения, артикул… не должны сравниваться
как произвольные строки»). Новая таблица — документная проекция содержимого;
не заменяет requirements и не вторая система хранения документов.

UNIQUE (document_version_id, row_index) — идемпотентность повторной
обработки той же версии (без дублей).

PG-совместимо (Numeric/VARCHAR), batch-режим для SQLite (env.py).
Down-скрипт обязателен (ADR-0001): удаляет таблицу.

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-10-20
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a7b8c9d0e1f2'
down_revision: Union[str, Sequence[str], None] = 'f6a7b8c9d0e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = 'document_extracted_rows'


def _table_exists(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def upgrade() -> None:
    if _table_exists(op.get_bind(), TABLE):  # идемпотентность (легаси-путь create_all мог создать раньше)
        return
    op.create_table(
        TABLE,
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('organization_id', sa.String(length=36), nullable=False),
        sa.Column('document_id', sa.String(length=36), nullable=False),
        sa.Column('document_version_id', sa.String(length=36), nullable=False),
        sa.Column('row_index', sa.Integer(), nullable=False),
        sa.Column('sheet', sa.String(length=128), nullable=True),
        sa.Column('page_number', sa.Integer(), nullable=True),
        sa.Column('article', sa.String(length=128), nullable=True),
        sa.Column('name', sa.String(length=300), nullable=False),
        sa.Column('quantity', sa.Numeric(18, 4), nullable=True),
        sa.Column('unit', sa.String(length=32), nullable=True),
        sa.Column('unit_price', sa.Numeric(18, 2), nullable=True),
        sa.Column('origin', sa.String(length=32), nullable=False, server_default='TABLE'),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['document_version_id'], ['document_versions.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('document_version_id', 'row_index', name='ux_document_extracted_rows_version_idx'),
    )
    op.create_index('ix_document_extracted_rows_document_id', TABLE, ['document_id'], unique=False)
    op.create_index('ix_document_extracted_rows_document_version_id', TABLE, ['document_version_id'], unique=False)
    op.create_index('ix_document_extracted_rows_organization_id', TABLE, ['organization_id'], unique=False)


def downgrade() -> None:
    if not _table_exists(op.get_bind(), TABLE):
        return
    idx = {row['name'] for row in sa.inspect(op.get_bind()).get_indexes(TABLE)}
    for name in ('ix_document_extracted_rows_document_version_id', 'ix_document_extracted_rows_document_id',
                 'ix_document_extracted_rows_organization_id'):
        if name in idx:
            op.drop_index(name, table_name=TABLE)
    op.drop_table(TABLE)
