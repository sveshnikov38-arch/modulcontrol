"""W14 Block F (R-09-084, ТЗ 9.92): сервис тегов — org-scoped таксономия,
привязка/снятие к сущностям, фильтрация списков по тегу.

Честные границы:
- теги НЕ подменяют структурированные поля ТЗ (9.92) — только метки
  фильтрации/группировки;
- привязка/снятие требует права изменения ЦЕЛЕВОЙ сущности ({entity}.update);
  управление справочником тегов — admin.settings (app/api/v1/governance.py);
- soft-удалённые сущности не тегируются ( guards ниже).
"""
from __future__ import annotations

from sqlalchemy import delete as sa_delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import utcnow
from app.core.errors import NotFound, ValidationFailed
from app.models.commercial import Client, Lead, Rfq, Supplier
from app.models.equipment import Equipment
from app.models.finance import Issue
from app.models.governance import EntityTag, Tag
from app.models.projects import Contract, Project
from app.models.quotes import Quote

# Ключ ресурса API → (модель, префикс права). Теги не являются способом
# обойти права: правка меток сущности = правка сущности.
ENTITY_MODELS: dict[str, tuple[type, str]] = {
    "projects": (Project, "project"),
    "clients": (Client, "client"),
    "suppliers": (Supplier, "supplier"),
    "issues": (Issue, "issue"),
    "equipment": (Equipment, "equipment"),
    "leads": (Lead, "lead"),
    "rfqs": (Rfq, "rfq"),
    "quotes": (Quote, "quote"),
    "contracts": (Contract, "contract"),
}


def entity_model(entity_type: str) -> tuple[type, str]:
    pair = ENTITY_MODELS.get(entity_type)
    if not pair:
        raise ValidationFailed(
            f"Неизвестный тип сущности: {entity_type}. Допустимо: "
            + ", ".join(sorted(ENTITY_MODELS)))
    return pair


async def load_entity(session: AsyncSession, org_id: str, entity_type: str, entity_id: str):
    """Сущность организации (org-scope; soft-удалённая = не найдена)."""
    model, _ = entity_model(entity_type)
    query = select(model).where(model.id == entity_id,
                                model.organization_id == org_id)
    if hasattr(model, "deleted_at"):
        query = query.where(model.deleted_at.is_(None))
    instance = (await session.execute(query)).scalars().first()
    if instance is None:
        raise NotFound(f"{entity_type}/{entity_id} не найден")
    return instance


async def create_tag(session: AsyncSession, org_id: str, name: str, *,
                     color: str | None = None, description: str | None = None,
                     user_id: str | None = None) -> Tag:
    name = (name or "").strip()
    if not name:
        raise ValidationFailed("Имя тега обязательно")
    if len(name) > 128:
        raise ValidationFailed("Имя тега длиннее 128 символов")
    existing = (await session.execute(select(Tag).where(
        Tag.organization_id == org_id, Tag.name == name,
        Tag.deleted_at.is_(None)))).scalars().first()
    if existing:
        from app.core.errors import ConflictError

        raise ConflictError(f"Тег «{name}» уже существует", code="TAG_EXISTS")
    tag = Tag(organization_id=org_id, name=name, color=color,
              description=description, created_by=user_id, updated_by=user_id)
    session.add(tag)
    await session.flush()
    return tag


async def assign(session: AsyncSession, org_id: str, entity_type: str,
                 entity_id: str, tag_ids: list[str], user_id: str | None) -> list[dict]:
    """Привязать теги к сущности (идемпотентно). Возвращает актуальные теги."""
    await load_entity(session, org_id, entity_type, entity_id)
    if not isinstance(tag_ids, list) or not all(isinstance(t, str) for t in tag_ids):
        raise ValidationFailed("tag_ids — список идентификаторов тегов")
    for tag_id in tag_ids:
        tag = (await session.execute(select(Tag).where(
            Tag.id == tag_id, Tag.organization_id == org_id,
            Tag.deleted_at.is_(None)))).scalars().first()
        if not tag:
            raise NotFound(f"Тег {tag_id} не найден")
        link = (await session.execute(select(EntityTag).where(
            EntityTag.organization_id == org_id, EntityTag.tag_id == tag_id,
            EntityTag.entity_type == entity_type,
            EntityTag.entity_id == entity_id))).scalars().first()
        if not link:
            session.add(EntityTag(organization_id=org_id, tag_id=tag_id,
                                  entity_type=entity_type, entity_id=entity_id,
                                  tagged_by=user_id))
    await session.flush()
    return await tags_of(session, org_id, entity_type, entity_id)


