"""W16 Module A (R-02-061, ТЗ ч.2 §61): холдинговая иерархия Holding→Company.

Два уровня прав: структура холдинга управляется на уровне холдинга
(holding.manage), операционная работа — в своей организации; бизнес-данные
(клиенты/финансы/документы) изолированы на 100% — наследуются только
настройки/политики (effective settings, root→org, org-приоритет).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok
from app.core.errors import NotFound, ValidationFailed
from app.core.security import hash_password
from app.models.tenancy import (
    Organization,
    OrganizationMember,
    Role,
    User,
    UserRole,
)
from app.services import holding_service
from app.api.v1.auth import _new_org_code

router = APIRouter()


class ChildOrgIn(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    legal_name: str = ""
    admin_email: str = Field(min_length=5, max_length=255)
    admin_first_name: str = ""
    admin_last_name: str = ""
    admin_password: str = Field(min_length=8, max_length=128)


class AttachOrgIn(BaseModel):
    parent_org_id: str | None = None  # NULL = отвязать от холдинга


def _org_row(o: Organization) -> dict:
    return {"id": o.id, "name": o.name, "org_code": o.org_code, "status": o.status,
            "plan": o.plan, "parent_org_id": o.parent_org_id}


@router.get("/organization/tree")
async def organization_tree(session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Дерево холдинга от корня цепочки вниз + цепочка предков (путь до root)."""
    auth.require("holding.read")
    org = await holding_service.get_org(session, auth.organization_id)
    if org is None:
        raise NotFound("Организация не найдена")
    chain = await holding_service.ancestor_chain(session, org)
    root = chain[-1] if chain else org
    tree = await holding_service.build_tree(session, root)
    return ok({"root": tree,
               "path_to_root": [_org_row(a) for a in reversed(chain)],
               "current_org_id": org.id})


@router.get("/organization/effective-settings")
async def organization_effective_settings(session: AsyncSession = Depends(get_session),
                                          auth: AuthContext = Depends(get_auth)):
    """Настройки с учётом наследования холдинга (root→org, org-приоритет)."""
    auth.require("holding.read")
    org = await holding_service.get_org(session, auth.organization_id)
    if org is None:
        raise NotFound("Организация не найдена")
    chain = await holding_service.ancestor_chain(session, org)
    return ok({"settings": await holding_service.effective_settings(session, org),
               "own_settings": org.settings or {},
               "inherited_from": [_org_row(a) for a in chain],
               "depth": len(chain)})


@router.post("/organization/children")
async def create_child_organization(body: ChildOrgIn,
                                    session: AsyncSession = Depends(get_session),
                                    auth: AuthContext = Depends(get_auth)):
    """Создание компании в холдинге: org + админ (OWNER дочерней org) + аудит.

    Дочерняя организация получает собственный org_code и полностью изолированные
    данные; настройки наследуются от холдинга (см. effective-settings).
    """
    auth.require("holding.manage")
    parent = await holding_service.get_org(session, auth.organization_id)
    if parent is None:
        raise NotFound("Организация не найдена")
    new_level = len(await holding_service.ancestor_chain(session, parent)) + 2
    if new_level > holding_service.MAX_HOLDING_DEPTH:
        raise ValidationFailed(
            f"Превышена максимальная глубина холдинговой иерархии "
            f"({holding_service.MAX_HOLDING_DEPTH})")
    email = body.admin_email.strip().lower()
    # Структурная запись: строки с новой organization_id пишутся в system-scope
    # (holding_structure_scope — см. holding_service; endpoint permission-gated).
    with holding_service.holding_structure_scope():
        existing_user = (await session.execute(
            select(User).where(User.email == email))).scalars().first()
        if existing_user:
            # существующий пользователь добавляется в новую org как OWNER
            user = existing_user
        else:
            from app.services.security_service import validate_password_policy, DEFAULT_SECURITY_SETTINGS
            validate_password_policy(body.admin_password, DEFAULT_SECURITY_SETTINGS["password_policy"])
            user = User(email=email, password_hash=hash_password(body.admin_password),
                        first_name=body.admin_first_name, last_name=body.admin_last_name,
                        username=email.split("@")[0])
            session.add(user)
        await session.flush()
        child = Organization(name=body.name.strip(), legal_name=body.legal_name.strip() or None,
                             parent_org_id=parent.id, org_code=await _new_org_code(session))
        session.add(child)
        await session.flush()
        session.add(OrganizationMember(organization_id=child.id, user_id=user.id))
        owner_role = (await session.execute(
            select(Role).where(Role.organization_id.is_(None), Role.name == "OWNER"))).scalars().first()
        if owner_role:
            session.add(UserRole(user_id=user.id, role_id=owner_role.id, organization_id=child.id))
        await session.flush()
        await audit_service.audit(session, entity_type="organization", entity_id=child.id,
                                  action="HOLDING_CHILD_CREATED",
                                  new_value={"name": child.name, "org_code": child.org_code,
                                             "parent_org_id": parent.id, "admin_email": email},
                                  organization_id=parent.id)
        await audit_service.audit(session, entity_type="organization", entity_id=parent.id,
                                  action="HOLDING_CHILD_CREATED", source="HOLDING",
                                  new_value={"child_org_id": child.id, "child_name": child.name},
                                  organization_id=child.id)
        # commit ВНУТРИ system-scope: flush на commit пишет audit-строки дочерней
        # org легитимно (вне scope tenant_guard заблокировал бы их как cross-tenant)
        await session.commit()
    return ok({"id": child.id, "name": child.name, "org_code": child.org_code,
               "parent_org_id": parent.id, "admin_email": email,
               "admin_user_id": user.id, "created_at": child.created_at.isoformat()})


