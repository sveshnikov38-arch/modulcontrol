"""Единый формат ответов и ошибок API (ТЗ 5.3-5.5, 8.8).

W14-4 (R-05-003, ТЗ 5.3): meta каждого success-конверта содержит request_id —
тот же идентификатор, что в заголовке X-Request-ID (ContextMiddleware,
app/core/middleware.py) и в error-конверте (app/core/errors.py). Клиент
коррелирует запрос/ответ/ошибку/лог по одному id без доступа к заголовкам.
"""
from __future__ import annotations

from typing import Any

from fastapi.responses import JSONResponse

from app.core import db


def current_request_id() -> str:
    """request_id текущего запроса (ContextVar; '-' вне запроса — boot/seed).

    Публичный хелпер: им пользуются и конверты ниже, и точечные JSONResponse
    (напр. cooperative-cancel 202 в admin.py), чтобы meta.request_id и
    заголовок X-Request-ID всегда несли один id (R-05-003).
    """
    return db.current_request_id.get() or "-"


def ok(data: Any, meta: dict[str, Any] | None = None, status_code: int = 200) -> dict[str, Any]:
    m: dict[str, Any] = dict(meta or {})
    # явный meta.request_id вызывающего не перезаписывается (совместимость)
    m.setdefault("request_id", current_request_id())
    body: dict[str, Any] = {"data": data, "meta": m}
    return body


def paginated(data: list[Any], page: int, page_size: int, total: int, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    m = {"page": page, "page_size": page_size, "total": total}
    m.update(meta or {})
    m.setdefault("request_id", current_request_id())
    return {"data": data, "meta": m}


def accepted(job_id: str, status: str = "QUEUED") -> JSONResponse:
    """202 Accepted для долгих операций (ТЗ 5.5)."""
    return JSONResponse(status_code=202, content={
        "data": {"job_id": job_id, "status": status},
        "meta": {"request_id": current_request_id()},
    })
