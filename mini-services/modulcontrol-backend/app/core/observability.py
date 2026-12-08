"""Наблюдаемость ч.14: latency ring, distributed-trace стадии, журнал инцидентов,
SLO-цели, self-heal каталог (R-14-008, 14.17-14.18, 14.61-14.63, 14.72-14.76, 14.82).

Честность реализации:
- latency ring/trace/circuit-breakers — IN-MEMORY, сбрасываются после рестарта
  (в песочнице нет Redis/Prometheus; экспорт в формате Prometheus уже есть —
  app/core/metrics.render_prometheus);
- журнал инцидентов — персистентный JSONL-файл в storage/logs (переживает рестарт);
- SLO-цели — начальные целевые значения конфига; финальные задаются после
  сбора реальной статистики нагрузки (ТЗ 14.74).
"""
from __future__ import annotations

import json
import time
import uuid
from collections import OrderedDict, deque
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

# ----------------------------------------------------------------------------
# 1. Latency ring buffer (ТЗ 14.17-14.18): лёгкий in-memory журнал запросов для
#    p50/p95/p99 и window-to-window регрессии (R-14-064). Сброс после рестарта —
#    честно помечается в ответах (meta.honesty).
# ----------------------------------------------------------------------------

RING_MAX = 6000
_ring: deque[tuple[float, str, str, int, float]] = deque(maxlen=RING_MAX)  # (ts, method, template, status, seconds)
_ring_lock = Lock()


def record_request(method: str, path_template: str, status_code: int, duration_seconds: float) -> None:
    """Вызывается из ContextMiddleware рядом с metrics.observe_request."""
    with _ring_lock:
        _ring.append((time.time(), method, path_template, int(status_code), float(duration_seconds)))


def _percentile(sorted_vals: list[float], p: float) -> float | None:
    if not sorted_vals:
        return None
    idx = min(len(sorted_vals) - 1, max(0, round(p / 100 * (len(sorted_vals) - 1))))
    return sorted_vals[idx]


def window_stats(window_seconds: float = 300.0) -> dict:
    """Статистика окна: count/errors/error_rate/p50/p95/p99 (мс) по ring buffer."""
    cutoff = time.time() - window_seconds
    with _ring_lock:
        rows = [r for r in _ring if r[0] >= cutoff]
    durs = sorted(r[4] * 1000 for r in rows)
    errors = sum(1 for r in rows if r[3] >= 500)
    return {
        "window_seconds": window_seconds,
        "count": len(rows),
        "errors_5xx": errors,
        "error_rate": round(errors / len(rows), 4) if rows else None,
        "p50_ms": round(_percentile(durs, 50), 1) if durs else None,
        "p95_ms": round(_percentile(durs, 95), 1) if durs else None,
        "p99_ms": round(_percentile(durs, 99), 1) if durs else None,
        "oldest_sample_age_s": round(time.time() - rows[0][0], 1) if rows else None,
        "in_memory": True,  # честно: сбрасывается после рестарта
    }


def regression_windows(window_seconds: float = 300.0) -> dict:
    """Регрессионный мониторинг (ТЗ 14.78): текущее окно против предыдущего —
    error rate и latency окно-к-окну. Сравнение детерминированное, без baseline-БД."""
    now = time.time()
    with _ring_lock:
        cur = [r for r in _ring if now - window_seconds <= r[0] < now]
        prev = [r for r in _ring if now - 2 * window_seconds <= r[0] < now - window_seconds]

    def _stats(rows) -> dict:
        durs = sorted(r[4] * 1000 for r in rows)
        errs = sum(1 for r in rows if r[3] >= 500)
        return {"count": len(rows), "errors_5xx": errs,
                "error_rate": round(errs / len(rows), 4) if rows else None,
                "p95_ms": round(_percentile(durs, 95), 1) if durs else None}

    cur_s, prev_s = _stats(cur), _stats(prev)

    def _delta(key: str) -> float | None:
        a, b = cur_s.get(key), prev_s.get(key)
        if a is None or b is None or b == 0:
            return None
        return round((a - b) / b, 4)

    def _flag(delta: float | None, threshold: float) -> bool:
        return delta is not None and delta >= threshold

    err_delta = _delta("error_rate")
    lat_delta = _delta("p95_ms")
    return {
        "window_seconds": window_seconds,
        "current": cur_s,
        "previous": prev_s,
        "delta": {"error_rate": err_delta, "p95_ms": lat_delta},
        "regression_detected": bool(_flag(err_delta, 0.5) and (cur_s["errors_5xx"] or 0) >= 3
                                    or _flag(lat_delta, 1.0) and cur_s["count"] >= 10),
        "note": "regression: error_rate вырос ≥50% (≥3 ошибок) или p95 вырос ≥100% (≥10 запросов); "
                "in-memory ring — сброс после рестарта",
    }


