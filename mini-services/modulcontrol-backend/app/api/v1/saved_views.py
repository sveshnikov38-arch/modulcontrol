"""Saved Views API (ТЗ 6.47/6.48 Saved Views; задача 26-g + R-06-049 W15-D).

Именованные выборки пользователя (filters + sort) для любого ресурса списка
(rfq, issues, projects, ...). Unique (user, resource, name) — дубль имени →
409 ENTITY_CONFLICT. is_default=true снимает дефолт с других своих views ресурса.
Права: достаточно аутентификации (get_auth).

R-06-049: область видимости visibility (UI-селектор готов от B1):
  MY      — только автор (личная);
  TEAM    — все пользователи организации;
  COMPANY — вся организация (в рамках одного контура org = компания;
            холдинговая иерархия отсутствует — поведение совпадает с TEAM,
            значение сохраняется для совместимости с UI/API-контрактом).
GET возвращает: свои views (любой visibility) + чужие с visibility TEAM/COMPANY.
Права записи: MY — только автор; TEAM/COMPANY — автор или admin (admin.settings).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok
from app.core.errors import ConflictError, Forbidden, NotFound, ValidationFailed
from app.models.collaboration import SavedView
from app.repositories.saved_views import SavedViewRepository

router = APIRouter()

# R-06-049: допустимые области видимости
VISIBILITIES = ("MY", "TEAM", "COMPANY")


def _payload(v: SavedView) -> dict:
    return {
        "id": v.id,
        "resource": v.resource,
        "name": v.name,
        "filters": v.filters or {},
        "sort": v.sort,
        "is_default": bool(v.is_default),
        "visibility": getattr(v, "visibility", None) or "MY",
        "user_id": v.user_id,
        "created_at": v.created_at,
        "updated_at": v.updated_at,
    }


class SavedViewCreateIn(BaseModel):
    resource: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=255)
    filters: dict = Field(default_factory=dict)
    sort: dict | None = None
    is_default: bool = False
    visibility: str = Field(default="MY", min_length=1, max_length=16)


class SavedViewPatchIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    filters: dict | None = None
    sort: dict | None = None
    is_default: bool | None = None
    visibility: str | None = Field(default=None, min_length=1, max_length=16)


def _normalize_visibility(value: str | None, default: str = "MY") -> str:
    v = (value or default).strip().upper()
    if v not in VISIBILITIES:
        raise ValidationFailed(
            f"visibility допускает значения: {', '.join(VISIBILITIES)} (получено: «{value}»)")
    return v


async def _view_for_read(view_id: str, session: AsyncSession, auth: AuthContext) -> SavedView:
    """View, видимая пользователю: своя — любая; чужая — только TEAM/COMPANY.
    W15-G (R-05-068): запрос видимости — в SavedViewRepository; 404 — решение API."""
    view = await SavedViewRepository(session, auth.organization_id).get_visible(
        view_id, auth.user_id)
    if not view:
        raise NotFound("Представление не найдено")
    return view


async def _view_for_write(view_id: str, session: AsyncSession, auth: AuthContext) -> SavedView:
    """View, доступная на изменение: MY — только автор; TEAM/COMPANY — автор или admin.
    W15-G (R-05-068): поиск строки — репозиторий; решения 404/403 — API."""
    view = await SavedViewRepository(session, auth.organization_id).get_in_org(view_id)
    if not view:
        raise NotFound("Представление не найдено")
    if view.user_id == auth.user_id:
        return view
    if (getattr(view, "visibility", None) or "MY") == "MY":
        raise NotFound("Представление не найдено")  # чужие личные — не раскрываем существование
    if not auth.can("admin.settings"):
        raise Forbidden("Изменение общего представления доступно автору или администратору")
    return view


async def _clear_defaults(session: AsyncSession, auth: AuthContext, resource: str, keep_id: str | None) -> None:
    """is_default=true → снять default у других своих views этого ресурса.
    W15-G (R-05-068): выборка строк — репозиторий; механический сброс флага — здесь."""
    for other in await SavedViewRepository(session, auth.organization_id).list_own_defaults(
            auth.user_id, resource):
        if other.id != keep_id:
            other.is_default = False


@router.get("/saved-views")
async def list_saved_views(resource: str | None = None,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Свои представления (любой visibility) + общие TEAM/COMPANY организации;
    дефолтные — первыми (R-06-049). W15-G: список — через SavedViewRepository."""
    rows = await SavedViewRepository(session, auth.organization_id).list_visible(
        auth.user_id, resource=resource,
        order_by=[SavedView.is_default.desc(), SavedView.created_at.asc()])
    return ok([_payload(v) for v in rows])


