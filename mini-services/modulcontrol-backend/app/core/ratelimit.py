"""Rate limiting middleware: in-memory sliding window (ТЗ 13.58, 8.57).

- /api/v1/auth/login, /api/v1/auth/register — лимит settings.rate_limit_login_per_minute на IP.
- Остальные /api/v1/* — лимит на хэш(Authorization)+IP.
- Превышение → 429 {"error": {code: RATE_LIMITED, ...}} + заголовок Retry-After.
- Исключения: /live, /ready, /health, /metrics, /api/docs, /api/redoc, /api/openapi.json.

W15-E (R-08-052, ТЗ 8.57 «Rate Limiting»): завершён per-integration overrides.
Порядок разрешения лимита (от частного к общему):
    1. override конкретной интеграции  (integration_id > …) — ConnectorState.rate_limits,
       применяется через POST /integrations/{id}/rate-limit или sync-функцию;
    2. override организации            (org_id);
    3. лимит категории пути            (ТЗ 8.57 «особенно для»: AI/Search/Exports/
                                        Imports/Webhooks) — env MC_RATE_LIMIT_<CAT>_PER_MINUTE;
    4. глобальный дефолт API           (settings.rate_limit_api_per_minute).

Запросы с заголовком X-Integration-ID лимитируются ОБЩИМ бакетом интеграции
(ТЗ 8.57: отдельный лимит на Integration). Заголовок заполняется API-ключом
интеграции; спуфинг заголовка меняет только бакет самого клиента (isolation не
ослабляется), энфорсмент соответствия ключа ↔ интеграции — слой auth/apikeys.
"""
from __future__ import annotations

import hashlib
import math
import os
import time
from collections import deque

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.core.config import settings

WINDOW_SECONDS = 60

EXEMPT_PATHS = {"/live", "/ready", "/health", "/metrics", "/api/docs", "/api/redoc", "/api/openapi.json"}
LOGIN_PATHS = {"/api/v1/auth/login", "/api/v1/auth/register"}

#: заголовок, по которому запрос ассоциируется с интеграцией (ТЗ 8.57)
INTEGRATION_HEADER = "X-Integration-ID"

#: ТЗ 8.57 «особенно для»: категории путей → префиксы /api/v1/*
CATEGORY_PATH_PREFIXES: dict[str, tuple[str, ...]] = {
    "ai": ("/api/v1/ai", "/api/v1/ai-findings"),
    "search": ("/api/v1/search",),
    "exports": ("/api/v1/export", "/api/v1/exports"),
    "imports": ("/api/v1/imports",),
    "webhooks": ("/api/v1/webhooks",),
}

#: дефолтные лимиты категорий (в минуту); переопределяются env
#: MC_RATE_LIMIT_AI_PER_MINUTE / _SEARCH_ / _EXPORTS_ / _IMPORTS_ / _WEBHOOKS_
_CATEGORY_DEFAULTS: dict[str, int] = {
    "ai": 60, "search": 240, "exports": 30, "imports": 60, "webhooks": 300,
}


