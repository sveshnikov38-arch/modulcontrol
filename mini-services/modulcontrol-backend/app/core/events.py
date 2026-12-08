"""Событийный слой: реестр обработчиков + dispatch outbox (ТЗ 24 ч.1, Part 8 §16-20, 10.57-10.58).

Обработчики регистрируются декоратором. Доставка at-least-once + идемпотентность (ТЗ 14.41-14.42).

Конвейер обработки outbox (P1-1):
  EVENT → OUTBOX → PICK EVENT (PENDING, next_retry_at <= now)
        → ESTABLISH TENANT CONTEXT (org события, SYSTEM, request_id=outbox-<id>)
        → PROCESS (SAVEPOINT: подписчики + webhooks)
        → DELIVERED (PROCESSED, коммит статуса и эффектов атомарно)
        |→ сбой: ROLLBACK частичных записей → RETRY (backoff) + per-event LAST_ERROR
        |→ после OUTBOX_MAX_RETRIES неудач — FAILED (dead letter outbox).

Гарантии (P1-1):
- org-контекст устанавливается на конкретное событие и очищается после обработки —
  «отравленный» ContextVar предыдущего job/события не протекает в следующие;
- ошибка одного события/tenant не блокирует обработку остальных и не убивает воркер;
- событие на retry (next_retry_at в будущем) не выбирается — не занимает голову
  очереди и не мешает событиям других организаций;
- частичные записи упавшего обработчика откатываются (SAVEPOINT) — повторная
  обработка события идемпотентна, дублей уведомлений/доставок нет;
- per-event last_error доступен в БД (OutboxEvent.last_error).
"""
from __future__ import annotations

import logging
from collections import defaultdict
from contextvars import ContextVar
from datetime import timedelta
from typing import Awaitable, Callable

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import db
from app.models.system import OutboxEvent

logger = logging.getLogger("modulcontrol.events")

# event_type -> [async handler(session, org_id, event_type, entity_type, entity_id, payload)]
HANDLERS: dict[str, list[Callable[..., Awaitable[None]]]] = defaultdict(list)
GLOBAL_HANDLERS: list[Callable[..., Awaitable[None]]] = []

# Retry-политика outbox (P1-1): максимум попыток обработки (стартовая + повторы),
# backoff между попытками. После исчерпания — FAILED (dead letter), событие не
# теряется: last_error хранит причину, статус доступен для диагностики/реобработки.
OUTBOX_MAX_RETRIES = 3
OUTBOX_RETRY_DELAYS_SECONDS = {1: 60, 2: 300}


def on(*event_types: str):
    def decorator(fn: Callable[..., Awaitable[None]]):
        for event_type in event_types:
            HANDLERS[event_type].append(fn)
        return fn

    return decorator


def on_any(fn: Callable[..., Awaitable[None]]) -> None:
    GLOBAL_HANDLERS.append(fn)


async def emit_event(
    session: AsyncSession,
    *,
    event_type: str,
    entity_type: str,
    entity_id: str,
    payload: dict | None = None,
    organization_id: str | None = None,
) -> None:
    """Доменное событие + outbox атомарно с бизнес-транзакцией (ТЗ 5.61-5.62, 9.118, 24 ч.1).

    Дублирует семантику app.core.audit.emit_event: часть вызовов в коде импортирует
    emit_event именно из events (events.emit_event), поэтому здесь canonical-реализация.
    """
    from app.models.system import EventRecord

    org = organization_id or db.current_organization_id.get() or ""
    session.add(EventRecord(
        organization_id=org,
        event_type=event_type,
        entity_type=entity_type,
        entity_id=entity_id,
        payload=payload or {},
    ))
    session.add(OutboxEvent(
        organization_id=org,
        event_type=event_type,
        aggregate_type=entity_type,
        aggregate_id=entity_id,
        payload=payload or {},
    ))


def _establish_event_context(organization_id: str, event_id: str) -> list[tuple[ContextVar, object]]:
    """Tenant-контекст конкретного события (P1-1).

    Воркер — долгоживущая asyncio-задача: ContextVar, выставленный для
    предыдущего job (runner.process_once), персистит в контексте задачи между
    итерациями. Поэтому каждому событию контекст устанавливается ЯВНО
    (org события, SYSTEM-actor, request_id=outbox-<id>), а после обработки —
    восстанавливается по токенам (_reset_event_context).
    """
    return [
        (db.current_organization_id, db.current_organization_id.set(organization_id)),
        (db.current_user_id, db.current_user_id.set(None)),
        (db.current_actor_type, db.current_actor_type.set("SYSTEM")),
        (db.current_request_id, db.current_request_id.set(f"outbox-{str(event_id)[:8]}")),
    ]


def _reset_event_context(tokens: list[tuple[ContextVar, object]]) -> None:
    """Очистить контекст события (восстановить предыдущие значения по токенам)."""
    for var, token in reversed(tokens):
        if token is None:
            continue
        try:
            var.reset(token)
        except ValueError:  # контекст пересоздан — сброс невозможен
            pass


