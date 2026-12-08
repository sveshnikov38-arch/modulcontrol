"""Точка входа MODULCONTROL backend (FastAPI).

Запуск: uvicorn app.main:app --reload
Локальная версия поднимает воркер in-process (ТЗ Part 3 §75).
"""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.context import AuthContext
from app.core.db import SessionLocal, dispose_db, init_db
from app.core.errors import register_exception_handlers
from app.core.idempotency import IdempotencyMiddleware
from app.core.lockdown import (
    WriteLockdownMiddleware,
    lockdown_state,
    verify_schema_compatible,
    write_lockdown_enabled,
)
from app.core.middleware import ContextMiddleware, setup_logging
from app.core.ratelimit import RateLimitMiddleware
from app.core.security_headers import SecurityHeadersMiddleware
from app.core.tenant_guard import register_tenant_guard


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    # P1-7: fail-fast при небезопасной production-конфигурации (проверка env, не «наличие middleware»)
    settings.validate_production_security()
    # Tenant guard (RLS-стиль, ТЗ Part 13) — до init_db/seed, чтобы любые записи были под контролем
    register_tenant_guard()

    # WRITE-LOCKDOWN (WRITE-LOCKDOWN IMPLEMENTATION GATE): глобальный режим запрета
    # записей. Fail-closed: любое значение MODULCONTROL_WRITE_LOCKDOWN, кроме строго
    # "0", означает включённый lockdown (отсутствие переменной = запрет записей).
    if write_lockdown_enabled():
        logging.getLogger("modulcontrol.lockdown").warning(
            "write_lockdown_startup",
            extra={"props": {
                "mode": "ACTIVE",
                "policy": "без create_all/миграций/sync_rbac/seed/worker; "
                          "изменяющие HTTP-запросы отклоняются кодом WRITE_LOCKDOWN_ACTIVE",
            }},
        )
        # §4.6/§4.7: startup НЕ применяет миграции/сидирование/инициализацию, меняющую БД.
        # Вместо init_db() — READ-ONLY проверка совместимости схемы; при несовместимости —
        # SchemaIncompatible → безопасный отказ запуска (uvicorn exit != 0), база не чинится.
        await verify_schema_compatible()
    else:
        await init_db()
        # P1.6-1: системные роли/права — НЕ demo-данные; без них на чистой production-БД
        # первый зарегистрированный пользователь не получает роль OWNER и все API дают 403.
        # sync_rbac идемпотентен (только недостающие Permission/Role→Permission).
        from app.seed.bootstrap import sync_rbac

        async with SessionLocal() as session:
            await sync_rbac(session)

    worker_task = None
    # §4.8: в lockdown фон (jobs/outbox/rule engine/уведомления/heartbeat/backup) не запускается.
    if not write_lockdown_enabled() and (settings.local_edition or settings.environment != "production"):
        from app.workers.runner import start_inprocess_worker

        worker_task = start_inprocess_worker()
    # P1-7: demo-seed в production отключён жёстко (не зависит от env-флага)
    if not write_lockdown_enabled() and settings.seed_demo_on_start and settings.environment != "production":
        from app.seed.bootstrap import seed_if_empty

        async with SessionLocal() as session:
            await seed_if_empty(session)
    yield
    if worker_task:
        worker_task.cancel()
    await dispose_db()


_PRODUCTION = settings.environment == "production"


async def _metrics_auth(request: Request) -> AuthContext | None:
    """P1-7: /metrics открыт вне production (локальная сборка); в production
    требуется аутентификация + право admin.monitoring."""
    if not _PRODUCTION:
        return None
    from app.core.context import get_auth

    auth = await get_auth(request)
    auth.require("admin.monitoring")
    return auth


app = FastAPI(
    title="MODULCONTROL API",
    version=settings.app_version,
    description="AI-платформа сквозного контроля коммерческого и проектного цикла. "
                "Единый формат: {data, meta} / {error:{code,message,details,request_id}}.",
    # P1-7: документация API и OpenAPI-схема — только вне production
    docs_url=None if _PRODUCTION else "/api/docs",
    redoc_url=None if _PRODUCTION else "/api/redoc",
    openapi_url=None if _PRODUCTION else "/api/openapi.json",
    lifespan=lifespan,
)

app.add_middleware(ContextMiddleware)
if settings.cors_origins == "*":
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False,
                       allow_methods=["*"], allow_headers=["*"])
