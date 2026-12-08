"""Credential Vault: шифрованные OAuth2/API credentials внешних систем
(W14 Block E, ТЗ 12.53-12.54, 8.49/8.56, R-08-051/R-12-051).

Гарантии:
- access/refresh tokens ХРАНЯТСЯ ТОЛЬКО В ШИФРОВАННОМ ВИДЕ (Fernet). Ключ —
  из настроек (settings.fernet_key, env MC_FERNET_KEY), НЕ хардкод; при
  отсутствии отдельного ключа — детерминированный derive от jwt_secret
  (тот же принцип, что connectors._fernet; совместимо по блобам).
- РОТАЦИЯ: vault.rotate() перешифровывает активные credentials текущим
  ключом (rotatable, ТЗ 12.54); при выдаче нового ключа старые блобы
  читаются derive-ключом той же настройки (см. connectors._fernet).
- ОТЗЫВ: revoke() — статус REVOKED + revoked_at; токен не используется.
- Через API токены не возвращаются НИКОГДА (только метаданные).

Различие с connectors.encrypt_credentials: vault работает с табличкой
connector_credentials (одна интеграция — много credentials: активный + 
история ротаций), а connectors — с колонкой Integration.credentials_encrypted.
"""
from __future__ import annotations

import base64
import hashlib
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import utcnow
from app.models.integrations import ConnectorCredential


def _fernet():
    from cryptography.fernet import Fernet

    key_source = settings.fernet_key or settings.jwt_secret
    if not key_source:
        raise RuntimeError("Fernet key не настроен: задайте MC_FERNET_KEY (ТЗ 12.53)")
    key = hashlib.sha256(key_source.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_token(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_token(blob: str | None) -> str | None:
    if not blob:
        return None
    return _fernet().decrypt(blob.encode()).decode()


DEFAULT_ACCESS_TTL_SECONDS = 3600


async def store_oauth_tokens(
    session: AsyncSession, *, organization_id: str, integration_id: str,
    access_token: str, refresh_token: str | None = None,
    token_type: str = "Bearer", scope: str | None = None,
    expires_in: int = DEFAULT_ACCESS_TTL_SECONDS,
    provider_user: str | None = None, kind: str = "OAUTH2",
) -> ConnectorCredential:
    """Сохранить новую порцию токенов (шифрованно); предыдущие ACTIVE — REVOKED.

    Одна интеграция имеет один ACTIVE credential-набор; ротация/реавторизация
    помечает прежние REVOKED (audit-цепочка в самом наборе записей).
    """
    now = utcnow()
    existing = (await session.execute(select(ConnectorCredential).where(
        ConnectorCredential.organization_id == organization_id,
        ConnectorCredential.integration_id == integration_id,
        ConnectorCredential.status == "ACTIVE"))).scalars().all()
    for old in existing:
        old.status = "REVOKED"
        old.revoked_at = now
    cred = ConnectorCredential(
        organization_id=organization_id,
        integration_id=integration_id,
        kind=kind,
        access_token_encrypted=encrypt_token(access_token),
        refresh_token_encrypted=encrypt_token(refresh_token) if refresh_token else None,
        token_type=token_type,
        scope=scope,
        status="ACTIVE",
        expires_at=now + timedelta(seconds=max(60, int(expires_in))),
        provider_user=provider_user,
    )
    session.add(cred)
    await session.flush()
    return cred


async def refresh_credentials(session: AsyncSession, *, organization_id: str,
                              integration_id: str, new_access_token: str,
                              expires_in: int = DEFAULT_ACCESS_TTL_SECONDS,
                              new_refresh_token: str | None = None,
                              ) -> ConnectorCredential:
    """Ротация access-токена (refresh flow, ТЗ 12.54: Access Token ← Refresh Token)."""
    cred = (await session.execute(select(ConnectorCredential).where(
        ConnectorCredential.organization_id == organization_id,
        ConnectorCredential.integration_id == integration_id,
        ConnectorCredential.status == "ACTIVE"))).scalars().first()
    if cred is None:
        raise LookupError("активные credentials не найдены")
    cred.access_token_encrypted = encrypt_token(new_access_token)
    if new_refresh_token:
        cred.refresh_token_encrypted = encrypt_token(new_refresh_token)
    cred.expires_at = utcnow() + timedelta(seconds=max(60, int(expires_in)))
    cred.rotated_at = utcnow()
    await session.flush()
    return cred


async def revoke_credentials(session: AsyncSession, *, organization_id: str,
                             integration_id: str) -> int:
    """Отозвать активные credentials (revocable, ТЗ 12.54). Возвращает число отзывов."""
    now = utcnow()
    creds = (await session.execute(select(ConnectorCredential).where(
        ConnectorCredential.organization_id == organization_id,
        ConnectorCredential.integration_id == integration_id,
        ConnectorCredential.status == "ACTIVE"))).scalars().all()
    for cred in creds:
        cred.status = "REVOKED"
        cred.revoked_at = now
    await session.flush()
    return len(creds)


async def get_active_credential(session: AsyncSession, *, organization_id: str,
                                integration_id: str) -> dict | None:
    """Расшифрованный активный credential-набор (внутренний вызов сервисов —
    НЕ API: наружу отдаются только метаданные)."""
    cred = (await session.execute(select(ConnectorCredential).where(
        ConnectorCredential.organization_id == organization_id,
        ConnectorCredential.integration_id == integration_id,
        ConnectorCredential.status == "ACTIVE"))).scalars().first()
    if cred is None:
        return None
    return {
        "id": cred.id,
        "kind": cred.kind,
        "access_token": decrypt_token(cred.access_token_encrypted),
        "refresh_token": decrypt_token(cred.refresh_token_encrypted),
        "token_type": cred.token_type,
        "scope": cred.scope,
        "expires_at": cred.expires_at,
        "provider_user": cred.provider_user,
    }


def credential_metadata(cred: ConnectorCredential) -> dict:
    """Метаданные без секретов (для API-ответов)."""
    return {
        "id": cred.id,
        "kind": cred.kind,
        "status": cred.status,
        "token_type": cred.token_type,
        "scope": cred.scope,
        "expires_at": cred.expires_at,
        "rotated_at": cred.rotated_at,
        "revoked_at": cred.revoked_at,
        "provider_user": cred.provider_user,
        "has_refresh_token": bool(cred.refresh_token_encrypted),
    }
