"""Интеграции, уведомления, импорт/экспорт, email, тарифы (ТЗ 4.42, 4.54, 9.83-9.87, Part 12)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, Timestamps, UUIDPk, utcnow
from app.models.types import JsonType, Money


class Notification(UUIDPk, OrgMixin, Base):
    """In-app уведомления (ТЗ 52 ч.2, 4.42, 9.83)."""
    __tablename__ = "notifications"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(48))  # CRITICAL_ISSUE|SHORTAGE|BUDGET_EXCEEDED|APPROVAL|NEW_RFQ|MARGIN|DEADLINE|AI
    severity: Mapped[str] = mapped_column(String(16), default="INFO")  # CRITICAL|WARNING|ACTION|INFO (ТЗ 6.42)
    title: Mapped[str] = mapped_column(String(255))
    message: Mapped[str | None] = mapped_column(Text)
    entity_type: Mapped[str | None] = mapped_column(String(32), index=True)
    entity_id: Mapped[str | None] = mapped_column(String(64), index=True)
    priority: Mapped[str] = mapped_column(String(16), default="NORMAL")
    read_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


class NotificationChannel(UUIDPk, OrgMixin, Timestamps, Base):
    """Каналы: IN_APP сейчас; EMAIL/TELEGRAM/WEBHOOK — адаптеры (ТЗ 52 ч.2, 9.84, 6.43)."""
    __tablename__ = "notification_channels"
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(32))  # IN_APP|EMAIL|TELEGRAM|WEBHOOK
    configuration: Mapped[dict] = mapped_column(JsonType, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")
    categories: Mapped[list] = mapped_column(JsonType, default=list)  # Critical Issues, Procurement, Finance, Approvals, AI, Deadlines, Documents


class NotificationDelivery(UUIDPk, OrgMixin, Timestamps, Base):
    """Журнал доставок уведомлений по внешним каналам (H-5, ТЗ 52 ч.1/ч.2).

    Один канал × одна попытка отправки = одна запись. Статус честный:
    SENT / FAILED (с ошибкой) / SKIPPED (канал не настроен — внешние
    credentials отсутствуют; успех не имитируется). in-app уведомления
    (notifications) в журнал не пишутся — их фактом является сама запись.
    """
    __tablename__ = "notification_deliveries"
    channel_id: Mapped[str] = mapped_column(
        ForeignKey("notification_channels.id", ondelete="CASCADE"), index=True)
    notification_type: Mapped[str] = mapped_column(String(48), index=True)
    severity: Mapped[str] = mapped_column(String(16), default="INFO")
    title: Mapped[str] = mapped_column(String(255))
    entity_type: Mapped[str | None] = mapped_column(String(32), index=True)
    entity_id: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True)  # SENT|FAILED|SKIPPED
    error: Mapped[str | None] = mapped_column(Text)


class Integration(UUIDPk, OrgMixin, Timestamps, Base):
    """Реестр интеграций (ТЗ 8.32, 9.85, 12.x)."""
    __tablename__ = "integrations"
    provider: Mapped[str] = mapped_column(String(64))  # email_imap | crm | erp_1c | warehouse | supplier_api | telegram
    integration_type: Mapped[str] = mapped_column(String(32))  # EMAIL|CRM|ERP|WAREHOUSE|SUPPLIER|MESSAGING|STORAGE
    name: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="DISCONNECTED")  # CONNECTED|DEGRADED|ERROR|DISCONNECTED|AUTH_ERROR|RATE_LIMITED (14.54)
    configuration: Mapped[dict] = mapped_column(JsonType, default=dict)  # без секретов
    credentials_reference: Mapped[str | None] = mapped_column(String(255))  # ссылка на secret, не plaintext (ТЗ 8.49, 12.53)
    credentials_encrypted: Mapped[str | None] = mapped_column(Text)  # Fernet-шифрованные секреты (токены, пароли)
    sync_direction: Mapped[str] = mapped_column(String(16), default="INBOUND")  # INBOUND|OUTBOUND|BIDIRECTIONAL (12.18)
    sync_strategy: Mapped[str] = mapped_column(String(16), default="SCHEDULED")  # WEBHOOK|INCREMENTAL|SCHEDULED|FULL
    last_sync_at: Mapped[datetime | None] = mapped_column(default=None)
    last_error: Mapped[str | None] = mapped_column(Text)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    health: Mapped[str] = mapped_column(String(16), default="UNKNOWN")  # CONNECTED|WARNING|ERROR|DISCONNECTED (8.50)
    freshness_minutes: Mapped[int] = mapped_column(Integer, default=15)  # допустимый срок данных (ТЗ 12.86)
    # MASTER SPEC W8: авто-синхронизация по расписанию (минуты; NULL = выкл).
    # Планировщик ставит Job integration.sync, когда данные stale; ручной sync
    # остаётся доступным. Ошибки не рушат расписание (честный ERROR-статус).
    auto_sync_minutes: Mapped[int | None] = mapped_column(Integer, default=None)
    is_sandbox: Mapped[bool] = mapped_column(Boolean, default=False)  # sandbox-режим (ТЗ 12.70)


class IntegrationEvent(UUIDPk, OrgMixin, Base):
    """Лог обменов: без секретов (ТЗ 8.53, 9.86, 12.82)."""
    __tablename__ = "integration_events"
    integration_id: Mapped[str] = mapped_column(ForeignKey("integrations.id", ondelete="CASCADE"), index=True)
    direction: Mapped[str] = mapped_column(String(8))  # IN | OUT
    event_type: Mapped[str] = mapped_column(String(64))
    external_id: Mapped[str | None] = mapped_column(String(128), index=True)
    status: Mapped[str] = mapped_column(String(16), default="PENDING")  # PENDING|PROCESSED|FAILED|RETRYING
    payload_hash: Mapped[str | None] = mapped_column(String(64))
    retries: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    request_metadata: Mapped[dict | None] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    processed_at: Mapped[datetime | None] = mapped_column(default=None)


class WebhookEndpoint(UUIDPk, OrgMixin, Timestamps, Base):
    """Исходящие webhook endpoints (ТЗ 5.54, 9.87)."""
    __tablename__ = "webhook_endpoints"
    url: Mapped[str] = mapped_column(String(512))
    secret_reference: Mapped[str | None] = mapped_column(String(255))
    # W1-1/GAP-066: колонка добавлена в модель — код давно пишет/читает её
    # напрямую (services/webhooks.py:124, api/v1/integrations.py:241,312),
    # а в схему она попадала только через core/migrations.py ALTER (дрейф модели).
    secret_encrypted: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")
    events: Mapped[list] = mapped_column(JsonType, default=list)  # подписка на типы событий
    description: Mapped[str | None] = mapped_column(String(255))


class WebhookDelivery(UUIDPk, OrgMixin, Base):
    """Доставки webhook: QUEUED..DEAD с retry 1m/5m/15m/1h/6h (ТЗ 8.40-8.41, 12.44-12.45)."""
    __tablename__ = "webhook_deliveries"
    endpoint_id: Mapped[str] = mapped_column(ForeignKey("webhook_endpoints.id", ondelete="CASCADE"), index=True)
    event_id: Mapped[str] = mapped_column(String(64), index=True)
    event_type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JsonType, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="QUEUED")  # QUEUED|SENT|DELIVERED|FAILED|RETRYING|DEAD
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    response_code: Mapped[int | None] = mapped_column(Integer)
    last_attempt_at: Mapped[datetime | None] = mapped_column(default=None)
    next_retry_at: Mapped[datetime | None] = mapped_column(default=None)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class EmailMessage(UUIDPk, OrgMixin, Timestamps, Base):
    """InboundMessage: единая модель письма (ТЗ 8.23, 12.10)."""
    __tablename__ = "email_messages"
    direction: Mapped[str] = mapped_column(String(8), default="IN")
    external_id: Mapped[str | None] = mapped_column(String(255), index=True)
    thread_id: Mapped[str | None] = mapped_column(String(255), index=True)
    sender: Mapped[str | None] = mapped_column(String(255))
    recipients: Mapped[list | None] = mapped_column(JsonType)
    subject: Mapped[str | None] = mapped_column(String(512))
    body_text: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str | None] = mapped_column(String(64), index=True)  # дедупликация (ТЗ 12.14)
    classification: Mapped[dict | None] = mapped_column(JsonType)  # RFQ|SUPPLIER_RESPONSE|CLIENT_MESSAGE|... (8.24)
    entity_type: Mapped[str | None] = mapped_column(String(32), index=True)  # привязка к RFQ/клиенту
    entity_id: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="RECEIVED")  # RECEIVED|PROCESSED|DRAFT|APPROVAL|SENT|FAILED (8.27, 12.15)
    draft_text: Mapped[str | None] = mapped_column(Text)
    approved_by: Mapped[str | None] = mapped_column(String(64))
    sent_at: Mapped[datetime | None] = mapped_column(default=None)


class ImportJob(UUIDPk, OrgMixin, Timestamps, Base):
    """Import Engine: STAGING→VALIDATION→PREVIEW→CONFIRM→IMPORT (ТЗ 5.53, 8.42-8.44, 12.34-12.37)."""
    __tablename__ = "imports"
    import_type: Mapped[str] = mapped_column(String(32))  # EQUIPMENT | RFQ_ITEMS | SUPPLIER_PRICES | CLIENTS
    status: Mapped[str] = mapped_column(String(32), default="STAGING")  # STAGING|VALIDATED|CONFIRMED|IMPORTED|FAILED
    source: Mapped[str] = mapped_column(String(32), default="XLSX")  # XLSX|CSV|JSON
    file_name: Mapped[str | None] = mapped_column(String(255))
    storage_key: Mapped[str | None] = mapped_column(String(512))
    mapping: Mapped[dict | None] = mapped_column(JsonType)  # column mapping, подтверждается пользователем (12.35)
    stats: Mapped[dict | None] = mapped_column(JsonType)  # valid/warnings/errors/duplicates (8.44)
    rows: Mapped[list | None] = mapped_column(JsonType)  # staging rows
    error_report: Mapped[list | None] = mapped_column(JsonType)
    created_by: Mapped[str | None] = mapped_column(String(64))
    confirmed_at: Mapped[datetime | None] = mapped_column(default=None)


class SyncMapping(UUIDPk, OrgMixin, Timestamps, Base):
    """Entity Mapping: внешняя сущность ↔ VERNO (ТЗ 12.62-12.63, R-12-059/060).

    Каждая синхронизированная запись хранит external_system/external_entity_type/
    external_id/verno_entity_id/last_synced_at/sync_status (ТЗ 12.62) плюс
    mapping-статус и confidence (ТЗ 12.63), качество данных (ТЗ 12.65) и
    provenance (ТЗ 12.66). Mapping-таблица едина для всех коннекторов.
    """
    __tablename__ = "sync_mappings"
    __table_args__ = (
        UniqueConstraint("organization_id", "external_system", "external_entity_type",
                         "external_id", name="uq_sync_mapping_external"),
        UniqueConstraint("organization_id", "verno_entity_type", "verno_entity_id",
                         "external_system", name="uq_sync_mapping_verno"),
    )
    integration_id: Mapped[str | None] = mapped_column(
        ForeignKey("integrations.id", ondelete="SET NULL"), index=True)
    connector_id: Mapped[str | None] = mapped_column(String(64), index=True)  # SDK-коннектор
    external_system: Mapped[str] = mapped_column(String(64), index=True)      # 1C | CRM | ERP | WAREHOUSE...
    external_entity_type: Mapped[str] = mapped_column(String(64))
    external_id: Mapped[str] = mapped_column(String(128), index=True)
    verno_entity_type: Mapped[str] = mapped_column(String(64))                 # client | lead | equipment | purchase_order...
    verno_entity_id: Mapped[str] = mapped_column(String(64), index=True)
    sync_strategy: Mapped[str] = mapped_column(String(16), default="SCHEDULED")  # WEBHOOK|INCREMENTAL|SCHEDULED|FULL (12.60)
    sync_direction: Mapped[str] = mapped_column(String(16), default="INBOUND")   # INBOUND|OUTBOUND|BIDIRECTIONAL (12.18)
    last_synced_at: Mapped[datetime | None] = mapped_column(default=None, index=True)
    sync_status: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)  # PENDING|SYNCED|ERROR|CONFLICT
    mapping_status: Mapped[str] = mapped_column(String(16), default="CONFIRMED")  # SUGGESTED|CONFIRMED|REJECTED (12.63-12.64)
    confidence: Mapped[int] = mapped_column(Integer, default=100)                 # 0..100, AI-маппинг < 100 до подтверждения
    suggested_by: Mapped[str | None] = mapped_column(String(16))                  # AI | HUMAN (12.64: AI предлагает — человек подтверждает)
    data_quality: Mapped[str] = mapped_column(String(16), default="UNKNOWN", index=True)  # VALID|WARNING|INCOMPLETE|CONFLICT|UNKNOWN (12.65)
    provenance: Mapped[dict] = mapped_column(JsonType, default=dict)  # source_system/source_record_id/source_timestamp/sync_timestamp/connector_version (12.66)
    last_error: Mapped[str | None] = mapped_column(Text)


class SyncConflict(UUIDPk, OrgMixin, Timestamps, Base):
    """SYNC_CONFLICT: расхождение VERNO ↔ внешний источник (ТЗ 12.17, 8.52, 12.26).

    VERNO не выбирает значение молча: конфликт фиксируется записью и
    разрешается политикой (source priority / newest wins / manual queue) —
    R-08-047. Решение аудируется (ТЗ 12.18).
    """
    __tablename__ = "sync_conflicts"
    integration_id: Mapped[str | None] = mapped_column(
        ForeignKey("integrations.id", ondelete="SET NULL"), index=True)
    entity_type: Mapped[str] = mapped_column(String(64), index=True)
    entity_id: Mapped[str | None] = mapped_column(String(64), index=True)
    external_system: Mapped[str] = mapped_column(String(64))
    external_entity_type: Mapped[str | None] = mapped_column(String(64))
    external_id: Mapped[str | None] = mapped_column(String(128))
    field_name: Mapped[str] = mapped_column(String(128))                  # quantity | price | name...
    verno_value: Mapped[dict | None] = mapped_column(JsonType)            # {value, recorded_at, source}
    external_value: Mapped[dict | None] = mapped_column(JsonType)
    policy: Mapped[str] = mapped_column(String(24), default="MANUAL")     # SOURCE_PRIORITY|NEWEST_WINS|VERNO_WINS|EXTERNAL_WINS|MANUAL (8.52)
    resolution: Mapped[str | None] = mapped_column(String(24), index=True)  # None=UNRESOLVED | USE_VERNO|USE_EXTERNAL|MERGE|MANUAL_REVIEW (12.18)
    resolution_payload: Mapped[dict | None] = mapped_column(JsonType)
    resolved_by: Mapped[str | None] = mapped_column(String(64))
    resolved_at: Mapped[datetime | None] = mapped_column(default=None)
    correlation_id: Mapped[str | None] = mapped_column(String(64))


class ConnectorState(UUIDPk, OrgMixin, Timestamps, Base):
    """Состояние коннектора: sandbox-режим, курсоры инкремента, лимиты (ТЗ 12.60, 12.70).

    cursor — watermark инкрементальной синхронизации (changed_since);
    mode — TEST|PRODUCTION (ТЗ 12.70: в TEST реальные внешние вызовы запрещены);
    rate_limits — переопределение лимитов коннектора (ТЗ 12.52).
    """
    __tablename__ = "connector_state"
    __table_args__ = (
        UniqueConstraint("organization_id", "integration_id", name="uq_connector_state"),
    )
    integration_id: Mapped[str] = mapped_column(
        ForeignKey("integrations.id", ondelete="CASCADE"), index=True)
    mode: Mapped[str] = mapped_column(String(16), default="TEST")  # TEST|PRODUCTION (12.70)
    cursor: Mapped[dict] = mapped_column(JsonType, default=dict)   # {entity_type: last_changed_since ISO}
    rate_limits: Mapped[dict] = mapped_column(JsonType, default=dict)
    sandbox_configuration: Mapped[dict] = mapped_column(JsonType, default=dict)
    last_health_at: Mapped[datetime | None] = mapped_column(default=None)


class ConnectorCredential(UUIDPk, OrgMixin, Timestamps, Base):
    """OAuth2 credentials внешних систем (ТЗ 12.54, 8.56, R-08-051/R-12-051).

    access/refresh tokens ХРАНЯТСЯ ТОЛЬКО ШИФРОВАННЫМИ (Fernet от
    settings.fernet_key; ключ — из настроек, не хардкод). Ротация и отзыв —
    через services/credential_vault.py: rotate/revoke; через API токены не
    возвращаются никогда.
    """
    __tablename__ = "connector_credentials"
    integration_id: Mapped[str] = mapped_column(
        ForeignKey("integrations.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(24), default="OAUTH2")  # OAUTH2 | API_KEY | BASIC
    access_token_encrypted: Mapped[str | None] = mapped_column(Text)
    refresh_token_encrypted: Mapped[str | None] = mapped_column(Text)
    token_type: Mapped[str | None] = mapped_column(String(32))       # Bearer...
    scope: Mapped[str | None] = mapped_column(String(512))
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", index=True)  # ACTIVE|REVOKED|EXPIRED
    expires_at: Mapped[datetime | None] = mapped_column(default=None, index=True)
    rotated_at: Mapped[datetime | None] = mapped_column(default=None)
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)
    provider_user: Mapped[str | None] = mapped_column(String(255))   # subject внешней системы (consent)


class TariffPlan(UUIDPk, Base):
    """Тарифная модель (ТЗ 3.72-3.74)."""
    __tablename__ = "tariff_plans"
    code: Mapped[str] = mapped_column(String(32), unique=True)  # STARTER|PROFESSIONAL|ENTERPRISE
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    monthly_price: Mapped[float | None] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    limits: Mapped[dict] = mapped_column(JsonType, default=dict)  # projects, documents, users, ai_tokens
    features: Mapped[dict] = mapped_column(JsonType, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class UsageCounter(UUIDPk, OrgMixin, Base):
    """Usage metering (ТЗ 3.73): projects, documents, ocr_pages, ai_tokens, ai_runs, api_requests, storage_mb."""
    __tablename__ = "usage_counters"
    __table_args__ = (UniqueConstraint("organization_id", "period", "metric", name="uq_usage"),)
    period: Mapped[str] = mapped_column(String(16), index=True)  # 2026-09
    metric: Mapped[str] = mapped_column(String(48))
    value: Mapped[float] = mapped_column(Numeric(18, 2), default=0)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)
