"""Tenancy: organizations, users, members, RBAC (ТЗ 4.4-4.6, 9.8-9.12, 13.2-13.3)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, Timestamps, UUIDPk, utcnow
from app.models.types import JsonType


class Organization(UUIDPk, Timestamps, Base):
    __tablename__ = "organizations"
    name: Mapped[str] = mapped_column(String(255), index=True)
    legal_name: Mapped[str | None] = mapped_column(String(255))
    inn: Mapped[str | None] = mapped_column(String(32), index=True)
    kpp: Mapped[str | None] = mapped_column(String(32))
    ogrn: Mapped[str | None] = mapped_column(String(32))
    country: Mapped[str] = mapped_column(String(64), default="RU")
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Moscow")
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE", index=True)
    settings: Mapped[dict] = mapped_column(JsonType, default=dict)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    # Тариф (ТЗ 3.72-3.74 + запрос 12: пробный период 5 дней, платные подписки, бесплатный план)
    plan: Mapped[str] = mapped_column(String(32), default="TRIAL")  # TRIAL | FREE | PRO_MONTHLY | PRO_YEARLY
    subscription_status: Mapped[str] = mapped_column(String(32), default="TRIAL")
    # Публичный ID компании: сотрудник вводит его при входе вместе с логином/паролем (запрос 12.2)
    org_code: Mapped[str | None] = mapped_column(String(32), index=True)
    # Окончание пробного периода / оплаченной подписки (NULL — бессрочно)
    trial_ends_at: Mapped[datetime | None] = mapped_column(default=None)
    plan_ends_at: Mapped[datetime | None] = mapped_column(default=None)
    billing_cycle: Mapped[str | None] = mapped_column(String(16))  # MONTHLY | YEARLY
    # W16 (R-02-061, ТЗ ч.2 §61): холдинговая иерархия Holding→Company A/B/C.
    # NULL — корневая/автономная организация. Данные строго изолированы
    # (OrgMixin/tenant_guard без изменений); наследуются ТОЛЬКО настройки/политики
    # (см. app/services/holding_service.py), никогда — бизнес-данные.
    parent_org_id: Mapped[str | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), index=True)


class User(UUIDPk, Timestamps, Base):
    __tablename__ = "users"
    # W14 Block F (R-04-007): DB-гарантия уникальности email. Пользователи —
    # глобальные (R-04-006, organization_members — связка с org), поэтому
    # org-scoped UNIQUE(organization_id, email) неприменим; уникальный индекс
    # фиксирует фактическое приложение-поведение (409 USER_EXISTS) на уровне БД.
    __table_args__ = (
        Index("uq_users_email", "email", unique=True),
    )
    email: Mapped[str] = mapped_column(String(255), index=True)
    # Логин сотрудника внутри организации (вход: ID компании + логин + пароль, запрос 12.2)
    username: Mapped[str | None] = mapped_column(String(64))
    password_hash: Mapped[str] = mapped_column(String(255))
    first_name: Mapped[str] = mapped_column(String(128), default="")
    last_name: Mapped[str] = mapped_column(String(128), default="")
    phone: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")  # ACTIVE | INACTIVE (5.8)
    last_login_at: Mapped[datetime | None] = mapped_column(default=None)
    # MFA TOTP (ТЗ 13.11; колонки добавлены миграцией 26-d): секрет — Fernet-шифр, коды — sha256-хеши
    mfa_secret: Mapped[str | None] = mapped_column(Text)
    mfa_enabled: Mapped[bool | None]
    mfa_enrolled_at: Mapped[datetime | None]
    mfa_backup_codes: Mapped[str | None] = mapped_column(Text)


class OrganizationMember(UUIDPk, Timestamps, Base):
    """Пользователь может состоять в нескольких организациях (ТЗ 9.9-9.10)."""
    __tablename__ = "organization_members"
    __table_args__ = (UniqueConstraint("organization_id", "user_id", name="uq_org_member"),)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")
    joined_at: Mapped[datetime] = mapped_column(default=utcnow)


class Role(UUIDPk, Timestamps, Base):
    __tablename__ = "roles"
    organization_id: Mapped[str | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)  # NULL = системная
    name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(512), default="")
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_role_org_name"),)


class Permission(UUIDPk, Base):
    __tablename__ = "permissions"
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(String(512), default="")


class RolePermission(Base):
    __tablename__ = "role_permissions"
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)
    permission_id: Mapped[str] = mapped_column(ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True)


class UserRole(Base):
    __tablename__ = "user_roles"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True)


class ApiKey(UUIDPk, Timestamps, OrgMixin, Base):
    """API keys для внешних интеграций: hashed, scoped, revocable (ТЗ 8.55, 13.36)."""
    __tablename__ = "api_keys"
    name: Mapped[str] = mapped_column(String(128))
    key_hash: Mapped[str] = mapped_column(String(255), index=True)
    key_prefix: Mapped[str] = mapped_column(String(16), default="")
    scopes: Mapped[list] = mapped_column(JsonType, default=list)
    expires_at: Mapped[datetime | None] = mapped_column(default=None)
    last_used_at: Mapped[datetime | None] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")


class AuthRateLimit(Base):
    """Простой in-DB счётчик для rate limit логина (ТЗ 13.58)."""
    __tablename__ = "auth_rate_limits"
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(default=utcnow)
    counter: Mapped[int] = mapped_column(default=0)
