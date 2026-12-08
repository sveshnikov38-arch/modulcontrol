"""Договоры и проекты: контракты, baseline, спецификации, изменения (ТЗ 20-26 ч.2, 4.19-4.23, 9.36-9.46)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, SoftDelete, Timestamps, UUIDPk, utcnow
from app.models.types import JsonType, Money, Rate


class Contract(UUIDPk, OrgMixin, Timestamps, SoftDelete, Base):
    __tablename__ = "contracts"
    # W14-4 (R-09-092, ТЗ 9.100): договорный журнал фильтруется по org+status,
    # карточка проекта — по org+project.
    __table_args__ = (
        UniqueConstraint("organization_id", "number", name="uq_contract_number"),
        Index("ix_contracts_org_status", "organization_id", "status"),
        Index("ix_contracts_org_project", "organization_id", "project_id"),
    )
    client_id: Mapped[str | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"), index=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"))
    quote_id: Mapped[str | None] = mapped_column(ForeignKey("quotes.id", ondelete="SET NULL"))  # Contract ↔ утверждённое КП (ТЗ 20 ч.2)
    number: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", index=True)  # DRAFT..COMPLETED (ТЗ 10.27)
    contract_type: Mapped[str | None] = mapped_column(String(64))
    contract_date: Mapped[date | None] = mapped_column(default=None)
    start_date: Mapped[date | None] = mapped_column(default=None)
    end_date: Mapped[date | None] = mapped_column(default=None)
    contract_value: Mapped[float | None] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))


class ContractVersion(UUIDPk, OrgMixin, Base):
    """Версии договора: append-only история условий (ТЗ 19 ч.2, REQ-120).

    C-3: версия = снимок состояния договора на момент создания/изменения
    VERSIONED-полей. Снимки никогда не редактируются и не удаляются —
    «запрет переписывания» условий договора (REQ-120) держится на append-only
    истории + аудите; сам Contract отражает текущее состояние.
    """
    __tablename__ = "contract_versions"
    __table_args__ = (
        UniqueConstraint("contract_id", "version_number", name="uq_contract_version_number"),
    )
    contract_id: Mapped[str] = mapped_column(ForeignKey("contracts.id", ondelete="CASCADE"), index=True)
    version_number: Mapped[int] = mapped_column(Integer)
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    is_current: Mapped[bool] = mapped_column(Boolean, default=False)
    # C-3 (REQ-120): снимок условий + источник версии — «версии договоров живут»
    snapshot: Mapped[dict | None] = mapped_column(JsonType)  # {name, contract_value, currency, dates, ...}
    change_note: Mapped[str | None] = mapped_column(Text)  # что изменилось относительно предыдущей версии
    source: Mapped[str | None] = mapped_column(String(32))  # CREATE | PATCH | FROM_QUOTE | DOCUMENT
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ContractIntelligenceRun(UUIDPk, OrgMixin, Base):
    """Прогон Contract Intelligence: история сверок договора с утверждённым КП.

    Append-only (ТЗ 10.28): каждый прогон — новая строка с полным результатом.
    Изменение исходного документа не «молча обновляет» прошлый результат —
    свежесть определяется по created_at последнего прогона (тест-матрица C-3 №10).
    """
    __tablename__ = "contract_intelligence_runs"
    contract_id: Mapped[str] = mapped_column(ForeignKey("contracts.id", ondelete="CASCADE"), index=True)
    quote_version_id: Mapped[str | None] = mapped_column(ForeignKey("quote_versions.id", ondelete="SET NULL"))
    mode: Mapped[str] = mapped_column(String(24))  # LINE_BY_LINE | TOTAL_ONLY | NO_APPROVED_VERSION | NO_DOCUMENTS
    result: Mapped[dict] = mapped_column(JsonType, default=dict)  # параметры, документы, примечания
    deviations_found: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ContractDeviation(UUIDPk, OrgMixin, Timestamps, Base):
    """Contract Deviation (ТЗ 20-21 ч.2, REQ-056): расхождение договор ↔ утверждённое КП.

    До решения живёт в статусе REVIEW_REQUIRED (видим, не «тихо» не принимается).
    Решение — через POST /contracts/{id}/deviations/{dev}/resolve (REVIEW_REQUIRED →
    RESOLVED, append-only аудит); автопринятия договорных значений нет — базлайн
    КП не переписывается (Change Request — существующий механизм, ТЗ 10.31).
    Повторный прогон не создаёт дубликатов: уникальный ЧАСТИЧНЫЙ индекс
    (contract_id, fingerprint) для открытых отклонений + SUPERSEDED для
    невоспроизводимых (документ/КП изменились).
    """
    __tablename__ = "contract_deviations"
    __table_args__ = (
        Index(
            "ux_contract_deviations_open_fp",
            "contract_id", "fingerprint",
            unique=True,
            sqlite_where=text("status = 'REVIEW_REQUIRED'"),
        ),
    )
    contract_id: Mapped[str] = mapped_column(ForeignKey("contracts.id", ondelete="CASCADE"), index=True)
    contract_version_id: Mapped[str | None] = mapped_column(ForeignKey("contract_versions.id", ondelete="SET NULL"))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("contract_intelligence_runs.id", ondelete="SET NULL"))
    quote_version_id: Mapped[str | None] = mapped_column(ForeignKey("quote_versions.id", ondelete="SET NULL"))
    quote_item_id: Mapped[str | None] = mapped_column(ForeignKey("quote_items.id", ondelete="SET NULL"))
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    document_version_id: Mapped[str | None] = mapped_column(ForeignKey("document_versions.id", ondelete="SET NULL"))
    parameter: Mapped[str] = mapped_column(String(32), index=True)  # QUANTITY|PRICE|AMOUNT|DEADLINE|PAYMENT_TERMS|WARRANTY|LIABILITY|ADDITIONAL_OBLIGATION|ATTACHMENTS|SPECIFICATIONS
    deviation_type: Mapped[str] = mapped_column(String(48))  # QUANTITY_DEVIATION|PRICE_DEVIATION|MISSING_IN_CONTRACT|EXTRA_IN_CONTRACT|AMOUNT_DEVIATION|DEADLINE_DEVIATION
    expected_value: Mapped[dict | None] = mapped_column(JsonType)  # значение утверждённого КП
    actual_value: Mapped[dict | None] = mapped_column(JsonType)  # значение договора
    expected_ref: Mapped[dict | None] = mapped_column(JsonType)  # источник ожидания: {kind, id, detail}
    actual_ref: Mapped[dict | None] = mapped_column(JsonType)  # источник факта: {kind, id, detail}
    unit: Mapped[str | None] = mapped_column(String(16))
    currency: Mapped[str | None] = mapped_column(String(8))
    estimated_impact: Mapped[float | None] = mapped_column(Money)  # предполагаемое финансовое влияние (не проводка)
    impact_currency: Mapped[str | None] = mapped_column(String(8))
    impact_note: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Numeric(5, 4))  # уверенность извлечения/сопоставления
    status: Mapped[str] = mapped_column(String(24), default="REVIEW_REQUIRED", index=True)  # REVIEW_REQUIRED|RESOLVED|SUPERSEDED
    resolution_decision: Mapped[str | None] = mapped_column(String(32))  # ACCEPT_CONTRACT|KEEP_QUOTE
    resolution_note: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    resolved_at: Mapped[datetime | None] = mapped_column(default=None)
    fingerprint: Mapped[str | None] = mapped_column(String(64), index=True)


class ContractClause(UUIDPk, Base):
    """Пункты договора для Contract Intelligence (ТЗ 20-21 ч.2, 9.37)."""
    __tablename__ = "contract_clauses"
    contract_id: Mapped[str] = mapped_column(ForeignKey("contracts.id", ondelete="CASCADE"), index=True)
    contract_version_id: Mapped[str | None] = mapped_column(ForeignKey("contract_versions.id", ondelete="CASCADE"))
    clause_number: Mapped[str | None] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(255))
    text: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(32))  # PAYMENT..LIABILITY (ТЗ 9.37)
    risk_level: Mapped[str | None] = mapped_column(String(16))  # LOW/MEDIUM/HIGH
    source_document_version_id: Mapped[str | None] = mapped_column(ForeignKey("document_versions.id", ondelete="SET NULL"))
    page: Mapped[int | None] = mapped_column(Integer)
    confidence: Mapped[float | None] = mapped_column(Numeric(5, 4))


class Project(UUIDPk, OrgMixin, Timestamps, SoftDelete, Base):
    """Центральная сущность (ТЗ 4.20, 9.32)."""
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("organization_id", "number", name="uq_project_number"),)
    client_id: Mapped[str | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"), index=True)
    contract_id: Mapped[str | None] = mapped_column(ForeignKey("contracts.id", ondelete="SET NULL"))
    quote_id: Mapped[str | None] = mapped_column(ForeignKey("quotes.id", ondelete="SET NULL"))
    rfq_id: Mapped[str | None] = mapped_column(ForeignKey("rfqs.id", ondelete="SET NULL"))
    number: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="PLANNING", index=True)  # PLANNING..ARCHIVED (9.33)
    project_manager_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    visibility: Mapped[str] = mapped_column(String(16), default="ORGANIZATION")  # ORGANIZATION|DEPARTMENT|PROJECT_TEAM|PRIVATE (13.19)
    planned_start_date: Mapped[date | None] = mapped_column(default=None)
    planned_end_date: Mapped[date | None] = mapped_column(default=None)
    actual_start_date: Mapped[date | None] = mapped_column(default=None)
    actual_end_date: Mapped[date | None] = mapped_column(default=None)
    planned_revenue: Mapped[float | None] = mapped_column(Money)
    planned_cost: Mapped[float | None] = mapped_column(Money)
    planned_margin: Mapped[float | None] = mapped_column(Money)
    # P1-4 (deprecated cache): actual_* НЕ источник финансовой истины и нигде не
    # пишутся. Факт выводится из авторитетных записей Cost/Revenue
    # (app/services/finance_service.py); колонки оставлены для совместимости.
    actual_revenue: Mapped[float | None] = mapped_column(Money)
    actual_cost: Mapped[float | None] = mapped_column(Money)
    actual_margin: Mapped[float | None] = mapped_column(Money)
    health_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN", index=True)  # HEALTHY|WARNING|CRITICAL|UNKNOWN
    currency: Mapped[str] = mapped_column(String(8), default="RUB")


class ProjectHealthComponent(UUIDPk, Base):
    """Health по 8 измерениям, каждый с объяснением (ТЗ 4 ч.2, 9.34-9.35)."""
    __tablename__ = "project_health_components"
    __table_args__ = (UniqueConstraint("project_id", "dimension", name="uq_health_dim"),)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    dimension: Mapped[str] = mapped_column(String(32))  # FINANCIAL..HANDOVER
    status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")  # HEALTHY|WARNING|CRITICAL|UNKNOWN
    explanation: Mapped[str | None] = mapped_column(Text)
    reasons: Mapped[list] = mapped_column(JsonType, default=list)  # [{source_type, source_id, text}]
    calculated_at: Mapped[datetime] = mapped_column(default=utcnow)


class ProjectHealthFinding(UUIDPk, OrgMixin, Timestamps, Base):
    """Персистентная находка health проекта (R-09-033, ТЗ 9.35).

    Каждая причина (reason) компонента ProjectHealthComponent дублируется в
    отдельную строку-находку при пересчёте health (GET /projects/{id}/health —
    единственный писатель), плюс lazy-бэкфилл исторических компонентов при
    чтении (GET /projects/{id}/health-findings, once — флаг в project.settings).

    Актуальность: resolved_at NULL = находка активна; при пересчёте причины,
    которой больше нет в компоненте, находка закрывается (resolved_at=utcnow) —
    история не теряется, но активный срез чист.
    """
    __tablename__ = "project_health_findings"
    __table_args__ = (
        Index("ix_health_findings_org_project_active", "organization_id", "project_id", "resolved_at"),
    )
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    # category = измерение health (FINANCIAL..HANDOVER) или SYSTEM
    category: Mapped[str] = mapped_column(String(32), index=True)
    # CRITICAL|WARNING|HEALTHY|UNKNOWN — статус компонента-источника
    severity: Mapped[str] = mapped_column(String(16), default="WARNING", index=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    # Доказательство: {dimension, component_status, source_type, source_id,
    # component_explanation, calculated_at}
    evidence: Mapped[dict] = mapped_column(JsonType, default=dict)
    source_type: Mapped[str | None] = mapped_column(String(32))  # USER|DOCUMENT|SYSTEM|... (ТЗ 9.6)
    source_id: Mapped[str | None] = mapped_column(String(64))
    detected_at: Mapped[datetime] = mapped_column(default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(default=None, index=True)


class ProjectBaseline(UUIDPk, OrgMixin, Base):
    """Baseline — контрольная версия проекта; после approval immutable (ТЗ 23 ч.2, 4.21, 10.30)."""
    __tablename__ = "project_baselines"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    version_number: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(32), default="DRAFT")  # DRAFT | APPROVED (locked)
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(default=None)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    notes: Mapped[str | None] = mapped_column(Text)


class ProjectBaselineItem(UUIDPk, Base):
    """Снимок позиций baseline; snapshot JSONB оправдан — это исторический снимок (ТЗ 9.39)."""
    __tablename__ = "project_baseline_items"
    baseline_id: Mapped[str] = mapped_column(ForeignKey("project_baselines.id", ondelete="CASCADE"), index=True)
    entity_type: Mapped[str] = mapped_column(String(32))  # SPECIFICATION_ITEM | CONTRACT_VALUE | DEADLINE | ...
    entity_id: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    snapshot: Mapped[dict] = mapped_column(JsonType, default=dict)


class Specification(UUIDPk, OrgMixin, Timestamps, Base):
    """Спецификация проекта с версиями (ТЗ 26 ч.2, 9.40-9.43)."""
    __tablename__ = "specifications"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    number: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="DRAFT")  # DRAFT | APPROVED | LOCKED
    current_version_id: Mapped[str | None] = mapped_column(ForeignKey("specification_versions.id", ondelete="SET NULL"))
    source_document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class SpecificationVersion(UUIDPk, Base):
    __tablename__ = "specification_versions"
    __table_args__ = (UniqueConstraint("specification_id", "version_number", name="uq_spec_version"),)
    specification_id: Mapped[str] = mapped_column(ForeignKey("specifications.id", ondelete="CASCADE"), index=True)
    version_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), default="DRAFT")
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    change_note: Mapped[str | None] = mapped_column(Text)


class SpecificationItem(UUIDPk, OrgMixin, Timestamps, Base):
    __tablename__ = "specification_items"
    # W14-4 (R-09-086, ТЗ 9.94): позиционное количество > 0, плановая цена >= 0
    # на уровне БД (NULL unit_price = «цена не задана» — CHECK пропускает NULL).
    # Имена — «голые» дескрипторы: конвенция Base (ck_%(table_name)s_%(constraint_name)s)
    # подставляет явное имя как токен → итог ck_specification_items_quantity_pos.
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_pos"),
        CheckConstraint("unit_price >= 0", name="unit_price_nonneg"),
    )
    specification_version_id: Mapped[str] = mapped_column(ForeignKey("specification_versions.id", ondelete="CASCADE"), index=True)
    line_number: Mapped[int] = mapped_column(Integer, default=1)
    equipment_id: Mapped[str | None] = mapped_column(ForeignKey("equipment.id", ondelete="SET NULL"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    manufacturer: Mapped[str | None] = mapped_column(String(128))
    model: Mapped[str | None] = mapped_column(String(128))
    part_number: Mapped[str | None] = mapped_column(String(128))
    quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=1)
    unit: Mapped[str | None] = mapped_column(String(16), default="шт")
    unit_price: Mapped[float | None] = mapped_column(Money)  # плановая цена
    technical_attributes: Mapped[dict] = mapped_column(JsonType, default=dict)
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")  # ACTIVE | REMOVED | CHANGED
    source_requirement_id: Mapped[str | None] = mapped_column(ForeignKey("requirements.id", ondelete="SET NULL"))


class SpecificationItemParameter(UUIDPk, Base):
    __tablename__ = "specification_item_parameters"
    specification_item_id: Mapped[str] = mapped_column(ForeignKey("specification_items.id", ondelete="CASCADE"), index=True)
    parameter_name: Mapped[str] = mapped_column(String(128))
    value: Mapped[str | None] = mapped_column(String(255))
    unit: Mapped[str | None] = mapped_column(String(32))


class SpecificationDiff(UUIDPk, Base):
    """Структурированный diff двух версий (ТЗ 26 ч.2, 9.44)."""
    __tablename__ = "specification_diffs"
    old_version_id: Mapped[str] = mapped_column(ForeignKey("specification_versions.id", ondelete="CASCADE"), index=True)
    new_version_id: Mapped[str] = mapped_column(ForeignKey("specification_versions.id", ondelete="CASCADE"), index=True)
    old_item_id: Mapped[str | None] = mapped_column(String(64))
    new_item_id: Mapped[str | None] = mapped_column(String(64))
    change_type: Mapped[str] = mapped_column(String(32))  # ADDED|REMOVED|MODIFIED|QUANTITY_CHANGED|TECHNICAL_PARAMETER_CHANGED
    field_name: Mapped[str | None] = mapped_column(String(64))
    old_value: Mapped[dict | None] = mapped_column(JsonType)
    new_value: Mapped[dict | None] = mapped_column(JsonType)
    financial_impact: Mapped[float | None] = mapped_column(Money)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ChangeRequest(UUIDPk, OrgMixin, Timestamps, Base):
    """Change Management: любое существенное изменение = CR (ТЗ 24-25 ч.2, 4.23, 9.45)."""
    __tablename__ = "change_requests"
    __table_args__ = (UniqueConstraint("organization_id", "number", name="uq_change_number"),)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    number: Mapped[str] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(32), default="SCOPE")  # SCOPE|SUBSTITUTION|QUANTITY|DEADLINE|PRICE|DOCUMENTATION
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", index=True)  # DRAFT→SUBMITTED→ANALYSIS→APPROVAL_REQUIRED→APPROVED/REJECTED→IMPLEMENTED (9.46)
    requested_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    financial_impact: Mapped[float | None] = mapped_column(Money)
    schedule_impact_days: Mapped[int | None] = mapped_column(Integer)
    technical_impact: Mapped[str | None] = mapped_column(Text)


class ChangeRequestItem(UUIDPk, Base):
    __tablename__ = "change_request_items"
    change_request_id: Mapped[str] = mapped_column(ForeignKey("change_requests.id", ondelete="CASCADE"), index=True)
    entity_type: Mapped[str] = mapped_column(String(32))  # specification_item | quote_item | ...
    entity_id: Mapped[str] = mapped_column(String(64))
    field_name: Mapped[str | None] = mapped_column(String(64))
    old_value: Mapped[dict | None] = mapped_column(JsonType)
    new_value: Mapped[dict | None] = mapped_column(JsonType)
    reason: Mapped[str | None] = mapped_column(Text)


class ChangeImpactRun(UUIDPk, OrgMixin, Base):
    """P0-7 Change Impact Propagation: история прогонов анализа изменения.

    Расчётный слой-снимок (прецедент delivery_audits): run фиксирует, ЧТО
    система вычислила по CR на момент анализа (totals + параметры). Проект
    анализ НЕ меняет — спецификация/PO/стоимость/маржа/сроки изменяются
    только через apply после approval.

    История прогонов сохраняется: повторный анализ создаёт новый run
    (предыдущие остаются), а Issues по findings дедуплицируются fingerprint'ом
    (повторный анализ одного CR не плодит дубли — ТЗ 10.48).
    """
    __tablename__ = "change_impact_runs"
    change_request_id: Mapped[str] = mapped_column(ForeignKey("change_requests.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[str] = mapped_column(String(36), index=True)
    status: Mapped[str] = mapped_column(String(16), default="COMPLETED")  # COMPLETED | FAILED
    # Снимки агрегатов на момент прогона (суммарные последствия изменения).
    totals: Mapped[dict] = mapped_column(JsonType, default=dict)
    # Параметры прогона: auto_issues (создавались ли Issues), items_resolved/unresolved.
    params: Mapped[dict] = mapped_column(JsonType, default=dict)
    created_by: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ChangeImpactFinding(UUIDPk, Base):
    """P0-7: одно вычисленное последствие изменения (категория → сигнал → факт).

    БЫЛО→СТАЛО→ПОСЛЕДСТВИЯ: before/after/delta JSON (структурированные данные
    БД, не AI-гипотезы), evidence — первоисточники (спецификация/PO/поставка/
    baseline/расчёт). Недостаточно данных → kind="UNKNOWN" со значением null
    (не выдумываем impact). Issue создаётся автоматически для значимых
    последствий (HIGH/CRITICAL) с дедупликацией — ссылка в issue_id.
    """
    __tablename__ = "change_impact_findings"
    run_id: Mapped[str] = mapped_column(ForeignKey("change_impact_runs.id", ondelete="CASCADE"), index=True)
    change_request_id: Mapped[str] = mapped_column(String(36), index=True)
    project_id: Mapped[str] = mapped_column(String(36), index=True)
    category: Mapped[str] = mapped_column(String(16), index=True)
    # TECHNICAL|PROCUREMENT|SUPPLY|COST|REVENUE|MARGIN|SCHEDULE|RISK|WORK
    kind: Mapped[str] = mapped_column(String(32), default="INFO")
    # Тип сигнала: QUANTITY_CHANGE|PRICE_CHANGE|ADDITIONAL_ORDER|CANCELLATION|
    # PARTIAL_RECEIVED|INSTALLED_CONFLICT|DATE_SHIFT|NO_DATA|INFO
    severity: Mapped[str] = mapped_column(String(16), default="LOW", index=True)  # LOW|MEDIUM|HIGH|CRITICAL
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    before: Mapped[dict | None] = mapped_column(JsonType)   # БЫЛО (baseline/current факт)
    after: Mapped[dict | None] = mapped_column(JsonType)    # СТАЛО (proposed)
    delta: Mapped[dict | None] = mapped_column(JsonType)    # ПОСЛЕДСТВИЕ (Δ quantities/money/days/pp)
    evidence: Mapped[list] = mapped_column(JsonType, default=list)  # [{source_type, source_id, ref, note}]
    action: Mapped[str | None] = mapped_column(Text)        # что требуется (напр. доп. согласование)
    issue_id: Mapped[str | None] = mapped_column(String(64))  # созданный/привязанный Issue
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ClosureOverrideRecord(UUIDPk, OrgMixin, Base):
    """Журнал override ворот закрытия проекта (P0-4): осознанное завершение
    проекта с активными блокерами уполномоченным пользователем.

    Override НЕ исправляет и НЕ удаляет блокеры: недопоставки, открытые
    проблемы, незакрытые документы и финансовые расхождения остаются в системе
    вместе со своим evidence. Запись фиксирует только решение бизнеса
    завершить проект несмотря на блокеры (кто, когда, какие блокеры,
    состояние до/после, причина по КАЖДОМУ критическому блокеру, влияние,
    обоснование, результат).

    Override ограничен: конкретный project + конкретный переход в COMPLETED +
    снимок конкретных блокеров. Глобальных настроек не меняет, вторую
    статус-машину не создаёт — ворота закрытия остаются единственными.
    """
    __tablename__ = "closure_override_records"
    project_id: Mapped[str] = mapped_column(String(36), index=True)      # конкретный проект
    transition: Mapped[str] = mapped_column(String(32), default="COMPLETED")  # конкретный переход
    gate_status: Mapped[str] = mapped_column(String(32), default="BLOCKED")   # вердикт ворот на момент override
    blockers_snapshot: Mapped[list] = mapped_column(JsonType, default=list)   # полная структура блокеров (id/тип/описание/влияние)
    blocker_resolutions: Mapped[list] = mapped_column(JsonType, default=list) # причина по каждому блокеру: [{blocker_id, blocker_type, blocker_description, impact, override_reason}]
    before_state: Mapped[str] = mapped_column(String(32))                # статус проекта до
    after_state: Mapped[str] = mapped_column(String(32))                 # статус проекта после
    reason: Mapped[str] = mapped_column(Text)                            # общая причина (обязательное)
    financial_impact: Mapped[str] = mapped_column(Text)                  # финансовое влияние (обязательное)
    schedule_impact: Mapped[str | None] = mapped_column(Text)            # влияние на сроки (опционально)
    justification: Mapped[str] = mapped_column(Text)                     # обоснование/доказательства (обязательное)
    actor: Mapped[str | None] = mapped_column(String(36))                # кто (user_id)
    actor_role: Mapped[str | None] = mapped_column(String(255))          # роль актора
    result: Mapped[str] = mapped_column(String(32), default="EXECUTED")  # EXECUTED | FAILED | REJECTED
    created_at: Mapped[datetime] = mapped_column(default=utcnow)         # timestamp
