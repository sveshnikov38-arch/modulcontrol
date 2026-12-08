"""Финансы и контроль: бюджеты, расходы, выручка, issues, risks, approvals (ТЗ 44-45 ч.2, 4.39-4.41, 4.44, 9.68-9.71)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, Timestamps, UUIDPk, utcnow
from app.models.types import JsonType, Money


class Budget(UUIDPk, OrgMixin, Timestamps, Base):
    """Бюджет проекта: план выручки/затрат/маржи (ТЗ 44 ч.2, 9.69)."""
    __tablename__ = "budgets"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")  # DRAFT|ACTIVE|SUPERSEDED
    planned_revenue: Mapped[float] = mapped_column(Money, default=0)
    planned_cost: Mapped[float] = mapped_column(Money, default=0)
    planned_margin: Mapped[float] = mapped_column(Money, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="RUB")


class BudgetItem(UUIDPk, Base):
    __tablename__ = "budget_items"
    budget_id: Mapped[str] = mapped_column(ForeignKey("budgets.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(64))  # EQUIPMENT|LOGISTICS|LABOR|SUBCONTRACT|OTHER
    planned_amount: Mapped[float] = mapped_column(Money, default=0)
    approved_amount: Mapped[float] = mapped_column(Money, default=0)


class Cost(UUIDPk, OrgMixin, Timestamps, Base):
    """Фактические затраты (ТЗ 4.39 costs, 9.70)."""
    __tablename__ = "costs"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(64))  # EQUIPMENT|LOGISTICS|LABOR|PENALTY|OTHER
    amount: Mapped[float] = mapped_column(Money, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    source_type: Mapped[str | None] = mapped_column(String(32))  # PURCHASE_ORDER | DELIVERY | MANUAL | AI
    source_id: Mapped[str | None] = mapped_column(String(64))
    date: Mapped[date | None] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(String(32), default="PLANNED")  # PLANNED|COMMITTED|ACTUAL (ТЗ 9.72)
    description: Mapped[str | None] = mapped_column(Text)


class Revenue(UUIDPk, OrgMixin, Timestamps, Base):
    __tablename__ = "revenues"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    amount: Mapped[float] = mapped_column(Money, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    source_type: Mapped[str | None] = mapped_column(String(32))  # ACT | CONTRACT | MANUAL
    source_id: Mapped[str | None] = mapped_column(String(64))
    date: Mapped[date | None] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(String(32), default="PLANNED")
    description: Mapped[str | None] = mapped_column(Text)


class Issue(UUIDPk, OrgMixin, Timestamps, Base):
    """Расхождение — центральная сущность контроля (ТЗ 13 ч.1, 4.40, 9.65-9.66)."""
    __tablename__ = "issues"
    # W14-4 (R-09-092, ТЗ 9.100): составные индексы Issue Center — список
    # проблем org+status (открытые/закрытые) и org+project (раздел проекта).
    __table_args__ = (
        UniqueConstraint("organization_id", "number", name="uq_issue_number"),
        Index("ix_issues_org_status", "organization_id", "status"),
        Index("ix_issues_org_project", "organization_id", "project_id"),
    )
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    number: Mapped[str] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(48), index=True)  # 12 типов из ТЗ 13 ч.1
    severity: Mapped[str] = mapped_column(String(16), default="MEDIUM", index=True)  # CRITICAL|HIGH|MEDIUM|LOW
    status: Mapped[str] = mapped_column(String(32), default="NEW", index=True)  # NEW..CLOSED (ТЗ 13 ч.1)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    source_type: Mapped[str | None] = mapped_column(String(32))  # RULE | AI | USER | DELIVERY_AUDIT | ...
    source_id: Mapped[str | None] = mapped_column(String(64))
    entity_type: Mapped[str | None] = mapped_column(String(32), index=True)
    entity_id: Mapped[str | None] = mapped_column(String(64), index=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64), index=True)  # дедупликация (ТЗ 10.48-10.49)
    expected_value: Mapped[dict | None] = mapped_column(JsonType)
    actual_value: Mapped[dict | None] = mapped_column(JsonType)
    difference: Mapped[dict | None] = mapped_column(JsonType)
    financial_impact: Mapped[float | None] = mapped_column(Money)
    schedule_impact_days: Mapped[int | None] = mapped_column(Integer)
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    due_date: Mapped[date | None] = mapped_column(default=None)
    resolution: Mapped[str | None] = mapped_column(Text)  # решение (ТЗ 13 ч.1)
    resolved_at: Mapped[datetime | None] = mapped_column(default=None)
    ai_run_id: Mapped[str | None] = mapped_column(String(64))
    occurrence_count: Mapped[int] = mapped_column(default=1)  # сколько раз правило переобнаружило
    # MASTER SPEC S5 (группа G, ТЗ 43 ч.2): ручной merge дубля — ссылка дубля на
    # первичную проблему. Дубль закрывается статусом CLOSED (НЕ RESOLVED — ручной
    # dedup не заявляет устранения причины), occurrence_count переносится на
    # первичную. Писатель — только POST /issues/{id}/merge (серверно).
    # ACC-FIX2 (финальная приёмка): тип согласован с миграцией e6f7a8b9c0d1
    # (VARCHAR(36)) и конвенцией UUID-ссылок проекта. Ранее модель объявляла
    # String(64) — alembic autogenerate на from-zero схеме показывал дрейф
    # modify_type VARCHAR(36) → String(64) (тест migrations_apply_from_zero).
    merged_into_id: Mapped[str | None] = mapped_column(String(36), index=True)


class Risk(UUIDPk, OrgMixin, Timestamps, Base):
    """Риск: RISK SCORE = PROBABILITY × IMPACT с методикой (ТЗ 14 ч.1, 4.41, 9.67)."""
    __tablename__ = "risks"
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(32))  # SUPPLY|FINANCIAL|SCHEDULE|TECHNICAL|CONTRACTUAL|REPUTATIONAL
    probability: Mapped[float] = mapped_column(Numeric(5, 2), default=3)  # 1..5
    impact: Mapped[float] = mapped_column(Numeric(5, 2), default=3)  # 1..5
    impact_kind: Mapped[str | None] = mapped_column(String(32))  # деньги | сроки | безопасность | договор | репутация | остановка (ТЗ 14 ч.1)
    financial_impact: Mapped[float | None] = mapped_column(Money)
    risk_score: Mapped[float | None] = mapped_column(Numeric(6, 2))
    risk_level: Mapped[str] = mapped_column(String(16), default="MEDIUM", index=True)  # LOW|MEDIUM|HIGH|CRITICAL
    methodology: Mapped[dict | None] = mapped_column(JsonType)  # почему риск высокий (ТЗ 14 ч.1)
    status: Mapped[str] = mapped_column(String(32), default="DETECTED", index=True)  # DETECTED|ASSESSED|MITIGATION_PLANNED|MONITORED|CLOSED (10.50)
    source_type: Mapped[str | None] = mapped_column(String(32))  # RULE | AI | USER
    source_id: Mapped[str | None] = mapped_column(String(64))
    mitigation: Mapped[str | None] = mapped_column(Text)
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class ApprovalRequest(UUIDPk, OrgMixin, Timestamps, Base):
    """Универсальное согласование (ТЗ 25 ч.2, 4.44, 9.68, 10.52-10.56)."""
    __tablename__ = "approval_requests"
    entity_type: Mapped[str] = mapped_column(String(32), index=True)  # QUOTE | CHANGE | SUBSTITUTION | PURCHASE | FINANCIAL_ADJUSTMENT | MARGIN
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    approval_type: Mapped[str] = mapped_column(String(48))  # LOW_MARGIN | SUBSTITUTION | BUDGET | CONTRACT | OTHER
    title: Mapped[str] = mapped_column(String(255), default="")
    mode: Mapped[str] = mapped_column(String(16), default="SEQUENTIAL")  # SEQUENTIAL | PARALLEL (ТЗ 10.54-10.55)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", index=True)  # PENDING|APPROVED|REJECTED|CANCELLED
    requested_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    request_reason: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict | None] = mapped_column(JsonType)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)
    # W2-4 (C-4, ТЗ 14.95): дедлайн SLA согласования. Заполняется при создании
    # (org-настройка approval_sla_hours, дефолт 48 ч — константа планировщика);
    # approval_sla_check эскалирует по фактическому дедлайну заявки, а fallback
    # (48 ч) остаётся для legacy-заявок без due_at. Nullable: старые строки не трогаются.
    due_at: Mapped[datetime | None] = mapped_column(default=None, index=True)


class ApprovalStep(UUIDPk, Base):
    __tablename__ = "approval_steps"
    approval_request_id: Mapped[str] = mapped_column(ForeignKey("approval_requests.id", ondelete="CASCADE"), index=True)
    step_order: Mapped[int] = mapped_column(Integer, default=1)
    approver_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approver_role: Mapped[str | None] = mapped_column(String(64))  # можно назначать по роли (W2-4: решение доступно любому носителю роли)
    status: Mapped[str] = mapped_column(String(32), default="WAITING")  # WAITING|CURRENT|APPROVED|REJECTED|SKIPPED
    decision: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    decided_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class ProjectClosureResult(UUIDPk, OrgMixin, Timestamps, Base):
    """Зафиксированный финансовый результат закрытия проекта (ТЗ 9.71, 44-45 ч.2; W13-3).

    Append-only: каждая фиксация закрытия (машина PROJECT → COMPLETED, включая
    закрытие с override) создаёт НОВУЮ запись — история результатов не переписывается.
    Значения — срез единого канона (finance_canon) на момент закрытия:
    признанная выручка (акты APPROVED) − (факт-затраты + незакрытая часть заказов
    нетто по поставкам). Расхождения с текущим состоянием НЕ исправляются задним
    числом — GET /projects/{id}/closure-result показывает и срез, и актуальность.
    """
    __tablename__ = "project_closure_results"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    effective_state: Mapped[str] = mapped_column(String(48))  # COMPLETED | COMPLETED_WITH_EXCEPTION
    gate_status: Mapped[str] = mapped_column(String(32), default="READY")  # READY | READY_WITH_WARNINGS | BLOCKED
    override_used: Mapped[bool] = mapped_column(Boolean, default=False)
    revenue_recognized: Mapped[float] = mapped_column(Money, default=0)
    revenue_prepayments: Mapped[float] = mapped_column(Money, default=0)
    cost_actual: Mapped[float] = mapped_column(Money, default=0)
    cost_committed_open: Mapped[float] = mapped_column(Money, default=0)
    cost_current: Mapped[float] = mapped_column(Money, default=0)
    margin_current: Mapped[float] = mapped_column(Money, default=0)
    margin_percent: Mapped[float] = mapped_column(Numeric(9, 4), default=0)
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    details: Mapped[dict | None] = mapped_column(JsonType)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
