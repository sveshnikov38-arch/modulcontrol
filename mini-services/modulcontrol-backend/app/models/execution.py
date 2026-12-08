"""Контур исполнения: пакеты работ, задачи, установленное оборудование, акты, as-built, handover (ТЗ 36-42 ч.2, 4.35-4.38, 9.57-9.64)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, Timestamps, UUIDPk, utcnow
from app.models.types import JsonType, Money


class WorkPackage(UUIDPk, OrgMixin, Timestamps, Base):
    """Пакет работ: монтаж, кабельные работы, ПНР и т.д. (ТЗ 36-37 ч.2, 9.57)."""
    __tablename__ = "work_packages"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    code: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str | None] = mapped_column(Text)
    planned_start: Mapped[date | None] = mapped_column(default=None)
    planned_end: Mapped[date | None] = mapped_column(default=None)
    actual_start: Mapped[date | None] = mapped_column(default=None)
    actual_end: Mapped[date | None] = mapped_column(default=None)
    progress_percent: Mapped[float] = mapped_column(Numeric(5, 2), default=0)
    status: Mapped[str] = mapped_column(String(32), default="PLANNED", index=True)  # PLANNED|READY|IN_PROGRESS|BLOCKED|COMPLETED|ACCEPTED (10.40)
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    readiness: Mapped[dict | None] = mapped_column(JsonType)  # Execution Readiness (ТЗ 10.41)


class Task(UUIDPk, OrgMixin, Timestamps, Base):
    """Задачи (ТЗ 4.36 tasks, 9.58)."""
    __tablename__ = "tasks"
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    work_package_id: Mapped[str | None] = mapped_column(ForeignKey("work_packages.id", ondelete="SET NULL"), index=True)
    issue_id: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    assignee_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(32), default="NEW", index=True)  # NEW|IN_PROGRESS|DONE|CANCELLED|OVERDUE
    priority: Mapped[str] = mapped_column(String(16), default="NORMAL")
    source_type: Mapped[str | None] = mapped_column(String(32))  # RULE | AI | USER | ESCALATION (ТЗ 10.74)
    source_id: Mapped[str | None] = mapped_column(String(64))
    planned_start: Mapped[datetime | None] = mapped_column(default=None)
    planned_end: Mapped[datetime | None] = mapped_column(default=None)
    due_date: Mapped[datetime | None] = mapped_column(default=None)
    actual_start: Mapped[datetime | None] = mapped_column(default=None)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)


class InstalledEquipment(UUIDPk, OrgMixin, Timestamps, Base):
    """Реестр фактически установленного оборудования — ключ связки SPEC→DELIVERY→INSTALL (ТЗ 38-39 ч.2, 9.59)."""
    __tablename__ = "installed_equipment"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    equipment_id: Mapped[str | None] = mapped_column(ForeignKey("equipment.id", ondelete="SET NULL"), index=True)
    specification_item_id: Mapped[str | None] = mapped_column(ForeignKey("specification_items.id", ondelete="SET NULL"), index=True)
    delivery_item_id: Mapped[str | None] = mapped_column(ForeignKey("delivery_items.id", ondelete="SET NULL"), index=True)
    work_package_id: Mapped[str | None] = mapped_column(ForeignKey("work_packages.id", ondelete="SET NULL"))
    model: Mapped[str | None] = mapped_column(String(128))
    serial_number: Mapped[str | None] = mapped_column(String(128), index=True)
    location: Mapped[str | None] = mapped_column(String(255))
    quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=1)
    installation_date: Mapped[date | None] = mapped_column(default=None)
    installed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    data_source: Mapped[str] = mapped_column(String(32), default="MANUAL")  # MANUAL | MOBILE | AI | IMPORT
    status: Mapped[str] = mapped_column(String(32), default="INSTALLED")  # INSTALLED | VERIFIED | APPROVED | REJECTED
    verification_status: Mapped[str] = mapped_column(String(16), default="PENDING")  # PENDING|VERIFIED|CONFLICT (ТЗ 38 ч.2)
    notes: Mapped[str | None] = mapped_column(Text)


class Act(UUIDPk, OrgMixin, Timestamps, Base):
    """Акты выполненных работ (ТЗ 4.37, 9.63).

    Версионирование коррекции (D-1, W5 25.10.2026): изменение суммы
    УТВЕРЖДЁННОГО акта выполняется ТОЛЬКО через новую версию — отдельную
    запись, связанную с исходной (POST /acts/{id}/correct). Исходная
    утверждённая запись сохраняется неизменной как финансовое доказательство:
    сумма, номер, дата и approved_by (последний утверждающий — исторический
    факт) не перезаписываются; аннулирование исходной версии записывается
    в аудит. Связи цепочки версий:
      supersedes_act_id     — на НОВОЙ версии: указывает на исходную;
      superseded_by_act_id  — на ИСХОДНОЙ: указывает на замещающую версию
                              (исходная после коррекции терминальна —
                              переходы и удаление запрещены, ACT_SUPERSEDED);
      version_number        — 1 у исходной, N+1 у каждой следующей;
      correction_reason     — обязательная причина коррекции на новой версии.
    Версионные поля управляются ТОЛЬКО сервером (не входят в write_fields
    generic API — обхода создания «фиктивных версий» через PATCH нет).
    """
    __tablename__ = "acts"
    __table_args__ = (UniqueConstraint("organization_id", "number", name="uq_act_number"),)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    work_package_id: Mapped[str | None] = mapped_column(ForeignKey("work_packages.id", ondelete="SET NULL"))
    number: Mapped[str] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(32), default="WORKS")  # WORKS | EQUIPMENT | INSTALLATION
    status: Mapped[str] = mapped_column(String(32), default="DRAFT")  # DRAFT|SUBMITTED|APPROVED|REJECTED
    act_date: Mapped[date | None] = mapped_column(default=None)
    amount: Mapped[float | None] = mapped_column(Money)
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # D-1 версионирование (см. docstring): серверные поля коррекции
    version_number: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    supersedes_act_id: Mapped[str | None] = mapped_column(
        ForeignKey("acts.id", ondelete="SET NULL"), index=True)
    superseded_by_act_id: Mapped[str | None] = mapped_column(ForeignKey("acts.id", ondelete="SET NULL"))
    correction_reason: Mapped[str | None] = mapped_column(Text)


class AsBuiltDocument(UUIDPk, OrgMixin, Timestamps, Base):
    """Исполнительная документация (ТЗ 40 ч.2, 4.38, 9.62)."""
    __tablename__ = "as_built_documents"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(32), default="RECEIVED")  # RECEIVED|CHECKED|CONFLICT|APPROVED
    checked_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    checked_at: Mapped[datetime | None] = mapped_column(default=None)
    # W1-6/GAP-047 (DEF-025): аудируемый автор утверждения — заполняется СЕРВЕРОМ
    # при CHECKED→APPROVED (переход /as-built/{id}/transition); APPROVED без
    # approved_by/at невозможен (тест W1-6). API-ключи утверждение не выполняют.
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(default=None)
    conflict_summary: Mapped[dict | None] = mapped_column(JsonType)


class AsBuiltItem(UUIDPk, Base):
    __tablename__ = "as_built_items"
    as_built_document_id: Mapped[str] = mapped_column(ForeignKey("as_built_documents.id", ondelete="CASCADE"), index=True)
    equipment_id: Mapped[str | None] = mapped_column(ForeignKey("equipment.id", ondelete="SET NULL"), index=True)
    installed_equipment_id: Mapped[str | None] = mapped_column(ForeignKey("installed_equipment.id", ondelete="SET NULL"))
    description: Mapped[str] = mapped_column(String(512), default="")
    quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=1)
    status: Mapped[str] = mapped_column(String(32), default="MATCHED")  # MATCHED | MISSING | EXTRA | CHANGED (ТЗ 6.29)


class HandoverCheck(UUIDPk, OrgMixin, Timestamps, Base):
    """Handover Audit: комплексная проверка готовности (ТЗ 41-42 ч.2, 9.64)."""
    __tablename__ = "handover_checks"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(32), default="IN_PROGRESS")  # IN_PROGRESS|COMPLETED|FAILED
    readiness_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")  # READY|READY_WITH_WARNINGS|NOT_READY|UNKNOWN
    scores: Mapped[dict | None] = mapped_column(JsonType)  # {DOCUMENTATION: 92, EQUIPMENT: 100, ...} (ТЗ 42 ч.2)
    overall_score: Mapped[float | None] = mapped_column(Numeric(5, 2))
    reasons: Mapped[list | None] = mapped_column(JsonType)  # причины НЕ готовности
    blockers: Mapped[list | None] = mapped_column(JsonType)
    started_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    completed_at: Mapped[datetime | None] = mapped_column(default=None)


class HandoverCheckItem(UUIDPk, Base):
    __tablename__ = "handover_check_items"
    handover_check_id: Mapped[str] = mapped_column(ForeignKey("handover_checks.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(32))  # EQUIPMENT|DOCUMENTS|CHANGES|WORKS|ISSUES|FINANCE
    description: Mapped[str] = mapped_column(String(512))
    status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")  # PASS|WARNING|FAIL|UNKNOWN
    evidence_id: Mapped[str | None] = mapped_column(ForeignKey("evidence.id", ondelete="SET NULL"))
    entity_type: Mapped[str | None] = mapped_column(String(32))
    entity_id: Mapped[str | None] = mapped_column(String(64))
