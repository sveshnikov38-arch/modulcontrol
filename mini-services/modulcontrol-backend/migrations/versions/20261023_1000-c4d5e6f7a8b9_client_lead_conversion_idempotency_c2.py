"""P1-C2 (дедупликация контрагентов): идемпотентность конверсии лида.

Расширяющая миграция (ADR-0001): roadmap C-2 кр.3 «конверсия лида не создаёт
дубликат клиента» + GAP-007 «конверсия лида (WON→client) с проверкой
существующего».

clients — аддитивная колонка converted_from_lead_id (VARCHAR(64), NULL):
единственный писатель — lead_conversion_service; связка «лид → порождённый
клиент» теперь отдельной колонкой (раньше — только в metadata JSON),
идемпотентность повторной конверсии читается по колонке без разбора JSON.
UNIQUE INDEX ux_clients_converted_from_lead (тем же именем, что в модели —
create_all и миграция сходятся; SQLite-совместимо): второй клиент на один
лид невозможен на уровне БД даже при гонке двух WON-переходов; NULL
допускается многократно (SQLite/PG: NULL различимы) — обычные карточки
не ограничены, допустимые повторения реквизитов не запрещаются (жёсткие
уникальные ограничения на ИНН/телефон/email «по политике» — открытое
решение владельца, НЕ вводятся).

Бэкфилл: из metadata JSON (json_extract) — исторические конверсии получают
колонку; дубликатов в живой БД нет (проверено перед миграцией: 49 конверсий,
0 конфликтов). Если конфликт всё же обнаружится, создание UNIQUE-индекса
падает ГРОМКО (fail-loud): молчаливый пропуск конфликтующих строк скрыл бы
двойные конверсии; данные не удаляются и не изменяются — владелец получает
точную картину и решает сам.

PG-совместимо (VARCHAR/JSON), batch-режим для SQLite (env.py).
Down-скрипт обязателен (ADR-0001): удаляет индекс и колонку.

Revision ID: c4d5e6f7a8b9
Revises: b3c4d5e6f7a8
Create Date: 2026-10-23
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'c4d5e6f7a8b9'
down_revision: Union[str, Sequence[str], None] = 'b3c4d5e6f7a8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CLIENTS = 'clients'
NEW_COLUMN = ('converted_from_lead_id', sa.String(length=64))
UNIQUE_INDEX = 'ux_clients_converted_from_lead'


def _columns(bind, name: str) -> set[str]:
    return {c['name'] for c in sa.inspect(bind).get_columns(name)}


def _table_exists(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def upgrade() -> None:
    bind = op.get_bind()
    if not _table_exists(bind, CLIENTS):
        return
    cols = _columns(bind, CLIENTS)
    if NEW_COLUMN[0] not in cols:
        with op.batch_alter_table(CLIENTS) as batch_op:
            batch_op.add_column(sa.Column(NEW_COLUMN[0], NEW_COLUMN[1], nullable=True))
    # Бэкфилл из metadata JSON (исторические конверсии): конфликтующие строки
    # не перезаписываются и не удаляются — история сохраняется.
    dialect = bind.dialect.name
    if dialect == 'sqlite':
        bind.execute(sa.text(
            f"UPDATE {CLIENTS} SET converted_from_lead_id = "
            f"json_extract(metadata, '$.converted_from_lead') "
            f"WHERE converted_from_lead_id IS NULL AND "
            f"json_extract(metadata, '$.converted_from_lead') IS NOT NULL"))
    elif dialect == 'postgresql':
        bind.execute(sa.text(
            f"UPDATE {CLIENTS} SET converted_from_lead_id = "
            f"metadata->>'converted_from_lead' "
            f"WHERE converted_from_lead_id IS NULL AND "
            f"metadata->>'converted_from_lead' IS NOT NULL"))
    idx = {i['name'] for i in sa.inspect(bind).get_indexes(CLIENTS)}
    if UNIQUE_INDEX not in idx:
        with op.batch_alter_table(CLIENTS) as batch_op:
            batch_op.create_index(UNIQUE_INDEX, [NEW_COLUMN[0]], unique=True)


def downgrade() -> None:
    bind = op.get_bind()
    if not _table_exists(bind, CLIENTS):
        return
    idx = {i['name'] for i in sa.inspect(bind).get_indexes(CLIENTS)}
    if UNIQUE_INDEX in idx:
        with op.batch_alter_table(CLIENTS) as batch_op:
            batch_op.drop_index(UNIQUE_INDEX)
    cols = _columns(bind, CLIENTS)
    if NEW_COLUMN[0] in cols:
        with op.batch_alter_table(CLIENTS) as batch_op:
            batch_op.drop_column(NEW_COLUMN[0])
