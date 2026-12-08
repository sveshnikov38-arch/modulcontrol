"""Пользовательские предпочтения уведомлений (ТЗ 6.43 Notification Preferences; задача 26-g)."""
from __future__ import annotations

from sqlalchemy import Boolean, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, Timestamps, UUIDPk
from app.models.types import JsonType


class NotificationPreference(UUIDPk, OrgMixin, Timestamps, Base):
    """Настройки уведомлений пользователя: заглушённые типы + каналы + дайджест.

    muted_types — список типов, которые НЕ доставлять in-app (notify() молча пропускает,
    app.core.audit.notify). channels — {"in_app": bool, "email": bool}.
    digest — "NONE" | "DAILY".
    """
    __tablename__ = "notification_preferences"
    user_id: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    muted_types: Mapped[list] = mapped_column(JsonType, default=list)
    channels: Mapped[dict] = mapped_column(JsonType, default=lambda: {"in_app": True, "email": False})
    digest: Mapped[str] = mapped_column(String(16), default="NONE")
