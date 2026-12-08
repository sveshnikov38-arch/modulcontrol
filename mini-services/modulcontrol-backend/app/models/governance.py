"""W14 Block F (R-09-084/085, ТЗ 9.92-9.93): теги и пользовательские поля.

Теги (ТЗ 9.92): tags + entity_tags — org-scoped таксономия; тегирование
НЕ подменяет структурированные поля ТЗ (9.92: «структурированные поля не
заменяются тегами») — метки только для фильтрации/группировки.

Пользовательские поля (ТЗ 9.93): custom_field_definitions (пер-организация:
entity_type/key/label/type/required/options) + custom_field_values
(entity_type/entity_id/field_id/value JSON) — динамические атрибуты БЕЗ
изменения схемы: значения типизированы и валидируются по определению.

Обе группы несут полный набор общих полей ТЗ 9.6 (R-09-006): id/organization_id/
created_at/updated_at/created_by/updated_by (+ deleted_at на tags — soft delete).
"""
from __future__ import annotations

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, SoftDelete, Timestamps, UUIDPk
from app.models.types import JsonType

# Типы пользовательских полей (ТЗ 9.93) — валидация значений по типу
CUSTOM_FIELD_TYPES = ("TEXT", "NUMBER", "DATE", "BOOLEAN", "SELECT", "MULTISELECT")


class Tag(UUIDPk, OrgMixin, Timestamps, SoftDelete, Base):
    """Тег организации (ТЗ 9.92): name уникален в рамках организации."""
    __tablename__ = "tags"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_tags_org_name"),
    )
    name: Mapped[str] = mapped_column(String(128), index=True)
    color: Mapped[str | None] = mapped_column(String(16))
    description: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(64))
    updated_by: Mapped[str | None] = mapped_column(String(64))


class EntityTag(UUIDPk, OrgMixin, Timestamps, Base):
    """Привязка тега к сущности (ТЗ 9.92): entity_type — ключ ресурса API
    (projects/clients/issues/equipment/...), entity_id — id записи."""
    __tablename__ = "entity_tags"
    __table_args__ = (
        UniqueConstraint("organization_id", "tag_id", "entity_type", "entity_id",
                         name="uq_entity_tags"),
        # R-09-092: горячая выборка «все теги сущности» / «все сущности с тегом»
        Index("ix_entity_tags_org_entity", "organization_id", "entity_type", "entity_id"),
    )
    tag_id: Mapped[str] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), index=True)
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(64))
    tagged_by: Mapped[str | None] = mapped_column(String(64))


class CustomFieldDefinition(UUIDPk, OrgMixin, Timestamps, Base):
    """Определение пользовательского поля (ТЗ 9.93): key уникален для
    (организация, entity_type). SELECT/MULTISELECT обязаны иметь options."""
    __tablename__ = "custom_field_definitions"
    __table_args__ = (
        UniqueConstraint("organization_id", "entity_type", "key",
                         name="uq_custom_field_definitions_key"),
        CheckConstraint(
            "field_type IN ('TEXT','NUMBER','DATE','BOOLEAN','SELECT','MULTISELECT')",
            name="custom_field_type_allowed"),
    )
    entity_type: Mapped[str] = mapped_column(String(32), index=True)
    key: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(255))
    field_type: Mapped[str] = mapped_column(String(16), default="TEXT")
    required: Mapped[bool] = mapped_column(Boolean, default=False)
    options: Mapped[list] = mapped_column(JsonType, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str | None] = mapped_column(String(64))
    updated_by: Mapped[str | None] = mapped_column(String(64))


class CustomFieldValue(UUIDPk, OrgMixin, Timestamps, Base):
    """Значение пользовательского поля (ТЗ 9.93): value JSON — тип контролируется
    определением (TEXT/NUMBER/DATE/BOOLEAN/SELECT/MULTISELECT); одно значение
    на (field, entity)."""
    __tablename__ = "custom_field_values"
    __table_args__ = (
        UniqueConstraint("organization_id", "field_id", "entity_type", "entity_id",
                         name="uq_custom_field_values"),
        Index("ix_custom_field_values_org_entity", "organization_id", "entity_type", "entity_id"),
    )
    field_id: Mapped[str] = mapped_column(
        ForeignKey("custom_field_definitions.id", ondelete="CASCADE"), index=True)
    entity_type: Mapped[str] = mapped_column(String(32), index=True)
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    value: Mapped[dict | list | str | float | bool | None] = mapped_column(JsonType)
    created_by: Mapped[str | None] = mapped_column(String(64))
    updated_by: Mapped[str | None] = mapped_column(String(64))


__all__ = ["Tag", "EntityTag", "CustomFieldDefinition", "CustomFieldValue", "CUSTOM_FIELD_TYPES"]
