"""W16 Module A (R-01-043, ТЗ ч.1 §29): отраслевая конфигурация.

Единый масштабируемый механизм Industry→Rules→Document Types→Equipment Types→
Workflows→Validation Rules: ядро отраслево-нейтрально, отраслевая специфика —
конфигурация организации (org-scoped пакеты), а не код.

- IndustryProfile — отраслевой профиль-пакет: ссылки на сущности уже существующих
  конфигурируемых уровней (BusinessRule / DocumentType / EquipmentCategory /
  WorkflowDefinition / feature_flags) + произвольные validation rules (JSON
  условий в формате rule_engine). Активация профиля = привязка к организации
  (organizations.settings.industry_profile_id) с аудитом.
- DocumentType — справочник типов документов (ранее document_type — свободная
  строка): code/name/status/default_classification, org-scoped, UNIQUE per org.
"""
from __future__ import annotations

from sqlalchemy import CheckConstraint, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, Timestamps, UUIDPk
from app.models.types import JsonType

INDUSTRY_STATUSES = ("DRAFT", "ACTIVE", "ARCHIVED")
DOC_TYPE_STATUSES = ("ACTIVE", "ARCHIVED")

# Уровни цепочки конфигурации (канонические ключи IndustryProfile.config)
INDUSTRY_CONFIG_LEVELS = (
    "rules",                 # BusinessRule.id
    "document_types",        # DocumentType.code
    "equipment_categories",  # EquipmentCategory.id
    "workflows",             # WorkflowDefinition.id
    "validation_rules",      # [{name, entity_type, condition, action, priority}]
)


class IndustryProfile(UUIDPk, Timestamps, OrgMixin, Base):
    """Отраслевой профиль организации (пакет отраслевых правил и справочников)."""
    __tablename__ = "industry_profiles"
    __table_args__ = (
        UniqueConstraint("organization_id", "code", name="uq_industry_profile_org_code"),
        CheckConstraint(
            "status IN ('DRAFT','ACTIVE','ARCHIVED')", name="industry_status_allowed"),
    )
    code: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(String(1024), default="")
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", index=True)
    # {"rules": [id...], "document_types": [code...], "equipment_categories": [id...],
    #  "workflows": [id...], "validation_rules": [{name, entity_type, condition, action}...]}
    config: Mapped[dict] = mapped_column(JsonType, default=dict)
    created_by: Mapped[str | None] = mapped_column(String(64))


class DocumentType(UUIDPk, Timestamps, OrgMixin, Base):
    """Справочник типов документов организации (ТЗ ч.1 §29: Document Types)."""
    __tablename__ = "document_types"
    __table_args__ = (
        UniqueConstraint("organization_id", "code", name="uq_document_type_org_code"),
        CheckConstraint("status IN ('ACTIVE','ARCHIVED')", name="doc_type_status_allowed"),
    )
    code: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE", index=True)
    # подсказка классификации документа (попадает в documents.classification)
    default_classification: Mapped[str] = mapped_column(String(64), default="")