def _category_env_limit(category: str) -> int:
    """Лимит категории: env override → дефолт ТЗ 8.57 (честно из настроек)."""
    raw = os.environ.get(f"MC_RATE_LIMIT_{category.upper()}_PER_MINUTE", "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return _CATEGORY_DEFAULTS.get(category, settings.rate_limit_api_per_minute)


def category_for_path(path: str) -> str | None:
    """Категория rate limit по пути (ТЗ 8.57) или None."""
    for category, prefixes in CATEGORY_PATH_PREFIXES.items():
        if any(path == p or path.startswith(p + "/") or path.startswith(p)
               for p in prefixes):
            return category
    return None


class IntegrationLimitResolver:
    """Разрешение лимита: integration_id > org > категория (ТЗ 8.57) > глобальный.

    Overrides хранятся в памяти процесса (in-memory честно для одного инстанса,
    как и весь rate limiting); источник постоянства — ConnectorState.rate_limits
    (БД), синхронизируется sync_connector_overrides_from_db / POST-эндпоинтом.
    """

    def __init__(self) -> None:
        self._integration: dict[str, dict[str, int]] = {}
        self._org: dict[str, dict[str, int]] = {}

    # --- настройка -----------------------------------------------------------
    def set_integration_override(self, integration_id: str, limits: dict | None) -> None:
        if not integration_id:
            return
        if not limits:
            self._integration.pop(integration_id, None)
            return
        self._integration[integration_id] = dict(limits)

    def set_org_override(self, org_id: str, limits: dict | None) -> None:
        if not org_id:
            return
        if not limits:
            self._org.pop(org_id, None)
            return
        self._org[org_id] = dict(limits)

    def clear(self) -> None:
        self._integration.clear()
        self._org.clear()

    # --- разрешение ----------------------------------------------------------
    def resolve(self, *, category: str | None = None,
                integration_id: str | None = None,
                org_id: str | None = None) -> int:
        """Лимит (запросов/мин) по приоритету integration > org > категория > global."""
        for overrides in (self._integration.get(integration_id or "") or None,
                          self._org.get(org_id or "") or None):
            if not overrides:
                continue
            if category and category in overrides:
                return int(overrides[category])
            for key in ("requests_per_minute", "default"):
                if key in overrides:
                    return int(overrides[key])
        if category:
            return _category_env_limit(category)
        return settings.rate_limit_api_per_minute

    def status(self) -> dict:
        return {"integrations": len(self._integration), "orgs": len(self._org)}


LIMIT_RESOLVER = IntegrationLimitResolver()


def apply_connector_rate_limits(integration_id: str, rate_limits: dict | None) -> None:
    """Применить rate_limits из ConnectorState к in-process резолверу (ТЗ 12.52).

    Поддерживаемые ключи: requests_per_minute | default | имя категории
    (ai/search/exports/imports/webhooks). Пустой dict снимает override.
    """
    if not rate_limits:
        LIMIT_RESOLVER.set_integration_override(integration_id, None)
        return
    prepared: dict[str, int] = {}
    for key, value in rate_limits.items():
        if value is None:
            continue
        try:
            prepared[str(key)] = int(value)
        except (TypeError, ValueError):
            continue
    LIMIT_RESOLVER.set_integration_override(integration_id, prepared or None)


async def sync_connector_overrides_from_db(session, organization_id: str) -> int:
    """Загрузить ConnectorState.rate_limits организации в резолвер (ТЗ 12.52/8.57).

    Вызывается при старте коннекторных операций; в HTTP-запросе middleware БД
    не касается (latency), поэтому overrides применяются эндпоинтом настройки
    и этой функцией. Возвращает число применённых override'ов.
    """
    from sqlalchemy import select

    from app.models.integrations import ConnectorState

    rows = (await session.execute(select(ConnectorState).where(
        ConnectorState.organization_id == organization_id))).scalars().all()
    applied = 0
    for state in rows:
        if state.rate_limits:
            apply_connector_rate_limits(state.integration_id, state.rate_limits)
            applied += 1
    return applied


class SlidingWindowLimiter:
    """Sliding window на deque: ключ → timestamps последних хитов, чистка старых."""

    def __init__(self) -> None:
        self._windows: dict[str, deque[float]] = {}

    def check(self, key: str, limit: int) -> tuple[bool, int]:
        """True если запрос в пределах лимита; иначе (False, retry_after_seconds)."""
        now = time.monotonic()
        window = self._windows.setdefault(key, deque())
        while window and now - window[0] > WINDOW_SECONDS:
            window.popleft()
        if len(window) >= limit:
            retry_after = max(1, math.ceil(WINDOW_SECONDS - (now - window[0])))
            return False, retry_after
        window.append(now)
        # opportunistическая чистка пустых окон, чтобы словарь не рос бесконечно
        if len(self._windows) > 10000:
            for k in [k for k, w in self._windows.items() if not w][:5000]:
                self._windows.pop(k, None)
        return True, 0

    def reset(self, key: str | None = None) -> None:
        """Сброс окна (админ/тесты): конкретный ключ или весь словарь."""
        if key is None:
            self._windows.clear()
        else:
            self._windows.pop(key, None)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Отсекает избыточный трафик до контекста/роутов (ТЗ 13.58, 8.57)."""

    def __init__(self, app, limiter: SlidingWindowLimiter | None = None) -> None:
        super().__init__(app)
        self.limiter = limiter or SlidingWindowLimiter()

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        if request.method == "OPTIONS" or path in EXEMPT_PATHS or not path.startswith("/api/v1/"):
            return await call_next(request)

        client_ip = self._client_ip(request)
        if path in LOGIN_PATHS:
            key = f"login:{client_ip}"
            limit = settings.rate_limit_login_per_minute
        else:
            auth_header = request.headers.get("Authorization", "")
            # P0 INTEGRITY HARDENING: разные API-ключи одного IP — разные бакеты
            # (ТЗ 8.57: лимиты разделяются в т.ч. по API Key), а не один общий.
            api_key_header = request.headers.get("X-API-Key", "")
            digest = hashlib.sha256(
                f"{auth_header}|{api_key_header}|{client_ip}".encode()).hexdigest()[:24]
            category = category_for_path(path)
            integration_id = (request.headers.get(INTEGRATION_HEADER) or "").strip()
            if integration_id:
                # ТЗ 8.57: отдельный бакет+лимит на Integration (X-Integration-ID)
                key = f"integ:{integration_id}"
                limit = LIMIT_RESOLVER.resolve(category=category, integration_id=integration_id)
            else:
                key = f"api:{digest}"
                limit = LIMIT_RESOLVER.resolve(category=category)

        allowed, retry_after = self.limiter.check(key, limit)
        if not allowed:
            request_id = request.headers.get("X-Request-ID", "")
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": str(retry_after)},
                content={
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": "Слишком много запросов, попробуйте позже",
                        "details": {"retry_after_seconds": retry_after,
                                    "limit_per_minute": limit},
                        "request_id": request_id,
                    }
                },
            )
        return await call_next(request)

    @staticmethod
    def _client_ip(request: Request) -> str:
        # MASTER SPEC W9: X-Forwarded-For учитывается ТОЛЬКО за доверенными
        # прокси (trusted_proxy_hops>0): берётся N-й справа адрес
        # (rightmost-untrusted). По умолчанию заголовок игнорируется —
        # подмена XFF не обходит login rate limit.
        hops = max(0, int(getattr(settings, "trusted_proxy_hops", 0) or 0))
        if hops > 0:
            forwarded = request.headers.get("X-Forwarded-For", "")
            if forwarded:
                chain = [x.strip() for x in forwarded.split(",") if x.strip()]
                if chain:
                    idx = max(0, len(chain) - hops)
                    return chain[idx]
        return request.client.host if request.client else "unknown"
