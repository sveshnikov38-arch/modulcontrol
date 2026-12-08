"""Security headers middleware (ТЗ 13.65): clickjacking, MIME sniffing, unsafe framing, CSP.

Подключается самым внешним в цепочке middleware (см. app/main.py), поэтому заголовки
попадают в любой ответ, включая 429 rate-limit и ошибки вышележащих слоёв.

Исключения (без security headers, чтобы Swagger UI и health-зонды работали как есть):
/api/docs, /api/redoc, /api/openapi.json, /live, /ready, /health, /metrics.
"""
from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

# Документация OpenAPI и health/metrics-зонды — без CSP/X-Frame (Swagger UI грузит свои скрипты)
EXEMPT_PATHS = {"/api/docs", "/api/redoc", "/api/openapi.json", "/live", "/ready", "/health", "/metrics"}

CSP = "default-src 'none'; frame-ancestors 'none'"


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Ставит защитные заголовки на ответы API (ТЗ 13.65)."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        if request.url.path in EXEMPT_PATHS:
            return response
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = CSP
        # HSTS имеет смысл только по TLS (за обратным прокси схема уже https)
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = "max-age=63072000"
        return response
