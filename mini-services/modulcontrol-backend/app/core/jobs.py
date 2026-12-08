"""Очередь задач: enqueue + claim + retry/backoff/DLQ (ТЗ 3.15-3.18, 14.38-14.44)."""
from __future__ import annotations

import logging
import random
from typing import Any, Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import db
from app.models.system import Job

# W14 Block D (R-11-040, ТЗ 11.44): именованные уровни приоритета очереди.
# Каноническое определение — app/core/task_types.PRIORITY_LEVELS
# (CRITICAL=10 … BATCH=90); здесь реэкспорт для enqueue-вызовов.
from app.core.task_types import PRIORITY_LEVELS, priority_value  # noqa: F401

logger = logging.getLogger("modulcontrol.jobs")

# job_type -> async handler(session, job) -> dict result
HANDLERS: dict[str, Callable[[AsyncSession, Job], Awaitable[dict]]] = {}


def job_handler(*job_types: str):
    def decorator(fn):
        for jt in job_types:
            HANDLERS[jt] = fn
        return fn

    return decorator


async def enqueue(
    session: AsyncSession,
    *,
    job_type: str,
    payload: dict[str, Any],
    organization_id: str | None = None,
    queue: str = "default",
    priority: int = 50,
    idempotency_key: str | None = None,
    created_by: str | None = None,
    max_attempts: int = 3,
) -> Job:
    """Создать задачу. При наличии idempotency_key повторный enqueue возвращает существующую (ТЗ 3.18).

    W14 Block H (R-14-008, ТЗ 14.10-14.11): correlation_id запроса автоматически
    фиксируется в payload["_request_id"] — распределённый trace (стадии RFQ→OCR→AI→Quote)
    реконструируется по нему (GET /admin/observability/trace/{correlation_id}).
    """
    org = organization_id or db.current_organization_id.get() or ""
    req_id = db.current_request_id.get()
    if req_id and "_request_id" not in payload:
        payload = {**payload, "_request_id": req_id}
    if idempotency_key:
        existing = await session.execute(
            select(Job).where(
                Job.organization_id == org,
                Job.idempotency_key == idempotency_key,
                Job.status.in_(["QUEUED", "RUNNING", "COMPLETED"]),
            )
        )
        found = existing.scalars().first()
        if found:
            return found
    job = Job(
        organization_id=org,
        job_type=job_type,
        payload=payload,
        queue=queue,
        priority=priority,
        idempotency_key=idempotency_key,
        created_by=created_by or db.current_user_id.get(),
        max_attempts=max_attempts,
    )
    session.add(job)
    await session.flush()
    return job


RETRY_DELAYS_SECONDS = {1: 2, 2: 8, 3: 30}
# Jitter backoff (ТЗ 14.42): ±20% к базовой задержке. Без jitter одновременные
# сбои пачки задач ретраятся «стаей» по одному расписанию и синхронной волной
# бьют по восстановившемуся сервису (thundering herd) — jitter рассыпает повторы.
RETRY_JITTER_SPREAD = 0.2


def retry_delay_seconds(attempts: int) -> float:
    """Задержка до следующего ретрая: базовый backoff × (1 ± 20%) (ТЗ 14.42).

    attempts — номер уже выполненной попытки (ключ RETRY_DELAYS_SECONDS);
    неизвестные попытки — базовые 60с. Всегда в [0.8*base, 1.2*base].
    """
    base = RETRY_DELAYS_SECONDS.get(attempts, 60)
    return random.uniform(1 - RETRY_JITTER_SPREAD, 1 + RETRY_JITTER_SPREAD) * base


async def claim_next(session: AsyncSession, queues: list[str]) -> Job | None:
    """Взять следующую задачу по приоритету (меньше = выше, ТЗ 3.70)."""
    rows = await session.execute(
        select(Job)
        .where(Job.status == "QUEUED", Job.queue.in_(queues))
        .order_by(Job.priority.asc(), Job.created_at.asc())
        .limit(1)
        .with_for_update(skip_locked=not db.engine.dialect.name == "sqlite")
    )
    job = rows.scalars().first()
    if job:
        job.status = "RUNNING"
        job.started_at = db.utcnow()
        job.attempts += 1
        await session.commit()
    return job


async def complete(session: AsyncSession, job: Job, result: dict | None) -> None:
    job.status = "COMPLETED"
    job.progress = 100
    job.result = result or {}
    job.completed_at = db.utcnow()
    await session.commit()


async def fail(session: AsyncSession, job: Job, error: str, error_code: str = "JOB_FAILED") -> None:
    """Retry с backoff+jitter; после исчерпания — FAILED (DLQ-состояние), технический алерт (ТЗ 10.65)."""
    job.error = error[:4000]
    job.error_code = error_code
    if job.attempts < job.max_attempts:
        job.status = "RETRYING"
        from datetime import timedelta

        job.scheduled_at = db.utcnow() + timedelta(seconds=retry_delay_seconds(job.attempts))
    else:
        job.status = "FAILED"
        job.completed_at = db.utcnow()
    await session.commit()
    if job.status == "FAILED":
        from app.core import audit as audit_service

        await audit_service.audit(session, entity_type="job", entity_id=job.id, action="JOB_FAILED",
                                  new_value={"error": error[:500], "code": error_code}, source="WORKER",
                                  actor_type="SYSTEM", organization_id=job.organization_id)
        # Технический алерт подписчикам (ТЗ 10.65): событие уходит в outbox,
        # воркер доставит его → уведомление ADMIN (app/events/subscribers.on_job_failed).
        await audit_service.emit_event(session, event_type="JOB_FAILED", entity_type="job", entity_id=job.id,
                                       payload={"job_type": job.job_type, "queue": job.queue,
                                                "error": error[:500], "error_code": error_code,
                                                "attempts": job.attempts, "max_attempts": job.max_attempts},
                                       organization_id=job.organization_id)
        await session.commit()
