"""Закупочный контур: потребность, заявки, КП поставщиков, заказы (ТЗ 27-32 ч.2, 4.30-4.32, 9.47-9.52)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, Timestamps, UUIDPk, utcnow
from app.models.types import Money


class ProcurementRequest(UUIDPk, OrgMixin, Timestamps, Base):
    """Закупочная потребность проекта (ТЗ 27-28 ч.2, 9.47)."""
    __tablename__ = "procurement_requests"
    # W14-4 (R-09-092, ТЗ 9.100): систематические составные индексы горячих
    # выборок org+status (список заявок по статусу) и org+project (потребность
    # проекта). Ранее были только одиночные индексы по каждой колонке.
    __table_args__ = (
        UniqueConstraint("organization_id", "number", name="uq_proc_request_number"),
        Index("ix_procurement_requests_org_status", "organization_id", "status"),
        Index("ix_procurement_requests_org_project", "organization_id", "project_id"),
    )
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    number: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", index=True)  # DRAFT|IN_REVIEW|APPROVED|ORDERED|CLOSED|CANCELLED
    requested_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    required_date: Mapped[date | None] = mapped_column(default=None)
    priority: Mapped[str] = mapped_column(String(16), default="NORMAL")


class ProcurementRequestItem(UUIDPk, Base):
    __tablename__ = "procurement_request_items"
    # W14-4 (R-09-086, ТЗ 9.94): позиционные количества > 0 и цены >= 0 —
    # на уровне БД, а не только сервисной валидации (NULL проходит CHECK —
    # nullable planned_price «цена неизвестна» остаётся легальной).
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_pos"),
        CheckConstraint("planned_price >= 0", name="planned_price_nonneg"),
    )
    procurement_request_id: Mapped[str] = mapped_column(ForeignKey("procurement_requests.id", ondelete="CASCADE"), index=True)
    equipment_id: Mapped[str | None] = mapped_column(ForeignKey("equipment.id", ondelete="SET NULL"), index=True)
    specification_item_id: Mapped[str | None] = mapped_column(ForeignKey("specification_items.id", ondelete="SET NULL"))
    quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=1)
    planned_price: Mapped[float | None] = mapped_column(Money)
    required_date: Mapped[date | None] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(String(32), default="OPEN")  # OPEN|QUOTED|ORDERED|FULFILLED|CANCELLED
    supplier_id: Mapped[str | None] = mapped_column(ForeignKey("suppliers.id", ondelete="SET NULL"))


class SupplierQuote(UUIDPk, OrgMixin, Timestamps, Base):
    """КП поставщика на закупку (ТЗ 29-30 ч.2, 9.49)."""
    __tablename__ = "supplier_quotes"
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id", ondelete="CASCADE"), index=True)
    procurement_request_id: Mapped[str] = mapped_column(ForeignKey("procurement_requests.id", ondelete="CASCADE"), index=True)
    number: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="RECEIVED")  # REQUESTED|RECEIVED|COMPARING|ACCEPTED|REJECTED|EXPIRED
    valid_until: Mapped[date | None] = mapped_column(default=None)
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    total: Mapped[float | None] = mapped_column(Money)
    delivery_days: Mapped[int | None] = mapped_column(Integer)
    payment_terms: Mapped[str | None] = mapped_column(String(128))
    warranty_months: Mapped[int | None] = mapped_column(Integer)
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    ai_comment: Mapped[str | None] = mapped_column(Text)  # рекомендация с обоснованием, не решение (ТЗ 6.24)


class SupplierQuoteItem(UUIDPk, Base):
    __tablename__ = "supplier_quote_items"
    # W14-4 (R-09-086, ТЗ 9.94): количество позиции КП поставщика > 0, цена >= 0.
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_pos"),
        CheckConstraint("unit_price >= 0", name="unit_price_nonneg"),
    )
    supplier_quote_id: Mapped[str] = mapped_column(ForeignKey("supplier_quotes.id", ondelete="CASCADE"), index=True)
    equipment_id: Mapped[str | None] = mapped_column(ForeignKey("equipment.id", ondelete="SET NULL"), index=True)
    description: Mapped[str] = mapped_column(String(512))
    quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=1)
    unit_price: Mapped[float] = mapped_column(Money, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    delivery_days: Mapped[int | None] = mapped_column(Integer)
    is_alternative: Mapped[bool] = mapped_column(default=False)
    notes: Mapped[str | None] = mapped_column(Text)


class PurchaseOrder(UUIDPk, OrgMixin, Timestamps, Base):
    """Заказ поставщику (ТЗ 31 ч.2, 4.32, 9.51)."""
    __tablename__ = "purchase_orders"
    # W14-4 (R-09-092, ТЗ 9.100): составные индексы org+status/org+project.
    __table_args__ = (
        UniqueConstraint("organization_id", "number", name="uq_po_number"),
        Index("ix_purchase_orders_org_status", "organization_id", "status"),
        Index("ix_purchase_orders_org_project", "organization_id", "project_id"),
    )
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id", ondelete="SET NULL"), index=True)
    procurement_request_id: Mapped[str | None] = mapped_column(ForeignKey("procurement_requests.id", ondelete="SET NULL"))
    number: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", index=True)  # DRAFT..CLOSED (ТЗ 10.36)
    order_date: Mapped[date | None] = mapped_column(default=None)
    expected_delivery_date: Mapped[date | None] = mapped_column(default=None)
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    total: Mapped[float] = mapped_column(Money, default=0)
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class PurchaseOrderItem(UUIDPk, Base):
    __tablename__ = "purchase_order_items"
    # W14-4 (R-09-086, ТЗ 9.94): заказанное количество > 0, цена >= 0.
    # received_quantity НЕ ограничивается (>0): 0 = «пока ничего не принято» —
    # легальное начальное состояние позиции до поставки.
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_pos"),
        CheckConstraint("unit_price >= 0", name="unit_price_nonneg"),
    )
    purchase_order_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"), index=True)
    equipment_id: Mapped[str | None] = mapped_column(ForeignKey("equipment.id", ondelete="SET NULL"), index=True)
    specification_item_id: Mapped[str | None] = mapped_column(ForeignKey("specification_items.id", ondelete="SET NULL"), index=True)
    description: Mapped[str] = mapped_column(String(512), default="")
    quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=1)
    unit: Mapped[str | None] = mapped_column(String(16), default="шт")
    unit_price: Mapped[float] = mapped_column(Money, default=0)
    received_quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=0)
    expected_date: Mapped[date | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