else:
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"])
# Порядок (снаружи внутрь): RateLimit → Idempotency → CORS → Context → роуты.
# RateLimit внешним к Context: отсекает трафик раньше (ТЗ 13.58); Idempotency
# переигрывает POST-ответы до входа в контекст (ТЗ 5.48).
app.add_middleware(IdempotencyMiddleware)
app.add_middleware(RateLimitMiddleware)
# Security headers — самый внешний в цепочке (последний add_middleware = первый при обработке запроса, ТЗ 13.65)
app.add_middleware(SecurityHeadersMiddleware)
# WRITE-LOCKDOWN — теперь САМЫЙ внешний (добавлен последним → первый при обработке):
# отклоняет изменяющие запросы ДО SecurityHeaders/RateLimit/Idempotency/Context/auth,
# поэтому отклонённый запрос не создаёт idempotency-записей и не доходит до бизнес-логики.
app.add_middleware(WriteLockdownMiddleware)
register_exception_handlers(app)


# --- Health checks (ТЗ 14.33): /live /ready /health ---
@app.get("/live", tags=["system"])
async def live():
    return {"status": "OK"}


@app.get("/ready", tags=["system"])
async def ready():
    return {"status": "OK"}


# P1.6-7: пороги свежести heartbeat-ов (сек)
_HEALTH_WORKER_CRITICAL_S = 90   # воркер считается мёртвым
_HEALTH_WORKER_DEGRADED_S = 30   # воркер замедлился
_HEALTH_SCHEDULER_DEGRADED_S = 120  # планировщик замедлился (>2 тика)
_HEALTH_SCHEDULER_CRITICAL_S = 300
_HEALTH_BACKUP_DEGRADED_H = 36   # последний бэкап старше полутора суток


def _age_seconds(iso_str: str | None) -> float | None:
    if not iso_str:
        return None
    try:
        from datetime import datetime

        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return max(0.0, (datetime.utcnow().replace(tzinfo=dt.tzinfo) - dt).total_seconds())
    except Exception:  # noqa: BLE001
        return None


