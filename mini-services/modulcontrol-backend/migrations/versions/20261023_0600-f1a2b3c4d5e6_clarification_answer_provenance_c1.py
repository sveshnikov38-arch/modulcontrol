"""P1-C1 (clarification-цикл): провенанс ответа + журнал применений к требованию.

Расширяющая миграция (ADR-0001): доказательный источник ответа клиента (ТЗ §7)
и применение ответа к каноническому требованию с историей до/после (ТЗ §5.4).

1) clarification_answers — аддитивные колонки провенанса:
   source_document_id / source_document_version_id (FK documents/document_versions,
   SET NULL — как в models), source_ref (внешняя ссылка: письмо/сообщение),
   dedup_key (идемпотентность повторной обработки). Выдумывать источник
   запрещено: без документа источник остаётся MANUAL (недостаток подтверждения
   виден честно). UNIQUE INDEX (organization_id, dedup_key) — тем же именем,
   что в модели (create_all) и лёгкой миграции: пути сходятся (SQLite-совместимо).

2) requirement_answer_applications — append-only журнал результатов обработки
   ответа (одна строка на пару ответ×требование, UNIQUE (answer_id, requirement_id)):
   статус APPLIED/PARTIAL/CONFLICT/SUPERSEDED/RECORDED, применённые поля, снимки
   требования/подбора/покрытия до-после, связанные сущности (КП), причина решения,
   reanalysis_job_id. Строки никогда не редактируются и не удаляются.

PG-совместимо (VARCHAR/JSON/FK), batch-режим для SQLite (env.py).
Down-скрипт обязателен (ADR-0001): удаляет таблицу, индекс и колонки.

Revision ID: f1a2b3c4d5e6
Revises: c9d0e1f2a3b4
Create Date: 2026-10-23
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'f1a2b3c4d5e6'
down_revision: Union[str, Sequence[str], None] = 'c9d0e1f2a3b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ANSWERS = 'clarification_answers'
APPLICATIONS = 'requirement_answer_applications'
NEW_COLUMNS = (
    ('source_document_id', 'VARCHAR(36)'),
    ('source_document_version_id', 'VARCHAR(36)'),
    ('source_ref', 'TEXT'),
    ('dedup_key', 'VARCHAR(64)'),
)
DEDUP_INDEX = 'ux_clarification_answers_org_dedup'


def _columns(bind, name: str) -> set[str]:
    return {c['name'] for c in sa.inspect(bind).get_columns(name)}


def _table_exists(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def upgrade() -> None:
    bind = op.get_bind()
    if _table_exists(bind, ANSWERS):  # существующая БД: аддитивные колонки + индекс + FK
        cols = _columns(bind, ANSWERS)
        for name, ddl in NEW_COLUMNS:
            if name not in cols:  # идемпотентность (легаси-путь мог добавить раньше)
                sa_type = sa.Text() if ddl == 'TEXT' else sa.String(length=36 if name != 'dedup_key' else 64)
                with op.batch_alter_table(ANSWERS) as batch_op:
                    batch_op.add_column(sa.Column(name, sa_type, nullable=True))
        idx = {i['name'] for i in sa.inspect(bind).get_indexes(ANSWERS)}
        if DEDUP_INDEX not in idx:
            with op.batch_alter_table(ANSWERS) as batch_op:
                batch_op.create_index(DEDUP_INDEX, ['organization_id', 'dedup_key'], unique=True)
        # FK провенанса — детерминированные имена как в моделях (naming_convention)
        fks = {fk['name'] for fk in sa.inspect(bind).get_foreign_keys(ANSWERS)}
        for col, reftable in (('source_document_id', 'documents'),
                              ('source_document_version_id', 'document_versions')):
            fk_name = f'fk_{ANSWERS}_{col}_{reftable}'
            if fk_name not in fks:
                with op.batch_alter_table(ANSWERS) as batch_op:
                    batch_op.create_foreign_key(
                        fk_name, reftable, [col], ['id'], ondelete='SET NULL')
    if not _table_exists(bind, APPLICATIONS):
        op.create_table(
            APPLICATIONS,
            sa.Column('id', sa.String(length=36), nullable=False),
            sa.Column('organization_id', sa.String(length=36), nullable=False),
            sa.Column('clarification_id', sa.String(length=36), nullable=False),
            sa.Column('answer_id', sa.String(length=36), nullable=False),
            sa.Column('requirement_id', sa.String(length=36), nullable=False),
            sa.Column('status', sa.String(length=32), nullable=False, server_default='RECORDED'),
            sa.Column('applied_fields', sa.JSON(), nullable=False),
            sa.Column('requirement_before', sa.JSON(), nullable=False),
            sa.Column('requirement_after', sa.JSON(), nullable=False),
            sa.Column('matching_before', sa.JSON(), nullable=False),
            sa.Column('matching_after', sa.JSON(), nullable=False),
            sa.Column('coverage_before', sa.JSON(), nullable=False),
            sa.Column('coverage_after', sa.JSON(), nullable=False),
            sa.Column('affected_refs', sa.JSON(), nullable=False),
            sa.Column('reason', sa.Text(), nullable=True),
            sa.Column('reanalysis_job_id', sa.String(length=36), nullable=True),
            sa.Column('applied_by', sa.String(length=36), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(['clarification_id'], ['clarification_requests.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['answer_id'], ['clarification_answers.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['requirement_id'], ['requirements.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['applied_by'], ['users.id'], ondelete='SET NULL'),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('answer_id', 'requirement_id', name='uq_answer_application'),
        )
        op.create_index('ix_requirement_answer_applications_clarification_id', APPLICATIONS, ['clarification_id'])
        op.create_index('ix_requirement_answer_applications_answer_id', APPLICATIONS, ['answer_id'])
        op.create_index('ix_requirement_answer_applications_requirement_id', APPLICATIONS, ['requirement_id'])
        op.create_index('ix_requirement_answer_applications_status', APPLICATIONS, ['status'])
        op.create_index('ix_requirement_answer_applications_organization_id', APPLICATIONS, ['organization_id'])


def downgrade() -> None:
    bind = op.get_bind()
    if _table_exists(bind, APPLICATIONS):
        op.drop_table(APPLICATIONS)
    if not _table_exists(bind, ANSWERS):
        return
    idx = {i['name'] for i in sa.inspect(bind).get_indexes(ANSWERS)}
    if DEDUP_INDEX in idx:
        with op.batch_alter_table(ANSWERS) as batch_op:
            batch_op.drop_index(DEDUP_INDEX)
    fks = {fk['name'] for fk in sa.inspect(bind).get_foreign_keys(ANSWERS)}
    for col, reftable in (('source_document_version_id', 'document_versions'),
                          ('source_document_id', 'documents')):
        fk_name = f'fk_{ANSWERS}_{col}_{reftable}'
        if fk_name in fks:
            with op.batch_alter_table(ANSWERS) as batch_op:
                batch_op.drop_constraint(fk_name, type_='foreignkey')
    cols = _columns(bind, ANSWERS)
    for name, _ddl in reversed(NEW_COLUMNS):
        if name in cols:
            with op.batch_alter_table(ANSWERS) as batch_op:
                batch_op.drop_column(name)
