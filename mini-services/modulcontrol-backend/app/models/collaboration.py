"""Collaboration: комментарии к сущностям и сохранённые представления (ТЗ 6.47, 6.59; задача 26-g).

ВАЖНО (расхождение с постановкой, зафиксировано в worklog): модель Comment с таблицей
`comments` (entity_type/entity_id/author_id/text/mentions, ТЗ 6.59, 9.90) УЖЕ существует
в app/models/system.py и подключена к generic-CRUD (/comments в resources.py). Повторное
объявление таблицы в метаданных Base ломает загрузку приложения
(InvalidRequestError: Table 'comments' is already defined). Поэтому здесь — реэкспорт
существующей модели (единый источник истины), а не дубликат. Новая сущность этой задачи —
SavedView (таблица saved_views).
"""
from __future__ import annotations

from sqlalchemy import Boolean, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, Timestamps, UUIDPk
from app.models.system import Comment  # noqa: F401 — реэкспорт: комментарии живут в system.py
from app.models.types import JsonType


class SavedView(UUIDPk, OrgMixin, Timestamps, Base):
    """Сохранённое представление списка: фильтры + сортировка (ТЗ 6.48 Saved Views).

    Именованные выборки пользователя в рамках ресурса (rfq/issues/projects/...):
    unique (user, resource, name) — дубль имени даёт ENTITY_CONFLICT на уровне API.
    """
    __tablename__ = "saved_views"
    __table_args__ = (UniqueConstraint("user_id", "resource", "name", name="uq_saved_view_user_resource_name"),)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    resource: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(255))
    filters: Mapped[dict] = mapped_column(JsonType, default=dict)
    sort: Mapped[dict | None] = mapped_column(JsonType)  # {"field": ..., "dir": "asc"|"desc"} | None
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    # R-06-049 (ТЗ 6.48, хвост W15-D): область видимости представления.
    # MY — только автор; TEAM — все участники организации; COMPANY — вся
    # организация (в рамках одного контура org = компания; холдинговая
    # иерархия организаций отсутствует — R-02-061, честно задокументировано).
    visibility: Mapped[str] = mapped_column(String(16), default="MY",
                                            server_default="MY", nullable=False)
