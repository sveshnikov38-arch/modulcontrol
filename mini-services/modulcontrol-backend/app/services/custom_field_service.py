"""W14 Block F (R-09-085, ТЗ 9.93): пользовательские поля — определения +
значения с типовой валидацией; включение значений в ответы сущностей.

Честные границы:
- определения — org-scoped конфигурация (admin.settings);
- запись значения требует права изменения целевой сущности ({entity}.update);
- значения типизированы по определению: TEXT/NUMBER/DATE/BOOLEAN/SELECT/
  MULTISELECT; SELECT/MULTISELECT обязаны иметь options, значение — из options;
- «включение в ответы» — additive-ключ custom_fields {key: value} в карточках
  и списках (crud.py enrichment), схема сущностей не меняется (ТЗ 9.93:
  динамические атрибуты без изменения схемы).
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import utcnow
from app.core.errors import ConflictError, NotFound, ValidationFailed
from app.models.governance import CUSTOM_FIELD_TYPES, CustomFieldDefinition, CustomFieldValue
from app.services.tag_service import load_entity  # единый реестр сущностей/org-guard


def _normalize_key(key: str) -> str:
    key = (key or "").strip().lower()
    if not key:
        raise ValidationFailed("key обязателен")
    if len(key) > 64 or not all(c.isalnum() or c in "._-" for c in key):
        raise ValidationFailed(
            "key: до 64 символов, латиница/цифры/._- (пример: warranty_months)")
    return key


async def create_definition(session: AsyncSession, org_id: str, data: dict,
                            user_id: str | None) -> CustomFieldDefinition:
    entity_type = (data.get("entity_type") or "").strip()
    if entity_type not in {t for t in _entity_keys()}:
        raise ValidationFailed(
            f"Неизвестный entity_type: {entity_type}. Допустимо: "
            + ", ".join(sorted(_entity_keys())))
    key = _normalize_key(str(data.get("key") or ""))
    label = (data.get("label") or "").strip()
    if not label:
        raise ValidationFailed("label обязателен")
    field_type = (data.get("field_type") or "TEXT").upper()
    if field_type not in CUSTOM_FIELD_TYPES:
        raise ValidationFailed(
            f"field_type недопустим: {field_type}. Допустимо: "
            + ", ".join(CUSTOM_FIELD_TYPES))
    options = data.get("options") or []
    if field_type in ("SELECT", "MULTISELECT"):
        if not isinstance(options, list) or not options:
            raise ValidationFailed("SELECT/MULTISELECT требуют непустой список options")
        options = [str(o) for o in options]
    elif options:
        raise ValidationFailed("options допустимы только для SELECT/MULTISELECT")
    existing = (await session.execute(select(CustomFieldDefinition).where(
        CustomFieldDefinition.organization_id == org_id,
        CustomFieldDefinition.entity_type == entity_type,
        CustomFieldDefinition.key == key))).scalars().first()
    if existing:
        raise ConflictError(
            f"Поле key={key} для {entity_type} уже определено", code="FIELD_EXISTS")
    definition = CustomFieldDefinition(
        organization_id=org_id, entity_type=entity_type, key=key, label=label,
        field_type=field_type, required=bool(data.get("required")),
        options=options, is_active=True, created_by=user_id, updated_by=user_id)
    session.add(definition)
    await session.flush()
    return definition


def _entity_keys() -> set[str]:
    from app.services.tag_service import ENTITY_MODELS

    return set(ENTITY_MODELS)


async def get_definition(session: AsyncSession, org_id: str, field_id: str) \
        -> CustomFieldDefinition:
    definition = (await session.execute(select(CustomFieldDefinition).where(
        CustomFieldDefinition.id == field_id,
        CustomFieldDefinition.organization_id == org_id))).scalars().first()
    if not definition:
        raise NotFound(f"Пользовательское поле {field_id} не найдено")
    return definition


def validate_value(definition: CustomFieldDefinition, value) -> object:
    """Типовая валидация значения по определению (ТЗ 9.93)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        if definition.required:
            raise ValidationFailed(
                f"Поле «{definition.label}» обязательно")
        return None
    ftype = definition.field_type
    try:
        if ftype == "TEXT":
            return str(value)
        if ftype == "NUMBER":
            if isinstance(value, bool):
                raise ValueError
            return float(value)
        if ftype == "BOOLEAN":
            if isinstance(value, bool):
                return value
            if str(value).lower() in ("true", "1", "yes", "да"):
                return True
            if str(value).lower() in ("false", "0", "no", "нет"):
                return False
            raise ValueError
        if ftype == "DATE":
            text = str(value)
            for fmt_len in (10,):
                if len(text) >= fmt_len:
                    dt.date.fromisoformat(text[:fmt_len])
                    return text
            raise ValueError
        if ftype == "SELECT":
            text = str(value)
            if text not in [str(o) for o in (definition.options or [])]:
                raise ValueError
            return text
        if ftype == "MULTISELECT":
            if not isinstance(value, list):
                raise ValueError
            allowed = [str(o) for o in (definition.options or [])]
            if any(str(v) not in allowed for v in value):
                raise ValueError
            return [str(v) for v in value]
    except ValueError as exc:
        raise ValidationFailed(
            f"Значение поля «{definition.label}» не соответствует типу {ftype}"
            + (f"; допустимо: {definition.options}" if ftype in ("SELECT", "MULTISELECT") else ""),
            details={"field": definition.key, "field_type": ftype}) from exc
    raise ValidationFailed(f"Неизвестный тип поля: {ftype}")


