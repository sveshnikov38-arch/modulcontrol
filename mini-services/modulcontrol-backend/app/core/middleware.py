"""Middleware: X-Request-ID, структурные логи, tenant context, метрики (ТЗ 5.58, 13.x, 14.4, 14.10)."""
from __future__ import annotations

import logging
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.core import db
from app.core.config import settings
from app.core.security import decode_token

# Auth-эндпоинты работают до контекста организации (регистрация создаёт новую org)
_AUTH_CONTEXT_EXEMPT = {"/api/v1/auth/login", "/api/v1/auth/register", "/api/v1/auth/demo", "/api/v1/auth/refresh"}

# R-14-071: maintenance mode не блокирует health/метрики и admin-контур
_MAINTENANCE_EXEMPT = {"/live", "/ready", "/health", "/metrics", "/api/openapi.json", "/api/docs", "/api/redoc"}


async def _log_access_denied(request: Request, request_id: str) -> None:
    """R-13-037: 403 → security_logs (ACCESS_DENIED) в отдельной сессии.

    Детали закрытого объекта не раскрываются: в записи только шаблон маршрута
    (route.path, например /documents/{document_id}/download), метод, код ошибки
    и request_id. Lockdown-отказы уже журналируются своим механизмом (lockdown.py)
    и дублируются здесь той же ручкой — единый журнал ACCESS_DENIED.
    """
    from app.core.db import SessionLocal
    from app.models.system import SecurityLog

    route = request.scope.get("route")
    path_template = getattr(route, "path", None) or request.url.path.split("/")[0] + "/…"
    error_code = ""
    org_id = db.current_organization_id.get()
    user_id = db.current_user_id.get()
    body = getattr(request.state, "_mc_error_code", None)
    if isinstance(body, str):
        error_code = body
    async with SessionLocal() as session:
        session.add(SecurityLog(
            organization_id=org_id or None,
            user_id=user_id or None,
            event_type="ACCESS_DENIED",
            details={"method": request.method, "route": path_template,
                     "request_id": request_id, "error_code": error_code},
            ip_address=request.client.host if request.client else None,
        ))
        await session.commit()


class ContextMiddleware(BaseHTTPMiddleware):
    """Присваивает request_id (или берёт X-Request-ID от клиента), замеряет latency, пишет access-лог.

    Дополнительно (ТЗ Part 13, RLS-стиль tenant guard):
    - из проверенного JWT (подпись+exp, app.core.security.decode_token) выставляет
      current_organization_id/current_user_id — их читает before_flush tenant_guard;
    - после ответа инкрементирует метрики app.core.metrics (ТЗ Part 14) и latency
      ring app.core.observability (R-14-009/010: p50/p95/p99 + регрессия окно-к-окну);
    - W14 Block H (R-14-071, ТЗ 14.88): maintenance mode — флаг system_status,
      бизнес-трафик получает 503 MAINTENANCE; /live /ready /health /metrics и
      /api/v1/admin/* остаются доступными (default off — не влияет на трафик).
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        token = db.current_request_id.set(request_id)
        # R-14-071: maintenance gate (до бизнес-обработки; чтение флага кэшировано, TTL 3с)
        if request.url.path not in _MAINTENANCE_EXEMPT and \
                not request.url.path.startswith("/api/v1/admin"):
            try:
                from app.core import observability as observability_module

                state = await observability_module.maintenance_state()
                if state.get("enabled"):
                    observability_module.invalidate_maintenance_cache()
                    db.current_request_id.reset(token)
                    return JSONResponse(status_code=503,
                                        content={"error": {
                                            "code": "MAINTENANCE",
                                            "message": str(state.get("message") or "Система в режиме обслуживания (ТЗ 14.88)"),
                                            "details": {"scope": state.get("scope") or "SYSTEM"},
                                            "request_id": request_id}},
                                        headers={"Retry-After": "60", "X-Request-ID": request_id})
            except Exception:  # noqa: BLE001 — сбой чтения флага не влияет на трафик
                pass
        org_token = user_token = None
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer ") and request.url.path not in _AUTH_CONTEXT_EXEMPT:
            payload = decode_token(auth_header[7:].strip())
            if payload and payload.get("typ") == "access":
                org_value = payload.get("org") or None
                user_value = payload.get("sub") or None
                if org_value or user_value:
                    org_token = db.current_organization_id.set(org_value)
                    user_token = db.current_user_id.set(user_value)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            if org_token is not None:
                db.current_organization_id.reset(org_token)
            if user_token is not None:
                db.current_user_id.reset(user_token)
            db.current_request_id.reset(token)
        duration_seconds = time.perf_counter() - start
        duration_ms = round(duration_seconds * 1000, 2)
        from app.core import metrics

        metrics.observe_request(request.method, request.url.path, response.status_code, duration_seconds)
        # R-14-009/010/011: latency ring (in-memory) для p50/p95/p99 и regression windows
        try:
            from app.core import observability as _obs

            _template = getattr(request.scope.get("route"), "path", None) or metrics.normalize_path(request.url.path)
            _obs.record_request(request.method, _template, response.status_code, duration_seconds)
        except Exception:  # noqa: BLE001 — телеметрия не влияет на ответ
            pass
        response.headers["X-Request-ID"] = request_id
        # W14 Block G (R-13-037): каждый ACCESS_DENIED (403) → security_logs.
        # Без утечки деталей закрытого объекта: только шаблон маршрута (не путь
        # с ID), метод и код ошибки. Best-effort: сбой журналирования не влияет
        # на ответ (403 уже сформирован обработчиком AppError).
        if response.status_code == 403 and request.url.path.startswith("/api/"):
            try:
                await _log_access_denied(request, request_id)
            except Exception:  # noqa: BLE001 — журналирование не должно ломать ответ
                logging.getLogger("modulcontrol.security").warning(
                    "access_denied_log_failed", extra={"props": {"request_id": request_id}})
        if request.url.path not in ("/live", "/ready", "/health"):
            logging.getLogger("modulcontrol.access").info(
                "api_request",
                extra={
                    "props": {
                        "request_id": request_id,
                        "method": request.method,
                        "path": request.url.path,
                        "status": response.status_code,
                        "duration_ms": duration_ms,
                        "environment": settings.environment,
                    }
                },
            )
        return response


class JsonFormatter(logging.Formatter):
    """Структурные JSON-логи (ТЗ 14.3-14.4). Секреты в логи не попадают (ТЗ 13.39, 14.5)."""

    def format(self, record: logging.LogRecord) -> str:
        import json

        payload = {
            "timestamp": self.formatTime(record, datefmt="%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "service": "modulcontrol-backend",
            "environment": settings.environment,
            "event": record.getMessage(),
            "request_id": db.current_request_id.get(),
            "organization_id": db.current_organization_id.get(),
            "user_id": db.current_user_id.get(),
        }
        props = getattr(record, "props", None)
        if isinstance(props, dict):
            payload.update(props)
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def setup_logging() -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    logging.getLogger("uvicorn.access").disabled = True
