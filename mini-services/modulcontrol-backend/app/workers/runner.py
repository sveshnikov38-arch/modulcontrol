"""Главный воркер-цикл: jobs + outbox + отложенные retry (ТЗ 3.16, 14.19-14.20, 14.40).

В локальной/одно-процессной конфигурации (SQLite, без Redis) воркер стартует in-process.
В docker-конфигурации запускается отдельным процессом `python -m app.workers.runner`.

P1.6-2 (worker topology):
- SINGLE-INSTANCE GUARD: flock на <data>/worker.lock — второй воркер на той же БД
  не стартует (fail-fast), случайно поднять несколько воркеров нельзя;
- HEARTBEAT: воркер пишет system_status['worker'] каждые ~10с — /health видит
  живость воркера даже при живом HTTP-процессе (смерть asyncio-задачи больше
  не «тихая» — P1.5 blocker #2);
- DONE-CALLBACK: неперехваченное исключение воркер-задачи → CRITICAL-лог +
  system_status['worker'] = DEAD → /health CRITICAL.
"""
from __future__ import annotations

import asyncio
import fcntl
import logging
import os
import socket
import time

from sqlalchemy import update

from app.core import db, events, jobs
from app.core.config import settings
from app.core.db import utcnow
from app.models.system import Job, OutboxEvent

# Side-effect импорты: регистрация подписчиков outbox-событий (@events.on в
# app/events/subscribers.py) и обработчиков jobs (@jobs.job_handler) — ДОЛЖНЫ
# выполняться в любом режиме запуска воркера (in-process и `python -m app.workers.runner`).
import app.events.subscribers  # noqa: F401
import app.workers.handlers  # noqa: F401

from app.workers import scheduler

logger = logging.getLogger("modulcontrol.worker")

# Периодика планировщика (сек): согласование SLA, зомби-jobs, дедлайны (ТЗ Part 14).
SCHEDULER_EVERY_SECONDS = 60

# P1.6-2: heartbeat-окна (сек). Пишем beat раз в HEARTBEAT_EVERY; /health считает
# воркер мёртвым если свежего бита нет дольше WORKER_STALE_CRITICAL.
HEARTBEAT_EVERY_SECONDS = 10
WORKER_STALE_CRITICAL_SECONDS = 90

WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"

QUEUES_BY_PRIORITY = {
    10: "high_priority", 30: "high_priority", 50: "default", 90: "low",
}


# ----------------------------------------------------------- P1.6-2: single-instance guard
_worker_lock_fd = None


def acquire_worker_lock() -> None:
    """Flock-гард: только один воркер на data-директорию (single-process pilot topology).

    При попытке второго воркера — RuntimeError (fail-fast), lock не удерживается.
    Lock привязан к директории файла БД (не к BASE data/): изолированные инстансы
    с собственной БД имеют собственный lock, инстансы на одной БД — общий.
    """
    global _worker_lock_fd
    from pathlib import Path

    db_path = Path(settings.database_url.replace("sqlite+aiosqlite:///", ""))
    lock_path = db_path.parent / "worker.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        raise RuntimeError(
            "WORKER_ALREADY_RUNNING: другой воркер уже удерживает "
            f"{lock_path} (single-process topology, см. docs/PILOT_RUNBOOK.md)")
    os.ftruncate(fd, 0)
    os.write(fd, f"{WORKER_ID} {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\n".encode())
    _worker_lock_fd = fd  # держим открытым всё время жизни процесса


# -------------------------------------------------------------------- P1.6-2: heartbeat
async def write_beat(key: str = "worker", extra: dict | None = None) -> None:
    """Heartbeat в system_status (cross-process видимость для /health)."""
    from app.models.system import SystemStatus

    value = {"beat": utcnow().isoformat() + "Z", "worker_id": WORKER_ID}
    if extra:
        value.update(extra)
    try:
        async with db.SessionLocal() as session:
            await session.merge(SystemStatus(key=key, value=value))
            await session.commit()
    except Exception:  # noqa: BLE001 — heartbeat не должен ронять цикл
        logger.exception("heartbeat_write_failed", extra={"props": {"key": key}})


