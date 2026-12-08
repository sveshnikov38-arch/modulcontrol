"""Безопасность: хеширование паролей (scrypt, salt), JWT access/refresh (ТЗ Part 3 §42, Part 13 §9-10)."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any

import jwt

from app.core.config import settings


# --- Пароли: никогда plaintext, никогда в логах (ТЗ 13.9) ---
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt_hex, dk_hex = stored.split("$")
        dk = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(dk.hex(), dk_hex)
    except Exception:
        return False


# --- JWT ---
def _encode(payload: dict[str, Any], minutes: int) -> str:
    now = int(time.time())
    body = {**payload, "iat": now, "exp": now + minutes * 60, "iss": "modulcontrol"}
    return jwt.encode(body, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def create_access_token(user_id: str, organization_id: str) -> str:
    return _encode({"sub": user_id, "org": organization_id, "typ": "access"}, settings.access_token_minutes)


def create_refresh_token(user_id: str, organization_id: str) -> str:
    return _encode({"sub": user_id, "org": organization_id, "typ": "refresh", "jti": secrets.token_hex(16)}, settings.refresh_token_days * 24 * 60)


def decode_token(token: str) -> dict[str, Any] | None:
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError:
        return None
