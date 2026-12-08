"""W2-12D (REBUILD Этап A, RECREATED): таблица document_version_idempotency.

Расширяющая миграция (ADR-0001, п.3): domain-идемпотентность загрузки версий
документов с заголовком Idempotency-Key.

Обоснование (постановка REBUILD W2-12D §4.1): один ключ на одну логическую
пользовательскую операцию; повтор того же ключа с тем же содержимым возвращает
ту же версию без создания файла; тот же ключ с другим содержимым → 409;
область уникальности ключа учитывает организацию и документ; конкурентные
запросы не создают две версии одной операции. Уникальность
(organization_id, document_id, key_hash) защищена на уровне БД — гонка
вставки отклоняется драйвером, проигравший перечитывает победителя.

SQLite-совместимо (CREATE TABLE), идемпотентно для легаси-пути create_all
(проверка существования таблицы перед созданием).
Down-скрипт обязателен (ADR-0001): DROP TABLE.

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-10-21
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c9d0e1f2a3b4'
down_revision: Union[str, Sequence[str], None] = 'b8c9d0e1f2a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = 'document_version_idempotency'
SCOPE_INDEX = 'ux_document_version_idempotency_scope'


def upgrade() -> None:
    bind = op.get_bind()
    existing_tables = set(sa.inspect(bind).get_table_names())
    if TABLE not in existing_tables:  # идемпотентность (create_all мог создать раньше)
        op.create_table(
            TABLE,
            sa.Column('id', sa.String(length=64), primary_key=True),
            sa.Column('organization_id', sa.String(length=64), nullable=False, index=True),
            sa.Column('document_id', sa.String(length=64), nullable=False, index=True),
            sa.Column('key_hash', sa.String(length=64), nullable=False, index=True),
            sa.Column('content_sha256', sa.String(length=64), nullable=False),
            sa.Column('file_name', sa.String(length=255), nullable=False),
            sa.Column('version_id', sa.String(length=64), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ondelete='CASCADE'),
        )
    existing_indexes = {i['name'] for i in sa.inspect(bind).get_indexes(TABLE)}
    if SCOPE_INDEX not in existing_indexes:  # идемпотентность
        op.create_index(SCOPE_INDEX, TABLE, ['organization_id', 'document_id', 'key_hash'], unique=True)


def downgrade() -> None:
    op.drop_index(SCOPE_INDEX, table_name=TABLE)
    op.drop_table(TABLE)