# ----------------------------------------------------------------------------
# 2. Distributed trace стадии (ТЗ 14.11, R-14-008): длительности стадий сложных
#    сценариев (RFQ→OCR→AI→Quote) в рамках correlation/request_id. In-memory,
#    ограниченный буфер, сброс после рестарта — честно.
# ----------------------------------------------------------------------------

TRACE_MAX_CORRELATIONS = 512
TRACE_MAX_STAGES = 64
_traces: OrderedDict[str, list[dict]] = OrderedDict()
_trace_lock = Lock()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def trace_stage(correlation_id: str, stage: str, duration_ms: float, *,
                status: str = "OK", meta: dict | None = None) -> None:
    """Записать стадию с фактической длительностью (вызывается из пайплайнов)."""
    if not correlation_id or not stage:
        return
    entry = {"stage": str(stage)[:64], "duration_ms": round(float(duration_ms), 2),
             "status": status, "at": _now_iso()}
    if meta:
        entry["meta"] = {k: str(v)[:200] for k, v in list(meta.items())[:6]}
    with _trace_lock:
        stages = _traces.get(correlation_id)
        if stages is None:
            stages = []
            _traces[correlation_id] = stages
            while len(_traces) > TRACE_MAX_CORRELATIONS:
                _traces.popitem(last=False)
        if len(stages) < TRACE_MAX_STAGES:
            stages.append(entry)


def get_trace(correlation_id: str) -> dict | None:
    """Stages из in-memory буфера (explicit instrumentation)."""
    with _trace_lock:
        stages = _traces.get(correlation_id)
        return [dict(s) for s in stages] if stages else None


def recent_correlations(limit: int = 20) -> list[str]:
    with _trace_lock:
        return list(_traces.keys())[-limit:]


# ----------------------------------------------------------------------------
# 3. Incident journal (ТЗ 14.72-14.73, R-14-061/062): персистентный JSONL.
# ----------------------------------------------------------------------------

POSTMORTEM_TEMPLATE = {
    "what_happened": "",
    "why": "",
    "what_failed": "",
    "why_detection_was_late": "",
    "business_impact": "",
    "what_prevents_recurrence": "",
    "blameless": "без поиска виновных; цель — устранить класс ошибки (ТЗ 14.73)",
}

INCIDENT_SEVERITIES = ("INFO", "WARNING", "ERROR", "CRITICAL")


def incidents_path() -> Path:
    from app.core.config import settings

    path = Path(settings.storage_dir) / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path / "incidents.jsonl"


def append_incident(record: dict) -> dict:
    """Создать запись инцидента (JSONL). Существующие записи не переписываются."""
    incident = {
        "incident_id": f"inc-{uuid.uuid4().hex[:12]}",
        "start_time": record.get("start_time") or _now_iso(),
        "detected_at": _now_iso(),
        "severity": (record.get("severity") or "WARNING").upper(),
        "title": (record.get("title") or "untitled incident")[:255],
        "services": record.get("services") or [],
        "organizations_affected": record.get("organizations_affected") or [],
        "business_impact": record.get("business_impact") or "",
        "root_cause": record.get("root_cause") or "",
        "actions": record.get("actions") or [],
        "resolution": record.get("resolution") or "",
        "status": "OPEN",
        "postmortem": None,
    }
    if incident["severity"] not in INCIDENT_SEVERITIES:
        incident["severity"] = "WARNING"
    with open(incidents_path(), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(incident, ensure_ascii=False) + "\n")
    return incident


def read_incidents(limit: int = 100, status: str | None = None) -> list[dict]:
    path = incidents_path()
    if not path.exists():
        return []
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if status and row.get("status") != status.upper():
            continue
        rows.append(row)
    return rows[-limit:]


