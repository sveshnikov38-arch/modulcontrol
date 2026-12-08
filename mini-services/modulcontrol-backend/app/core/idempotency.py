"""Idempotency-Key middleware (ТЗ 5.48-5.51, 8.9, 10.64): повтор POST не создаёт дубль.

Механика:
- Только POST с заголовком Idempotency-Key на путях /api/v1/*.
- Fingerprint: sha256("{org_hint}:{path}:{idempotency_key}"), org_hint — Authorization (или IP).
- Свежая запись (<24ч) → вернуть сохранённые status_code + тело + заголовок Idempotency-Replayed: true.
- Иначе выполнить запрос; статус < 500 → сохранить в idempotency_keys.
- Гонка: IntegrityError по уникальному индексу (organization_id, key_hash, endpoint)
  → перечитать запись победителя и вернуть её сохранённый ответ.
- Чистка старше 24ч — opportunistически на каждой 100-й записи.

ИСКЛЮЧЕНИЯ (REBUILD W2-12D Этап A): POST /api/v1/documents/{id}/versions
обслуживается domain-идемпотентностью (app/services/document_version_idempotency.py).
Generic-middleware НЕ применяется к этому пути: он переигрывает сохранённый
ответ без сверки содержимого (повтор того же ключа с ДРУГИМ файлом должен
давать 409 IDEMPOTENCY_KEY_CONFLICT, а не чужой ответ) и привязывает ключ
к строке Authorization (нестабильно между выдачами токена). Domain-уровень
скоупит ключ по (организация, документ) и сверяет sha256 содержимого.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.core.db import SessionLocal, utcnow
from app.core.security import decode_token
from app.models.system import IdempotencyKey

TTL_HOURS = 24
_CLEANUP_EVERY = 100

# Пути с domain-идемпотентностью — generic-middleware не переигрывает их
_DOMAIN_IDEMPOTENT_PATHS = re.compile(r"^/api/v1/documents/[^/]+/versions$")

logger = logging.getLogger("modulcontrol.idempotency")


def idempotency_fingerprint(org_hint: str, path: str, idempotency_key: str) -> str:
    material = f"{org_hint}:{path}:{idempotency_key}"
    return hashlib.sha256(material.encode()).hexdigest()


def _organization_hint_id(request: Request) -> str:
    """organization_id записи: из проверенного JWT (payload['org']); без токена — ''."""
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        payload = decode_token(auth[7:].strip())
        if payload and payload.get("typ") == "access":
            return str(payload.get("org") or "")
    return ""


class IdempotencyMiddleware(BaseHTTPMiddleware):
    """Сохраняет и переигрывает ответы POST-запросов с Idempotency-Key (ТЗ 5.48)."""

    def __init__(self, app) -> None:
        super().__init__(app)
        self._writes = 0

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method != "POST" or not request.url.path.startswith("/api/v1/"):
            return await call_next(request)
        idempotency_key = request.headers.get("Idempotency-Key")
        if not idempotency_key:
            return await call_next(request)
        if _DOMAIN_IDEMPOTENT_PATHS.match(request.url.path):
            return await call_next(request)  # domain-идемпотентность (см. docstring модуля)

        path = request.url.path
        org_hint = request.headers.get("Authorization", "") or (
            request.client.host if request.client else "anonymous"
        )
        fingerprint = idempotency_fingerprint(org_hint, path, idempotency_key)
        organization_id = _organization_hint_id(request)

        stored = await self._find_fresh(organization_id, fingerprint, path)
        if stored is not None:
            return self._replay(stored)

        response = await call_next(request)
        if response.status_code >= 500:
            # ошибки сервера не кэшируем — клиент может повторить (ТЗ 5.48)
            return response

        body = b""
        async for chunk in response.body_iterator:  # у нас JSON-ответы — стриминг не используется
            body += chunk
        parsed = None
        try:
            parsed = json.loads(body.decode("utf-8")) if body else None
        except (UnicodeDecodeError, ValueError):
            parsed = None

        if parsed is not None:
            winner = await self._save(organization_id, fingerprint, path, response.status_code, parsed)
            if winner is not None:  # проиграли гонку — возвращаем сохранённый ответ победителя
                return self._replay(winner)

        headers = {
            k: v for k, v in response.headers.items()
            if k.lower() not in ("content-length", "transfer-encoding")
        }
        return Response(content=body, status_code=response.status_code, headers=headers)

    # --- helpers ---

    async def _find_fresh(self, organization_id: str, fingerprint: str, path: str) -> IdempotencyKey | None:
        async with SessionLocal() as session:
            record = (await session.execute(
                select(IdempotencyKey).where(
                    IdempotencyKey.organization_id == organization_id,
                    IdempotencyKey.key_hash == fingerprint,
                    IdempotencyKey.endpoint == path,
                )
            )).scalars().first()
            if record is None:
                return None
            created_at = record.created_at
            if created_at is None or (utcnow() - created_at) >= timedelta(hours=TTL_HOURS):
                await session.delete(record)  # истёкший ключ — начинаем заново
                await session.commit()
                return None
            return record

    async def _save(
        self, organization_id: str, fingerprint: str, path: str, status_code: int, body: dict
    ) -> IdempotencyKey | None:
        """Сохраняет ответ. Возвращает запись победителя, если вставку выиграл конкурент."""
        async with SessionLocal() as session:
            record = IdempotencyKey(
                organization_id=organization_id,
                key_hash=fingerprint,
                endpoint=path,
                response_status=status_code,
                response_body=body,
            )
            session.add(record)
            try:
                await session.commit()
            except IntegrityError:
                # concurrent safety: тот же ключ уже сохранил параллельный запрос
                await session.rollback()
                return (await session.execute(
                    select(IdempotencyKey).where(
                        IdempotencyKey.organization_id == organization_id,
                        IdempotencyKey.key_hash == fingerprint,
                        IdempotencyKey.endpoint == path,
                    )
                )).scalars().first()
            self._writes += 1
            if self._writes % _CLEANUP_EVERY == 0:
                try:
                    await session.execute(
                        delete(IdempotencyKey).where(
                            IdempotencyKey.created_at < utcnow() - timedelta(hours=TTL_HOURS)
                        )
                    )
                    await session.commit()
                except Exception:  # noqa: BLE001 — чистка не должна ломать ответ
                    await session.rollback()
                    logger.exception("idempotency_cleanup_failed")
            return None

    @staticmethod
    def _replay(record: IdempotencyKey) -> JSONResponse:
        return JSONResponse(
            status_code=record.response_status,
            content=record.response_body,
            headers={"Idempotency-Replayed": "true"},
        )