async def _mark_worker_dead(exc: BaseException | None) -> None:
    """Фиксация смерти воркер-задачи (system_status) — сигнал для /health CRITICAL."""
    from app.models.system import SystemStatus

    value = {"beat": None, "worker_id": WORKER_ID, "dead": True,
             "error": str(exc)[:500] if exc else "task-done-without-exception"}
    try:
        async with db.SessionLocal() as session:
            await session.merge(SystemStatus(key="worker", value=value))
            await session.commit()
    except Exception:  # noqa: BLE001
        logger.exception("worker_dead_marker_failed")


def _trace_exec(corr: str, job: Job, exec_started: float, *, status: str, error: str = "") -> None:
    """R-14-008: стадия EXEC:<job_type> с фактической длительностью (best-effort)."""
    try:
        from app.core import observability as obs

        obs.trace_stage(corr, f"EXEC:{job.job_type}", (time.monotonic() - exec_started) * 1000,
                        status=status, meta={"job_id": job.id, **({"error": error[:120]} if error else {})})
    except Exception:  # noqa: BLE001
        pass


def _worker_task_done_callback(task: asyncio.Task) -> None:
    """Неперехваченное исключение/отмена воркер-задачи НЕ должна быть «тихой» (P1.5 blocker #2)."""
    if task.cancelled():
        logger.info("worker_task_cancelled")  # штатная остановка (lifespan shutdown)
        return
    exc = task.exception()
    if exc is not None:
        logger.critical("worker_task_died", exc_info=exc,
                        extra={"props": {"worker_id": WORKER_ID}})
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(_mark_worker_dead(exc))
        except RuntimeError:
            pass


async def process_once() -> tuple[int, int]:
    """Один цикл: вернуть отложенные RETRYING в QUEUED, выполнить 1 job, разгрести outbox."""
    async with db.SessionLocal() as session:
        # RETRYING → QUEUED когда время пришло (backoff, ТЗ 14.39)
        await session.execute(
            update(Job).where(Job.status == "RETRYING", Job.scheduled_at.is_not(None),
                              Job.scheduled_at <= utcnow()).values(status="QUEUED")
        )
        await session.commit()

    # Исходящие webhooks: due RETRYING-доставки → очередь (ТЗ 8.40-8.41, 12.44-12.45).
    # Сбой промоутера не должен прерывать цикл воркера.
    try:
        from app.services import webhooks as webhooks_service

        async with db.SessionLocal() as session:
            await webhooks_service.promote_due_retries(session)
    except Exception:
        logger.exception("webhook_promote_error")

    handled = 0
    async with db.SessionLocal() as session:
        # R-14-039 (ТЗ 14.46-14.47) bulkhead, единый воркер — честная семантика:
        # при backlog в CRITICAL-очереди аналитика (low) откладывается на цикл,
        # чтобы критичный проектный риск не ждал рядом с batch-задачей.
        claim_queues = ["high_priority", "default", "document", "ai", "low"]
        try:
            from sqlalchemy import func, select as _select

            hp_backlog = (await session.execute(
                _select(func.count()).select_from(Job)
                .where(Job.status == "QUEUED", Job.queue == "high_priority"))).scalar() or 0
            if hp_backlog:
                claim_queues = [q for q in claim_queues if q != "low"]
                logger.info("bulkhead_defer_low", extra={"props": {"high_priority_backlog": int(hp_backlog)}})
        except Exception:  # noqa: BLE001 — сбой проверки не должен ломать claim
            pass
        job = await jobs.claim_next(session, claim_queues)
        if job:
            handler = jobs.HANDLERS.get(job.job_type)
            org_token = user_token = actor_token = req_token = None
            # R-14-008: correlation стадии — из payload (enqueue фиксирует _request_id)
            corr = (job.payload or {}).get("_request_id") if isinstance(job.payload, dict) else None
            corr = corr or f"job-{job.id[:8]}"
            try:
                from app.core import observability as obs
                from app.core.db import utcnow as _utcnow

                if job.created_at and job.started_at:
                    obs.trace_stage(corr, "QUEUE_WAIT",
                                    (job.started_at - job.created_at).total_seconds() * 1000,
                                    meta={"job_id": job.id, "job_type": job.job_type,
                                          "queue": job.queue, "priority": job.priority})
            except Exception:  # noqa: BLE001 — телеметрия не влияет на исполнение
                pass
            exec_started = time.monotonic()
            try:
                if handler is None:
                    raise RuntimeError(f"Нет обработчика для job_type={job.job_type}")
                # Tenant-контекст задачи (P1-1): выставляется на время выполнения
                # job и ОБЯЗАТЕЛЬНО сбрасывается в finally — иначе «отравленный»
                # org последнего job персистит в контексте задачи воркера и
                # протекает в последующие циклы (outbox-события других
                # организаций, scheduler, webhooks).
                org_token = db.current_organization_id.set(job.organization_id)
                user_token = db.current_user_id.set(None)
                actor_token = db.current_actor_type.set("SYSTEM")
                req_token = db.current_request_id.set(f"job-{job.id[:8]}")
                result = await handler(session, job)
                await jobs.complete(session, job, result)
                handled += 1
                logger.info("job_completed", extra={"props": {"job_id": job.id, "type": job.job_type}})
            except Exception as exc:
                await jobs.fail(session, job, str(exc))
                logger.warning("job_failed", extra={"props": {"job_id": job.id, "error": str(exc)[:300]}})
                _trace_exec(corr, job, exec_started, status="FAILED", error=str(exc))
            else:
                _trace_exec(corr, job, exec_started, status="COMPLETED")
            finally:
                for var, token in (
                    (db.current_organization_id, org_token),
                    (db.current_user_id, user_token),
                    (db.current_actor_type, actor_token),
                    (db.current_request_id, req_token),
                ):
                    if token is not None:
                        try:
                            var.reset(token)
                        except ValueError:  # контекст пересоздан — сброс невозможен
                            pass

    outbox = 0
    async with db.SessionLocal() as session:
        outbox = await events.process_outbox(session)
    return handled, outbox