def find_incident(incident_id: str) -> dict | None:
    for row in read_incidents(limit=1000):
        if row.get("incident_id") == incident_id:
            return row
    return None


def update_incident(incident_id: str, patch: dict) -> dict | None:
    """Обновить запись (resolution/postmortem/status) — перезапись файла построчно."""
    path = incidents_path()
    if not path.exists():
        return None
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    updated = None
    for row in rows:
        if row.get("incident_id") == incident_id:
            row.update({k: v for k, v in patch.items() if k != "incident_id"})
            updated = row
    if updated is None:
        return None
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return updated


# ----------------------------------------------------------------------------
# 4. SLO цели (ТЗ 14.74-14.75, R-14-063): начальные целевые значения конфига.
# ----------------------------------------------------------------------------

SLO_TARGETS: dict[str, dict] = {
    "api_availability": {"target": 0.995, "window": "30d", "unit": "ratio",
                         "note": "начальная цель; финальная — по реальной статистике (ТЗ 14.74)"},
    "api_latency_p95_ms": {"target": 800, "window": "30d", "unit": "ms"},
    "document_processing_success": {"target": 0.95, "window": "7d", "unit": "ratio"},
    "ai_task_success": {"target": 0.90, "window": "7d", "unit": "ratio"},
    "integration_freshness_min": {"target": 15, "window": "per-connector", "unit": "minutes",
                                  "note": "фактический порог — Integration.freshness_minutes"},
    "job_failure_rate": {"target": 0.05, "window": "24h", "unit": "ratio"},
}


def slo_config_path() -> Path:
    """Путь к JSON-конфигу SLO-целей (backend/config/slo.json, R-14-063)."""
    return Path(__file__).resolve().parents[2] / "config" / "slo.json"


def slo_targets() -> dict:
    """SLO-цели из конфига (R-14-063): config/slo.json при наличии, иначе
    встроенные стартовые значения SLO_TARGETS (identical по составу)."""
    path = slo_config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("targets"):
            out = dict(data["targets"])
            out["_config_source"] = str(path)
            out["_config_loaded"] = True
            return out
    except Exception:  # noqa: BLE001 — конфиг не читается → честный fallback на дефолт
        pass
    out = {k: dict(v) for k, v in SLO_TARGETS.items()}
    out["_config_source"] = "built-in defaults (config/slo.json отсутствует или невалиден)"
    out["_config_loaded"] = False
    return out

# ----------------------------------------------------------------------------
# 5. Self-healing каталог (R-14-082, ТЗ 14.86 ч.2 operational AI): БЕЛЫЙ список.
# ----------------------------------------------------------------------------

SELF_HEAL_SAFE_ACTIONS = {
    "retry_job": "Повторный запуск FAILED job (jobs.fail → QUEUED, attempts reset)",
    "reconnect_connector": "Повторная проверка коннектора (health_check + FSM-переход)",
    "revalidate_credentials": "Повторная валидация credentials коннектора (authenticate, без чтения секретов в ответ)",
}

#: Опасные действия — ЗАПРЕЩЕНЫ автоматикой (всегда требуют человека/инфра-слой)
SELF_HEAL_FORBIDDEN_ACTIONS = {
    "restart_worker": "перезапуск процесса — вне компетенции приложения",
    "drop_table": "разрушающая операция БД",
    "delete_data": "массовое удаление бизнес-данных",
    "restore_backup": "восстановление БД — только ручная процедура (docs/dev/DISASTER_RECOVERY.md)",
    "rotate_encryption_key": "ротация ключей — ручная контролируемая операция",
    "disable_lockdown": "снятие write-lockdown — только человек с правом admin.infrastructure",
}

# ----------------------------------------------------------------------------
# 6. Maintenance mode (ТЗ 14.88, R-14-071): system-флаг в system_status.
# ----------------------------------------------------------------------------

MAINTENANCE_KEY = "maintenance_mode"
_MAINT_CACHE: dict = {"value": None, "ts": 0.0}
_MAINT_TTL = 3.0