async def _health_components() -> tuple[dict, dict]:
    """P1.6-7: реальные проверки компонентов. Нельзя возвращать OK при мёртвом воркере.

    Семантика: HEALTHY — всё работает; DEGRADED — часть функций недоступна;
    CRITICAL — критический контур остановлен.
    """
    from datetime import datetime

    from sqlalchemy import func, select, text

    from app.models.system import Job, OutboxEvent, SystemStatus
    from app.services.storage_monitor import disk_usage_pct, classify

    components: dict[str, str] = {}
    details: dict[str, dict] = {}
    async with SessionLocal() as session:
        # DB
        try:
            await session.execute(text("SELECT 1"))
            components["DATABASE"] = "OK"
        except Exception:
            components["DATABASE"] = "DOWN"
            details["DATABASE"] = {"error": "no connection"}

        # WORKER: heartbeat из system_status (cross-process; смерть asyncio-задачи
        # при живом HTTP больше не тихая — P1.6-2)
        worker_row = (await session.execute(
            select(SystemStatus).where(SystemStatus.key == "worker"))).scalars().first()
        if worker_row is None:
            components["WORKER"] = "CRITICAL"
            details["WORKER"] = {"reason": "no heartbeat at all"}
        else:
            v = worker_row.value or {}
            if v.get("dead"):
                components["WORKER"] = "CRITICAL"
                details["WORKER"] = {"reason": "worker task died", "error": v.get("error")}
            else:
                age = _age_seconds(v.get("beat"))
                if age is None or age > _HEALTH_WORKER_CRITICAL_S:
                    components["WORKER"] = "CRITICAL"
                    details["WORKER"] = {"reason": "heartbeat stale", "age_s": age}
                elif age > _HEALTH_WORKER_DEGRADED_S:
                    components["WORKER"] = "DEGRADED"
                    details["WORKER"] = {"reason": "heartbeat slow", "age_s": age}
                else:
                    components["WORKER"] = "OK"

        # SCHEDULER (контур SLA/дедлайнов/backup)
        sched_row = (await session.execute(
            select(SystemStatus).where(SystemStatus.key == "scheduler"))).scalars().first()
        if sched_row is None:
            components["SCHEDULER"] = "DEGRADED"
            details["SCHEDULER"] = {"reason": "no scheduler heartbeat yet"}
        else:
            age = _age_seconds((sched_row.value or {}).get("beat"))
            if age is None or age > _HEALTH_SCHEDULER_CRITICAL_S:
                components["SCHEDULER"] = "CRITICAL"
                details["SCHEDULER"] = {"reason": "scheduler stale", "age_s": age}
            elif age > _HEALTH_SCHEDULER_DEGRADED_S:
                components["SCHEDULER"] = "DEGRADED"
                details["SCHEDULER"] = {"reason": "scheduler slow", "age_s": age}
            else:
                components["SCHEDULER"] = "OK"

        # OUTBOX: backlog + stuck + dead letters
        try:
            pending = (await session.execute(
                select(func.count()).select_from(OutboxEvent).where(OutboxEvent.status == "PENDING"))).scalar() or 0
            failed = (await session.execute(
                select(func.count()).select_from(OutboxEvent).where(OutboxEvent.status == "FAILED"))).scalar() or 0
            oldest = (await session.execute(
                select(func.min(OutboxEvent.created_at)).where(OutboxEvent.status == "PENDING"))).scalar()
            details["OUTBOX"] = {"pending": int(pending), "dead_letters": int(failed),
                                 "oldest_pending_s": (datetime.utcnow() - oldest).total_seconds() if oldest else 0}
            if pending > 0 and details["OUTBOX"]["oldest_pending_s"] > 300:
                components["OUTBOX"] = "CRITICAL"  # backlog не дренажится — рабочий контур остановлен
            elif pending > 100 or failed > 0:
                components["OUTBOX"] = "DEGRADED"
            else:
                components["OUTBOX"] = "OK"
        except Exception:
            components["OUTBOX"] = "UNKNOWN"

    # STORAGE / DISK (P1.6-5): замер живьём + последний уровень из system_status
    try:
        pct = disk_usage_pct()
        level = classify(pct)
        components["STORAGE"] = "CRITICAL" if level in ("CRITICAL", "EMERGENCY") else (
            "DEGRADED" if level == "WARNING" else "OK")
        details["STORAGE"] = {"disk_pct": pct, "level": level}
    except Exception:
        components["STORAGE"] = "CRITICAL"
        details["STORAGE"] = {"reason": "disk usage check failed"}

    # BACKUP: свежесть последнего бэкапа (db- или full-) + durable-offsite статус
    # (PERSISTENCE R2 Этап 2): отсутствие durable-носителя — не тихая деградация:
    # BACKUP=DEGRADED + подробности резолюции (source/path/durable_status).
    try:
        from app.services import maintenance_service

        backups = sorted(maintenance_service.BACKUP_DIR.glob("modulcontrol-*.db"),
                         key=lambda p: p.stat().st_mtime, reverse=True)
        full_dir = maintenance_service.FULL_BACKUP_DIR
        fulls = sorted(full_dir.glob("modulcontrol-full-*"), key=lambda p: p.stat().st_mtime, reverse=True)
        candidates = [b for b in backups] + [f for f in fulls]
        offsite_res = maintenance_service.get_offsite_resolution(settings)
        offsite_details = {
            "path": offsite_res.path, "source": offsite_res.source,
            "durable_path": offsite_res.durable_path,
            "durable_status": offsite_res.durable_status,
        }
        if offsite_res.probe_error:
            offsite_details["durable_probe_error"] = offsite_res.probe_error[:200]
        if not candidates:
            components["BACKUP"] = "DEGRADED"
            details["BACKUP"] = {"reason": "no backups yet", **offsite_details}
        else:
            latest_mtime = max(c.stat().st_mtime for c in candidates)
            age_h = (time.time() - latest_mtime) / 3600
            degraded = age_h > _HEALTH_BACKUP_DEGRADED_H or \
                offsite_res.durable_status == "DURABLE_OFFSITE_UNAVAILABLE"
            components["BACKUP"] = "DEGRADED" if degraded else "OK"
            details["BACKUP"] = {"latest_age_h": round(age_h, 1), **offsite_details}
    except Exception:
        components["BACKUP"] = "DEGRADED"
        details["BACKUP"] = {"reason": "backup check failed"}

    # RECOVERY_KIT (PERSISTENCE R2 Этап 3 §5.3): полный kit ≠ DB-only backup.
    # STALE/FAILED/DURABLE недоступен = DEGRADED (не скрывается за BACKUP_OK);
    # DISABLED (механизм выключен) = OK — активация контролируемая (Этап 6).
    try:
        import os as _os

        from app.core.offsite import get_offsite_resolution
        from app.services import kit_scheduler

        _env_flag = _os.environ.get("MC_KIT_AUTO_ENABLED", "").strip()
        _kit_enabled = (_env_flag == "1") if _env_flag else bool(settings.kit_auto_enabled)
        _res = get_offsite_resolution(settings)
        _auto_dir = kit_scheduler.default_auto_dir(
            _res.durable_path if _res.durable_available else _res.path)
        _kit = kit_scheduler.kit_status(_auto_dir, enabled=_kit_enabled)
        _kit_status = _kit.get("status", "KIT_FAILED")
        if _kit_status in ("KIT_STALE", "KIT_FAILED", "DURABLE_OFFSITE_UNAVAILABLE"):
            components["RECOVERY_KIT"] = "DEGRADED"
        else:
            components["RECOVERY_KIT"] = "OK"
        details["RECOVERY_KIT"] = _kit
    except Exception:
        components["RECOVERY_KIT"] = "DEGRADED"
        details["RECOVERY_KIT"] = {"reason": "kit status check failed"}

    # INTEGRATIONS: AI-провайдер (mock — валидный режим с fallback-поиском)
    components["AI_PROVIDER"] = "OK" if settings.ai_provider not in ("", "none", "disabled") else "DOWN"

    # W14 Block H (R-03-079, ТЗ 14.32-14.33): состав deep health дополнен до
    # API/DATABASE/QUEUE/STORAGE/AI/OCR (QUEUE = jobs backlog + claim живости).
    # API: сам процесс отвечает (эндпоинт выполняется) — компонент явный.
    components["API"] = "OK"
    try:
        queued = (await session.execute(
            select(func.count()).select_from(Job).where(Job.status == "QUEUED"))).scalar() or 0
        oldest = (await session.execute(
            select(func.min(Job.created_at)).where(Job.status == "QUEUED"))).scalar()
        oldest_age = (datetime.utcnow() - oldest).total_seconds() if oldest else 0
        details["QUEUE"] = {"queued": int(queued), "oldest_queued_s": int(oldest_age)}
        # Сигнал застоя очереди: воркер жив (WORKER=OK), но QUEUED старше 10 минут
        components["QUEUE"] = "DEGRADED" if (queued > 0 and oldest_age > 600
                                             and components.get("WORKER") == "OK") else "OK"
    except Exception:
        components["QUEUE"] = "UNKNOWN"
        details["QUEUE"] = {"reason": "queue check failed"}

    try:
        from app.services.ocr import resolve_provider

        provider, reason = resolve_provider()
        details["OCR"] = {"provider": provider, "reason": reason}
        # none = OCR недоступен: документ-скан честно уходит в REVIEW_REQUIRED —
        # это деградация контура OCR, не падение системы (ТЗ 15 ч.2, 14.52)
        components["OCR"] = "OK" if provider != "none" else "UNKNOWN"
    except Exception:
        components["OCR"] = "UNKNOWN"
        details["OCR"] = {"reason": "ocr check failed"}
    return components, details


