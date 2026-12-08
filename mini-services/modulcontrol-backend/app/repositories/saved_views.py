"""SavedViewRepository — reference-реализация Repository Layer для SavedView
(R-05-068 + R-09-108, W15-G; ТЗ 5.68).

Видимость (MY/TEAM/COMPANY, R-06-049) как ЗАПРОС принадлежит слою данных —
репозиторий возвращает строки по правилу видимости; решение об ошибке
(404/403), правах записи и валидации visibility принимает API.
"""
from __future__ import annotations

from sqlalchemy import or_, select

from app.models.collaboration import SavedView
from app.repositories.base import BaseRepository

# R-06-049: допустимые области видимости (канонический источник — api/v1/saved_views.py)
SHARED_VISIBILITIES = ("TEAM", "COMPANY")


class SavedViewRepository(BaseRepository[SavedView]):
    """Org-scoped доступ к именованным выборкам (app/models/collaboration.py)."""

    model = SavedView

    async def get_in_org(self, view_id: str) -> SavedView | None:
        """Строка организации по pk (без правил видимости — их применяет API)."""
        return (await self.session.execute(
            self._org_scoped().where(SavedView.id == view_id))).scalars().first()

    async def get_visible(self, view_id: str, user_id: str) -> SavedView | None:
        """View, видимая пользователю: своя — любая; чужая — только TEAM/COMPANY."""
        return (await self.session.execute(
            self._org_scoped().where(
                SavedView.id == view_id,
                or_(SavedView.user_id == user_id,
                    SavedView.visibility.in_(SHARED_VISIBILITIES)))
        )).scalars().first()

    async def list_visible(self, user_id: str, *, resource: str | None = None,
                           order_by: list | None = None) -> list[SavedView]:
        """Свои views (любой visibility) + общие TEAM/COMPANY организации."""
        query = self._org_scoped().where(
            or_(SavedView.user_id == user_id,
                SavedView.visibility.in_(SHARED_VISIBILITIES)))
        if resource:
            query = query.where(SavedView.resource == resource)
        if order_by:
            query = query.order_by(*order_by)
        return list((await self.session.execute(query)).scalars().all())

    async def find_own_duplicate(self, user_id: str, resource: str, name: str,
                                 *, exclude_id: str | None = None) -> SavedView | None:
        """Дубликат имени среди views ОДНОГО пользователя и ресурса
        (unique (user, resource, name) — pre-check перед flush)."""
        query = self._org_scoped().where(
            SavedView.user_id == user_id,
            SavedView.resource == resource,
            SavedView.name == name)
        if exclude_id:
            query = query.where(SavedView.id != exclude_id)
        return (await self.session.execute(query.limit(1))).scalars().first()

    async def list_own_defaults(self, user_id: str, resource: str) -> list[SavedView]:
        """Дефолтные views пользователя по ресурсу (для снятия is_default)."""
        rows = await self.session.execute(self._org_scoped().where(
            SavedView.user_id == user_id,
            SavedView.resource == resource,
            SavedView.is_default.is_(True)))
        return list(rows.scalars().all())
