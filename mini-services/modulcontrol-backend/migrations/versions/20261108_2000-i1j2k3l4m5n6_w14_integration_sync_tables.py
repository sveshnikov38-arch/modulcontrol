"""W14 Block E (R-12-059/060, R-08-047, R-12-070, R-08-051/R-12-051): таблицы
интеграционной синхронизации.

Требования реестра W14:
  R-12-059/060 (ТЗ 12.62-12.63): sync_mappings — entity mapping
    external_system/external_entity_type/external_id ↔ verno_entity_type/
    verno_entity_id + last_synced_at/sync_status + mapping_status/confidence
    (AI-assisted mapping: SUGGESTED→CONFIRMED человеком, ТЗ 12.64) +
    data_quality (ТЗ 12.65) + provenance (ТЗ 12.66).
  R-08-047 (ТЗ 8.52, 12.17/12.26): sync_conflicts — SYNC_CONFLICT + политика
    разрешения (SOURCE_PRIORITY/NEWEST_WINS/VERNO_WINS/EXTERNAL_WINS/MANUAL).
  R-12-070 (ТЗ 12.70): connector_state — sandbox-режим TEST/PRODUCTION,
    курсоры инкрементальной синхронизации (changed_since), лимиты коннектора.
  R-08-051/R-12-051 (ТЗ 8.56, 12.54): connector_credentials — OAuth2
    access/refresh tokens ТОЛЬКО шифрованными (Fernet), rotatable/revocable.

SQLite: новые таблицы создаются batch-семантикой alembic (create_table);
существующие установки, где таблицы уже созданы create_all из моделей,
пропускаются по inspector.has_table (идемпотентно). CHECK/индексы — по
образцу 0044.

Revision ID: i1j2k3l4m5n6
Revises: h0c1d2e3f4a5
Create Date: 2026-11-08 20:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "i1j2k3l4m5n6"
down_revision: Union[str, Sequence[str], None] = "h0c1d2e3f4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(conn, name: str) -> bool:
    insp = sa.inspect(conn)
    return bool(insp.dialect.has_table(conn, name)) if hasattr(insp.dialect, "has_table") \
        else name in insp.get_table_names()


def upgrade() -> None:
    conn = op.get_bind()

    if not _has_table(conn, "sync_mappings"):
        op.create_table(
            "sync_mappings",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("organization_id", sa.String(36), nullable=False, index=True),
            sa.Column("integration_id", sa.String(36),
                      sa.ForeignKey("integrations.id", ondelete="SET NULL"), index=True),
            sa.Column("connector_id", sa.String(64), index=True),
            sa.Column("external_system", sa.String(64), nullable=False, index=True),
            sa.Column("external_entity_type", sa.String(64), nullable=False),
            sa.Column("external_id", sa.String(128), nullable=False, index=True),
            sa.Column("verno_entity_type", sa.String(64), nullable=False),
            sa.Column("verno_entity_id", sa.String(64), nullable=False, index=True),
            sa.Column("sync_strategy", sa.String(16), nullable=False, server_default="SCHEDULED"),
            sa.Column("sync_direction", sa.String(16), nullable=False, server_default="INBOUND"),
            sa.Column("last_synced_at", sa.DateTime(), index=True),
            sa.Column("sync_status", sa.String(16), nullable=False, server_default="PENDING",
                      index=True),
            sa.Column("mapping_status", sa.String(16), nullable=False, server_default="CONFIRMED"),
            sa.Column("confidence", sa.Integer(), nullable=False, server_default="100"),
            sa.Column("suggested_by", sa.String(16)),
            sa.Column("data_quality", sa.String(16), nullable=False, server_default="UNKNOWN",
                      index=True),
            sa.Column("provenance", sa.JSON(), nullable=False),
            sa.Column("last_error", sa.Text()),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("organization_id", "external_system", "external_entity_type",
                                "external_id", name="uq_sync_mapping_external"),
            sa.UniqueConstraint("organization_id", "verno_entity_type", "verno_entity_id",
                                "external_system", name="uq_sync_mapping_verno"),
            sa.CheckConstraint("confidence >= 0 AND confidence <= 100", name="confidence_range"),
            sa.CheckConstraint("sync_status IN ('PENDING','SYNCED','ERROR','CONFLICT')",
                               name="sync_status_allowed"),
            sa.CheckConstraint("data_quality IN ('VALID','WARNING','INCOMPLETE','CONFLICT','UNKNOWN')",
                               name="data_quality_allowed"),
            sa.CheckConstraint("mapping_status IN ('SUGGESTED','CONFIRMED','REJECTED')",
                               name="mapping_status_allowed"),
        )
        # Дополнительные композитные индексы НЕ создаются: канон — модели
        # (index=True на колонках, см. ADR-0001 п.6 «нет вторых источников истины
        # схемы»), иначе from-zero дифф tests/migrations_apply_from_zero непуст.

    if not _has_table(conn, "sync_conflicts"):
        op.create_table(
            "sync_conflicts",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("organization_id", sa.String(36), nullable=False, index=True),
            sa.Column("integration_id", sa.String(36),
                      sa.ForeignKey("integrations.id", ondelete="SET NULL"), index=True),
            sa.Column("entity_type", sa.String(64), nullable=False, index=True),
            sa.Column("entity_id", sa.String(64), index=True),
            sa.Column("external_system", sa.String(64), nullable=False),
            sa.Column("external_entity_type", sa.String(64)),
            sa.Column("external_id", sa.String(128)),
            sa.Column("field_name", sa.String(128), nullable=False),
            sa.Column("verno_value", sa.JSON()),
            sa.Column("external_value", sa.JSON()),
            sa.Column("policy", sa.String(24), nullable=False, server_default="MANUAL"),
            sa.Column("resolution", sa.String(24), index=True),
            sa.Column("resolution_payload", sa.JSON()),
            sa.Column("resolved_by", sa.String(64)),
            sa.Column("resolved_at", sa.DateTime()),
            sa.Column("correlation_id", sa.String(64)),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.CheckConstraint("policy IN ('SOURCE_PRIORITY','NEWEST_WINS','VERNO_WINS',"
                               "'EXTERNAL_WINS','MANUAL')", name="conflict_policy_allowed"),
            sa.CheckConstraint("resolution IS NULL OR resolution IN ('USE_VERNO','USE_EXTERNAL',"
                               "'MERGE','MANUAL_REVIEW')", name="conflict_resolution_allowed"),
        )

    if not _has_table(conn, "connector_state"):
        op.create_table(
            "connector_state",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("organization_id", sa.String(36), nullable=False, index=True),
            sa.Column("integration_id", sa.String(36),
                      sa.ForeignKey("integrations.id", ondelete="CASCADE"), nullable=False,
                      index=True),
            sa.Column("mode", sa.String(16), nullable=False, server_default="TEST"),
            sa.Column("cursor", sa.JSON(), nullable=False),
            sa.Column("rate_limits", sa.JSON(), nullable=False),
            sa.Column("sandbox_configuration", sa.JSON(), nullable=False),
            sa.Column("last_health_at", sa.DateTime()),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("organization_id", "integration_id", name="uq_connector_state"),
            sa.CheckConstraint("mode IN ('TEST','PRODUCTION')", name="connector_mode_allowed"),
        )

    if not _has_table(conn, "connector_credentials"):
        op.create_table(
            "connector_credentials",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("organization_id", sa.String(36), nullable=False, index=True),
            sa.Column("integration_id", sa.String(36),
                      sa.ForeignKey("integrations.id", ondelete="CASCADE"), nullable=False,
                      index=True),
            sa.Column("kind", sa.String(24), nullable=False, server_default="OAUTH2"),
            sa.Column("access_token_encrypted", sa.Text()),
            sa.Column("refresh_token_encrypted", sa.Text()),
            sa.Column("token_type", sa.String(32)),
            sa.Column("scope", sa.String(512)),
            sa.Column("status", sa.String(16), nullable=False, server_default="ACTIVE",
                      index=True),
            sa.Column("expires_at", sa.DateTime(), index=True),
            sa.Column("rotated_at", sa.DateTime()),
            sa.Column("revoked_at", sa.DateTime()),
            sa.Column("provider_user", sa.String(255)),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.CheckConstraint("status IN ('ACTIVE','REVOKED','EXPIRED')",
                               name="credential_status_allowed"),
            sa.CheckConstraint("kind IN ('OAUTH2','API_KEY','BASIC')",
                               name="credential_kind_allowed"),
        )


def downgrade() -> None:
    """Downgrade: снять таблицы в порядке зависимостей."""
    for table in ("connector_credentials", "connector_state",
                  "sync_conflicts", "sync_mappings"):
        conn = op.get_bind()
        if _has_table(conn, table):
            op.drop_table(table)