async def process_outbox(session: AsyncSession, batch_size: int = 50) -> int:
    """Обработать пачку событий из outbox (вызывается воркером/после commit).

    См. докстринг модуля: полная схема конвейера и гарантий P1-1.

    Итерация ведётся по снимкам событий (plain-структуры, снятые до обработки):
    ORM-объекты после rollback экспайрятся, и доступ к их атрибутам в async-
    сессии невозможен (MissingGreenlet). Статусы пишутся Core-UPDATE по id —
    bookkeeping не зависит от состояния ORM.
    """
    now = db.utcnow()
    rows = await session.execute(
        select(OutboxEvent)
        .where(OutboxEvent.status == "PENDING")
        .where(or_(OutboxEvent.next_retry_at.is_(None), OutboxEvent.next_retry_at <= now))
        .order_by(OutboxEvent.created_at.asc())
        .limit(batch_size)
    )
    batch = rows.scalars().all()
    snapshots = [
        {
            "id": ev.id,
            "organization_id": ev.organization_id or "",
            "event_type": ev.event_type,
            "aggregate_type": ev.aggregate_type,
            "aggregate_id": ev.aggregate_id,
            "payload": ev.payload or {},
            "retry_count": ev.retry_count or 0,
        }
        for ev in batch
    ]
    processed = 0
    for snap in snapshots:
        tokens = _establish_event_context(snap["organization_id"], snap["id"])
        try:
            # SAVEPOINT: записи обработчиков и статус события атомарны.
            # Частичный сбой откатывается целиком — ределивери не даёт дублей.
            async with session.begin_nested():
                for handler in GLOBAL_HANDLERS + HANDLERS.get(snap["event_type"], []):
                    await handler(
                        session,
                        snap["organization_id"],
                        snap["event_type"],
                        snap["aggregate_type"],
                        snap["aggregate_id"],
                        snap["payload"],
                    )
                # Исходящие webhooks (ТЗ 5.54, 8.39-8.41, 12.44-12.45): enqueue доставок
                # для подписанных ACTIVE endpoint'ов. Сбой вебхуков не должен ломать
                # событие — доставки retry-ются своей очередью (dedup по event_id).
                try:
                    from app.services import webhooks as webhooks_service

                    await webhooks_service.enqueue_deliveries(
                        session,
                        organization_id=snap["organization_id"],
                        event_type=snap["event_type"],
                        entity_type=snap["aggregate_type"],
                        entity_id=snap["aggregate_id"],
                        payload=snap["payload"],
                        event_id=snap["id"],
                    )
                except Exception:
                    logger.exception("webhook_enqueue_failed",
                                     extra={"props": {"event_id": snap["id"], "type": snap["event_type"]}})
            # Per-event commit: статус + эффекты обработчиков атомарно; сбой
            # процесса между событиями теряет только текущее (at-least-once).
            await session.execute(
                update(OutboxEvent)
                .where(OutboxEvent.id == snap["id"])
                .values(status="PROCESSED", published_at=db.utcnow(),
                        last_error=None, next_retry_at=None)
            )
            await session.commit()
            processed += 1
        except Exception as exc:  # noqa: BLE001 — сбой события не прерывает пачку
            # Откатить внешнюю транзакцию (частичные записи обработчика уже
            # откатились вместе с SAVEPOINT; rollback страховочно сбрасывает
            # любое «полусломанное» состояние сессии — например, DBAPI-сбой).
            try:
                await session.rollback()
            except Exception:  # noqa: BLE001
                logger.exception("outbox_rollback_failed",
                                 extra={"props": {"event_id": snap["id"], "type": snap["event_type"]}})
            # Bookkeeping retry — отдельной транзакцией через Core UPDATE
            # (устойчив к expiry ORM-объектов после rollback). Сбой bookkeeping'а
            # одного события не мешает остальным и не убивает воркер.
            attempts = snap["retry_count"] + 1
            last_error = f"{type(exc).__name__}: {exc}"[:2000]
            try:
                if attempts >= OUTBOX_MAX_RETRIES:
                    await session.execute(
                        update(OutboxEvent)
                        .where(OutboxEvent.id == snap["id"])
                        .values(status="FAILED", retry_count=attempts,
                                last_error=last_error, next_retry_at=None)
                    )
                    await session.commit()
                    logger.error("outbox_event_dead_letter", extra={"props": {
                        "event_id": snap["id"], "type": snap["event_type"],
                        "org": snap["organization_id"], "attempts": attempts,
                        "error": last_error[:300]}})
                else:
                    delay = OUTBOX_RETRY_DELAYS_SECONDS.get(attempts, 600)
                    await session.execute(
                        update(OutboxEvent)
                        .where(OutboxEvent.id == snap["id"])
                        .values(status="PENDING", retry_count=attempts, last_error=last_error,
                                next_retry_at=db.utcnow() + timedelta(seconds=delay))
                    )
                    await session.commit()
                    logger.warning("outbox_event_retry_scheduled", extra={"props": {
                        "event_id": snap["id"], "type": snap["event_type"],
                        "attempt": attempts, "retry_in_seconds": delay,
                        "error": last_error[:200]}})
            except Exception:  # noqa: BLE001
                logger.exception("outbox_bookkeeping_failed",
                                 extra={"props": {"event_id": snap["id"]}})
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001
                    pass
        finally:
            # Контекст события очищен — org этого события не протекает в следующие.
            _reset_event_context(tokens)
    return processed
