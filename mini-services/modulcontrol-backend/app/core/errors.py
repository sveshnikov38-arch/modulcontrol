"""Доменные ошибки с кодами (ТЗ 5.4, 14.7) и глобальные обработчики."""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core import db


class AppError(Exception):
    status_code = 400
    code = "APP_ERROR"

    def __init__(self, message: str = "", details: Any = None, code: str | None = None, status_code: int | None = None):
        self.message = message or self.__class__.__name__
        self.details = details if details is not None else {}
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code
        super().__init__(self.message)


class NotFound(AppError):
    status_code, code = 404, "NOT_FOUND"


class ValidationFailed(AppError):
    status_code, code = 422, "VALIDATION_ERROR"


class ConflictError(AppError):
    status_code, code = 409, "ENTITY_CONFLICT"


class Unauthorized(AppError):
    status_code, code = 401, "UNAUTHORIZED"


class Forbidden(AppError):
    status_code, code = 403, "FORBIDDEN"


class TenantAccessDenied(Forbidden):
    code = "TENANT_ACCESS_DENIED"


class BusinessRuleBlocked(AppError):
    """Блокировка бизнес-правилом (ТЗ 10.25, 10.86)."""
    status_code, code = 409, "BUSINESS_RULE_BLOCKED"


class WorkflowTransitionRequired(AppError):
    """Прямая смена workflow-статуса запрещена: переход выполняется только
    выделенным механизмом (P0-8 Workflow Integrity).

    Возвращается вместо generic 400/500, когда клиент пытается изменить статус
    (или workflow-маркер) через путь, который не несёт бизнес-логику перехода:
    generic PATCH на сущностях со спец-эндпоинтами приёмки/перехода, поля,
    управляемые только утверждением (спецификация, change request) и т.п.

    details обязательны и самодокументируемы:
      entity            — тип сущности (напр. DELIVERY);
      current_state     — текущий статус;
      requested_state   — запрошенный статус;
      allowed_transitions — допустимые цели из текущего состояния (если есть машина);
      required_action   — легальный путь (эндпоинт/механизм перехода);
      reason            — причина отказа.
    """
    status_code, code = 409, "WORKFLOW_TRANSITION_REQUIRED"


class UnsupportedMediaError(AppError):
    """Формат не поддержан и не имитируется (R-08-037: импорт — реальные
    XLSX/CSV/JSON; остальное — честный 415 Unsupported Media Type)."""
    status_code, code = 415, "UNSUPPORTED_FORMAT"


class AiProviderError(AppError):
    status_code, code = 503, "AI_PROVIDER_ERROR"


class DocumentProcessingError(AppError):
    status_code, code = 422, "DOC_PROCESSING_FAILED"


def error_body(exc: AppError, request_id: str) -> dict[str, Any]:
    return {
        "error": {
            "code": exc.code,
            "message": exc.message,
            "details": exc.details,
            "request_id": request_id,
        }
    }


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError):
        return JSONResponse(status_code=exc.status_code, content=error_body(exc, db.current_request_id.get()))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        # D-C3-3 (фикс до верификации C-3): exc.errors() в Pydantic v2 содержит
        # в ctx экземпляры исключений (напр. ValueError из field_validator) —
        # они не сериализуются в JSON, и 422 превращался в 500 (TypeError внутри
        # JSONResponse). Детали приводятся к сериализуемому виду без потери смысла.
        import json as _json

        def _safe(value):
            try:
                _json.dumps(value)
                return value
            except (TypeError, ValueError):
                return str(value)

        errors = [{k: _safe(v) for k, v in e.items()} for e in exc.errors()]
        wrapped = ValidationFailed("Некорректные параметры запроса", details={"errors": errors})
        return JSONResponse(status_code=422, content=error_body(wrapped, db.current_request_id.get()))

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):
        # Пользователь не видит traceback (ТЗ 5.59, 14.8): понятное сообщение, детали — в логах
        import logging

        logging.getLogger("modulcontrol").exception("unhandled_error")
        wrapped = AppError("Внутренняя ошибка сервера. Попробуйте повторить операцию позже.", code="INTERNAL_ERROR", status_code=500)
        return JSONResponse(status_code=500, content=error_body(wrapped, db.current_request_id.get()))