async def maintenance_state() -> dict:
    """Кэшированное (TTL 3с) состояние maintenance из system_status (без миграций)."""
    if time.time() - _MAINT_CACHE["ts"] < _MAINT_TTL and _MAINT_CACHE["value"] is not None:
        return _MAINT_CACHE["value"]
    try:
        from sqlalchemy import select

        from app.core.db import SessionLocal
        from app.models.system import SystemStatus

        async with SessionLocal() as session:
            row = (await session.execute(
                select(SystemStatus).where(SystemStatus.key == MAINTENANCE_KEY))).scalars().first()
        value = dict(row.value or {}) if row else {"enabled": False}
    except Exception:  # noqa: BLE001 — сбой чтения флага не должен ломать трафик
        value = {"enabled": False, "read_error": True}
    _MAINT_CACHE["value"] = value
    _MAINT_CACHE["ts"] = time.time()
    return value


def invalidate_maintenance_cache() -> None:
    _MAINT_CACHE["ts"] = 0.0


# ----------------------------------------------------------------------------
# 7. Synthetic monitoring (ТЗ 14.76, R-14-065): внутренний smoke-пробник.
# ----------------------------------------------------------------------------

SYNTHETIC_EVERY_MINUTES = 15
SYNTHETIC_KEY = "synthetic_monitoring"


async def run_synthetic_probe(session) -> dict:
    """Внутренние smoke-проверки воркером: DB read / auth-crypto / read-only API.

    Честно: проверки выполняются in-process (единый процесс — HTTP-вызов самого
    себя не требуется); login проверяется реальным криптопутём (create+decode
    service-token), read-only API — фактическим SELECT по доменной таблице.
    Результат — в system_status (key=synthetic_monitoring), история до 20 прогонов.
    """
    import logging

    from sqlalchemy import func, select, text

    from app.core.db import utcnow
    from app.models.system import SystemStatus
    from app.models.tenancy import User

    checks: dict[str, str] = {}
    # 1) DATABASE: реальный read
    try:
        await session.execute(text("SELECT 1"))
        checks["DATABASE"] = "OK"
    except Exception as exc:  # noqa: BLE001
        checks["DATABASE"] = f"FAIL: {str(exc)[:120]}"
    # 2) AUTH: create→decode access-token (реальный путь подписи)
    try:
        from app.core.security import create_access_token, decode_token

        token = create_access_token("synthetic-probe", "synthetic-org")
        payload = decode_token(token)
        checks["AUTH"] = "OK" if payload and payload.get("sub") else "FAIL: decode"
    except Exception as exc:  # noqa: BLE001
        checks["AUTH"] = f"FAIL: {str(exc)[:120]}"
    # 3) READ-ONLY API: фактический доменный SELECT (users)
    try:
        n = (await session.execute(select(func.count()).select_from(User))).scalar()
        checks["READ_ONLY_API"] = "OK" if n is not None else "FAIL"
    except Exception as exc:  # noqa: BLE001
        checks["READ_ONLY_API"] = f"FAIL: {str(exc)[:120]}"
    # 4) QUEUE: глубина очереди
    try:
        from app.models.system import Job

        queued = (await session.execute(
            select(func.count()).select_from(Job).where(Job.status == "QUEUED"))).scalar()
        checks["QUEUE"] = "OK"
    except Exception as exc:  # noqa: BLE001
        queued = None
        checks["QUEUE"] = f"FAIL: {str(exc)[:120]}"

    ok = all(v == "OK" for v in checks.values())
    probe = {"at": utcnow().isoformat() + "Z", "ok": ok, "checks": checks}
    try:
        row = (await session.execute(
            select(SystemStatus).where(SystemStatus.key == SYNTHETIC_KEY))).scalars().first()
        history = list((row.value or {}).get("history") or []) if row else []
        history.append(probe)
        value = {"last": probe, "history": history[-20:]}
        await session.merge(SystemStatus(key=SYNTHETIC_KEY, value=value))
        await session.commit()
    except Exception:  # noqa: BLE001
        logging.getLogger("modulcontrol.observability").warning("synthetic_probe_record_failed")
    return probe


async def last_synthetic_probe(session) -> dict | None:
    """Последний (и история) прогон synthetic-пробника из system_status."""
    from sqlalchemy import select

    from app.models.system import SystemStatus

    row = (await session.execute(
        select(SystemStatus).where(SystemStatus.key == SYNTHETIC_KEY))).scalars().first()
    return dict(row.value or {}) if row else None
