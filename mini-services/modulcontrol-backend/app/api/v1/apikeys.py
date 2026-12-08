"""Admin-API API-ключей (ТЗ 8.55, 13.36): создание, список, отзыв.

- Полный ключ возвращается РОВНО ОДИН РАЗ при создании; в БД — только sha256-хеш
  и префикс первых 12 символов для отображения (masking).
- Ревокация мягкая: status=REVOKED (не физическое удаление), контекст API-ключей
  (core/context.py) принимает только ACTIVE.
- Формат ключа: "mc_" + secrets.token_urlsafe(32); hash = sha256(ключ) — совпадает
  с тем, как get_auth() валидирует X-API-Key.
"""
from __future__ import annotations

import hashlib
import secrets

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok
from app.core.errors import NotFound, ValidationFailed
from app.models.tenancy import ApiKey, Organization
from app.services.security_service import assert_recent_auth, get_security_settings

router = APIRouter()

KEY_PREFIX = "mc_"


class ApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    # Скоупы = коды прав RBAC (например ["project.read", "issue.read"]) — они становятся
    # правами AuthContext при X-API-Key (см. core/context.py). Пусто = ключ без прав.
    scopes: list[str] = Field(default_factory=list)


def _masked(row: ApiKey) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "key_prefix": row.key_prefix,
        "scopes": row.scopes or [],
        "status": row.status,
        "last_used_at": row.last_used_at,
        "expires_at": row.expires_at,
        "created_at": row.created_at,
    }


@router.get("/api-keys")
async def list_api_keys(auth: AuthContext = Depends(get_auth),
                        session: AsyncSession = Depends(get_session)):
    """Список API-ключей организации (маскированный: только префикс, никогда хеш/ключ)."""
    auth.require("admin.users")
    rows = (await session.execute(
        select(ApiKey).where(ApiKey.organization_id == auth.organization_id)
        .order_by(ApiKey.created_at.desc())
    )).scalars().all()
    return ok([_masked(row) for row in rows])


@router.post("/api-keys")
async def create_api_key(body: ApiKeyIn, auth: AuthContext = Depends(get_auth),
                         session: AsyncSession = Depends(get_session)):
    """Создать ключ: plaintext возвращается один раз, хранится только sha256-хеш (ТЗ 13.36).

    W14 Block G (R-13-010): ротация credentials — критическая операция, требует
    недавней аутентификации (свежий JWT или POST /auth/reauth перед созданием).
    """
    auth.require("admin.users")
    _org = (await session.execute(select(Organization).where(
        Organization.id == auth.organization_id))).scalar_one_or_none()
    assert_recent_auth(auth, get_security_settings(_org))
    if any(not isinstance(s, str) or not s.strip() or len(s) > 64 for s in body.scopes):
        raise ValidationFailed("Скоупы — непустые строки длиной до 64 символов (коды прав RBAC)")
    # P0 INTEGRITY HARDENING: скоупы валидируются по каталогу прав RBAC —
    # ключ с опечаткой/выдуманным скоупом не создаёт мнимых полномочий
    # (ТЗ 25094: «интеграция или API никогда не должны получать больше доступа,
    # чем им явно разрешено»)
    from app.core.permissions import PERMISSION_CODES

    unknown = sorted({s.strip() for s in body.scopes if s.strip() and s.strip() not in PERMISSION_CODES})
    if unknown:
        raise ValidationFailed(
            "Неизвестные скоупы (коды прав RBAC): " + ", ".join(unknown)[:300],
            details={"unknown_scopes": unknown})
    # W1-2/DEF-023 (GAP-045): административные скоупы admin.* ЗАПРЕЩЕНЫ для
    # API-ключей — эскалация/саморепликация (ключ с admin.users создаёт/отзывает
    # ключи). Пользовательские роли сохраняют admin.* — запрет только для
    # интеграционных ключей (ТЗ 8.55, REQ-247 scoped keys).
    admin_scopes = sorted({s.strip() for s in body.scopes if s.strip().startswith("admin.")})
    if admin_scopes:
        from app.core.audit import security_event

        await security_event(
            session, event_type="API_KEY_ADMIN_SCOPE_REJECTED",
            details={"name": body.name, "scopes": admin_scopes},
            user_id=auth.user_id, organization_id=auth.organization_id)
        await session.commit()
        raise ValidationFailed(
            "Административные скоупы admin.* запрещены для API-ключей (ТЗ 8.55, REQ-247): "
            + ", ".join(admin_scopes),
            details={"rejected_scopes": admin_scopes, "policy": "DEF-023/GAP-045"})
    plaintext = KEY_PREFIX + secrets.token_urlsafe(32)
    row = ApiKey(
        organization_id=auth.organization_id,
        name=body.name,
        key_hash=hashlib.sha256(plaintext.encode()).hexdigest(),
        key_prefix=plaintext[:12],
        scopes=[s.strip() for s in body.scopes if s.strip()],
        status="ACTIVE",
    )
    session.add(row)
    await session.flush()  # чтобы получить row.id до commit (uuid-дефолт применяется при flush)
    await audit_service.audit(session, entity_type="api_key", entity_id=row.id, action="CREATE",
                              organization_id=auth.organization_id, user_id=auth.user_id,
                              new_value={"name": row.name, "key_prefix": row.key_prefix,
                                         "scopes": row.scopes})
    await session.commit()
    return ok({
        "id": row.id,
        "name": row.name,
        "key": plaintext,  # ОДИН РАЗ — сохраните, повторно не показывается
        "key_prefix": row.key_prefix,
        "scopes": row.scopes or [],
        "status": row.status,
        "created_at": row.created_at,
    })


@router.delete("/api-keys/{key_id}")
async def revoke_api_key(key_id: str, auth: AuthContext = Depends(get_auth),
                         session: AsyncSession = Depends(get_session)):
    """Отозвать ключ: status=REVOKED (soft, не физическое удаление) — ТЗ 13.36 revocable.

    W14 Block G (R-13-010): отзыв ключа = смена credentials — recent auth.
    """
    auth.require("admin.users")
    _org = (await session.execute(select(Organization).where(
        Organization.id == auth.organization_id))).scalar_one_or_none()
    assert_recent_auth(auth, get_security_settings(_org))
    row = (await session.execute(select(ApiKey).where(
        ApiKey.id == key_id, ApiKey.organization_id == auth.organization_id))).scalars().first()
    if not row:
        raise NotFound("API-ключ не найден")
    row.status = "REVOKED"
    await audit_service.audit(session, entity_type="api_key", entity_id=row.id, action="REVOKE",
                              organization_id=auth.organization_id, user_id=auth.user_id,
                              old_value={"status": "ACTIVE"}, new_value={"status": "REVOKED"})
    await session.commit()
    return ok({"id": row.id, "status": row.status})
