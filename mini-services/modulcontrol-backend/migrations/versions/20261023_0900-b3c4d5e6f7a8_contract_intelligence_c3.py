"""P1-C3 (договорной контур): версии договоров, Contract Intelligence, Contract Deviations.

Расширяющая миграция (ADR-0001): REQ-120 (contract_versions живут, запрет
переписывания), REQ-055 (Contract Intelligence), REQ-056 (Contract Deviation).

1) contract_versions — аддитивные колонки (таблица существовала, была пустой):
   snapshot (JSON — снимок VERSIONED-условий), change_note (TEXT), source
   (VARCHAR(32): CREATE|PATCH|FROM_QUOTE|DOCUMENT) + UNIQUE (contract_id,
   version_number) — корректная последовательность версий защищена на уровне БД
   (гонка параллельных изменений отклоняется, как у document_versions C-9-R1).

2) contract_intelligence_runs — append-only история прогонов сверки
   (договор ↔ утверждённое КП): mode, полный результат (JSON), счётчик
   отклонений. Изменение исходного документа не «молча обновляет» прошлый
   результат — свежесть по created_at последнего прогона.

3) contract_deviations — отклонения (REQ-056): параметр (10 параметров
   сверки), тип, обе стороны значения + источники каждого (expected_ref/
   actual_ref), предполагаемое финансовое влияние (НЕ проводка), уверенность,
   статус REVIEW_REQUIRED → RESOLVED | SUPERSEDED, решение (decision/note/
   resolved_by/resolved_at), fingerprint. Частичный УНИКАЛЬНЫЙ индекс
   (contract_id, fingerprint) WHERE status='REVIEW_REQUIRED' — повторный
   прогон не создаёт дубликатов открытых отклонений (SQLite-совместимо;
   история RESOLVED не ограничивается).

PG-совместимо (VARCHAR/JSON/FK), batch-режим для SQLite (env.py).
Down-скрипт обязателен (ADR-0001): удаляет таблицы, индексы и колонки.

Revision ID: b3c4d5e6f7a8
Revises: f1a2b3c4d5e6
Create Date: 2026-10-23
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'b3c4d5e6f7a8'
down_revision: Union[str, Sequence[str], None] = 'f1a2b3c4d5e6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

VERSIONS = 'contract_versions'
RUNS = 'contract_intelligence_runs'
DEVIATIONS = 'contract_deviations'

NEW_COLUMNS = (
    ('snapshot', sa.JSON()),
    ('change_note', sa.Text()),
    ('source', sa.String(length=32)),
)


def _columns(bind, name: str) -> set[str]:
    return {c['name'] for c in sa.inspect(bind).get_columns(name)}


def _table_exists(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def _indexes(bind, name: str) -> set[str]:
    return {i['name'] for i in sa.inspect(bind).get_indexes(name)}


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    # 1) contract_versions: колонки + уникальность последовательности версий
    if _table_exists(bind, VERSIONS):
        cols = _columns(bind, VERSIONS)
        for name, sa_type in NEW_COLUMNS:
            if name not in cols:
                with op.batch_alter_table(VERSIONS) as batch_op:
                    batch_op.add_column(sa.Column(name, sa_type, nullable=True))
        if 'uq_contract_version_number' not in _indexes(bind, VERSIONS):
            with op.batch_alter_table(VERSIONS) as batch_op:
                batch_op.create_unique_constraint(
                    'uq_contract_version_number', ['contract_id', 'version_number'])

    # 2) contract_intelligence_runs — новая таблица (create_all её уже создал
    # на свежих БД; здесь — для существующих)
    if not _table_exists(bind, RUNS):
        op.create_table(
            RUNS,
            sa.Column('id', sa.String(length=36), primary_key=True),
            sa.Column('organization_id', sa.String(length=36), nullable=False),
            sa.Column('contract_id', sa.String(length=36),
                      sa.ForeignKey('contracts.id', ondelete='CASCADE'), nullable=False),
            sa.Column('quote_version_id', sa.String(length=36),
                      sa.ForeignKey('quote_versions.id', ondelete='SET NULL'), nullable=True),
            sa.Column('mode', sa.String(length=24), nullable=False),
            sa.Column('result', sa.JSON(), nullable=False),
            sa.Column('deviations_found', sa.Integer(), nullable=False),
            sa.Column('created_by', sa.String(length=36),
                      sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
        )
        op.create_index('ix_contract_intelligence_runs_contract_id', RUNS, ['contract_id'])

    # 3) contract_deviations — новая таблица + частичный уникальный индекс
    if not _table_exists(bind, DEVIATIONS):
        op.create_table(
            DEVIATIONS,
            sa.Column('id', sa.String(length=36), primary_key=True),
            sa.Column('organization_id', sa.String(length=36), nullable=False),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.Column('contract_id', sa.String(length=36),
                      sa.ForeignKey('contracts.id', ondelete='CASCADE'), nullable=False),
            sa.Column('contract_version_id', sa.String(length=36),
                      sa.ForeignKey('contract_versions.id', ondelete='SET NULL'), nullable=True),
            sa.Column('run_id', sa.String(length=36),
                      sa.ForeignKey('contract_intelligence_runs.id', ondelete='SET NULL'), nullable=True),
            sa.Column('quote_version_id', sa.String(length=36),
                      sa.ForeignKey('quote_versions.id', ondelete='SET NULL'), nullable=True),
            sa.Column('quote_item_id', sa.String(length=36),
                      sa.ForeignKey('quote_items.id', ondelete='SET NULL'), nullable=True),
            sa.Column('document_id', sa.String(length=36),
                      sa.ForeignKey('documents.id', ondelete='SET NULL'), nullable=True),
            sa.Column('document_version_id', sa.String(length=36),
                      sa.ForeignKey('document_versions.id', ondelete='SET NULL'), nullable=True),
            sa.Column('parameter', sa.String(length=32), nullable=False),
            sa.Column('deviation_type', sa.String(length=48), nullable=False),
            sa.Column('expected_value', sa.JSON(), nullable=True),
            sa.Column('actual_value', sa.JSON(), nullable=True),
            sa.Column('expected_ref', sa.JSON(), nullable=True),
            sa.Column('actual_ref', sa.JSON(), nullable=True),
            sa.Column('unit', sa.String(length=16), nullable=True),
            sa.Column('currency', sa.String(length=8), nullable=True),
            sa.Column('estimated_impact', sa.Numeric(18, 2), nullable=True),
            sa.Column('impact_currency', sa.String(length=8), nullable=True),
            sa.Column('impact_note', sa.Text(), nullable=True),
            sa.Column('confidence', sa.Numeric(5, 4), nullable=True),
            sa.Column('status', sa.String(length=24), nullable=False),
            sa.Column('resolution_decision', sa.String(length=32), nullable=True),
            sa.Column('resolution_note', sa.Text(), nullable=True),
            sa.Column('resolved_by', sa.String(length=36),
                      sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
            sa.Column('resolved_at', sa.DateTime(), nullable=True),
            sa.Column('fingerprint', sa.String(length=64), nullable=True),
        )
        op.create_index('ix_contract_deviations_contract_id', DEVIATIONS, ['contract_id'])
        op.create_index('ix_contract_deviations_parameter', DEVIATIONS, ['parameter'])
        op.create_index('ix_contract_deviations_status', DEVIATIONS, ['status'])
        op.create_index('ix_contract_deviations_fingerprint', DEVIATIONS, ['fingerprint'])
    # Частичный уникальный индекс (SQLite: частичные индексы поддерживаются;
    # для PG тот же DDL валиден). Идемпотентно по имени.
    if _table_exists(bind, DEVIATIONS) and \
            'ux_contract_deviations_open_fp' not in _indexes(bind, DEVIATIONS):
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_deviations_open_fp "
            f"ON {DEVIATIONS} (contract_id, fingerprint) WHERE status = 'REVIEW_REQUIRED'")


def downgrade() -> None:
    bind = op.get_bind()
    if _table_exists(bind, DEVIATIONS):
        idx = _indexes(bind, DEVIATIONS)
        if 'ux_contract_deviations_open_fp' in idx:
            op.execute("DROP INDEX IF EXISTS ux_contract_deviations_open_fp")
        op.drop_table(DEVIATIONS)
    if _table_exists(bind, RUNS):
        op.drop_table(RUNS)
    if _table_exists(bind, VERSIONS):
        cols = _columns(bind, VERSIONS)
        with op.batch_alter_table(VERSIONS) as batch_op:
            if 'uq_contract_version_number' in _indexes(bind, VERSIONS):
                batch_op.drop_constraint('uq_contract_version_number', type_='unique')
            for name, _t in reversed(NEW_COLUMNS):
                if name in cols:
                    batch_op.drop_column(name)
