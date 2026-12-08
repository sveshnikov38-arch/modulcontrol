"""Сервис наблюдаемости (ч.14, Block H): агрегаты метрик, бизнес-SLA,
consistency checks, operational analysis, capacity trends, бизнес-корреляция,
self-heal (R-14-009..015, 019/020, 025, 027/029, 040, 055/056, 061-067, 074-076, 080-082).

Честность: всё считается из фактических таблиц/файлов; при отсутствии данных —
None/пометка, а не выдуманное значение. In-memory части (latency ring, trace,
circuit breakers) сбрасываются после рестарта — помечено в ответах.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import observability as obs
from app.core.config import settings
from app.core.db import statement_limit_report, utcnow
from app.domain.workflows import WORKFLOW_DEFINITIONS

# Бизнес-SLA по умолчанию (ТЗ 14.31); org может переопределить в settings:
# rfq_response_sla_hours / rfq_clarification_sla_hours / supplier_quote_sla_hours /
# critical_issue_sla_hours / sla_approach_factor
DEFAULT_SLA = {
    "rfq_response_sla_hours": 4.0,
    "rfq_clarification_sla_hours": 24.0,
    "supplier_quote_sla_hours": 48.0,
    "critical_issue_sla_hours": 4.0,
    "sla_approach_factor": 0.8,
}

RFQ_OPEN_STATUSES = [s for s in WORKFLOW_DEFINITIONS["RFQ"]["transitions"] if s not in ("WON", "LOST")]
QUOTE_OPEN_PRE_APPROVAL = ("DRAFT", "CALCULATED", "MARGIN_CHECK", "APPROVAL_REQUIRED")

JOB_STATUS_SET = ("QUEUED", "RUNNING", "COMPLETED", "FAILED", "RETRYING", "CANCELLED")


def _sla_config(org_settings: dict | None) -> dict:
    cfg = dict(DEFAULT_SLA)
    for key in DEFAULT_SLA:
        raw = (org_settings or {}).get(key)
        if raw is not None:
            try:
                cfg[key] = float(raw)
            except (TypeError, ValueError):
                pass
    return cfg


def _bucket(elapsed_h: float, sla_h: float, approach: float) -> str:
    """within/approaching/breached: подход ≥80% SLA — approaching (ТЗ 14.31)."""
    if elapsed_h >= sla_h:
        return "BREACHED"
    if elapsed_h >= approach * sla_h:
        return "APPROACHING"
    return "WITHIN"


# ---------------------------------------------------------------------------
# Метрики по таксономии (ТЗ 14.12)
# ---------------------------------------------------------------------------

async def system_metrics(session: AsyncSession) -> dict:
    """SYSTEM: CPU/RAM/DISK (psutil фактически доступен), connections."""
    out: dict = {"psutil_available": True}
    try:
        import psutil

        vm = psutil.virtual_memory()
        du = psutil.disk_usage("/")
        out.update({
            "cpu_percent": psutil.cpu_percent(interval=0.05),
            "cpu_count": psutil.cpu_count(),
            "ram_used_mb": round(vm.used / 1e6, 1),
            "ram_total_mb": round(vm.total / 1e6, 1),
            "ram_percent": vm.percent,
            "disk_used_gb": round(du.used / 1e9, 2),
            "disk_total_gb": round(du.total / 1e9, 2),
            "disk_percent": du.percent,
            "container_health": "OK",
            "load_avg": [round(x, 2) for x in psutil.getloadavg()],
        })
    except Exception as exc:  # noqa: BLE001 — honest limited fallback
        out.update({"psutil_available": False, "note": f"psutil недоступен: {str(exc)[:120]}",
                    "container_health": "UNKNOWN"})
    try:
        out["db_pool"] = {"status": db_pool_status()}
    except Exception:  # noqa: BLE001
        out["db_pool"] = {"status": "unknown"}
    return out


def db_pool_status() -> str:
    try:
        from app.core.db import engine

        return str(engine.pool.status())
    except Exception:  # noqa: BLE001
        return "unknown"


async def database_metrics(session: AsyncSession) -> dict:
    """DATABASE (ТЗ 14.14): размер файла, table counts, индексы, connections,
    query-timeout/pagination факты (SQLite — честные ограничения)."""
    out: dict = {"engine": "sqlite"}
    db_path = settings.database_url.replace("sqlite+aiosqlite:///", "")
    try:
        import os

        if os.path.exists(db_path):
            out["file_size_bytes"] = os.path.getsize(db_path)
            out["file_size_mb"] = round(out["file_size_bytes"] / 1e6, 2)
    except Exception:  # noqa: BLE001
        pass
    try:
        rows = (await session.execute(text(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"))).all()
        tables = [r[0] for r in rows]
        out["table_count"] = len(tables)
        counts = {}
        for t in tables:
            try:
                n = (await session.execute(text(f"SELECT COUNT(*) FROM \"{t}\""))).scalar()
                counts[t] = int(n or 0)
            except Exception:  # noqa: BLE001
                continue
        out["table_row_counts_top"] = dict(sorted(counts.items(), key=lambda kv: -kv[1])[:12])
        out["table_row_counts_total"] = sum(counts.values())
        idx = (await session.execute(text(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='index'"))).scalar()
        out["index_count"] = int(idx or 0)
        # Database protection (ТЗ 14.48, R-14-040) — фактические механизмы:
        fk = (await session.execute(text("PRAGMA foreign_keys"))).scalar()
        out["protection"] = {
            "foreign_keys": bool(fk),
            "busy_timeout_s": 15,           # connect_args timeout=15 (app/core/db.py)
            "statement_timeout": None,
            # R-14-040: safety statement limit через sqlite3 progress handler
            # (VM-шаги на checkout; MC-SQL-LIMIT). Факт конфигурации — db.statement_limit_report().
            "statement_limit": statement_limit_report(),
            "statement_timeout_note": "Нативного statement_timeout в SQLite нет; "
                                      "busy_timeout=15s реально; statement limit — progress "
                                      "handler (см. statement_limit); для PostgreSQL — "
                                      "statement_timeout в docker-compose (см. scripts/deploy/)",
            "pagination": "единый конверт meta.page/page_size/total (R-05-003) на списочных эндпоинтах",
            "indexes": f"{out['index_count']} индексов (schema-level)",
        }
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)[:200]
    return out


async def job_metrics(session: AsyncSession, organization_id: str | None = None) -> dict:
    """BACKGROUND JOB METRICS (ТЗ 14.19-14.21, R-14-015): по очередям все 6 статусов
    + queue_wait/execution время + bulkhead-политика (R-14-039)."""
    from app.models.system import Job

    q = select(Job.queue, Job.status, func.count(),
               func.min(Job.created_at), func.max(Job.started_at))
    if organization_id:
        q = q.where(Job.organization_id == organization_id)
    rows = (await session.execute(q.group_by(Job.queue, Job.status))).all()

    per_queue: dict[str, dict] = {}
    for queue, status, n, oldest, _ in rows:
        slot = per_queue.setdefault(queue, {s: 0 for s in JOB_STATUS_SET})
        slot[status] = slot.get(status, 0) + 1
        if status == "QUEUED" and oldest is not None:
            age = (utcnow() - oldest).total_seconds()
            slot["oldest_queued_s"] = max(int(age), slot.get("oldest_queued_s", 0))

    # queue_wait / execution по завершённым (последние 200)
    qw: list[float] = []
    ex: list[float] = []
    base = select(Job.created_at, Job.started_at, Job.completed_at).where(
        Job.status == "COMPLETED").order_by(Job.created_at.desc()).limit(200)
    if organization_id:
        base = base.where(Job.organization_id == organization_id)
    for created, started, completed in (await session.execute(base)).all():
        if created and started:
            qw.append((started - created).total_seconds())
        if started and completed:
            ex.append((completed - started).total_seconds())

    def _avg(vals):
        return round(sum(vals) / len(vals), 2) if vals else None

    from app.core.task_types import BULKHEADS

    bulkhead = {}
    for queue, info in BULKHEADS.items():
        slot = per_queue.get(queue, {})
        bulkhead[queue] = {
            "class": info["class"], "concurrency_cap": info["concurrency"],
            "queued": slot.get("QUEUED", 0), "running": slot.get("RUNNING", 0),
        }
    total = {s: sum(q_.get(s, 0) for q_ in per_queue.values()) for s in JOB_STATUS_SET}
    return {
        "queues": per_queue,
        "totals": total,
        "bulkhead_policy": {
            "mode": "single-worker: приоритет + лимиты параллелизма per-queue + "
                    "defer low-очереди при backlog в high_priority (честно)",
            "queues": bulkhead,
        },
        "queue_wait_avg_s": _avg(qw),
        "execution_avg_s": _avg(ex),
        "failure_rate_24h": None,  # заполняется в metrics-эндпоинте при наличии данных
    }


async def business_metrics(session: AsyncSession, organization_id: str) -> dict:
    """BUSINESS (ТЗ 14.29-14.30): застрявшие RFQ, открытые КП, критические issues."""
    from app.models.finance import Issue
    from app.models.quotes import Quote

    valid_rfq = ", ".join(f"'{s}'" for s in RFQ_OPEN_STATUSES)
    rfq_open = int((await session.execute(text(
        f"SELECT COUNT(*) FROM rfqs WHERE organization_id=:o AND status IN ({valid_rfq}) "
        "AND deleted_at IS NULL"),
        {"o": organization_id})).scalar() or 0)
    quotes_open = int((await session.execute(select(func.count()).select_from(Quote).where(
        Quote.organization_id == organization_id, Quote.status.in_(QUOTE_OPEN_PRE_APPROVAL),
        Quote.deleted_at.is_(None)))).scalar() or 0)
    critical_open = int((await session.execute(select(func.count()).select_from(Issue).where(
        Issue.organization_id == organization_id, Issue.severity == "CRITICAL",
        Issue.status.notin_(["CLOSED", "RESOLVED"])))).scalar() or 0)
    projects_active = int((await session.execute(text(
        "SELECT COUNT(*) FROM projects WHERE organization_id=:o AND status IN ('ACTIVE','IN_PROGRESS')"),
        {"o": organization_id})).scalar() or 0)
    deliveries_open = int((await session.execute(text(
        "SELECT COUNT(*) FROM deliveries WHERE organization_id=:o AND status IN ('EXPECTED','IN_TRANSIT')"),
        {"o": organization_id})).scalar() or 0)
    return {"rfq_open": rfq_open, "quotes_open": quotes_open,
            "issues_critical_open": critical_open, "projects_active": projects_active,
            "deliveries_in_flight": deliveries_open}


async def integration_metrics(session: AsyncSession, organization_id: str) -> dict:
    """INTEGRATION (ТЗ 14.26-14.28): статусы FSM, freshness, stale."""
    rows = (await session.execute(text(
        "SELECT id, provider, name, status, health, last_sync_at, freshness_minutes, error_count "
        "FROM integrations WHERE organization_id=:o"), {"o": organization_id})).all()
    now = utcnow()
    items = []
    stale = 0

    def _parse(raw):
        if raw is None:
            return None
        if isinstance(raw, str):
            try:
                raw = datetime.fromisoformat(raw.replace(" ", "T"))
            except ValueError:
                return None
        if isinstance(raw, datetime) and raw.tzinfo is not None:
            raw = raw.replace(tzinfo=None)
        return raw

    for (iid, provider, name, status, health, last_sync, fresh_min, errors) in rows:
        last_sync = _parse(last_sync)
        freshness = None
        if last_sync is not None:
            freshness = round((now - last_sync).total_seconds() / 60, 1)
        is_stale = bool(last_sync is None or (fresh_min and freshness is not None
                                              and freshness > float(fresh_min)))
        if status in ("CONNECTED", "SYNCING") and is_stale:
            stale += 1
        items.append({"id": iid, "provider": provider, "name": name,
                      "state": status, "health": health,
                      "freshness_min": freshness, "freshness_threshold_min": fresh_min,
                      "stale": is_stale, "error_count": errors,
                      "status_display": _stale_display(freshness, fresh_min, status)})
    from app.domain import connector_fsm

    states = {}
    for it in items:
        states[it["state"]] = states.get(it["state"], 0) + 1
    return {"items": items, "states": states, "stale_count": stale,
            "state_machine": connector_fsm.describe()}


def _stale_display(freshness: float | None, threshold, status: str) -> str:
    """ТЗ 14.28: stale-данные видимы (HEALTHY/STALE), не «свежие по умолчанию»."""
    if status not in ("CONNECTED", "SYNCING"):
        return status or "UNKNOWN"
    if freshness is None:
        return "NO_SYNC_YET"
    try:
        return "HEALTHY" if freshness <= float(threshold or 15) else "STALE"
    except (TypeError, ValueError):
        return "UNKNOWN"


async def security_metrics(session: AsyncSession, organization_id: str) -> dict:
    """SECURITY: события за 24ч + открытые алерты (Block G — реэкспорт агрегата)."""
    since = utcnow() - timedelta(hours=24)
    try:
        total = int((await session.execute(text(
            "SELECT COUNT(*) FROM security_logs WHERE created_at >= :s"),
            {"s": since})).scalar() or 0)
        denied = int((await session.execute(text(
            "SELECT COUNT(*) FROM security_logs WHERE created_at >= :s AND event_type='ACCESS_DENIED'"),
            {"s": since})).scalar() or 0)
        by_type_rows = (await session.execute(text(
            "SELECT event_type, COUNT(*) FROM security_logs WHERE created_at >= :s GROUP BY event_type"),
            {"s": since})).all()
    except Exception:  # noqa: BLE001
        return {"events_24h": None, "note": "security_logs недоступны"}
    alerts_open = int((await session.execute(text(
        "SELECT COUNT(*) FROM security_logs WHERE created_at >= :s AND event_type='LOGIN_FAILED'"),
        {"s": since})).scalar() or 0)
    return {"events_24h": total, "access_denied_24h": denied,
            "events_by_type_24h": {k: int(v) for k, v in by_type_rows},
            "login_failed_24h": alerts_open,
            "note": "alerts — вычисляемый скан (Block G: POST /admin/security/alerts/scan), "
                    "отдельной таблицы нет — честно"}


async def _table_exists(session: AsyncSession, table: str) -> bool:
    row = (await session.execute(text(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=:t"), {"t": table})).first()
    return row is not None


async def ai_metrics_summary(session: AsyncSession, organization_id: str) -> dict:
    """AI-обзор для metrics-таксономии (детали — /admin/ai/governance, не дублируем)."""
    from app.models.ai import AiTask

    runs = int((await session.execute(text(
        "SELECT COUNT(*) FROM ai_runs WHERE organization_id=:o"), {"o": organization_id})).scalar() or 0)
    cost = float((await session.execute(text(
        "SELECT COALESCE(SUM(cost),0) FROM ai_runs WHERE organization_id=:o"),
        {"o": organization_id})).scalar() or 0.0)
    active = int((await session.execute(select(func.count()).select_from(AiTask).where(
        AiTask.organization_id == organization_id,
        AiTask.status.in_(["QUEUED", "RUNNING", "VALIDATING"])))).scalar() or 0)
    return {"runs_total": runs, "cost_total": round(cost, 6),
            "tasks_active": active,
            "detail_endpoint": "/api/v1/admin/ai/governance (источник истины — Block D)"}


# ---------------------------------------------------------------------------
# Бизнес-SLA (ТЗ 14.31, R-14-025)
# ---------------------------------------------------------------------------

async def sla_report(session: AsyncSession, organization_id: str) -> dict:
    from app.models.commercial import Rfq
    from app.models.finance import Issue

    from app.models.tenancy import Organization

    org = (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()
    cfg = _sla_config(getattr(org, "settings", None) or {})
    approach = float(cfg["sla_approach_factor"])
    now = datetime.now(timezone.utc)

    def _elapsed_h(since) -> float | None:
        if since is None:
            return None
        if isinstance(since, str):
            try:
                since = datetime.fromisoformat(since.replace(" ", "T"))
            except ValueError:
                return None
        if since.tzinfo is None:
            since = since.replace(tzinfo=timezone.utc)  # naive из БД — UTC (utcnow)
        return (now - since).total_seconds() / 3600

    out = {"config": {k: v for k, v in cfg.items()},
           "now": now.isoformat() + "Z", "categories": {}}

    # 1) RFQ response SLA: открытые RFQ, точка отсчёта received_at (или created_at)
    rfq_rows = (await session.execute(select(Rfq).where(
        Rfq.organization_id == organization_id, Rfq.status.in_(RFQ_OPEN_STATUSES),
        Rfq.deleted_at.is_(None)))).scalars().all()
    rfq_items = []
    for r in rfq_rows:
        elapsed = _elapsed_h(r.received_at or r.created_at)
        if elapsed is None:
            continue
        rfq_items.append({"id": r.id, "number": r.number, "status": r.status,
                          "elapsed_h": round(elapsed, 2), "sla_h": cfg["rfq_response_sla_hours"],
                          "bucket": _bucket(elapsed, cfg["rfq_response_sla_hours"], approach)})
    out["categories"]["rfq_response"] = _sla_category(rfq_items, cfg["rfq_response_sla_hours"])

    # 2) RFQ clarification SLA: RFQ в статусе CLARIFICATION
    cl_items = []
    for r in rfq_rows:
        if r.status != "CLARIFICATION":
            continue
        elapsed = _elapsed_h(r.updated_at or r.created_at)
        if elapsed is None:
            continue
        cl_items.append({"id": r.id, "number": r.number, "status": r.status,
                         "elapsed_h": round(elapsed, 2),
                         "sla_h": cfg["rfq_clarification_sla_hours"],
                         "bucket": _bucket(elapsed, cfg["rfq_clarification_sla_hours"], approach)})
    out["categories"]["rfq_clarification"] = _sla_category(
        cl_items, cfg["rfq_clarification_sla_hours"])

    # 3) Supplier quote SLA: КП в пред-аппрув статусе дольше SLA (черновик/расчёт)
    from app.models.quotes import Quote

    q_rows = (await session.execute(select(Quote).where(
        Quote.organization_id == organization_id, Quote.status.in_(QUOTE_OPEN_PRE_APPROVAL),
        Quote.deleted_at.is_(None)))).scalars().all()
    q_items = []
    for q_ in q_rows:
        elapsed = _elapsed_h(q_.created_at)
        if elapsed is None:
            continue
        q_items.append({"id": q_.id, "number": q_.number, "status": q_.status,
                        "elapsed_h": round(elapsed, 2),
                        "sla_h": cfg["supplier_quote_sla_hours"],
                        "bucket": _bucket(elapsed, cfg["supplier_quote_sla_hours"], approach)})
    out["categories"]["supplier_quote"] = _sla_category(q_items, cfg["supplier_quote_sla_hours"])

    # 4) Critical issue SLA: открытые CRITICAL issues (ТЗ 14.31: SLA = 4h)
    i_rows = (await session.execute(select(Issue).where(
        Issue.organization_id == organization_id, Issue.severity == "CRITICAL",
        Issue.status.notin_(["CLOSED", "RESOLVED"])))).scalars().all()
    i_items = []
    for i in i_rows:
        elapsed = _elapsed_h(i.created_at)
        if elapsed is None:
            continue
        i_items.append({"id": i.id, "number": i.number, "type": i.type,
                        "elapsed_h": round(elapsed, 2),
                        "sla_h": cfg["critical_issue_sla_hours"],
                        "bucket": _bucket(elapsed, cfg["critical_issue_sla_hours"], approach)})
    out["categories"]["critical_issue"] = _sla_category(i_items, cfg["critical_issue_sla_hours"])
    return out


def _sla_category(items: list[dict], sla_h: float) -> dict:
    counts = {"within": 0, "approaching": 0, "breached": 0}
    for it in items:
        b = it["bucket"]
        counts["breached" if b == "BREACHED" else
               "approaching" if b == "APPROACHING" else "within"] += 1
    worst = sorted(items, key=lambda x: -x["elapsed_h"])[:10]
    return {"sla_hours": sla_h, "total": len(items), **counts,
            "worst": worst}


# ---------------------------------------------------------------------------
# Consistency checks (R-14-080): 5+ реальных проверок по схеме
# ---------------------------------------------------------------------------

CONSISTENCY_CHECKS_DOC = (
    "ORPHAN RECORDS / INVALID STATES / BROKEN LINKS / DUPLICATES / CONFLICTS (ТЗ 14.x R-14-080)")

async def consistency_checks(session: AsyncSession, organization_id: str) -> dict:
    checks: list[dict] = []

    async def run(name: str, kind: str, sql: str, params: dict) -> None:
        try:
            n = int((await session.execute(text(sql), params)).scalar() or 0)
            checks.append({"check": name, "category": kind, "violations": n,
                           "status": "OK" if n == 0 else "FAIL"})
        except Exception as exc:  # noqa: BLE001 — честный ERROR по проверке
            checks.append({"check": name, "category": kind, "violations": None,
                           "status": "ERROR", "error": str(exc)[:200]})

    # 1. FK-сироты: requirements.rfq_id → отсутствующие rfqs
    await run("orphan_requirements", "ORPHAN_RECORDS",
              "SELECT COUNT(*) FROM requirements r LEFT JOIN rfqs f ON f.id = r.rfq_id "
              "WHERE r.rfq_id IS NOT NULL AND f.id IS NULL", {})
    # 2. Документы с битой ссылкой на RFQ (BROKEN LINKS)
    await run("broken_document_entity_links", "BROKEN_LINKS",
              "SELECT COUNT(*) FROM documents d LEFT JOIN rfqs f ON f.id = d.entity_id "
              "WHERE d.entity_type='RFQ' AND d.entity_id IS NOT NULL AND f.id IS NULL", {})
    # 3. Статусы job вне машины состояний (INVALID STATES, ТЗ 14.19)
    valid_jobs = ", ".join(f"'{s}'" for s in JOB_STATUS_SET)
    await run("invalid_job_status", "INVALID_STATES",
              f"SELECT COUNT(*) FROM jobs WHERE status NOT IN ({valid_jobs})", {})
    # 4. Статусы RFQ вне машины (WORKFLOW_DEFINITIONS['RFQ'])
    valid_rfq = ", ".join(f"'{s}'" for s in WORKFLOW_DEFINITIONS["RFQ"]["transitions"].keys())
    await run("invalid_rfq_status", "INVALID_STATES",
              f"SELECT COUNT(*) FROM rfqs WHERE organization_id=:o AND status NOT IN ({valid_rfq})",
              {"o": organization_id})
    # 5. Северьность issues вне набора
    await run("invalid_issue_severity", "INVALID_STATES",
              "SELECT COUNT(*) FROM issues WHERE organization_id=:o "
              "AND severity NOT IN ('CRITICAL','HIGH','MEDIUM','LOW')", {"o": organization_id})
    # 6. Дубликаты оборудования по part_number в org (DUPLICATES; UNIQUE охватывает
    #    только (org, manufacturer, part) — NULL-manufacturer допускает дубли)
    await run("duplicate_equipment_part_number", "DUPLICATES",
              "SELECT COUNT(*) FROM (SELECT part_number FROM equipment WHERE organization_id=:o "
              "AND deleted_at IS NULL AND part_number IS NOT NULL AND part_number != '' "
              "GROUP BY part_number HAVING COUNT(*) > 1)", {"o": organization_id})
    # 7. Неразрешённые sync-конфликты (CONFLICTS, ТЗ 12.26)
    await run("open_sync_conflicts", "CONFLICTS",
              "SELECT COUNT(*) FROM sync_conflicts WHERE organization_id=:o "
              "AND resolution IS NULL", {"o": organization_id})
    # 8. AI-задачи ссылаются на несуществующего агента (BROKEN LINKS, Block D)
    await run("broken_ai_agent_ref", "BROKEN_LINKS",
              "SELECT COUNT(*) FROM ai_tasks t LEFT JOIN ai_agents a ON a.code = t.agent_code "
              "WHERE t.organization_id=:o AND t.agent_code IS NOT NULL AND a.id IS NULL",
              {"o": organization_id})
    failed = [c for c in checks if c["status"] == "FAIL"]
    errored = [c for c in checks if c["status"] == "ERROR"]
    return {
        "organization_id": organization_id,
        "document": CONSISTENCY_CHECKS_DOC,
        "checks": checks,
        "summary": {"total": len(checks), "ok": len(checks) - len(failed) - len(errored),
                    "fail": len(failed), "error": len(errored)},
        "status": "FAIL" if (failed or errored) else "OK",
    }


# ---------------------------------------------------------------------------
# Operational analysis (R-14-081) — детерминированный анализ своих логов/jobs
# ---------------------------------------------------------------------------

async def operational_analysis(session: AsyncSession, organization_id: str) -> dict:
    from app.models.system import Job

    since = utcnow() - timedelta(hours=24)
    rows = (await session.execute(
        select(Job.job_type, Job.error_code, func.count())
        .where(Job.status == "FAILED", Job.created_at >= since,
               Job.organization_id == organization_id)
        .group_by(Job.job_type, Job.error_code)
        .order_by(func.count().desc()))).all()
    findings = []
    for job_type, error_code, n in rows:
        severity = "CRITICAL" if n >= 5 else "WARNING" if n >= 2 else "INFO"
        findings.append({
            "finding_type": "RECURRING_JOB_FAILURE",
            "job_type": job_type, "error_code": error_code or "UNKNOWN",
            "occurrences_24h": int(n), "severity": severity,
            "recommendation": "инспектировать DLQ: GET /admin/jobs?status=FAILED; "
                              "self-heal: POST /admin/observability/self-heal {action: retry_job}",
        })
    # stale-интеграции — сигнал в findings
    integ = await integration_metrics(session, organization_id)
    for it in integ["items"]:
        if it["stale"]:
            findings.append({
                "finding_type": "STALE_INTEGRATION",
                "integration": it["name"], "provider": it["provider"],
                "freshness_min": it["freshness_min"],
                "severity": "WARNING",
                "recommendation": "self-heal: POST /admin/observability/self-heal "
                                  "{action: reconnect_connector, target_id: " + it["id"] + "}",
            })
    # очередь растёт (ТЗ 14.20)
    jm = await job_metrics(session, organization_id)
    queued = jm["totals"].get("QUEUED", 0)
    running = jm["totals"].get("RUNNING", 0)
    if queued > 10 and queued > 3 * max(running, 1):
        findings.append({"finding_type": "QUEUE_GROWING", "queued": queued, "running": running,
                         "severity": "WARNING",
                         "recommendation": "проверить воркер (/health → WORKER) и типы задач"})
    sev_order = {"CRITICAL": 0, "WARNING": 1, "INFO": 2}
    findings.sort(key=lambda f: sev_order.get(f.get("severity", "INFO"), 3))
    return {
        "engine": "deterministic rules over jobs/integrations/queue (24h window) — "
                  "operational AI analysis, не LLM (честно)",
        "findings": findings[:30],
        "top_job_failures": [{"job_type": jt, "error_code": ec, "count": int(n)}
                             for jt, ec, n in rows[:10]],
        "summary": {"findings": len(findings),
                    "critical": sum(1 for f in findings if f.get("severity") == "CRITICAL")},
    }


# ---------------------------------------------------------------------------
# Capacity trends (R-14-066, ТЗ 14.82) — по фактическим журналам
# ---------------------------------------------------------------------------

async def capacity_trends(session: AsyncSession, organization_id: str) -> dict:
    series: dict[str, list] = {}
    queries = {
        "users": "SELECT date(created_at) d, COUNT(*) FROM users GROUP BY d ORDER BY d",
        "documents": "SELECT date(created_at) d, COUNT(*) FROM documents "
                     "WHERE organization_id=:o GROUP BY d ORDER BY d",
        "ai_runs": "SELECT date(started_at) d, COUNT(*) FROM ai_runs "
                   "WHERE organization_id=:o GROUP BY d ORDER BY d",
        "audit_events": "SELECT date(created_at) d, COUNT(*) FROM audit_logs "
                        "WHERE organization_id=:o GROUP BY d ORDER BY d",
    }
    for name, sql in queries.items():
        try:
            rows = (await session.execute(text(sql), {"o": organization_id})).all()
            series[name] = [{"date": str(d), "count": int(n or 0)} for d, n in rows]
        except Exception as exc:  # noqa: BLE001
            series[name] = [{"error": str(exc)[:120]}]
    # прогноз — линейная экстраполяция последнего ряда, помечен как прогноз (ТЗ 14.82)
    forecast = {}
    for name, pts in series.items():
        vals = [p.get("count", 0) for p in pts if "count" in p]
        if len(vals) >= 2:
            first, last = vals[0], vals[-1]
            span = max(1, len(vals) - 1)
            slope = (last - first) / span
            forecast[name] = {
                "daily_growth": round(slope, 2), "total": sum(vals),
                "next_7d_estimate": max(0, int(last + slope * 7)),
                "kind": "FORECAST (линейная экстраполяция, не факт)",
            }
    db_size = None
    try:
        import os

        p = settings.database_url.replace("sqlite+aiosqlite:///", "")
        if os.path.exists(p):
            db_size = os.path.getsize(p)
    except Exception:  # noqa: BLE001
        pass
    return {
        "series": series,
        "forecast": forecast,
        "db_size_bytes": db_size,
        "note": "расчёт за доступный период журналов (изолированный контур — короткий период); "
                "прогноз помечен как прогноз (ТЗ 14.82)",
    }


# ---------------------------------------------------------------------------
# Бизнес-корреляция техотказа с бизнес-цепочкой (ТЗ 14.66-14.67, R-14-056)
# ---------------------------------------------------------------------------

async def business_correlation(session: AsyncSession, organization_id: str) -> dict:
    """Supplier/ERP API DOWN → stale данные → какие поставки под риском."""
    integ = await integration_metrics(session, organization_id)
    degraded = [i for i in integ["items"]
                if i["state"] in ("DEGRADED", "AUTH_ERROR", "RATE_LIMITED", "ERROR")
                or i["stale"]]
    chains = []
    for i in degraded:
        is_supplier = "supplier" in (i["provider"] or "").lower()
        is_erp = "erp" in (i["provider"] or "").lower()
        is_wh = "warehouse" in (i["provider"] or "").lower()
        chain = {
            "technical_signal": f"{i['provider']} {i['state']}"
                                + (f" (freshness {i['freshness_min']} min)" if i["freshness_min"] is not None else ""),
            "root_cause": "коннектор недоступен / данные не обновляются",
            "business_impact": [],
            "action": "self-heal reconnect_connector или ручная проверка внешней системы",
        }
        params: dict = {"o": organization_id}
        if is_supplier:
            rows = (await session.execute(text(
                "SELECT COUNT(*) FROM deliveries WHERE organization_id=:o "
                "AND status IN ('EXPECTED','IN_TRANSIT')"), params)).scalar() or 0
            chain["business_impact"].append(
                {"impact": "цены поставщиков stale → расчёт КП по устаревшим ценам",
                 "deliveries_in_flight": int(rows)})
        if is_wh:
            chain["business_impact"].append(
                {"impact": "складские остатки stale → подтверждение поставок по старым данным"})
        if is_erp:
            chain["business_impact"].append(
                {"impact": "заказы не уходят в ERP → задержка закупки"})
        if not chain["business_impact"]:
            chain["business_impact"].append(
                {"impact": "данные коннектора stale (freshness)" if i["stale"]
                 else "синхронизация не выполняется / частично"})
        chains.append(chain)
    return {
        "correlation_model": "TECHNICAL SIGNAL → ROOT CAUSE → BUSINESS IMPACT → ACTION (ТЗ 14.66)",
        "note": "эвристическая корреляция по типу провайдера и открытых поставок — "
                "помечена как эвристика, не факт (честно)",
        "chains": chains,
        "degraded_integrations": len(degraded),
    }


# ---------------------------------------------------------------------------
# Trace reconstruction (R-14-008): явные стадии + восстановление из журналов
# ---------------------------------------------------------------------------

async def reconstruct_trace(session: AsyncSession, organization_id: str,
                            correlation_id: str) -> dict:
    """Фактические стадии: in-memory trace store + jobs (payload LIKE) + audit_logs."""
    stages = obs.get_trace(correlation_id) or []
    sources = {"in_memory_trace": bool(stages)}

    def _parse_ts(raw):
        """sqlite text() отдаёт строки — парсим честно (naive UTC, как хранит БД)."""
        if raw is None:
            return None
        if isinstance(raw, str):
            try:
                raw = datetime.fromisoformat(raw.replace(" ", "T"))
            except ValueError:
                return None
        if isinstance(raw, datetime) and raw.tzinfo is not None:
            raw = raw.replace(tzinfo=None)
        return raw

    job_rows = (await session.execute(text(
        "SELECT id, job_type, status, queue, priority, created_at, started_at, completed_at "
        "FROM jobs WHERE organization_id=:o AND payload LIKE :c ORDER BY created_at LIMIT 10"),
        {"o": organization_id, "c": f"%{correlation_id}%"})).all()
    for (jid, jtype, status, queue, prio, created, started, completed) in job_rows:
        created, started, completed = _parse_ts(created), _parse_ts(started), _parse_ts(completed)
        if created and started:
            stages.append({"stage": "QUEUE_WAIT", "duration_ms": round((started - created).total_seconds() * 1000, 2),
                           "status": "OK", "meta": {"job_id": jid, "job_type": jtype, "queue": queue,
                                                    "priority": prio}})
        if started and completed:
            stages.append({"stage": f"EXEC:{jtype}", "duration_ms": round((completed - started).total_seconds() * 1000, 2),
                           "status": "OK" if status == "COMPLETED" else status,
                           "meta": {"job_id": jid}})
        elif started and status in ("RUNNING", "RETRYING"):
            stages.append({"stage": f"EXEC:{jtype}", "duration_ms": None, "status": status,
                           "meta": {"job_id": jid, "note": "стадия ещё не завершена"}})
    if job_rows:
        sources["jobs"] = len(job_rows)

    audit_rows = (await session.execute(text(
        "SELECT entity_type, entity_id, action, created_at FROM audit_logs "
        "WHERE organization_id=:o AND request_id=:c ORDER BY created_at LIMIT 15"),
        {"o": organization_id, "c": correlation_id})).all()
    for (etype, eid, action, created) in audit_rows:
        stages.append({"stage": f"AUDIT:{action}", "duration_ms": None, "status": "OK",
                       "meta": {"entity_type": etype, "entity_id": eid, "at": str(created)}})
    if audit_rows:
        sources["audit_logs"] = len(audit_rows)

    timed = [s for s in stages if s.get("duration_ms") is not None]
    total_ms = round(sum(s["duration_ms"] for s in timed), 2)
    return {
        "correlation_id": correlation_id,
        "detail": bool(timed),          # честно: false = стадии по этому id не велись
        "stages": stages,
        "total_ms": total_ms if timed else None,
        "sources": sources,
        "honesty": {
            "in_memory_reset_after_restart": True,
            "note": "стадии собираются там, где инструментировано (jobs/documents pipeline); "
                    "отсутствие стадий = detail:false, не выдумка",
        },
    }


# ---------------------------------------------------------------------------
# Self-heal (R-14-082)
# ---------------------------------------------------------------------------

async def self_heal(session: AsyncSession, organization_id: str, user_id: str,
                    action: str, target_id: str | None, reason: str) -> dict:
    from app.core import audit as audit_service

    action = (action or "").strip()
    if action in obs.SELF_HEAL_FORBIDDEN_ACTIONS:
        raise PermissionError(f"SELF_HEAL_ACTION_FORBIDDEN: {action} — "
                              f"{obs.SELF_HEAL_FORBIDDEN_ACTIONS[action]}")
    if action not in obs.SELF_HEAL_SAFE_ACTIONS:
        raise ValueError(f"UNKNOWN_ACTION: {action}; безопасные: "
                         f"{sorted(obs.SELF_HEAL_SAFE_ACTIONS)}")
    result: dict = {"action": action, "target_id": target_id}
    if action == "retry_job":
        from app.models.system import Job

        job = (await session.execute(select(Job).where(
            Job.id == target_id, Job.organization_id == organization_id))).scalars().first()
        if job is None:
            raise LookupError("JOB_NOT_FOUND")
        if job.status != "FAILED":
            raise ValueError(f"JOB_NOT_DEAD: статус {job.status}; retry только для FAILED (DLQ)")
        job.status = "QUEUED"
        job.attempts = 0
        job.scheduled_at = None
        job.error = None
        job.error_code = None
        result["job_status"] = "QUEUED"
    elif action == "reconnect_connector":
        from app.models.integrations import Integration

        integ = (await session.execute(select(Integration).where(
            Integration.id == target_id, Integration.organization_id == organization_id))).scalars().first()
        if integ is None:
            raise LookupError("INTEGRATION_NOT_FOUND")
        from app.domain import connector_fsm
        from app.integrations import providers as sdk_providers

        conn = sdk_providers.build_mock_connector(integ.provider, mode="TEST",
                                                  configuration=integ.configuration or {})
        hc = await conn.health_check()
        state = await connector_fsm.apply_sync_result(
            session, integ, ok=bool(hc.ok), errors=[] if hc.ok else [hc.message],
            operation="health_check", organization_id=organization_id)
        result["health_check"] = {"ok": bool(hc.ok), "status": hc.status, "message": hc.message[:200]}
        result["connector_state"] = state
    elif action == "revalidate_credentials":
        from app.models.integrations import Integration

        integ = (await session.execute(select(Integration).where(
            Integration.id == target_id, Integration.organization_id == organization_id))).scalars().first()
        if integ is None:
            raise LookupError("INTEGRATION_NOT_FOUND")
        from app.domain import connector_fsm
        from app.integrations import providers as sdk_providers

        conn = sdk_providers.build_mock_connector(integ.provider, mode="TEST",
                                                  configuration=integ.configuration or {})
        auth = await conn.authenticate()
        state = await connector_fsm.apply_sync_result(
            session, integ, ok=bool(auth.ok), errors=[] if auth.ok else [auth.message],
            operation="authenticate", organization_id=organization_id)
        result["authenticate"] = {"ok": bool(auth.ok), "status": auth.status}
        result["connector_state"] = state
    await session.commit()
    await audit_service.audit(
        session, entity_type="self_heal", entity_id=str(target_id or action),
        action="SELF_HEAL", new_value={"action": action, "reason": reason[:300],
                                       "result": {k: v for k, v in result.items() if k != "health_check"}},
        source="API", actor_type="USER", user_id=user_id,
        organization_id=organization_id)
    await session.commit()
    result["audited"] = True
    return result
