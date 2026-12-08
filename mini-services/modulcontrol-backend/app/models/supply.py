"""Контур поставок и склад: deliveries, аудит поставок, склад, недопоставки (ТЗ 33-35 ч.2, 4.33-4.34, 9.53-9.56)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Index, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, Timestamps, UUIDPk, utcnow
from app.models.types import JsonType, Money


class Delivery(UUIDPk, OrgMixin, Timestamps, Base):
    """Поставка/отгрузка; partial delivery поддержан (ТЗ 35 ч.2, 9.53)."""
    __tablename__ = "deliveries"
    # W14-4 (R-09-092, ТЗ 9.100): журнал поставок фильтруется по org+status,
    # карточка проекта — по org+project.
    __table_args__ = (
        UniqueConstraint("organization_id", "number", name="uq_delivery_number"),
        Index("ix_deliveries_org_status", "organization_id", "status"),
        Index("ix_deliveries_org_project", "organization_id", "project_id"),
    )
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    purchase_order_id: Mapped[str | None] = mapped_column(ForeignKey("purchase_orders.id", ondelete="SET NULL"), index=True)
    supplier_id: Mapped[str | None] = mapped_column(ForeignKey("suppliers.id", ondelete="SET NULL"))
    number: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="EXPECTED", index=True)  # EXPECTED|IN_TRANSIT|RECEIVED|INSPECTION|ACCEPTED|PARTIALLY_ACCEPTED|REJECTED (10.37)
    delivery_date: Mapped[date | None] = mapped_column(default=None)
    received_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    received_at: Mapped[datetime | None] = mapped_column(default=None)
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    waybill_number: Mapped[str | None] = mapped_column(String(128))


class DeliveryItem(UUIDPk, Base):
    """ordered vs delivered по каждой позиции; серийные номера (ТЗ 33 ч.2, 9.54)."""
    __tablename__ = "delivery_items"
    # W1-5/GAP-049 (DEF-027): уникальность позиции приёмки на уровне БД —
    # гонка параллельных receive не создаёт дублей (миграция b2c3d4e5f6a7;
    # здесь объявлена для create_all/изолированных контуров)
    __table_args__ = (
        Index("ux_delivery_items_delivery_po_item", "delivery_id", "purchase_order_item_id", unique=True),
    )
    delivery_id: Mapped[str] = mapped_column(ForeignKey("deliveries.id", ondelete="CASCADE"), index=True)
    purchase_order_item_id: Mapped[str | None] = mapped_column(ForeignKey("purchase_order_items.id", ondelete="SET NULL"), index=True)
    equipment_id: Mapped[str | None] = mapped_column(ForeignKey("equipment.id", ondelete="SET NULL"), index=True)
    specification_item_id: Mapped[str | None] = mapped_column(ForeignKey("specification_items.id", ondelete="SET NULL"), index=True)
    description: Mapped[str] = mapped_column(String(512), default="")
    ordered_quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=0)
    delivered_quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=0)
    accepted_quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=0)
    rejected_quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=0)
    condition: Mapped[str | None] = mapped_column(String(32))  # OK | DAMAGED | REPLACED | DEVIATION (ТЗ «Контур поставок»)
    serial_numbers: Mapped[list | None] = mapped_column(JsonType)
    source_document_ref: Mapped[str | None] = mapped_column(String(255))  # позиция накладной для lineage (ТЗ 9.110)
    # P0-6 (PRICE_DEVIATION): фактическая цена поставщика за единицу по накладной/счёту.
    # Nullable = факт неизвестен → аудит даёт UNKNOWN, значение не выдумывается.
    # Baseline (согласованная цена) — PurchaseOrderItem.unit_price; здесь — только факт.
    unit_price: Mapped[float | None] = mapped_column(Money, default=None)


class DeliveryAudit(UUIDPk, OrgMixin, Base):
    """Результат автоматического аудита поставки: ORDERED vs DELIVERED vs SPECIFICATION (ТЗ 6.26, 9.55)."""
    __tablename__ = "delivery_audits"
    delivery_id: Mapped[str] = mapped_column(ForeignKey("deliveries.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(32), default="PENDING")  # PENDING|OK|DEVIATIONS|FAILED
    quantity_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    equipment_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    document_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    substitution_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    # P0-6: статусы новых типов отклонений (аддитивно; семантика прежних колонок не изменена).
    # OK | DEVIATIONS | UNKNOWN — UNKNOWN = данных для вывода нет (не выдумываем отклонение).
    overdelivery_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    schedule_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")   # LATE_DELIVERY
    price_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")      # PRICE_DEVIATION
    summary: Mapped[dict | None] = mapped_column(JsonType)  # найденные отклонения
    audited_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    audited_at: Mapped[datetime] = mapped_column(default=utcnow)


class Shortage(UUIDPk, OrgMixin, Timestamps, Base):
    """Недопоставка — связана с проектной потребностью (ТЗ 34 ч.2).

    P0-6: purchase_order_item_id — ключ дедупликации недопоставок по позиции
    заказа: повторные частичные поставки ОБНОВЛЯЮТ открытую запись, а не
    создают новую (один deviation ≠ N записей в воротах закрытия).
    """
    __tablename__ = "shortages"
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    purchase_order_id: Mapped[str | None] = mapped_column(ForeignKey("purchase_orders.id", ondelete="SET NULL"))
    purchase_order_item_id: Mapped[str | None] = mapped_column(ForeignKey("purchase_order_items.id", ondelete="SET NULL"))
    delivery_id: Mapped[str | None] = mapped_column(ForeignKey("deliveries.id", ondelete="SET NULL"))
    delivery_item_id: Mapped[str | None] = mapped_column(ForeignKey("delivery_items.id", ondelete="SET NULL"))
    equipment_id: Mapped[str | None] = mapped_column(ForeignKey("equipment.id", ondelete="SET NULL"), index=True)
    specification_item_id: Mapped[str | None] = mapped_column(ForeignKey("specification_items.id", ondelete="SET NULL"))
    ordered_quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=0)
    delivered_quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=0)
    shortage_quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=0)
    status: Mapped[str] = mapped_column(String(32), default="OPEN", index=True)  # OPEN | PARTIALLY_CLOSED | CLOSED | CANCELLED
    expected_delivery_date: Mapped[date | None] = mapped_column(default=None)
    issue_id: Mapped[str | None] = mapped_column(ForeignKey("issues.id", ondelete="SET NULL"))


class Warehouse(UUIDPk, OrgMixin, Timestamps, Base):
    __tablename__ = "warehouses"
    name: Mapped[str] = mapped_column(String(255))
    address: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")


class StockItem(UUIDPk, Base):
    """Остатки: quantity / reserved (ТЗ 4.34).

    Org-изоляция (Task 26-e): колонка organization_id добавлена (ТЗ Part 4/Part 13) —
    tenant_guard (app/core/tenant_guard.py) подхватывает её по наличию в таблице:
    на flush автозаполняет из контекста запроса и блокирует cross-tenant записи.
    Nullable, потому что seed (bootstrap.py — вне зоны этой задачи) создаёт остатки
    до контекста организации; legacy-строки заполняет backfill в core/migrations.py.
    """
    __tablename__ = "stock_items"
    __table_args__ = (UniqueConstraint("warehouse_id", "equipment_id", name="uq_stock_wh_eq"),)
    organization_id: Mapped[str | None] = mapped_column(String(36), index=True)
    warehouse_id: Mapped[str] = mapped_column(ForeignKey("warehouses.id", ondelete="CASCADE"), index=True)
    equipment_id: Mapped[str] = mapped_column(ForeignKey("equipment.id", ondelete="CASCADE"), index=True)
    quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=0)
    reserved_quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=0)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class StockMovement(UUIDPk, OrgMixin, Timestamps, Base):
    """Журнал складских движений (ТЗ 4.34, 55 ч.2; W13-2 складской контур).

    Append-only ledger: приход IN (из приёмки поставки), выдача OUT на проект,
    корректировка ADJUST (инвентаризация/списание). Движения не редактируются
    и не удаляются — исправление только новым движением (компенсирующим ADJUST).
    quantity — знаковое изменение остатка; balance_after фиксирует остаток после
    движения (доказательная цепочка прихода/расхода).
    """
    __tablename__ = "stock_movements"
    __table_args__ = (Index("ix_stock_movements_org_created", "organization_id", "created_at"),)
    stock_item_id: Mapped[str] = mapped_column(ForeignKey("stock_items.id", ondelete="CASCADE"), index=True)
    warehouse_id: Mapped[str] = mapped_column(ForeignKey("warehouses.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)  # IN | OUT | ADJUST
    quantity: Mapped[float] = mapped_column(Numeric(18, 3))  # знаковое: +IN / -OUT / ±ADJUST
    balance_after: Mapped[float] = mapped_column(Numeric(18, 3), default=0)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    delivery_id: Mapped[str | None] = mapped_column(ForeignKey("deliveries.id", ondelete="SET NULL"), index=True)
    cost_id: Mapped[str | None] = mapped_column(ForeignKey("costs.id", ondelete="SET NULL"))
    reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