@router.post("/saved-views")
async def create_saved_view(body: SavedViewCreateIn,
                            session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    name = body.name.strip()
    if not name:
        raise ConflictError("Название представления не может быть пустым")
    repo = SavedViewRepository(session, auth.organization_id)
    if await repo.find_own_duplicate(auth.user_id, body.resource, name):
        raise ConflictError(f"Представление с именем «{name}» уже существует для этого ресурса")

    view = SavedView(
        organization_id=auth.organization_id,
        user_id=auth.user_id,
        resource=body.resource,
        name=name,
        filters=body.filters or {},
        sort=body.sort,
        is_default=body.is_default,
        visibility=_normalize_visibility(body.visibility),
    )
    try:
        # W15-G (R-05-068): запись через репозиторий (flush, БЕЗ commit — граница в API);
        # IntegrityError гонки на unique (user, resource, name) всплывает из flush
        repo.add(view)
        await session.flush()
    except IntegrityError as exc:  # гонка на unique (user, resource, name)
        await session.rollback()
        raise ConflictError(f"Представление с именем «{name}» уже существует") from exc
    if body.is_default:
        await _clear_defaults(session, auth, body.resource, keep_id=view.id)
    await audit_service.audit(session, entity_type="saved_view", entity_id=view.id, action="CREATE",
                              new_value={"resource": view.resource, "name": view.name,
                                         "visibility": view.visibility},
                              organization_id=auth.organization_id, source="API")
    await session.commit()
    return ok(_payload(view))


@router.patch("/saved-views/{view_id}")
async def update_saved_view(view_id: str, body: SavedViewPatchIn,
                            session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """PATCH: MY — только автор; TEAM/COMPANY — автор или admin (R-06-049)."""
    view = await _view_for_write(view_id, session, auth)
    repo = SavedViewRepository(session, auth.organization_id)
    data = body.model_dump(exclude_unset=True)

    if "visibility" in data and data["visibility"] is not None:
        new_visibility = _normalize_visibility(data["visibility"])
        # менять область видимости может только автор (admin управляет содержимым)
        if view.user_id != auth.user_id and new_visibility != view.visibility:
            raise Forbidden("Область видимости представления изменяется только автором")
        view.visibility = new_visibility
    if "name" in data:
        new_name = (data["name"] or "").strip()
        if not new_name:
            raise ConflictError("Название представления не может быть пустым")
        if await repo.find_own_duplicate(auth.user_id, view.resource, new_name, exclude_id=view.id):
            raise ConflictError(f"Представление с именем «{new_name}» уже существует")
        view.name = new_name
    if "filters" in data:
        view.filters = data["filters"] or {}
    if "sort" in data:
        view.sort = data["sort"]
    if "is_default" in data and data["is_default"]:
        await _clear_defaults(session, auth, view.resource, keep_id=view.id)
        view.is_default = True
    elif data.get("is_default") is False:
        view.is_default = False

    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("Представление с таким именем уже существует") from exc
    await audit_service.audit(session, entity_type="saved_view", entity_id=view.id, action="UPDATE",
                              new_value={k: v for k, v in data.items() if k != "filters"},
                              organization_id=auth.organization_id, source="API")
    await session.commit()
    return ok(_payload(view))


@router.delete("/saved-views/{view_id}")
async def delete_saved_view(view_id: str,
                            session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    view = await _view_for_write(view_id, session, auth)
    await SavedViewRepository(session, auth.organization_id).delete(view)
    await audit_service.audit(session, entity_type="saved_view", entity_id=view_id, action="DELETE",
                              organization_id=auth.organization_id, source="API")
    await session.commit()
    return ok({"id": view_id, "deleted": True})