async def set_values(session: AsyncSession, org_id: str, entity_type: str,
                     entity_id: str, values: dict, user_id: str | None) -> dict:
    """Upsert значений {field_id|key: value} для сущности (org-scope)."""
    await load_entity(session, org_id, entity_type, entity_id)
    if not isinstance(values, dict) or not values:
        raise ValidationFailed("values — непустой объект {field_id|key: value}")
    definitions = (await session.execute(select(CustomFieldDefinition).where(
        CustomFieldDefinition.organization_id == org_id,
        CustomFieldDefinition.entity_type == entity_type))).scalars().all()
    by_id = {d.id: d for d in definitions}
    by_key = {d.key: d for d in definitions}
    result = {}
    for raw_key, value in values.items():
        definition = by_id.get(raw_key) or by_key.get(str(raw_key).strip().lower())
        if not definition or not definition.is_active:
            raise NotFound(f"Пользовательское поле {raw_key} не определено для {entity_type}")
        validated = validate_value(definition, value)
        row = (await session.execute(select(CustomFieldValue).where(
            CustomFieldValue.organization_id == org_id,
            CustomFieldValue.field_id == definition.id,
            CustomFieldValue.entity_type == entity_type,
            CustomFieldValue.entity_id == entity_id))).scalars().first()
        if validated is None:
            if row:
                await session.delete(row)
            result[definition.key] = None
            continue
        if row:
            row.value = validated
            row.updated_by = user_id
        else:
            session.add(CustomFieldValue(
                organization_id=org_id, field_id=definition.id,
                entity_type=entity_type, entity_id=entity_id,
                value=validated, created_by=user_id, updated_by=user_id))
        result[definition.key] = validated
    await session.flush()
    return result


async def values_for_entities(session: AsyncSession, org_id: str, entity_type: str,
                              entity_ids: list[str]) -> dict[str, dict]:
    """Пакетно: {entity_id: {key: value}} — обогащение списков/карточек."""
    entity_ids = [e for e in entity_ids if e]
    if not entity_ids:
        return {}
    rows = (await session.execute(
        select(CustomFieldValue.entity_id, CustomFieldDefinition.key,
               CustomFieldValue.value)
        .join(CustomFieldDefinition,
              CustomFieldDefinition.id == CustomFieldValue.field_id)
        .where(CustomFieldValue.organization_id == org_id,
               CustomFieldValue.entity_type == entity_type,
               CustomFieldValue.entity_id.in_(entity_ids)))).all()
    out: dict[str, dict] = {}
    for entity_id, key, value in rows:
        out.setdefault(entity_id, {})[key] = value
    return out


async def missing_required(session: AsyncSession, org_id: str, entity_type: str,
                           entity_id: str) -> list[dict]:
    """Незаполненные обязательные поля сущности (для Data Quality R-09-104)."""
    definitions = (await session.execute(select(CustomFieldDefinition).where(
        CustomFieldDefinition.organization_id == org_id,
        CustomFieldDefinition.entity_type == entity_type,
        CustomFieldDefinition.required.is_(True),
        CustomFieldDefinition.is_active.is_(True)))).scalars().all()
    if not definitions:
        return []
    filled = await values_for_entities(session, org_id, entity_type, [entity_id])
    values = filled.get(entity_id) or {}
    return [{"key": d.key, "label": d.label}
            for d in definitions if values.get(d.key) in (None, "", [])]


async def serialize_definition(definition: CustomFieldDefinition) -> dict:
    return {"id": definition.id, "entity_type": definition.entity_type,
            "key": definition.key, "label": definition.label,
            "field_type": definition.field_type, "required": bool(definition.required),
            "options": definition.options or [], "is_active": bool(definition.is_active),
            "created_at": definition.created_at.isoformat() if definition.created_at else None,
            "updated_at": definition.updated_at.isoformat() if definition.updated_at else None}


async def deactivate_definition(session: AsyncSession, org_id: str, field_id: str,
                                user_id: str | None) -> dict:
    """DELETE определения: если есть значения — soft (is_active=False, значения
    сохраняются — история); иначе удаляется физически (мусор не копится)."""
    definition = await get_definition(session, org_id, field_id)
    used = (await session.execute(select(CustomFieldValue.id).where(
        CustomFieldValue.field_id == definition.id))).first()
    if used:
        definition.is_active = False
        definition.updated_by = user_id
        definition.updated_at = utcnow()
        await session.flush()
        return {"deleted": False, "deactivated": True, "id": definition.id}
    await session.delete(definition)
    return {"deleted": True, "deactivated": False, "id": definition.id}
