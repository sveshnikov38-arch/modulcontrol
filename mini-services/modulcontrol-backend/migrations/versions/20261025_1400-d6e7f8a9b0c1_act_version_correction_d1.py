"""PKT-2/D-1 (W5): версионирование коррекции акта — отдельная запись-версия.

Утверждённое решение D-1 (docs/decisions/W5_OWNER_DECISIONS_2026-10-25.md):
изменение утверждённой суммы проходит через НОВУЮ ВЕРСИЮ и повторное
согласование; исходная утверждённая запись сохраняется неизменной как
финансовое доказательство. До этой ревизии «новая версия» реализовывалась
только статусной машиной той же записи (APPROVED→REJECTED→DRAFT→…), что
не создавало отдельной записи и не сохраняло исходную утверждённую запись.

1) acts — аддитивные серверные колонки цепочки версий:
   version_number INTEGER NOT NULL DEFAULT 1 — номер версии в цепочке
     (1 у исходной записи; существующим строкам — 1, цепочек нет);
   supersedes_act_id VARCHAR(36) FK acts.id (SET NULL) — на новой версии:
     связь с исходной версией (индекс ix_acts_supersedes_act_id как в модели);
   superseded_by_act_id VARCHAR(36) FK acts.id (SET NULL) — на исходной:
     связь с замещающей версией (исходная после коррекции терминальна);
   correction_reason TEXT — обязательная причина коррекции на новой версии.
   Колонки серверные (в write_fields generic API не входят) — «фиктивную
   версию» через PATCH создать нельзя.

2) Совпадение с моделью (create_all) и boot-путём (app/core/migrations.py):
   пути сходятся — имена колонок/индекса идентичны, DDL SQLite-совместим.

PG-совместимо (INTEGER/VARCHAR/TEXT/FK), batch-режим для SQLite (env.py).
Down-скрипт обязателен (ADR-0001): удаляет индекс и колонки (batch).

Revision ID: d6e7f8a9b0c1
Revises: c5d6e7f8a9b0
Create Date: 2026-10-25
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'd6e7f8a9b0c1'
down_revision: Union[str, Sequence[str], None] = 'c5d6e7f8a9b0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ACTS = 'acts'
NEW_COLUMNS = (
    ('version_number', 'INTEGER NOT NULL DEFAULT 1'),
    ('supersedes_act_id', 'VARCHAR(36)'),
    ('superseded_by_act_id', 'VARCHAR(36)'),
    ('correction_reason', 'TEXT'),
)
SUPERSEDES_INDEX = 'ix_acts_supersedes_act_id'


def _columns(bind, name: str) -> set[str]:
    return {c['name'] for c in sa.inspect(bind).get_columns(name)}


def _table_exists(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def upgrade() -> None:
    bind = op.get_bind()
    if not _table_exists(bind, ACTS):
        return  # свежая БД: схему создаст create_all уже со всеми колонками
    cols = _columns(bind, ACTS)
    for name, ddl in NEW_COLUMNS:
        if name in cols:  # идемпотентность (boot-путь мог добавить раньше)
            continue
        if name == 'version_number':
            col = sa.Column(name, sa.Integer(), nullable=False, server_default='1')
        elif name == 'correction_reason':
            col = sa.Column(name, sa.Text(), nullable=True)
        else:  # supersedes_act_id / superseded_by_act_id — FK на исходную запись
            col = sa.Column(name, sa.String(length=36), nullable=True)
        with op.batch_alter_table(ACTS) as batch_op:  # SQLite: copy-and-move
            batch_op.add_column(col)
    # FK цепочки версий — детерминированные имена, batch-режим (SQLite)
    fks = {fk['name'] for fk in sa.inspect(bind).get_foreign_keys(ACTS)}
    for col_name in ('supersedes_act_id', 'superseded_by_act_id'):
        fk_name = f'fk_{ACTS}_{col_name}_acts'
        if col_name in _columns(bind, ACTS) and fk_name not in fks:
            with op.batch_alter_table(ACTS) as batch_op:
                batch_op.create_foreign_key(
                    fk_name, ACTS, [col_name], ['id'], ondelete='SET NULL')
    idx = {i['name'] for i in sa.inspect(bind).get_indexes(ACTS)}
    if SUPERSEDES_INDEX not in idx:
        op.create_index(SUPERSEDES_INDEX, ACTS, ['supersedes_act_id'])


def downgrade() -> None:
    bind = op.get_bind()
    if not _table_exists(bind, ACTS):
        return
    idx = {i['name'] for i in sa.inspect(bind).get_indexes(ACTS)}
    if SUPERSEDES_INDEX in idx:
        op.drop_index(SUPERSEDES_INDEX, table_name=ACTS)
    cols = _columns(bind, ACTS)
    with op.batch_alter_table(ACTS) as batch_op:
        for name, _ddl in reversed(NEW_COLUMNS):
            if name in cols:
                batch_op.drop_column(name)