@router.patch("/organization/{org_id}/holding")
async def attach_org_to_holding(org_id: str, body: AttachOrgIn,
                                session: AsyncSession = Depends(get_session),
                                auth: AuthContext = Depends(get_auth)):
    """Привязка/отвязка организации к холдингу (управление структурой).

    Права: holding.manage в организации-родителе (текущая org выступает
    родителем) либо в текущем родителе привязываемой org (отвязка).
    """
    auth.require("holding.manage")
    org = await holding_service.get_org(session, org_id)
    if org is None:
        raise NotFound("Организация не найдена")
    current_parent_id = org.parent_org_id
    allowed = auth.organization_id in {current_parent_id, body.parent_org_id} \
        or auth.organization_id == org.id
    if not allowed:
        # управление структурой разрешено только родителям (текущему/новому)
        # или самой организации (добровольный вход в холдинг)
        raise ValidationFailed("Управление привязкой доступно только организациям-родителям "
                               "или самой организации")
    if current_parent_id is None and body.parent_org_id is not None \
            and auth.organization_id != org.id:
        # защита от угона: свободную организацию может привязать только
        # holding-админ, являющийся её участником (OrganizationMember)
        from app.models.tenancy import OrganizationMember
        membership = (await session.execute(
            select(OrganizationMember.id).where(
                OrganizationMember.organization_id == org.id,
                OrganizationMember.user_id == auth.actor_db_id))).scalars().first() \
            if auth.actor_db_id else None
        if not membership:
            raise ValidationFailed(
                "Свободную организацию может привязать к холдингу только её участник "
                "с правом holding.manage")
    old_parent = current_parent_id
    if body.parent_org_id is not None:
        await holding_service.assert_no_cycle(session, org, body.parent_org_id)
    org.parent_org_id = body.parent_org_id
    await audit_service.audit(session, entity_type="organization", entity_id=org.id,
                              action="HOLDING_ATTACH_CHANGED",
                              old_value={"parent_org_id": old_parent},
                              new_value={"parent_org_id": body.parent_org_id},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok(_org_row(org))


@router.get("/organization/holding-summary")
async def holding_summary(session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Сводка холдинга для родителя: только СТРУКТУРНЫЕ метаданные дочерних org.

    Никаких клиентов/финансов/документов дочерних организаций (проверяется
    негативными сценариями tests/w16_block_a_industry_holding.py).
    """
    auth.require("holding.read")
    org = await holding_service.get_org(session, auth.organization_id)
    if org is None:
        raise NotFound("Организация не найдена")
    children = (await session.execute(
        select(Organization)
        .where(Organization.parent_org_id == org.id)
        .order_by(Organization.name))).scalars().all()
    return ok({"org": _org_row(org),
               "children": [_org_row(c) for c in children],
               "max_depth": holding_service.MAX_HOLDING_DEPTH})
