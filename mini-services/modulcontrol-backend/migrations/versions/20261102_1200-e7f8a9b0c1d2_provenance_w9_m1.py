"""W9 M1 (W1, 2026-11-02): document provenance core — dual-axis model + append-only audit.

Additive columns on document_versions (Addendum R2 §2.1, §3):
  - provenance        — ORIGINAL | SYNTHETIC_DEMO | PLACEHOLDER_BACKFILL | UNKNOWN (NULL = UNKNOWN);
                        происхождение записи; изменения только через record_transition() (§3.2).
  - file_state        — NOT_PROVIDED | NOT_VERIFIED | VERIFIED | FILE_MISSING | FILE_CORRUPTED;
                        физическая реальность на последнюю проверку. NOT NULL, default NOT_VERIFIED —
                        существующие строки честно стартуют как «не проверенные» (W8-backfill —
                        отдельное решение владельца, вне M1).
  - verified_at       — момент последней успешной/провальной сверки (UTC).
  - verified_sha256   — фактический SHA-256 на последней сверке (может ≠ sha256 при FILE_CORRUPTED).
  - verified_source   — UPLOAD | DOWNLOAD | RECONCILIATION | ON_DEMAND (§2.2).
  - provenance_basis  — JSON: {kind, summary, evidence_refs} — основание классификации (§3.1).

Append-only гарантия истории provenance (R2 §3.8): SQLite-триггеры на audit_logs
запрещают UPDATE/DELETE (RAISE ABORT). Raw SQL вне autogenerate; down-миграция
удаляет триггеры. Семантика audit_logs самой по себе недостаточна (конвенциональна)
— техническое ограничение вводится именно здесь (решение ворот, R2 §3.11).

Строго additive: никаких изменений существующих колонок/данных; batch mode —
применимо к существующей SQLite-БД без пересоздания таблиц (образец —
20261027_1500-d1e2f3a4b5c6_inbox_autosync_w8.py).

Revision ID: e7f8a9b0c1d2
Revises: d1e2f3a4b5c6
Create Date: 2026-11-02
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'e7f8a9b0c1d2'
down_revision: Union[str, Sequence[str], None] = 'd1e2f3a4b5c6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_AUDIT_APPEND_ONLY_TRIGGERS: tuple[tuple[str, str], ...] = (
    ("audit_logs_no_update",
     "CREATE TRIGGER audit_logs_no_update BEFORE UPDATE ON audit_logs\n"
     "BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;"),
    ("audit_logs_no_delete",
     "CREATE TRIGGER audit_logs_no_delete BEFORE DELETE ON audit_logs\n"
     "BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;"),
)

_NEW_COLUMNS: tuple[sa.Column, ...] = (
    sa.Column('provenance', sa.String(length=32), nullable=True),
    sa.Column('file_state', sa.String(length=32), nullable=False, server_default='NOT_VERIFIED'),
    sa.Column('verified_at', sa.DateTime(), nullable=True),
    sa.Column('verified_sha256', sa.String(length=64), nullable=True),
    sa.Column('verified_source', sa.String(length=16), nullable=True),
    sa.Column('provenance_basis', sa.JSON().with_variant(
        sa.JSON(), 'postgresql'), nullable=True),
)


def _columns(bind, name: str) -> set[str]:
    return {c['name'] for c in sa.inspect(bind).get_columns(name)}


def _table_exists(bind, name: str) -> bool:
    return name in sa.inspect(bind).get_table_names()


def _triggers(bind) -> set[str]:
    # W17: запрос sqlite_master специфичен для SQLite; на PostgreSQL — pg_trigger
    # (внутренние триггеры исключаются). Сам DDL append-only триггеров
    # (RAISE(ABORT)) — SQLite-специфичный синтаксис, применяется только там.
    if bind.dialect.name == "postgresql":
        rows = bind.execute(sa.text(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")).fetchall()
    else:
        rows = bind.execute(sa.text(
            "SELECT name FROM sqlite_master WHERE type='trigger'")).fetchall()
    return {r[0] for r in rows}


def upgrade() -> None:
    bind = op.get_bind()
    if _table_exists(bind, "document_versions"):
        existing = _columns(bind, "document_versions")
        for column in _NEW_COLUMNS:
            if column.name not in existing:
                with op.batch_alter_table("document_versions") as batch_op:
                    batch_op.add_column(column.copy())
    # R2 §3.8: append-only триггеры (idempotent — re-run безопасен).
    # W17: DDL — SQLite-специфичный синтаксис (BEGIN SELECT RAISE(ABORT) END);
    # на PostgreSQL не применяется (guard по dialect).
    if bind.dialect.name == "sqlite" and _table_exists(bind, "audit_logs"):
        present = _triggers(bind)
        for name, ddl in _AUDIT_APPEND_ONLY_TRIGGERS:
            if name not in present:
                bind.execute(sa.text(ddl))


def downgrade() -> None:
    bind = op.get_bind()
    present = _triggers(bind)
    for name, _ddl in _AUDIT_APPEND_ONLY_TRIGGERS:
        if name in present:
            bind.execute(sa.text(f"DROP TRIGGER IF EXISTS {name}"))
    if _table_exists(bind, "document_versions"):
        existing = _columns(bind, "document_versions")
        for column in reversed(_NEW_COLUMNS):
            if column.name in existing:
                with op.batch_alter_table("document_versions") as batch_op:
                    batch_op.drop_column(column.name)
