"""MFA (TOTP) сервис (ТЗ 13.11): enroll, проверка кодов, backup-коды, короткоживущий mfa-JWT.

- Секрет TOTP хранится зашифрованным: переиспользуем Fernet-хелперы коннекторов
  (services/connectors.py — тем же способом, что и credentials интеграций, ТЗ 12.53).
- Backup-коды хранятся ТОЛЬКО как sha256-хеши (JSON-список) в users.mfa_backup_codes;
  использованный код удаляется из списка (одноразовость).
- mfa_token — отдельный JWT с claim typ="mfa" на 5 минут (структура как в core/security.py).
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from typing import Any

import jwt
import pyotp

from app.core.config import settings

ISSUER_NAME = "MODULCONTROL"
MFA_TOKEN_MINUTES = 5  # короткоживущий токен второго шага логина
BACKUP_CODES_COUNT = 10


# --- Секрет TOTP: зашифрованное хранение (тот же Fernet, что у интеграций) ---

def encrypt_secret(secret: str) -> str:
    from app.services.connectors import encrypt_credentials

    return encrypt_credentials({"secret": secret})


def decrypt_secret(blob: str | None) -> str | None:
    from app.services.connectors import decrypt_credentials

    return (decrypt_credentials(blob) or {}).get("secret")


# --- Enroll / verify (ТЗ 13.11: login + MFA) ---

def enroll_secret(email: str) -> tuple[str, str]:
    """Новый secret + otpauth:// URI для приложения-аутентификатора."""
    secret = pyotp.random_base32()
    otpauth_url = pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=ISSUER_NAME)
    return secret, otpauth_url


def verify_code(secret: str | None, code: str | None) -> bool:
    """Проверка 6-значного TOTP-кода; valid_window=1 допускает расхождение на один шаг."""
    if not secret or not code:
        return False
    try:
        return bool(pyotp.TOTP(secret).verify(code.strip(), valid_window=1))
    except Exception:  # noqa: BLE001 — некорректный формат кода не должен ронять API
        return False


# --- Backup-коды: plaintext только при выдаче, в БД — sha256-хеши ---

def generate_backup_codes(count: int = BACKUP_CODES_COUNT) -> list[str]:
    """10 одноразовых кодов вида 'XXXX-XXXX' (hex)."""
    codes = []
    for _ in range(count):
        raw = secrets.token_hex(4)  # 8 hex-символов
        codes.append(f"{raw[:4]}-{raw[4:]}".upper())
    return codes


def _code_digest(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


def hash_backup_codes(codes: list[str]) -> str:
    """JSON-список sha256-хешей для users.mfa_backup_codes (plaintext не храним, ТЗ 13.36)."""
    return json.dumps([_code_digest(c) for c in codes])


def consume_backup_code(code: str | None, blob: str | None) -> str | None:
    """Если код ещё не использован — возвращает обновлённый JSON (хеш удалён), иначе None."""
    if not code or not blob:
        return None
    try:
        hashes = json.loads(blob)
        if not isinstance(hashes, list):
            return None
    except Exception:  # noqa: BLE001
        return None
    digest = _code_digest(code)
    if digest not in hashes:
        return None
    hashes.remove(digest)
    return json.dumps(hashes)


# --- mfa_token: JWT второго шага логина (claim typ="mfa", 5 минут) ---

def create_mfa_token(user_id: str, organization_id: str, minutes: int = MFA_TOKEN_MINUTES) -> str:
    now = int(time.time())
    body = {"sub": user_id, "org": organization_id, "typ": "mfa",
            "jti": secrets.token_hex(16), "iat": now, "exp": now + minutes * 60,
            "iss": "modulcontrol"}
    return jwt.encode(body, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def verify_mfa_token(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError:
        return None
    return payload if payload.get("typ") == "mfa" else None
