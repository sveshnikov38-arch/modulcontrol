"""MASTER SPEC S5 (группа G, ТЗ 43 ч.2): merge дублей проблем — issues.merged_into_id.

Новый промпт §11: «Не допускай, чтобы ручной dedup или операция объединения
проблем автоматически переводила действующую проблему в RESOLVED».

1) issues — аддитивная серверная колонка:
   merged_into_id VARCHAR(36) — на записи-ДУБЛЕ ссылка на первичную проблему.
   Дубль закрывается статусом CLOSED (не RESOLVED — ручной dedup не заявляет
   устранения причины), occurrence_count переносится на первичную запись.
   Писатель — только серверный POST /issues/{id}/merge (в write_fields generic
   API поле не входит — «фиктивный merge» через PATCH создать нельзя).
   Существующим строкам NULL (не дубль). Индекс ix_issues_merged_into_id —
   как в модели (create_all).

2) Совпадение с моделью (create_all) и boot-путём (app/core/migrations.py):
   имена колонки/индекса идентичны, DDL SQLite-совместим.

Down-скрипт обязателен (ADR-0001): удаляет индекс и колонку (batch).

Revision ID: e6f7a8b9c0d1
Revises: d6e7f8a9b0c1
Create Date: 2026-10-26
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'e6f7a8b9c0d1'
down_revision: Union[str, Sequence[str], None] = 'd6e7f8a9b0c1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ISSUES = 'issues'
NEW_COLUMN = ('merged_into_id', 'VARCHAR(36)')
MERGED_INDEX = 'ix_issues_merged_into_id'


def _columns(bind, name: str) -> set[str]:
    return {c['name'] for c in sa.inspect(bind).get_columns(name)}


def _table_exists(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def upgrade() -> None:
    bind = op.get_bind()
    if not _table_exists(bind, ISSUES):
        return  # свежая БД: схему создаст create_all уже со всеми колонками
    cols = _columns(bind, ISSUES)
    name, ddl = NEW_COLUMN
    if name not in cols:
        with op.batch_alter_table(ISSUES) as batch_op:  # SQLite: copy-and-move
            batch_op.add_column(sa.Column(name, sa.String(length=36), nullable=True))
    idx = {i['name'] for i in sa.inspect(bind).get_indexes(ISSUES)}
    if MERGED_INDEX not in idx:
        op.create_index(MERGED_INDEX, ISSUES, [name])


def downgrade() -> None:
    bind = op.get_bind()
    if not _table_exists(bind, ISSUES):
        return
    idx = {i['name'] for i in sa.inspect(bind).get_indexes(ISSUES)}
    if MERGED_INDEX in idx:
        op.drop_index(MERGED_INDEX, table_name=ISSUES)
    cols = _columns(bind, ISSUES)
    if NEW_COLUMN[0] in cols:
        with op.batch_alter_table(ISSUES) as batch_op:
            batch_op.drop_column(NEW_COLUMN[0])