async def run_forever(interval_seconds: float = 1.0) -> None:
    acquire_worker_lock()  # P1.6-2: второй воркер на той же БД невозможен (fail-fast)
    logger.info("worker_started", extra={"props": {"scheduler_every_seconds": SCHEDULER_EVERY_SECONDS,
                                                    "worker_id": WORKER_ID}})
    last_scheduler_run = 0.0
    last_beat = 0.0
    cycles = 0
    while True:
        try:
            handled, outbox = await process_once()
            cycles += 1
            now = time.monotonic()
            if now - last_beat >= HEARTBEAT_EVERY_SECONDS:
                last_beat = now
                await write_beat("worker", {"cycles": cycles})
            if not handled and not outbox:
                await asyncio.sleep(interval_seconds)
        except Exception:
            logger.exception("worker_cycle_error")
            await write_beat("worker", {"last_cycle_error": True})
            await asyncio.sleep(3)

        # Планировщик периодических задач — в отдельной сессии, ошибка не прерывает цикл.
        try:
            now = time.monotonic()
            if now - last_scheduler_run >= SCHEDULER_EVERY_SECONDS:
                last_scheduler_run = now
                async with db.SessionLocal() as session:
                    result = await scheduler.run_periodic(session)
                logger.info("scheduler_tick", extra={"props": dict(result)})
        except Exception:
            logger.exception("scheduler_error")


def start_inprocess_worker() -> asyncio.Task | None:
    """Запуск воркера в том же процессе (локальная версия, ТЗ «лёгкий старт»).

    P1.6-2: вешается done-callback — смерть asyncio-задачи становится
    наблюдаемой (CRITICAL-лог + system_status worker=DEAD → /health CRITICAL).
    """
    try:
        loop = asyncio.get_running_loop()
        task = loop.create_task(run_forever())
        task.add_done_callback(_worker_task_done_callback)
        return task
    except RuntimeError:
        return None


async def _main() -> None:
    from app.core.db import init_db

    await init_db()
    try:
        await run_forever()
    finally:
        await db.engine.dispose()


if __name__ == "__main__":
    # Отдельный воркер-процесс: python -m app.workers.runner
    # (P1.6: блок ДОЛЖЕН идти после определения _main — раньше стоял выше и
    # воркер-процесс падал с NameError при любом запуске, blocker #2 P1.5)
    from app.core.middleware import setup_logging

    setup_logging()
    from app import models  # noqa: F401

    asyncio.run(_main())
