"""W2-12 (roadmap C-9-R1): UNIQUE (document_id, version_number) на document_versions.

Расширяющая миграция (ADR-0001, п.3): уникальный индекс ux_document_versions_number
на document_versions (document_id, version_number).

Обоснование (roadmap §C-9-R1, REQ-008): загрузка новой версии существующего
документа (POST /documents/{id}/versions) вычисляет номер версии как
MAX(существующих)+1. Без ограничения на уровне БД параллельные загрузки
версий одного документа могли бы получить одинаковый номер (гонка чтения MAX).
Immutable-контракт версий (ТЗ 4.25, 13.30) требует корректной,
бездырочной последовательности: конфликт нумерации отклоняется БД
(IntegrityError → 409/422 без частичной записи), предыдущие версии не страдают.

Дедуп-проверка: во всех известных средах каждый документ имеет одну версию
(version_number=1) — создание уникального индекса на существующих данных
безопасно. PG-совместимо (обычный CREATE UNIQUE INDEX), идемпотентно
для легаси-пути create_all (IF NOT EXISTS в app/core/migrations.py).

Down-скрипт обязателен (ADR-0001): удаляет индекс.

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-10-20
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'b8c9d0e1f2a3'
down_revision: Union[str, Sequence[str], None] = 'a7b8c9d0e1f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX = 'ux_document_versions_number'
TABLE = 'document_versions'


def upgrade() -> None:
    bind = op.get_bind()
    existing = {i['name'] for i in sa.inspect(bind).get_indexes(TABLE)}
    if INDEX not in existing:  # идемпотентность (create_all мог создать раньше)
        op.create_index(INDEX, TABLE, ['document_id', 'version_number'], unique=True)


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
