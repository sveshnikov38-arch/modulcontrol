"""SSE realtime-поток доменных событий (ТЗ 5.47, 8.13 «WebSocket / SSE», Part 8 realtime).

POST /realtime/ticket          (Authorization: Bearer JWT) → {ticket, expires_in}
GET /realtime/stream?ticket=...&types=QUOTE_UPDATED,ISSUE_CREATED
  → text/event-stream:
    event: domain
    data: {"event_type": ..., "entity_type": ..., "entity_id": ..., "payload": ...}

Дизайн:
- P1-7: JWT НЕ передаётся в query (утечка в access-логи/прокси). EventSource не
  умеет заголовки, поэтому клиент обменивает JWT на ОДНОРАЗОВЫЙ короткоживущий
  ticket (TTL 60 с, ин-memory, единственное использование) и подключается с ним;
- курсор — rowid outbox_events (монотонный целочисленный; UUID-PK нельзя
  сравнивать «больше/меньше»), старт с текущего MAX(rowid) — только новые события;
- короткие сессии SQLAlchemy на каждый опрос (async with SessionLocal());
- heartbeat ": ping" каждые 15с, жизнь соединения 300с — дальше поток
  завершается, клиент (mc-live.ts) переподключается сам;
- org-контекст выставлен в контексте потока (tenant guard).
"""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import text

from app.core import db
from app.core.context import AuthContext, get_auth
from app.core.errors import Unauthorized

router = APIRouter()

logger = logging.getLogger("modulcontrol.realtime")

POLL_INTERVAL_SECONDS = 2.0
HEARTBEAT_INTERVAL_SECONDS = 15.0
MAX_CONNECTION_SECONDS = 300.0
BATCH_SIZE = 100
SSE_TICKET_TTL_SECONDS = 60.0

# P1-7: одноразовые SSE-билеты: ticket → (org, user_id, expires_monotonic).
# Ин-memory — соответствует однопроцессному развёртыванию backend.
_SSE_TICKETS: dict[str, tuple[str, str, float]] = {}

_SQL_CURSOR = text("SELECT COALESCE(MAX(rowid), 0) FROM outbox_events WHERE organization_id = :org")
_SQL_POLL = text(
    "SELECT rowid AS rid, event_type, aggregate_type, aggregate_id, payload, created_at "
    "FROM outbox_events WHERE organization_id = :org AND rowid > :cursor "
    "ORDER BY rowid ASC LIMIT :lim"
)


def _sse_frame(data: dict) -> str:
    return f"event: domain\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


@router.post("/realtime/ticket", tags=["realtime"])
async def realtime_ticket(auth: AuthContext = Depends(get_auth)) -> dict:
    """P1-7: обменять JWT (в заголовке) на ОДНОРАЗОВЫЙ короткоживущий SSE-билет.

    Билет живёт 60 с, ин-memory, принимается ОДИН раз — утечка из access-логов
    бесполезна. EventSource не умеет заголовки, поэтому подключение:
    GET /realtime/stream?ticket=<билет>"""
    from app.core.envelope import ok

    now = time.monotonic()
    for k in [k for k, (_, _, exp) in _SSE_TICKETS.items() if exp <= now]:
        _SSE_TICKETS.pop(k, None)
    ticket = secrets.token_urlsafe(32)
    _SSE_TICKETS[ticket] = (auth.organization_id, auth.user_id, now + SSE_TICKET_TTL_SECONDS)
    return ok({"ticket": ticket, "expires_in": int(SSE_TICKET_TTL_SECONDS)})


@router.get("/realtime/stream", tags=["realtime"])
async def realtime_stream(ticket: str = "", types: str = "") -> StreamingResponse:
    # P1-7: identity приходит из одноразового билета (не JWT в query)
    issued = _SSE_TICKETS.pop(ticket, None) if ticket else None
    now = time.monotonic()
    if not issued or issued[2] <= now:
        raise Unauthorized("SSE-билет недействителен или истёк — получите новый: POST /realtime/ticket")
    org, user_id, _exp = issued
    wanted = {t.strip().upper() for t in (types or "").split(",") if t.strip()}

    async def event_stream():
        # Tenant-контекст потока (ТЗ Part 3 §10): иначе tenant guard отсечёт записи
        db.current_organization_id.set(org)
        db.current_user_id.set(user_id)
        db.current_request_id.set(f"sse-{user_id[:8]}")
        started = time.monotonic()
        last_heartbeat = 0.0
        cursor = 0
        try:
            async with db.SessionLocal() as session:
                cursor = int((await session.execute(_SQL_CURSOR, {"org": org})).scalar() or 0)
            yield ": connected\n\n"
            last_heartbeat = time.monotonic()

            while True:
                if time.monotonic() - started >= MAX_CONNECTION_SECONDS:
                    yield ": reconnect\n\n"  # лимит жизни соединения — клиент переподключится
                    break
                try:
                    async with db.SessionLocal() as session:
                        rows = (await session.execute(
                            _SQL_POLL, {"org": org, "cursor": cursor, "lim": BATCH_SIZE}
                        )).fetchall()
                    for row in rows:
                        cursor = int(row.rid)
                        if wanted and str(row.event_type or "").upper() not in wanted:
                            continue  # фильтр по типам событий (query-параметр types)
                        try:
                            payload_obj = json.loads(row.payload) if isinstance(row.payload, str) \
                                else (row.payload or {})
                        except Exception:  # noqa: BLE001
                            payload_obj = {}
                        yield _sse_frame({
                            "event_type": row.event_type,
                            "entity_type": row.aggregate_type,
                            "entity_id": row.aggregate_id,
                            "payload": payload_obj,
                            "occurred_at": str(row.created_at),
                        })
                except Exception:  # noqa: BLE001 — ошибка опроса не роняет поток
                    logger.exception("realtime_poll_error")
                    yield ": poll-error\n\n"
                now = time.monotonic()
                if now - last_heartbeat >= HEARTBEAT_INTERVAL_SECONDS:
                    yield ": ping\n\n"
                    last_heartbeat = now
                await asyncio.sleep(POLL_INTERVAL_SECONDS)
        except asyncio.CancelledError:  # клиент отключился
            raise
        finally:
            logger.info("realtime_stream_closed", extra={"props": {
                "organization_id": org, "user_id": user_id,
                "lifetime_s": round(time.monotonic() - started, 1)}})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # nginx-совместимость на будущее
        },
    )
