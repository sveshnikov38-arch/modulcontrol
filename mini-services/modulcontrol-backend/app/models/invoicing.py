"""Invoice — счёт на оплату (R-03-072, W15-D; биллинг-контур подписки/услуг).

ОТДЕЛЕН от финансового канона проекта (app/models/finance.py: Cost/Revenue/
Budget, acts/approvals — НЕ тронуты). Invoice — это счёт ОРГАНИЗАЦИИ за план
подписки/услуги MODULCONTROL (период, сумма, статус жизненного цикла
DRAFT → ISSUED → PAID/VOID), а не документ движения денег проекта.

Связь с биллингом (app/core/billing.py): plan — снимок тарифа организации на
момент выставления (Organization.plan); subscription_id — опциональная ссылка
на подписку (в текущей модели подписка — поля Organization.plan/
plan_ends_at/billing_cycle, отдельной таблицы нет — честно задокументировано).

Common fields (ТЗ 9.6, R-09-006): id/organization_id/created_at/updated_at/
created_by/updated_by (Timestamps mixin).
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, Index, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, Timestamps, UUIDPk
from app.models.types import JsonType, Money

INVOICE_STATUSES = ["DRAFT", "ISSUED", "PAID", "VOID"]

# Легальные переходы статуса (машина счёта; всё прочее — 409/422)
INVOICE_TRANSITIONS: dict[str, set[str]] = {
    "DRAFT": {"ISSUED", "VOID"},
    "ISSUED": {"PAID", "VOID"},
    "PAID": set(),
    "VOID": set(),
}


class Invoice(UUIDPk, OrgMixin, Timestamps, Base):
    """Счёт организации: number уникален в рамках организации."""
    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("organization_id", "number", name="uq_invoice_org_number"),
        Index("ix_invoices_org_status", "organization_id", "status"),
    )
    # Счёт может адресоваться клиенту организации (внешние продажи/услуги);
    # для счетов подписки MODULCONTROL остаётся NULL (план — на организации).
    client_id: Mapped[str | None] = mapped_column(
        ForeignKey("clients.id", ondelete="SET NULL"), index=True)
    number: Mapped[str] = mapped_column(String(64))
    # Снимок тарифа на момент выставления (billing.py PLAN_*; не FK — тарифы строки)
    plan: Mapped[str | None] = mapped_column(String(32))
    # Опциональная ссылка на подписку (внешний идентификатор/будущая таблица)
    subscription_id: Mapped[str | None] = mapped_column(String(64))
    period_start: Mapped[datetime | None] = mapped_column(default=None)
    period_end: Mapped[datetime | None] = mapped_column(default=None)
    amount: Mapped[float | None] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    status: Mapped[str] = mapped_column(String(16), default="DRAFT", index=True)
    issued_at: Mapped[datetime | None] = mapped_column(default=None)
    paid_at: Mapped[datetime | None] = mapped_column(default=None)
    due_date: Mapped[datetime | None] = mapped_column(default=None)
    void_reason: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict] = mapped_column(JsonType, default=dict)
