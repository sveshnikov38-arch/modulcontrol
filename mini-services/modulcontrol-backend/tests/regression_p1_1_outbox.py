#!/usr/bin/env python3
"""P1-1 OUTBOX / EVENT PIPELINE — regression suite.

Матрица регрессии (ТЗ P1-1):
  1. multi-org events        — контекст события = org события; отравленный
                               ContextVar воркера не протекает в обработку;
                               контекст очищается после обработки;
  2. nested emit             — вложенный emit_event без явного org наследует
                               org события (нет кросс-tenant записи);
  3. one failing event       — не блокирует остальные; частичные записи
                               обработчика откатываются (SAVEPOINT);
  4. head-of-line            — событие на retry (next_retry_at в будущем) не
                               блокирует очередь другим организациям;
  5. retry                   — backoff по next_retry_at; per-event last_error;
                               после исчерпания попыток FAILED (dead letter),
                               воркер продолжает работу;
  6. idempotency             — повторная обработка терминальных событий не
                               создаёт дублей уведомлений;
  7. backlog drains          — многократные циклы воркера («рестарт») доизвлекают
                               очередь; нет бесконечно висящих PENDING;
  8. job context             — контекст job выставляется и СБРАСЫВАЕТСЯ после
                               обработки (root cause «ContextVar остаётся в worker»).

Запуск: /home/z/.venv/bin/python3 tests/regression_p1_1_outbox.py
Изолированная SQLite-БД (MC_DATABASE_URL) — демо-стенд не затрагивается.
Статусы шагов: PASSED / FAILED (проценты не используются).
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import traceback
from datetime import timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

# Изолированная БД — установить ДО импортов app.* (settings читает MC_* на import).
_TMPDIR = tempfile.mkdtemp(prefix="p11-outbox-")
_DB_PATH = os.path.join(_TMPDIR, "p11-outbox.db")
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{_DB_PATH}"

from sqlalchemy import select  # noqa: E402

from app.core import db, events, jobs  # noqa: E402
from app.core.audit import emit_event as audit_emit_event  # noqa: E402
from app.core.db import utcnow  # noqa: E402
from app.models.integrations import Notification  # noqa: E402
from app.models.system import Job, OutboxEvent  # noqa: E402
from app.models.tenancy import User  # noqa: E402

ORG_A = "org-p11-a"
ORG_B = "org-p11-b"
TEST_USER_ID = "p11-test-user"

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS.append((name, passed, detail))
    mark = "PASS" if passed else "FAIL"
    print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))


# ------------------------------------------------------------------ handlers

CTX_OBSERVED: list[tuple[str, str | None]] = []  # (org события, ContextVar org)
FAILED_ENTITY_IDS: set[str] = set()


@events.on("P11_MULTI_ORG")
async def _h_multi_org(session, organization_id, event_type, entity_type, entity_id, payload):
    """Фиксирует контекст + пишет уведомление через ContextVar (вектор протечки)."""
    CTX_OBSERVED.append((organization_id, db.current_organization_id.get()))
    session.add(Notification(
        organization_id=db.current_organization_id.get() or "",
        user_id=TEST_USER_ID, type="P11", title=f"multi:{entity_id}",
    ))


@events.on("P11_PARTIAL")
async def _h_partial(session, organization_id, event_type, entity_type, entity_id, payload):
    """Пишет запись ДО возможного сбоя: при неудаче она обязана откатиться."""
    session.add(Notification(
        organization_id=organization_id, user_id=TEST_USER_ID,
        type="P11_PARTIAL", title=f"partial:{entity_id}",
    ))
    if entity_id in FAILED_ENTITY_IDS:
        raise RuntimeError("P11: simulated handler failure")


@events.on("P11_NESTED_EMIT")
async def _h_nested_emit(session, organization_id, event_type, entity_type, entity_id, payload):
    """Вложенный emit БЕЗ organization_id — org должен прийти из контекста события."""
    await audit_emit_event(
        session, event_type="P11_NESTED_CHILD", entity_type="p11",
        entity_id=entity_id, payload={},
    )


# -------------------------------------------------------------------- scenarios

async def scenario_multi_org_and_context(s) -> None:
    print("\n▶ 1-2. Multi-org events + tenant context + nested emit")
    ev_a = OutboxEvent(organization_id=ORG_A, event_type="P11_MULTI_ORG",
                       aggregate_type="p11", aggregate_id="a-1")
    ev_b = OutboxEvent(organization_id=ORG_B, event_type="P11_MULTI_ORG",
                       aggregate_type="p11", aggregate_id="b-1")
    s.add_all([ev_a, ev_b])
    await s.commit()

    poison = "org-POISONED-WORKER"
    db.current_organization_id.set(poison)  # эмуляция отравленного воркера (дефект до P1-1)
    processed = await events.process_outbox(s)
    check("multi-org: оба события обработаны", processed == 2, f"processed={processed}")
    check("multi-org: ContextVar внутри хендлера == org события (без протечки)",
          bool(CTX_OBSERVED) and all(o == c for o, c in CTX_OBSERVED), str(CTX_OBSERVED))
    rows = (await s.execute(select(Notification).where(Notification.type == "P11"))).scalars().all()
    check("multi-org: уведомления записаны под org события (не под отравленным)",
          len(rows) == 2 and {r.organization_id for r in rows} == {ORG_A, ORG_B},
          str([(r.organization_id, r.title) for r in rows]))
    check("multi-org: контекст очищен после обработки (восстановлен исходный)",
          db.current_organization_id.get() == poison,
          f"after={db.current_organization_id.get()}")

    # nested emit: org наследуется от события, не от отравленного воркера
    ev_n = OutboxEvent(organization_id=ORG_A, event_type="P11_NESTED_EMIT",
                       aggregate_type="p11", aggregate_id="n-1")
    s.add(ev_n)
    await s.commit()
    poison_token = db.current_organization_id.set(poison)
    await events.process_outbox(s)
    child = (await s.execute(
        select(OutboxEvent).where(OutboxEvent.event_type == "P11_NESTED_CHILD"))).scalars().first()
    check("nested emit: дочернее событие под org события (не под отравленным)",
          child is not None and child.organization_id == ORG_A,
          f"child.org={getattr(child, 'organization_id', None)}")
    db.current_organization_id.reset(poison_token)


async def scenario_failing_event_and_retry(s) -> None:
    print("\n▶ 3-5. Failing event + head-of-line + retry/backoff/dead-letter")
    ev_fail = OutboxEvent(organization_id=ORG_A, event_type="P11_PARTIAL",
                          aggregate_type="p11", aggregate_id="f-1")
    ev_ok = OutboxEvent(organization_id=ORG_B, event_type="P11_PARTIAL",
                        aggregate_type="p11", aggregate_id="ok-1")
    s.add_all([ev_fail, ev_ok])
    await s.commit()
    FAILED_ENTITY_IDS.add("f-1")

    processed = await events.process_outbox(s)
    # В батче также P11_NESTED_CHILD (из сценария 1-2, без хендлеров) —
    # он тоже обработан: 2 успеха (child + ev_ok), ev_fail ушёл в retry.
    await s.refresh(ev_ok)
    check("one failing event: успешные события обработаны, сбойное — нет",
          processed == 2 and ev_ok.status == "PROCESSED",
          f"processed={processed}, ev_ok={ev_ok.status}")
    await s.refresh(ev_fail)
    check("failing event: статус PENDING (retry запланирован)",
          ev_fail.status == "PENDING", ev_fail.status)
    check("failing event: retry_count = 1", ev_fail.retry_count == 1, str(ev_fail.retry_count))
    check("failing event: per-event last_error записан",
          bool(ev_fail.last_error) and "simulated" in ev_fail.last_error, str(ev_fail.last_error))
    check("failing event: next_retry_at в будущем (backoff)",
          ev_fail.next_retry_at is not None and ev_fail.next_retry_at > utcnow(),
          str(ev_fail.next_retry_at))
    notifs = (await s.execute(
        select(Notification).where(Notification.type == "P11_PARTIAL"))).scalars().all()
    check("one failing event: частичные записи упавшего обработчика откачены (SAVEPOINT)",
          len(notifs) == 1 and notifs[0].organization_id == ORG_B and "ok-1" in notifs[0].title,
          str([(n.organization_id, n.title) for n in notifs]))

    # head-of-line: зависшее retry-событие не мешает событиям других организаций
    ev_c = OutboxEvent(organization_id=ORG_B, event_type="P11_MULTI_ORG",
                       aggregate_type="p11", aggregate_id="c-1")
    s.add(ev_c)
    await s.commit()
    processed = await events.process_outbox(s)
    check("head-of-line: событие другой организации обработано, несмотря на зависшее retry-событие",
          processed == 1, f"processed={processed}")

    # retry-прогрессия: 2-я попытка → backoff; 3-я → FAILED; воркер жив
    ev_fail.next_retry_at = utcnow() - timedelta(seconds=1)
    await s.commit()
    await events.process_outbox(s)
    await s.refresh(ev_fail)
    check("retry: вторая попытка отработана, снова в backoff",
          ev_fail.retry_count == 2 and ev_fail.status == "PENDING"
          and ev_fail.next_retry_at is not None,
          f"status={ev_fail.status}, attempts={ev_fail.retry_count}")
    ev_fail.next_retry_at = utcnow() - timedelta(seconds=1)
    await s.commit()
    await events.process_outbox(s)
    await s.refresh(ev_fail)
    check("retry: после исчерпания попыток — FAILED (dead letter), last_error сохранён",
          ev_fail.status == "FAILED" and ev_fail.retry_count == 3 and bool(ev_fail.last_error),
          f"status={ev_fail.status}, attempts={ev_fail.retry_count}")
    ev_d = OutboxEvent(organization_id=ORG_A, event_type="P11_MULTI_ORG",
                       aggregate_type="p11", aggregate_id="d-1")
    s.add(ev_d)
    await s.commit()
    processed = await events.process_outbox(s)
    check("dead letter: воркер продолжает обработку после FAILED", processed == 1,
          f"processed={processed}")


async def scenario_idempotency_and_drain(s) -> None:
    print("\n▶ 6-7. Idempotency + backlog drains (рестарт воркера)")
    count_before = len((await s.execute(select(Notification))).scalars().all())
    again = await events.process_outbox(s)
    count_after = len((await s.execute(select(Notification))).scalars().all())
    check("idempotency: повторный прогон не обрабатывает терминальные события",
          again == 0, f"processed={again}")
    check("idempotency: дублей уведомлений нет", count_before == count_after,
          f"{count_before} → {count_after}")

    for i in range(5):
        s.add(OutboxEvent(organization_id=ORG_A if i % 2 else ORG_B,
                          event_type="P11_MULTI_ORG", aggregate_type="p11",
                          aggregate_id=f"drain-{i}"))
    await s.commit()
    for _ in range(3):  # эмуляция нескольких циклов воркера после рестарта
        await events.process_outbox(s)
    stuck = len((await s.execute(
        select(OutboxEvent).where(OutboxEvent.status == "PENDING",
                                  OutboxEvent.next_retry_at.is_(None)))).scalars().all())
    check("backlog drains: нет бесконечно висящих PENDING без next_retry_at", stuck == 0,
          f"stuck={stuck}")
    drain_notifs = (await s.execute(
        select(Notification).where(Notification.type == "P11",
                                   Notification.title.like("multi:drain-%")))).scalars().all()
    check("backlog drains: все 5 событий доставлены ровно один раз", len(drain_notifs) == 5,
          f"delivered={len(drain_notifs)}")


async def scenario_job_context_reset() -> None:
    print("\n▶ 8. Job context: выставляется и сбрасывается после обработки")
    seen_job_ctx: list[str | None] = []

    @jobs.job_handler("p11.ctx")
    async def _h_ctx(session, job):
        seen_job_ctx.append(db.current_organization_id.get())
        return {"ok": True}

    async with db.SessionLocal() as s:
        s.add(Job(organization_id=ORG_B, job_type="p11.ctx", status="QUEUED", queue="default"))
        await s.commit()
        poison = "org-POISONED-2"
        db.current_organization_id.set(poison)
        from app.workers import runner

        await runner.process_once()
        check("job: хендлер видит org задачи", bool(seen_job_ctx) and seen_job_ctx[0] == ORG_B,
              str(seen_job_ctx))
        check("job: контекст сброшен после обработки (org задачи не остаётся в воркере)",
              db.current_organization_id.get() == poison,
              f"after={db.current_organization_id.get()}")
        job_row = (await s.execute(
            select(Job).where(Job.job_type == "p11.ctx"))).scalars().first()
        check("job: задача завершена", job_row is not None and job_row.status == "COMPLETED",
              f"status={getattr(job_row, 'status', None)}")


async def main() -> int:
    print(f"P1-1 regression: изолированная БД {_DB_PATH}")
    await db.init_db()
    async with db.SessionLocal() as s:
        s.add(User(id=TEST_USER_ID, email="p11@test.local", password_hash="x"))
        await s.commit()

    try:
        async with db.SessionLocal() as s:
            await scenario_multi_org_and_context(s)
        async with db.SessionLocal() as s:
            await scenario_failing_event_and_retry(s)
        async with db.SessionLocal() as s:
            await scenario_idempotency_and_drain(s)
        await scenario_job_context_reset()
    except Exception as exc:  # noqa: BLE001
        print(f"    [FAIL] неожиданное исключение: {exc}")
        traceback.print_exc()
        CHECKS.append(("неожиданное исключение", False, str(exc)))

    failed = [c for c in CHECKS if not c[1]]
    print("\n" + "=" * 72)
    for name, ok, detail in CHECKS:
        if not ok:
            print(f"  FAILED: {name}" + (f" — {detail}" if detail else ""))
    print("=" * 72)
    print(f"ИТОГО P1-1: {len(CHECKS) - len(failed)}/{len(CHECKS)} шагов PASSED, failed={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