async def unassign(session: AsyncSession, org_id: str, entity_type: str,
                   entity_id: str, tag_id: str, user_id: str | None) -> list[dict]:
    await load_entity(session, org_id, entity_type, entity_id)
    await session.execute(sa_delete(EntityTag).where(
        EntityTag.organization_id == org_id, EntityTag.tag_id == tag_id,
        EntityTag.entity_type == entity_type, EntityTag.entity_id == entity_id))
    await session.flush()
    return await tags_of(session, org_id, entity_type, entity_id)


async def tags_of(session: AsyncSession, org_id: str, entity_type: str,
                  entity_id: str) -> list[dict]:
    rows = (await session.execute(
        select(Tag.id, Tag.name, Tag.color)
        .join(EntityTag, EntityTag.tag_id == Tag.id)
        .where(EntityTag.organization_id == org_id,
               EntityTag.entity_type == entity_type, EntityTag.entity_id == entity_id,
               Tag.deleted_at.is_(None))
        .order_by(Tag.name.asc()))).all()
    return [{"id": r[0], "name": r[1], "color": r[2]} for r in rows]


async def tags_for_entities(session: AsyncSession, org_id: str, entity_type: str,
                            entity_ids: list[str]) -> dict[str, list[dict]]:
    """Пакетно: {entity_id: [tags]} для обогащения списков (без N+1)."""
    entity_ids = [e for e in entity_ids if e]
    if not entity_ids:
        return {}
    rows = (await session.execute(
        select(EntityTag.entity_id, Tag.id, Tag.name, Tag.color)
        .join(Tag, Tag.id == EntityTag.tag_id)
        .where(EntityTag.organization_id == org_id,
               EntityTag.entity_type == entity_type,
               EntityTag.entity_id.in_(entity_ids),
               Tag.deleted_at.is_(None))
        .order_by(Tag.name.asc()))).all()
    out: dict[str, list[dict]] = {}
    for entity_id, tag_id, name, color in rows:
        out.setdefault(entity_id, []).append({"id": tag_id, "name": name, "color": color})
    return out


def tag_filter_subquery(org_id: str, entity_type: str, tag_id: str):
    """Подзапрос entity_id с тегом — для фильтрации списков (?tag_id=)."""
    return select(EntityTag.entity_id).where(
        EntityTag.organization_id == org_id,
        EntityTag.entity_type == entity_type,
        EntityTag.tag_id == tag_id)


async def purge_tag(session: AsyncSession, org_id: str, tag_id: str,
                    user_id: str | None) -> None:
    """Soft delete тега + снятие привязок (списки остаются чистыми)."""
    tag = (await session.execute(select(Tag).where(
        Tag.id == tag_id, Tag.organization_id == org_id,
        Tag.deleted_at.is_(None)))).scalars().first()
    if not tag:
        raise NotFound(f"Тег {tag_id} не найден")
    tag.deleted_at = utcnow()
    tag.updated_by = user_id
    await session.execute(sa_delete(EntityTag).where(
        EntityTag.organization_id == org_id, EntityTag.tag_id == tag_id))


async def count_tags(session: AsyncSession, org_id: str) -> int:
    return (await session.execute(select(func.count()).select_from(Tag).where(
        Tag.organization_id == org_id, Tag.deleted_at.is_(None)))).scalar() or 0
