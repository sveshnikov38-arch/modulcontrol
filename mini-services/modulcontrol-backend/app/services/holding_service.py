"""W16 Module A (R-02-061, ТЗ ч.2 §61): холдинговая иерархия организаций.

Holding→Company A/B/C:
- структура (parent_org_id) с защитой от циклов и глубины;
- ДАННЫЕ строго изолированы (OrgMixin/tenant_guard не затронуты) — холдинг
  НИКОГДА не видит клиентов/финансы дочерних организаций через обычные
  контуры; изолированные проверки — tests/w16_block_a_industry_holding.py;
- наследуются ТОЛЬКО настройки/политики: effective settings = слияние цепочки
  root→...→org (дочерняя организация переопределяет родителя).
"""
from __future__ import annotations

from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import db as db_context
from app.core.errors import ValidationFailed
from app.models.tenancy import Organization

MAX_HOLDING_DEPTH = 3  # холдинг → компания → филиал (ТЗ ч.2 §61: A/B/C)


@contextmanager
def holding_structure_scope():
    """System-scope для структурных записей холдинга (создание дочерней org).

    Легитимное исключение tenant_guard (аналог /auth/register): endpoint
    permission-gated (holding.manage); создаются строки С НОВОЙ organization_id
    (Organizations/Members/UserRole/аудит обеих org). Все обычные контуры
    продолжают жёстко проверяться guard'ом.
    """
    tok_org = db_context.current_organization_id.set(None)
    tok_user = db_context.current_user_id.set(None)
    tok_actor = db_context.current_actor_type.set("SYSTEM")
    try:
        yield
    finally:
        db_context.current_organization_id.reset(tok_org)
        db_context.current_user_id.reset(tok_user)
        db_context.current_actor_type.reset(tok_actor)


async def get_org(session: AsyncSession, org_id: str) -> Organization | None:
    return (await session.execute(
        select(Organization).where(Organization.id == org_id))).scalars().first()


async def ancestor_chain(session: AsyncSession, org: Organization) -> list[Organization]:
    """Цепочка родителей от непосредственного родителя до корня (без org)."""
    chain: list[Organization] = []
    seen: set[str] = {org.id}
    current = org
    while current.parent_org_id:
        parent = await get_org(session, current.parent_org_id)
        if parent is None or parent.id in seen:
            break  # оборванная ссылка/цикл в данных — не зацикливаемся
        chain.append(parent)
        seen.add(parent.id)
        current = parent
    return chain


async def descendant_ids(session: AsyncSession, org_id: str) -> list[str]:
    """Все id организаций поддерева org_id (кроме самой org_id)."""
    children = (await session.execute(
        select(Organization.id).where(Organization.parent_org_id == org_id))).scalars().all()
    result: list[str] = []
    frontier = list(children)
    seen: set[str] = set()
    while frontier:
        current = frontier.pop(0)
        if current in seen:
            continue
        seen.add(current)
        result.append(current)
        next_children = (await session.execute(
            select(Organization.id).where(Organization.parent_org_id == current))).scalars().all()
        frontier.extend(next_children)
    return result


async def assert_no_cycle(session: AsyncSession, org: Organization, new_parent_id: str | None) -> None:
    """Запрет циклов и превышения глубины при установке parent_org_id."""
    if new_parent_id is None:
        return
    if new_parent_id == org.id:
        raise ValidationFailed("Организация не может быть родителем самой себя")
    parent = await get_org(session, new_parent_id)
    if parent is None:
        raise ValidationFailed("Родительская организация не найдена")
    if parent.status != "ACTIVE":
        raise ValidationFailed("Родительская организация не активна")
    # новый родитель не может находиться в поддереве org (иначе цикл)
    if new_parent_id in await descendant_ids(session, org.id):
        raise ValidationFailed("Цикл в холдинговой иерархии запрещён: родитель находится в поддереве организации")
    # высота итоговой структуры: предки нового родителя + родитель + поддерево org
    subtree_height = await _subtree_height(session, org.id)
    total_height = len(await ancestor_chain(session, parent)) + 1 + subtree_height
    if total_height > MAX_HOLDING_DEPTH:
        raise ValidationFailed(
            f"Превышена максимальная глубина холдинговой иерархии ({MAX_HOLDING_DEPTH})")


async def _subtree_height(session: AsyncSession, org_id: str) -> int:
    """Высота поддерева org_id (сама org = 1; org с ребёнком = 2)."""
    children = (await session.execute(
        select(Organization.id).where(Organization.parent_org_id == org_id))).scalars().all()
    return 1 + max((_subtree_height_safe(session, c) for c in children), default=0)


async def _subtree_height_safe(session: AsyncSession, org_id: str) -> int:
    try:
        return await _subtree_height(session, org_id)
    except RecursionError:
        return 1


async def effective_settings(session: AsyncSession, org: Organization) -> dict:
    """Слияние настроек цепочки холдинга: root → ... → org (org имеет приоритет).

    Дочерняя организация переопределяет значения родителя по ключам верхнего
    уровня; вложенные dict-политики (например document_acl, retention) сливаются
    на один уровень вглубь (shallow-merge внутри ключа, org-значение цельное).
    """
    chain = await ancestor_chain(session, org)
    merged: dict = {}
    for level in reversed([org, *chain]):  # от корня к org
        level_settings = level.settings or {}
        for key, value in level_settings.items():
            if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
                merged[key] = {**merged[key], **value}
            else:
                merged[key] = value
    return merged


async def build_tree(session: AsyncSession, root: Organization) -> dict:
    """Поддерево от root вниз (children отсортированы по имени)."""
    children = (await session.execute(
        select(Organization)
        .where(Organization.parent_org_id == root.id)
        .order_by(Organization.name))).scalars().all()
    return {
        "id": root.id, "name": root.name, "org_code": root.org_code,
        "status": root.status, "plan": root.plan,
        "children": [await build_tree(session, child) for child in children],
    }