@app.get("/health", tags=["system"])
async def health():
    """Deep health (ТЗ 3.79, 14.33-14.34; P1.6-7): реальные проверки, семантика
    HEALTHY / DEGRADED / CRITICAL. НЕ возвращает OK при мёртвом воркере/недоступной БД."""
    try:
        components, details = await _health_components()
    except Exception as exc:  # noqa: BLE001 — health не должен 500-ить
        return {"status": "CRITICAL", "components": {"HEALTH": "CRITICAL"}, "details": {"HEALTH": {"error": str(exc)[:200]}}}
    critical = {"DOWN", "CRITICAL"}
    if any(v in critical for v in components.values()):
        overall = "CRITICAL"
    elif any(v == "DEGRADED" for v in components.values()):
        overall = "DEGRADED"
    else:
        overall = "HEALTHY"
    # WRITE-LOCKDOWN: индикатор глобального режима запрета записей (для контроля
    # rollout'а и диагностик). Не влияет на статус HEALTHY/DEGRADED/CRITICAL.
    return {"status": overall, "write_lockdown": lockdown_state(),
            "components": components, "details": details}


# --- Metrics (ТЗ Part 14) — P1-7: в production требуют права admin.monitoring ---
@app.get("/metrics", tags=["system"])
async def metrics_endpoint(auth: AuthContext | None = Depends(_metrics_auth)):
    from fastapi.responses import PlainTextResponse
    from sqlalchemy import func, select

    from app.core.metrics import render_prometheus
    from app.models.ai import AiTask
    from app.models.system import Job, OutboxEvent

    gauges: dict[str, float] = {}
    try:
        async with SessionLocal() as session:  # отдельная сессия для живых gauge
            jobs = (await session.execute(
                select(func.count()).select_from(Job).where(Job.status == "QUEUED"))).scalar() or 0
            outbox = (await session.execute(
                select(func.count()).select_from(OutboxEvent).where(OutboxEvent.status == "PENDING"))).scalar() or 0
            ai_tasks = (await session.execute(
                select(func.count()).select_from(AiTask).where(AiTask.status.in_(["QUEUED", "RUNNING"])))).scalar() or 0
        gauges = {"mc_job_queue_depth": float(jobs),
                  "mc_outbox_backlog": float(outbox),
                  "mc_ai_tasks_active": float(ai_tasks)}
    except Exception:  # noqa: BLE001 — при сбое БД gauge = 0, счётчики всё равно отдаются
        import logging

        logging.getLogger("modulcontrol.metrics").exception("metrics_gauges_failed")
        gauges = {"mc_job_queue_depth": 0.0, "mc_outbox_backlog": 0.0, "mc_ai_tasks_active": 0.0}
    return PlainTextResponse(render_prometheus(gauges), media_type="text/plain; version=0.0.4; charset=utf-8")


# --- API v1 ---
from app.api.v1 import router as v1_router  # noqa: E402

app.include_router(v1_router, prefix="/api/v1")
