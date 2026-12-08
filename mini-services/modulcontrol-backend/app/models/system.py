"""Workflow Engine, бизнес-правила, события, jobs, аудит (ТЗ 4.43, 4.49-4.51, 9.81-9.85, 9.88-9.120)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, Timestamps, UUIDPk, utcnow
from app.models.types import InetType, JsonType, Money


class WorkflowDefinition(UUIDPk, OrgMixin, Timestamps, Base):
    """Настраиваемый workflow (ТЗ 16 ч.1, 4.43): definition = states/transitions/conditions/approvals."""
    __tablename__ = "workflows"
    __table_args__ = (UniqueConstraint("organization_id", "entity_type", "name", name="uq_workflow_entity"),)
    name: Mapped[str] = mapped_column(String(128))
    entity_type: Mapped[str] = mapped_column(String(32), index=True)  # LEAD | RFQ | QUOTE | CONTRACT | CHANGE_REQUEST | ...
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")
    version_number: Mapped[int] = mapped_column(Integer, default=1)
    definition: Mapped[dict] = mapped_column(JsonType)  # {initial, states: [], transitions: [{from,to,name,permission,condition}]}


class WorkflowInstance(UUIDPk, OrgMixin, Base):
    __tablename__ = "workflow_instances"
    workflow_id: Mapped[str] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"), index=True)
    entity_type: Mapped[str] = mapped_column(String(32), index=True)
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    current_state: Mapped[str] = mapped_column(String(48))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class WorkflowTransition(UUIDPk, Base):
    __tablename__ = "workflow_transitions"
    workflow_instance_id: Mapped[str] = mapped_column(ForeignKey("workflow_instances.id", ondelete="CASCADE"), index=True)
    from_state: Mapped[str] = mapped_column(String(48))
    to_state: Mapped[str] = mapped_column(String(48))
    executed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    actor_type: Mapped[str] = mapped_column(String(16), default="USER")
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class BusinessRule(UUIDPk, OrgMixin, Timestamps, Base):
    """Правила без изменения кода (ТЗ 58 ч.2, 4.x, 9.81, 10.3-10.7)."""
    __tablename__ = "business_rules"
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    rule_type: Mapped[str] = mapped_column(String(32), default="VALIDATION")  # VALIDATION | GUARD | AUTOMATION
    scope: Mapped[str] = mapped_column(String(32), default="ORGANIZATION")  # GLOBAL|ORGANIZATION|PROJECT|QUOTE|DELIVERY|...
    project_id: Mapped[str | None] = mapped_column(String(64))
    entity_type: Mapped[str] = mapped_column(String(32), index=True)  # QUOTE | DELIVERY | PROJECT | ...
    condition: Mapped[dict] = mapped_column(JsonType)  # {all|any|not: [{field, operator, value}]}
    action: Mapped[dict] = mapped_column(JsonType)  # {type: CREATE_ISSUE, params: {...}}
    priority: Mapped[int] = mapped_column(Integer, default=100)
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE", index=True)  # DRAFT|TESTING|ACTIVE|DRY_RUN|PAUSED|ARCHIVED (10.4)
    version_number: Mapped[int] = mapped_column(Integer, default=1)
    is_system: Mapped[bool] = mapped_column(default=False)


class RuleExecution(UUIDPk, OrgMixin, Base):
    """Лог запуска правил: explainability (ТЗ 10.82-10.85)."""
    __tablename__ = "rule_executions"
    rule_id: Mapped[str] = mapped_column(ForeignKey("business_rules.id", ondelete="CASCADE"), index=True)
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    condition_result: Mapped[bool] = mapped_column(default=False)
    actions_executed: Mapped[list | None] = mapped_column(JsonType)
    context_snapshot: Mapped[dict | None] = mapped_column(JsonType)
    dry_run: Mapped[bool] = mapped_column(default=False)
    executed_at: Mapped[datetime] = mapped_column(default=utcnow)


class BusinessCalendarDay(UUIDPk, OrgMixin, Base):
    """Бизнес-календарь организации (ТЗ 10.76): праздники и рабочие выходные.

    Семантика в app.services.rule_engine: по умолчанию пн-пт рабочие; записи
    календаря переопределяют день (is_working_day=True — рабочая суббота,
    False — праздник). Нет записи — действует обычный пн-пт.
    """
    __tablename__ = "business_calendar_days"
    __table_args__ = (UniqueConstraint("organization_id", "date", name="uq_calendar_org_date"),)
    date: Mapped[date] = mapped_column(Date, index=True)
    is_working_day: Mapped[bool] = mapped_column(default=False)
    name: Mapped[str | None] = mapped_column(String(255))


class EventRecord(UUIDPk, OrgMixin, Base):
    """Доменные события (ТЗ 24 ч.1, 4.50, 10.57)."""
    __tablename__ = "events"
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    entity_type: Mapped[str] = mapped_column(String(32), index=True)
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict] = mapped_column(JsonType, default=dict)
    schema_version: Mapped[int] = mapped_column(Integer, default=1)  # ТЗ 12.48
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


class OutboxEvent(UUIDPk, OrgMixin, Base):
    """Outbox pattern: бизнес-транзакция + событие атомарно (ТЗ 5.62, 9.118-9.119, 12.50)."""
    __tablename__ = "outbox_events"
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    aggregate_type: Mapped[str] = mapped_column(String(32))
    aggregate_id: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JsonType, default=dict)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", index=True)  # PENDING|PROCESSED|FAILED
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    # P1-1: причина последнего сбоя обработки (per-event last_error)
    last_error: Mapped[str | None] = mapped_column(Text)
    # P1-1: backoff retry — событие не выбирается до этого момента (PENDING)
    next_retry_at: Mapped[datetime | None] = mapped_column(default=None, index=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    published_at: Mapped[datetime | None] = mapped_column(default=None)


class InboxEvent(UUIDPk, OrgMixin, Base):
    """Inbox pattern: дедупликация внешних событий (ТЗ 9.120, 12.49)."""
    __tablename__ = "inbox_events"
    external_event_id: Mapped[str] = mapped_column(String(128), index=True)
    source: Mapped[str] = mapped_column(String(64))
    event_type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JsonType, default=dict)
    status: Mapped[str] = mapped_column(String(32), default="PENDING")  # PENDING|PROCESSED|DUPLICATE|FAILED
    received_at: Mapped[datetime] = mapped_column(default=utcnow)
    processed_at: Mapped[datetime | None] = mapped_column(default=None)
    # MASTER SPEC W8: причина FAILED обработчиком инбокса (видна пользователю)
    error: Mapped[str | None] = mapped_column(Text)


class Job(UUIDPk, OrgMixin, Base):
    """Background jobs (ТЗ 3.16-3.17, 4.51, 8.14-8.15)."""
    __tablename__ = "jobs"
    # W14-4 (R-09-092, ТЗ 9.100): админ-обозрение очереди — org+status
    # (DLQ-список FAILED, живые QUEUED/RUNNING); api/v1/admin.py admin_jobs.
    __table_args__ = (
        Index("ix_jobs_org_status", "organization_id", "status"),
    )
    job_type: Mapped[str] = mapped_column(String(64), index=True)  # DOCUMENT_PROCESSING | AI_ANALYSIS | IMPORT | EXPORT | RECALCULATION | SYNC
    queue: Mapped[str] = mapped_column(String(32), default="default")  # default|document|ai|high_priority (ТЗ 3.69)
    priority: Mapped[int] = mapped_column(Integer, default=50)  # CRITICAL=10, HIGH=30, NORMAL=50, LOW=90 (ТЗ 3.70)
    status: Mapped[str] = mapped_column(String(32), default="QUEUED", index=True)  # QUEUED|RUNNING|COMPLETED|FAILED|CANCELLED|RETRYING
    progress: Mapped[int] = mapped_column(Integer, default=0)
    progress_stage: Mapped[str | None] = mapped_column(String(64))  # реальный этап pipeline, не progress bar (ТЗ 5.28)
    payload: Mapped[dict] = mapped_column(JsonType, default=dict)
    result: Mapped[dict | None] = mapped_column(JsonType)
    error: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), index=True)
    created_by: Mapped[str | None] = mapped_column(String(64))
    scheduled_at: Mapped[datetime | None] = mapped_column(default=None)
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


class AuditLog(UUIDPk, OrgMixin, Base):
    """Audit Log — immutable (ТЗ 20 ч.1, 4.49, 9.88, 13.42-13.47)."""
    __tablename__ = "audit_logs"
    user_id: Mapped[str | None] = mapped_column(String(64), index=True)
    actor_type: Mapped[str] = mapped_column(String(16), default="USER")  # USER|AI|SYSTEM|API|IMPORT|INTEGRATION
    entity_type: Mapped[str] = mapped_column(String(32), index=True)
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)  # CREATE|UPDATE|DELETE|APPROVE|REJECT|TRANSITION|AI_ACTION
    old_value: Mapped[dict | None] = mapped_column(JsonType)
    new_value: Mapped[dict | None] = mapped_column(JsonType)
    source: Mapped[str] = mapped_column(String(32), default="WEB_UI")  # WEB_UI | API | WORKER | RULE | AI
    ai_run_id: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(64))
    ip_address: Mapped[str | None] = mapped_column(InetType)
    user_agent: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


class SecurityLog(UUIDPk, Base):
    """Security-логи отделены от бизнес-аудита (ТЗ 13.48)."""
    __tablename__ = "security_logs"
    organization_id: Mapped[str | None] = mapped_column(String(64), index=True)
    user_id: Mapped[str | None] = mapped_column(String(64))
    event_type: Mapped[str] = mapped_column(String(64), index=True)  # LOGIN|LOGIN_FAILED|ACCESS_DENIED|TOKEN_REVOKED|SUSPICIOUS
    details: Mapped[dict] = mapped_column(JsonType, default=dict)
    ip_address: Mapped[str | None] = mapped_column(InetType)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


class EntityActivity(UUIDPk, OrgMixin, Base):
    """Единая activity-лента для timeline (ТЗ 6.58, 9.91)."""
    __tablename__ = "entity_activity"
    entity_type: Mapped[str] = mapped_column(String(32), index=True)
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    activity_type: Mapped[str] = mapped_column(String(64))
    actor_type: Mapped[str] = mapped_column(String(16), default="USER")
    actor_id: Mapped[str | None] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


class Comment(UUIDPk, OrgMixin, Timestamps, Base):
    """Комментарии с mentions (ТЗ 6.59, 9.90)."""
    __tablename__ = "comments"
    entity_type: Mapped[str] = mapped_column(String(32), index=True)
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    author_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    text: Mapped[str] = mapped_column(Text)
    mentions: Mapped[list | None] = mapped_column(JsonType)


class ProjectTruthSnapshot(UUIDPk, OrgMixin, Base):
    """Снапшот Project Truth — производное представление, не источник истины (ТЗ 4.52-4.53, 9.61)."""
    __tablename__ = "project_truth_snapshots"
    # W1-1/GAP-066: де-факто уникальный ИНДЕКС (core/migrations.py:82,
    # CREATE UNIQUE INDEX ux_truth_snapshots_org_project_version) объявлен
    # в модели — единый источник истины схемы (один снапшот на
    # (org, project, version); повторный снапшот той же версии невозможен).
    __table_args__ = (
        Index("ux_truth_snapshots_org_project_version", "organization_id", "project_id",
              "snapshot_version", unique=True),
    )
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    snapshot_version: Mapped[int] = mapped_column(Integer, default=1)
    snapshot: Mapped[dict] = mapped_column(JsonType)
    generated_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


class ProjectTruthConflictResolution(UUIDPk, OrgMixin, Base):
    """Явное решение пользователя по конфликту источников Project Truth (P1-3 финализация).

    Гарантии FINALIZATION §4:
    - решение создаётся ТОЛЬКО явным авторизованным действием (POST resolve,
      право project.update) — чтение GET /truth решение не создаёт;
    - решение НЕ переписывает исходные документы и не меняет финансовый канон:
      фиксируется выбор источника, основание (reason), автор, время, ссылка на
      снимок и стороны конфликта на момент решения;
    - UNIQUE (organization_id, conflict_id): одна активная запись на конфликт —
      повторное применение того же решения идемпотентно (дубль не создаётся);
    - conflict_id стабилен, пока неизменны стороны/значения; изменение данных
      порождает НОВЫЙ conflict_id → конфликт снова UNRESOLVED (история —
      audit_logs + настоящая таблица сохраняются).
    """
    __tablename__ = "project_truth_conflict_resolutions"
    __table_args__ = (
        UniqueConstraint("organization_id", "conflict_id", name="uq_truth_conflict_resolution"),
    )
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    conflict_id: Mapped[str] = mapped_column(String(64), index=True)
    entity: Mapped[str] = mapped_column(String(64))
    field: Mapped[str] = mapped_column(String(64))
    source_a: Mapped[dict] = mapped_column(JsonType)
    source_b: Mapped[dict] = mapped_column(JsonType)
    chosen_source_type: Mapped[str] = mapped_column(String(64))
    chosen_source_ref: Mapped[str | None] = mapped_column(String(255))
    chosen_value: Mapped[float] = mapped_column(Money)
    reason: Mapped[str] = mapped_column(Text)
    resolved_by: Mapped[str | None] = mapped_column(String(64))
    resolved_by_label: Mapped[str | None] = mapped_column(String(255))
    resolved_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    snapshot_id: Mapped[str | None] = mapped_column(String(64))  # ссылка на снимок (project_truth_snapshots.id), если зафиксирован


class IdempotencyKey(UUIDPk, Base):
    __tablename__ = "idempotency_keys"
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    key_hash: Mapped[str] = mapped_column(String(64), index=True)
    endpoint: Mapped[str] = mapped_column(String(255))
    response_status: Mapped[int] = mapped_column(Integer, default=200)
    response_body: Mapped[dict | None] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    __table_args__ = (UniqueConstraint("organization_id", "key_hash", "endpoint", name="uq_idempotency"),)


class RevokedToken(UUIDPk, Base):
    """P1-7: отозванные refresh-токены (jti) — logout/ротация реально отзывает сессию."""
    __tablename__ = "revoked_tokens"
    jti: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)  # после exp можно чистить
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class FeatureFlag(UUIDPk, OrgMixin, Base):
    """Feature flags (ТЗ 3.57, 14.62)."""
    __tablename__ = "feature_flags"
    __table_args__ = (UniqueConstraint("organization_id", "code", name="uq_flag_org_code"),)
    code: Mapped[str] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(default=False)
    description: Mapped[str | None] = mapped_column(String(255))
    rollout_percent: Mapped[int] = mapped_column(Integer, default=0)  # canary (ТЗ 14.63)


class SystemStatus(Base):
    """P1.6-7: системные heartbeat-показатели для /health (не tenant-данные).

    Ключи: worker (beat воркер-цикла), scheduler (beat планировщика),
    disk (последний замер storage_monitor), backup (последний полный бэкап).
    Cross-process видимость: пишется в БД, /health читает — смерть внутреннего
    asyncio-воркера при живом процессе больше не может быть «тихой».
    """
    __tablename__ = "system_status"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JsonType, default=dict)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
