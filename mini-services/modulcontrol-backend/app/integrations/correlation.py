"""Request Correlation для интеграционных цепочек (R-12-077, ТЗ 12.80).

X-Request-ID присваивается middleware каждому HTTP-запросу (app/core/middleware.py).
Для МЕЖСИСТЕМНЫХ sync-цепочек (webhook → коннектор → job → воркер → результат)
вводится correlation_id: он генерируется в точке входа цепочки, переносится в
payload job'а, пишется в IntegrationEvent.request_metadata и возвращаетcя в
API-ответе — по нему трассируется вся цепочка (ТЗ 12.80: CRM→API→Job→Worker→...).

Дополнительно (additive) поддержан входящий заголовок X-Correlation-ID на
эндпоинтах интеграций: внешний инициатор может привязать цепочку к своей.
"""
from __future__ import annotations

import uuid

from contextvars import ContextVar

#: correlation_id текущей интеграционной цепочки (устанавливается API/воркером)
current_correlation_id: ContextVar[str | None] = ContextVar(
    "current_correlation_id", default=None)


def new_correlation_id(prefix: str = "sync") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


def get_correlation_id() -> str | None:
    return current_correlation_id.get()


def set_correlation_id(correlation_id: str | None):
    """Установить correlation_id контекста (API-эндпоинт или job-воркер)."""
    return current_correlation_id.set(correlation_id or new_correlation_id())


def job_payload_correlation(payload: dict | None) -> dict:
    """Вложить correlation_id в payload job'а (сквозная трассировка через очередь)."""
    base = dict(payload or {})
    base.setdefault("correlation_id", get_correlation_id() or new_correlation_id())
    return base


def from_job_payload(payload: dict | None) -> str:
    """Извлечь correlation_id из payload job'а (воркер) — или сгенерировать новый."""
    cid = (payload or {}).get("correlation_id")
    return cid if isinstance(cid, str) and cid else new_correlation_id()
