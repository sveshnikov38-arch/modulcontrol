"""Каталог оборудования: производители, категории, параметры, аналоги, офферы поставщиков (ТЗ 4.13-4.15, 9.20-9.26)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, SoftDelete, Timestamps, UUIDPk
from app.models.types import JsonType


class Manufacturer(UUIDPk, Base):
    __tablename__ = "manufacturers"
    organization_id: Mapped[str | None] = mapped_column(index=True)  # NULL = глобальный справочник
    name: Mapped[str] = mapped_column(String(128), index=True)
    normalized_name: Mapped[str] = mapped_column(String(128), index=True)
    country: Mapped[str | None] = mapped_column(String(64))
    website: Mapped[str | None] = mapped_column(String(255))


class EquipmentCategory(UUIDPk, Base):
    __tablename__ = "equipment_categories"
    organization_id: Mapped[str] = mapped_column(index=True)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("equipment_categories.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(128))
    code: Mapped[str | None] = mapped_column(String(64))


class Equipment(UUIDPk, OrgMixin, Timestamps, SoftDelete, Base):
    __tablename__ = "equipment"
    __table_args__ = (UniqueConstraint("organization_id", "manufacturer_id", "part_number", name="uq_equipment_part"),)
    manufacturer_id: Mapped[str | None] = mapped_column(ForeignKey("manufacturers.id", ondelete="SET NULL"), index=True)
    category_id: Mapped[str | None] = mapped_column(ForeignKey("equipment_categories.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(255), index=True)
    model: Mapped[str | None] = mapped_column(String(128))
    part_number: Mapped[str | None] = mapped_column(String(128), index=True)
    normalized_part_number: Mapped[str | None] = mapped_column(String(128), index=True)  # для Matching Engine
    description: Mapped[str | None] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(String(16), default="шт")
    default_currency: Mapped[str] = mapped_column(String(8), default="RUB")
    default_price: Mapped[float | None] = mapped_column(Numeric(18, 2))
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")
    technical_attributes: Mapped[dict] = mapped_column(JsonType, default=dict)


class EquipmentParameter(UUIDPk, Base):
    """Нормализованные параметры оборудования для сопоставления (ТЗ 9.22)."""
    __tablename__ = "equipment_parameters"
    equipment_id: Mapped[str] = mapped_column(ForeignKey("equipment.id", ondelete="CASCADE"), index=True)
    parameter_name: Mapped[str] = mapped_column(String(128))
    value_text: Mapped[str | None] = mapped_column(String(255))
    value_numeric: Mapped[float | None] = mapped_column(Numeric(18, 4))
    value_unit: Mapped[str | None] = mapped_column(String(32))
    normalized_value: Mapped[str | None] = mapped_column(String(255))
    source: Mapped[str | None] = mapped_column(String(64))


class EquipmentAlternative(UUIDPk, OrgMixin, Timestamps, Base):
    """Аналоги: AI не может превратить POTENTIAL в APPROVED без workflow (ТЗ 4.14, 15 ч.2)."""
    __tablename__ = "equipment_alternatives"
    source_equipment_id: Mapped[str] = mapped_column(ForeignKey("equipment.id", ondelete="CASCADE"), index=True)
    alternative_equipment_id: Mapped[str] = mapped_column(ForeignKey("equipment.id", ondelete="CASCADE"))
    classification: Mapped[str] = mapped_column(String(32), default="UNKNOWN")  # ORIGINAL..UNKNOWN
    compatibility_score: Mapped[float | None] = mapped_column(Numeric(5, 4))
    reason: Mapped[str | None] = mapped_column(Text)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(default=None)


class SupplierOffer(UUIDPk, OrgMixin, Timestamps, Base):
    """Где купить, цена/срок (ТЗ 4.15, 9.25)."""
    __tablename__ = "supplier_offers"
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id", ondelete="CASCADE"), index=True)
    equipment_id: Mapped[str] = mapped_column(ForeignKey("equipment.id", ondelete="CASCADE"), index=True)
    external_article: Mapped[str | None] = mapped_column(String(128))
    price: Mapped[float | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    availability: Mapped[str] = mapped_column(String(32), default="UNKNOWN")  # IN_STOCK..DISCONTINUED (ТЗ 12.31)
    lead_time_days: Mapped[int | None] = mapped_column(Integer)
    minimum_quantity: Mapped[float | None] = mapped_column(Numeric(18, 3))
    valid_from: Mapped[date | None] = mapped_column(default=None)
    valid_to: Mapped[date | None] = mapped_column(default=None)
    source: Mapped[str] = mapped_column(String(32), default="MANUAL")  # MANUAL | IMPORT | API | EMAIL
    last_price_update: Mapped[datetime | None] = mapped_column(default=None)


class SupplierPriceHistory(UUIDPk, Base):
    """История цен — не перезаписывается (ТЗ 9.26, 12.30).

    W2-3 (roadmap C-5): supplier_quote_id — ссылка на принятое КП поставщика,
    из которого зафиксирована цена (трассировка источника + идемпотентность
    записи: КП добавляется в историю не более одного раза). Nullable +
    ondelete SET NULL: история переживает удаление КП (append-only).
    """
    __tablename__ = "supplier_price_history"
    organization_id: Mapped[str] = mapped_column(index=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id", ondelete="CASCADE"), index=True)
    equipment_id: Mapped[str] = mapped_column(ForeignKey("equipment.id", ondelete="CASCADE"), index=True)
    supplier_quote_id: Mapped[str | None] = mapped_column(
        ForeignKey("supplier_quotes.id", ondelete="SET NULL"), index=True)
    price: Mapped[float] = mapped_column(Numeric(18, 2))
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    recorded_at: Mapped[datetime] = mapped_column(index=True)
    source: Mapped[str] = mapped_column(String(32), default="MANUAL")
