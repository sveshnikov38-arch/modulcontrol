#!/usr/bin/env python3
"""W14 BLOCK H — Observability / надёжность (реестр W14: R-14-008..087, ч.3 остатки).

Запуск только через tests/run_isolated.py (изоляция MODULCONTROL_TEST_STORAGE_ROOT:
отдельный uvicorn + временная БД; живой :3010 и постоянная БД не используются).

Секции:
  H1. R-14-008 distributed trace: стадии RFQ→OCR→EXTRACT→INDEX→MATCH с
      длительностями по correlation_id (upload request_id → job payload); где не
      велись — detail=false (честно).
  H2. R-14-009/010/011/014/015/039: метрики таксономии SYSTEM/APPLICATION/
      BUSINESS/AI/INTEGRATION/SECURITY + DATABASE + jobs по очередям (6 статусов)
      + bulkhead-политика.
  H3. R-14-025 бизнес-SLA: RFQ response / critical issue — within/approaching/breached.
  H4. R-14-029 circuit breaker: unit-машину NORMAL→OPEN→(WAIT)→HALF_OPEN→RECOVER
      + fast-reject + non-fatal rate-limit; API-эндпоинт состояния.
  H5. R-14-082 self-heal: retry_job (FAILED→QUEUED, аудит), reconnect_connector,
      опасное действие → 403, admin.infrastructure — отдельное право (R-14-072).
  H6. R-14-080 consistency checks: 8 проверок, категории; реальный дубликат
      part_number → FAIL.
  H7. R-14-061/062 incident journal JSONL + postmortem (ТЗ 14.73).
  H8. R-14-071/072 maintenance mode: default off, 503 MAINTENANCE на бизнес-API,
      /health и admin доступны; право admin.infrastructure.
  H9. R-14-019/020/074..076 AI observability: стык с /admin/ai/governance (не
      дублируем), failure classification 14.93, HITL 14.94, cost-срезы.
  H10. R-14-065 synthetic probe: DB/auth/read-only/queue.
  H11. R-14-027 отказ зависимости не валит систему: неизвестный job_type →
      FAILED/DLQ, API жив.
  H12. R-14-055/056/063/064/066: dashboard (агрегат + бизнес-корреляция),
      regression, capacity, slo.
  H13. R-14-045 integration FSM: DISCONNECTED→SYNCING→CONNECTED + аудит перехода.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "tests"))

from smoke_common import Api, register_or_login  # noqa: E402

DB_PATH = os.environ.get("MC_DB_PATH", "")
BASE = os.environ.get("MC_SMOKE_BASE", "")
if not BASE or not DB_PATH:
    raise SystemExit("запуск только через tests/run_isolated.py")
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"

TAG = "W14H"
# /health живёт на корне приложения (BASE включает /api/v1) — для health-проверок
# используется абсолютный корневой URL (факт main.py: /live /ready /health на корне)
ROOT = BASE[:-len("/api/v1")] if BASE.endswith("/api/v1") else BASE
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_rows(sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def db_exec(sql: str, args: tuple = ()) -> None:
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()


def wait_for(fn, timeout: float = 60.0, interval: float = 1.0):
    deadline = time.monotonic() + timeout
    last = fn()
    while not last and time.monotonic() < deadline:
        time.sleep(interval)
        last = fn()
    return last


def smoke_ids() -> tuple[str, str]:
    rows = db_rows(
        "SELECT om.organization_id, u.id FROM organization_members om "
        "JOIN users u ON u.id = om.user_id WHERE u.email = 'smoke@modulcontrol.ru'")
    return rows[0][0], rows[0][1]


def _viewer_api(api: Api) -> Api:
    st, body = api.try_req("GET", "/roles")
    viewer = next((r for r in (body.get("data") or []) if r.get("name") == "VIEWER"), None)
    if not viewer:
        raise SystemExit("VIEWER не найден в изолированном контуре")
    uname = f"w14hview{int(time.time()) % 100000}"
    st, body = api.try_req("POST", "/users", {"username": uname, "password": "AbacPass1234",
                                              "role_id": viewer["id"]})
    company_code = (body.get("data") or {}).get("company_code", "")
    st, body = Api().try_req("POST", "/auth/employee-login",
                             {"company_code": company_code, "login": uname, "password": "AbacPass1234"})
    return Api((body.get("data") or {}).get("access_token", ""))


# ----------------------------------------------------------------- H1

def _upload(api: Api, name: str, content: bytes) -> tuple[int, dict]:
    import io

    try:
        resp = api.http.post("/documents/upload",
                             files={"file": (name, io.BytesIO(content), "text/plain")},
                             data={"document_type": "OTHER"})
        try:
            return resp.status_code, resp.json()
        except Exception:
            return resp.status_code, {}
    except Exception as exc:  # noqa: BLE001
        print(f"    [WARN] upload: {exc}")
        return 0, {}


def h1_trace(api: Api) -> None:
    print("\n▶ H1. Distributed trace: стадии пайплайна с длительностями (ТЗ 14.11, R-14-008)")
    st, body = _upload(api, "w14h-trace.txt", b"W14H trace fixture " + b"y" * 64)
    if st not in (200, 201):
        check("H1.1 upload документа", False, f"st={st} {str(body)[:160]}")
        return
    corr = ((body.get("meta") or {}).get("request_id")
            or (body.get("data") or {}).get("id"))
    check("H1.1 upload → meta.request_id (correlation)", bool(corr), f"st={st}")
    done = wait_for(lambda: db_rows(
        "SELECT status FROM jobs WHERE payload LIKE ? AND job_type='DOCUMENT_PROCESSING'",
        (f"%{corr}%",)) and any(
            r[0] in ("COMPLETED", "FAILED") for r in db_rows(
                "SELECT status FROM jobs WHERE payload LIKE ? AND job_type='DOCUMENT_PROCESSING'",
                (f"%{corr}%",))), timeout=60)
    check("H1.2 DOCUMENT_PROCESSING job обработан воркером", bool(done))

    st, body = api.try_req("GET", f"/admin/observability/trace/{corr}")
    d = body.get("data") or {}
    stages = d.get("stages") or []
    names = [s.get("stage") for s in stages]
    check("H1.3 GET trace/{correlation_id} → detail=true (стадии есть)", st == 200 and d.get("detail") is True,
          f"st={st} stages={names}")
    check("H1.4 стадии QUEUE_WAIT + EXEC:DOCUMENT_PROCESSING (job)",
          "QUEUE_WAIT" in names and "EXEC:DOCUMENT_PROCESSING" in names, f"names={names}")
    check("H1.5 стадии пайплайна документа: OCR/EXTRACT/PIPELINE (ТЗ 14.11 RFQ→OCR→AI→Quote)",
          {"OCR", "EXTRACT", "PIPELINE"} <= set(names), f"names={names}")
    timed = [s for s in stages if s.get("duration_ms") is not None]
    check("H1.6 у стадий фактические длительности (duration_ms ≥ 0) и total_ms",
          timed and all(s["duration_ms"] >= 0 for s in timed) and (d.get("total_ms") or 0) >= 0,
          f"total={d.get('total_ms')}")
    check("H1.7 честность: sources/honesty помечают in-memory (reset-after-restart)",
          bool(d.get("sources")) and (d.get("honesty") or {}).get("in_memory_reset_after_restart") is True,
          f"{d.get('sources')}")
    st, body = api.try_req("GET", f"/admin/observability/trace/nonexistent-{TAG}")
    d = body.get("data") or {}
    check("H1.8 неизвестный correlation → detail=false (честно, не выдумка)",
          st == 200 and d.get("detail") is False, f"st={st} detail={d.get('detail')}")


# ----------------------------------------------------------------- H2

def h2_metrics(api: Api) -> None:
    print("\n▶ H2. Метрики: таксономия SYSTEM/APPLICATION/… + jobs по очередям (ТЗ 14.12-14.21)")
    st, body = api.try_req("GET", "/admin/observability/metrics")
    tax = ((body.get("data") or {}).get("taxonomy")) or {}
    check("H2.1 все 7 разделов таксономии (R-14-009/010/011/014)",
          st == 200 and {"SYSTEM", "APPLICATION", "DATABASE", "BUSINESS", "AI",
                         "INTEGRATION", "SECURITY"} <= set(tax), f"st={st} keys={sorted(tax)}")
    sysm = tax.get("SYSTEM") or {}
    check("H2.2 SYSTEM: CPU/RAM/DISK фактические (psutil)", sysm.get("psutil_available") is True
          and isinstance(sysm.get("cpu_percent"), (int, float)) and isinstance(sysm.get("disk_percent"), (int, float)),
          f"{ {k: sysm.get(k) for k in ('cpu_percent', 'ram_percent', 'disk_percent')} }")
    app = tax.get("APPLICATION") or {}
    http = app.get("http") or {}
    check("H2.3 APPLICATION: p50/p95/p99 из latency ring (R-14-010/014)",
          all(k in http for k in ("p50_ms", "p95_ms", "p99_ms", "count")), f"http={http}")
    check("H2.4 latency ring in-memory — честная пометка",
          http.get("in_memory") is True, f"in_memory={http.get('in_memory')}")
    dbm = tax.get("DATABASE") or {}
    check("H2.5 DATABASE: размер файла, таблицы, индексы, protection (R-14-040)",
          dbm.get("file_size_bytes", 0) > 0 and dbm.get("table_count", 0) > 10
          and (dbm.get("protection") or {}).get("busy_timeout_s") == 15
          and (dbm.get("protection") or {}).get("foreign_keys") is True,
          f"tables={dbm.get('table_count')} prot={dbm.get('protection')}")
    jm = (body.get("data") or {}).get("jobs") or {}
    totals = jm.get("totals") or {}
    check("H2.6 jobs по очередям: все 6 статусов таксономии (R-14-015)",
          {"QUEUED", "RUNNING", "COMPLETED", "FAILED", "RETRYING", "CANCELLED"} <= set(totals),
          f"totals={totals}")
    check("H2.7 bulkhead-политика (R-14-039): классы CRITICAL/GENERAL/ANALYTICS + caps",
          (jm.get("bulkhead_policy") or {}).get("queues", {}).get("high_priority", {}).get("class") == "CRITICAL"
          and (jm.get("bulkhead_policy") or {}).get("queues", {}).get("low", {}).get("class") == "ANALYTICS",
          f"{str(jm.get('bulkhead_policy'))[:160]}")
    integ = tax.get("INTEGRATION") or {}
    check("H2.8 INTEGRATION: FSM-машина + freshness/stale (ТЗ 14.27-14.28)",
          "state_machine" in integ and "stale_count" in integ, f"keys={sorted(integ)[:8]}")
    sec = tax.get("SECURITY") or {}
    check("H2.9 SECURITY: события 24ч (без дубля Block G)", "events_24h" in sec, f"keys={sorted(sec)}")


# ----------------------------------------------------------------- H3

def h3_sla(api: Api) -> None:
    print("\n▶ H3. Бизнес-SLA: within/approaching/breached (ТЗ 14.31, R-14-025)")
    st, body = api.try_req("POST", "/projects", {"name": f"W14H SLA project {TAG}"})
    project_id = (body.get("data") or {}).get("id")
    st, body = api.try_req("POST", "/rfqs", {"title": f"W14H RFQ {TAG}", "project_id": project_id})
    rfq_id = (body.get("data") or {}).get("id")
    check("H3.1 RFQ создан (внутри SLA — свежий)", st == 200 and rfq_id, f"st={st}")
    st, body = api.try_req("POST", "/issues", {"project_id": project_id, "type": "OTHER",
                                               "severity": "CRITICAL", "title": f"W14H critical {TAG}"})
    issue_id = (body.get("data") or {}).get("id")
    check("H3.2 CRITICAL issue создан", st == 200 and issue_id, f"st={st}")
    # fixtures: backdate (честная фиксация — как факт для расчёта SLA)
    db_exec("UPDATE rfqs SET received_at = datetime('now', '-5 hours') WHERE id = ?", (rfq_id,))
    db_exec("UPDATE issues SET created_at = datetime('now', '-5 hours') WHERE id = ?", (issue_id,))
    st, body = api.try_req("GET", "/admin/observability/sla")
    cats = ((body.get("data") or {}).get("categories")) or {}
    rfq_cat = cats.get("rfq_response") or {}
    issue_cat = cats.get("critical_issue") or {}
    check("H3.3 RFQ response SLA: breached посчитан из received_at (5h > 4h SLA)",
          st == 200 and rfq_cat.get("breached", 0) >= 1 and rfq_cat.get("sla_hours") == 4.0,
          f"st={st} rfq_cat={rfq_cat}")
    check("H3.4 critical issue SLA 4h: breached", issue_cat.get("breached", 0) >= 1,
          f"issue_cat={issue_cat}")
    check("H3.5 worst-выборка с elapsed_h/bucket (не только счётчики)",
          bool(rfq_cat.get("worst")) and {"elapsed_h", "bucket", "number"} <= set(rfq_cat["worst"][0]),
          f"worst={str(rfq_cat.get('worst'))[:160]}")
    st, body = api.try_req("GET", "/admin/observability/sla")
    cfg = ((body.get("data") or {}).get("config")) or {}
    check("H3.6 SLA-конфиг прозрачен (4h/1d/2d/4h, ТЗ 14.31)",
          cfg.get("rfq_response_sla_hours") == 4.0 and cfg.get("rfq_clarification_sla_hours") == 24.0
          and cfg.get("supplier_quote_sla_hours") == 48.0, f"cfg={cfg}")


# ----------------------------------------------------------------- H4

def h4_breakers(api: Api) -> None:
    print("\n▶ H4. Circuit breaker NORMAL→OPEN→WAIT→HALF_OPEN→RECOVER (ТЗ 14.37, R-14-029)")
    import asyncio

    from app.core import resilience as R

    R.reset_registry()
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        raise RuntimeError("dependency down")

    async def unit():
        name = "w14h:unit"
        for _ in range(3):
            try:
                await R.guarded(name, flaky)
            except RuntimeError:
                pass
        br = R.breaker(name)
        check("H4.1 3 отказа подряд → OPEN", br.state == "OPEN", f"state={br.state}")
        before = calls["n"]
        try:
            await R.guarded(name, flaky)
            return False
        except R.CircuitOpenError:
            pass
        check("H4.2 OPEN: быстрый отказ — функция НЕ вызывалась", calls["n"] == before,
              f"calls={calls['n']} before={before}")
        br.recovery_window = 0.05
        await asyncio.sleep(0.08)
        allowed = br.allow()  # ленивый переход OPEN→HALF_OPEN при первой пробе
        check("H4.3 после окна WAIT → HALF_OPEN (проба разрешена)",
              allowed and br.state == "HALF_OPEN", f"state={br.state} allowed={allowed}")
        br.half_open_probes = 0
        res = await R.guarded(name, lambda: asyncio.sleep(0, result="ok"))
        check("H4.4 успех пробы → RECOVER (NORMAL)", res == "ok" and br.state == "NORMAL",
              f"state={br.state}")
        from app.integrations.sdk import RateLimitExceeded

        async def rl():
            raise RateLimitExceeded(1.0, "test")
        for _ in range(5):
            try:
                await R.guarded("w14h:rl", rl, non_fatal=(RateLimitExceeded,))
            except RateLimitExceeded:
                pass
        check("H4.5 rate-limit не открывает breaker (своё состояние интеграции)",
              R.breaker("w14h:rl").state == "NORMAL")
        return True

    ok = asyncio.run(unit())
    check("H4.6 unit-машина пройдена", ok is True)
    st, body = api.try_req("GET", "/admin/observability/circuit-breakers")
    d = body.get("data") or {}
    check("H4.7 GET circuit-breakers → 200, машина описана", st == 200
          and "NORMAL → OPEN → WAIT → HALF_OPEN → RECOVER" in (d.get("machine") or ""),
          f"st={st}")


# ----------------------------------------------------------------- H5

def h5_self_heal(api: Api, viewer: Api) -> None:
    print("\n▶ H5. Self-healing: белый список + аудит; опасное — запрещено (R-14-082/072)")
    org_id, user_id = smoke_ids()
    job_id = f"job-w14h-{uuid.uuid4().hex[:12]}"
    db_exec("INSERT INTO jobs (id, organization_id, job_type, payload, status, queue, priority, "
            "progress, attempts, max_attempts, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,datetime('now'))",
            (job_id, org_id, "TEST_W14H_SELFHEAL", "{}", "FAILED", "default", 50, 0, 3, 3, user_id))
    st, body = api.try_req("POST", "/admin/observability/self-heal",
                           {"action": "retry_job", "target_id": job_id, "reason": f"W14H retry {TAG}"})
    d = body.get("data") or {}
    check("H5.1 retry_job: FAILED→QUEUED (DLQ-инспекция + retry)", st == 200 and d.get("job_status") == "QUEUED",
          f"st={st} {str(body)[:160]}")
    st, body = api.try_req("POST", "/admin/observability/self-heal",
                           {"action": "retry_job", "target_id": job_id, "reason": "повтор до исполнения"})
    check("H5.2 повторный retry не-FAILED → 422 JOB_NOT_DEAD", st == 422, f"st={st}")
    st, body = api.try_req("POST", "/admin/observability/self-heal",
                           {"action": "drop_table", "target_id": "jobs", "reason": "опасное действие"})
    check("H5.3 опасное действие (drop_table) → 403 SELF_HEAL_ACTION_FORBIDDEN", st == 403, f"st={st}")
    st, body = api.try_req("POST", "/admin/observability/self-heal",
                           {"action": "teleport", "reason": "неизвестное действие"})
    check("H5.4 неизвестное действие → 422", st == 422, f"st={st}")
    audit_n = db_rows("SELECT COUNT(*) FROM audit_logs WHERE action='SELF_HEAL'")[0][0]
    check("H5.5 каждое safe-действие аудируется (audit_logs SELF_HEAL)", audit_n >= 1, f"n={audit_n}")

    st, body = api.try_req("POST", "/integrations",
                           {"provider": "supplier_mock", "integration_type": "SUPPLIER",
                            "name": f"W14H supplier {TAG}", "is_sandbox": True})
    integ_id = (body.get("data") or {}).get("id")
    check("H5.6 интеграция supplier_mock создана (DISCONNECTED)", st == 200 and integ_id, f"st={st}")
    st, body = api.try_req("POST", "/admin/observability/self-heal",
                           {"action": "reconnect_connector", "target_id": integ_id,
                            "reason": f"W14H reconnect {TAG}"})
    d = body.get("data") or {}
    check("H5.7 reconnect_connector: health_check ok + FSM → CONNECTED",
          st == 200 and d.get("connector_state") == "CONNECTED"
          and (d.get("health_check") or {}).get("ok") is True, f"st={st} {str(body)[:180]}")
    st, body = viewer.try_req("POST", "/admin/observability/self-heal",
                              {"action": "retry_job", "target_id": job_id, "reason": "viewer не имеет права"})
    check("H5.8 self-heal требует admin.infrastructure: VIEWER → 403 (R-14-072)", st == 403, f"st={st}")


# ----------------------------------------------------------------- H6

def h6_consistency(api: Api) -> None:
    print("\n▶ H6. Automated consistency checks (R-14-080)")
    st, body = api.try_req("POST", "/equipment", {"name": f"W14H dup A {TAG}", "part_number": f"PN-W14H-DUP"})
    check("H6.1 equipment A создан", st == 200, f"st={st} {str(body)[:120]}")
    st, body = api.try_req("POST", "/equipment", {"name": f"W14H dup B {TAG}", "part_number": f"PN-W14H-DUP"})
    check("H6.2 equipment B создан (тот же part_number, manufacturer NULL — дубликат возможен)",
          st == 200, f"st={st}")
    st, body = api.try_req("GET", "/admin/observability/consistency-check")
    d = body.get("data") or {}
    checks = d.get("checks") or []
    cats = {c.get("category") for c in checks}
    check("H6.3 ≥8 проверок, категории ORPHAN/INVALID/BROKEN/DUPLICATES/CONFLICTS",
          st == 200 and len(checks) >= 8 and {"ORPHAN_RECORDS", "INVALID_STATES", "BROKEN_LINKS",
                                              "DUPLICATES", "CONFLICTS"} <= cats,
          f"st={st} n={len(checks)} cats={cats}")
    dup = next((c for c in checks if c.get("check") == "duplicate_equipment_part_number"), {})
    check("H6.4 реальный дубликат part_number обнаружен (FAIL, violations≥1)",
          dup.get("status") == "FAIL" and (dup.get("violations") or 0) >= 1, f"dup={dup}")
    check("H6.5 остальные проверки OK (FK-сироты нет и т.д.) — итог FAIL из-за дубликата",
          d.get("status") == "FAIL" and (d.get("summary") or {}).get("ok", 0) >= 6,
          f"summary={d.get('summary')}")


# ----------------------------------------------------------------- H7

def h7_incidents(api: Api) -> None:
    print("\n▶ H7. Incident journal + postmortem (ТЗ 14.72-14.73, R-14-061/062)")
    st, body = api.try_req("POST", "/admin/observability/incidents",
                           {"title": f"W14H supplier API down {TAG}", "severity": "ERROR",
                            "services": ["supplier_mock"], "business_impact": "КП по stale ценам"})
    inc = body.get("data") or {}
    check("H7.1 POST incident → запись с полями ТЗ 14.72",
          st == 200 and inc.get("incident_id") and inc.get("status") == "OPEN"
          and {"start_time", "detected_at", "severity", "business_impact"} <= set(inc),
          f"st={st} {str(inc)[:160]}")
    st, body = api.try_req("GET", "/admin/observability/incidents")
    rows = (body.get("data") or {}).get("incidents") or []
    check("H7.2 GET incidents: журнал JSONL содержит запись (персистентен)",
          any(r.get("incident_id") == inc.get("incident_id") for r in rows),
          f"n={len(rows)}")
    st, body = api.try_req("POST", f"/admin/observability/incidents/{inc['incident_id']}/postmortem",
                           {"what_happened": "Supplier API был недоступен 12 минут",
                            "why": "сетевая недоступность провайдера",
                            "what_failed": "supplier_mock pull",
                            "why_detection_was_late": "пробник раз в 15 минут",
                            "business_impact": "1 RFQ пересчитан по старым ценам",
                            "what_prevents_recurrence": "circuit breaker + synthetic probe 5 мин"})
    d = body.get("data") or {}
    check("H7.3 postmortem записан, инцидент RESOLVED, blameless-пометка",
          st == 200 and d.get("status") == "RESOLVED"
          and (d.get("postmortem") or {}).get("blameless"), f"st={st} {str(d)[:160]}")
    tmpl = ((body.get("data") or {}).get("postmortem")) or {}
    st2, body2 = api.try_req("GET", "/admin/observability/incidents")
    tmpl2 = (body2.get("data") or {}).get("postmortem_template") or {}
    check("H7.4 шаблон postmortem содержит 6 разделов ТЗ 14.73",
          {"what_happened", "why", "what_failed", "why_detection_was_late",
           "business_impact", "what_prevents_recurrence"} <= set(tmpl2), f"keys={sorted(tmpl2)}")


# ----------------------------------------------------------------- H8

def h8_maintenance(api: Api, viewer: Api) -> None:
    print("\n▶ H8. Maintenance mode (ТЗ 14.88, R-14-071/072)")
    st, body = api.try_req("GET", "/admin/maintenance")
    check("H8.1 default off (существующие контуры не затронуты)",
          st == 200 and (body.get("data") or {}).get("enabled") is False, f"st={st}")
    st, _ = api.try_req("GET", "/projects?page_size=1")
    check("H8.2 бизнес-API до включения → 200", st == 200, f"st={st}")
    st, body = viewer.try_req("POST", "/admin/maintenance", {"enabled": True})
    check("H8.3 включение требует admin.infrastructure: VIEWER → 403", st == 403, f"st={st}")
    st, body = api.try_req("POST", "/admin/maintenance",
                           {"enabled": True, "scope": "SYSTEM", "message": f"W14H обслуживание {TAG}"})
    check("H8.4 POST /admin/maintenance (admin.infrastructure) → enabled",
          st == 200 and (body.get("data") or {}).get("enabled") is True, f"st={st}")
    st, body = api.try_req("GET", "/projects?page_size=1")
    err = body.get("error") or {}
    check("H8.5 бизнес-API в maintenance → 503 MAINTENANCE (единый конверт ошибки)",
          st == 503 and err.get("code") == "MAINTENANCE", f"st={st} err={err.get('code')}")
    st, _ = api.try_req("GET", f"{ROOT}/health")
    check("H8.6 /health доступен в maintenance (ТЗ 14.33)", st == 200, f"st={st}")
    st, _ = api.try_req("GET", "/admin/observability/metrics")
    check("H8.7 admin-контур наблюдаемости доступен (кроме admin — блокируем только бизнес)",
          st == 200, f"st={st}")
    st, body = api.try_req("POST", "/admin/maintenance", {"enabled": False})
    check("H8.8 выключение → бизнес-API снова 200", st == 200
          and api.try_req("GET", "/projects?page_size=1")[0] == 200, f"st={st}")
    audit_n = db_rows("SELECT COUNT(*) FROM audit_logs WHERE action='MAINTENANCE_MODE'")[0][0]
    check("H8.9 переключения аудируются", audit_n >= 2, f"n={audit_n}")


# ----------------------------------------------------------------- H9

def h9_ai_observability(api: Api) -> None:
    print("\n▶ H9. AI observability: стык с Block D + classification + HITL + cost "
          "(ТЗ 14.22-14.24, 14.92-14.94)")
    st, body = api.try_req("GET", "/admin/observability/ai/observability")
    d = body.get("data") or {}
    sot = d.get("source_of_truth") or {}
    check("H9.1 стык зафиксирован: governance = /admin/ai/governance (не дублируем)",
          st == 200 and "/admin/ai/governance" in (sot.get("governance") or ""), f"st={st}")
    fc = d.get("failure_classification") or {}
    check("H9.2 failure classification: фактические failure_type + нормализация ТЗ 14.93",
          "raw" in fc and "tz_14_93" in fc, f"keys={sorted(fc)}")
    hitl = d.get("hitl_metrics") or {}
    check("H9.3 HITL: accepted/edited/rejected из ai_feedback (ТЗ 14.94)",
          {"accepted", "edited", "rejected"} <= set(hitl), f"keys={sorted(hitl)}")
    st, body = api.try_req("GET", "/admin/observability/ai/cost")
    d = body.get("data") or {}
    check("H9.4 AI cost: total + срезы day/agent/model/provider (ТЗ 14.24)",
          st == 200 and "total_cost" in d and "by_day" in d and "by_user" in d and "by_project" in d,
          f"st={st} keys={sorted(d)[:10]}")
    check("H9.5 разрезы user/project через ai_tasks (join фактический)",
          (d.get("dimensions_note") or "").find("user") >= 0, f"{d.get('dimensions_note')}")


# ----------------------------------------------------------------- H10

def h10_synthetic(api: Api) -> None:
    print("\n▶ H10. Synthetic monitoring (ТЗ 14.76, R-14-065)")
    st, body = api.try_req("POST", "/admin/observability/synthetic-probe")
    d = body.get("data") or {}
    checks = d.get("checks") or {}
    check("H10.1 пробник: DATABASE/AUTH/READ_ONLY_API/QUEUE — все OK",
          st == 200 and d.get("ok") is True and {"DATABASE", "AUTH", "READ_ONLY_API", "QUEUE"} <= set(checks)
          and all(v == "OK" for v in checks.values()), f"st={st} checks={checks}")


# ----------------------------------------------------------------- H11

def h11_dependency_failure(api: Api) -> None:
    print("\n▶ H11. Отказ зависимости не валит систему (ТЗ 14.34/14.46, R-14-027)")
    org_id, user_id = smoke_ids()
    job_id = f"job-w14h-{uuid.uuid4().hex[:12]}"
    db_exec("INSERT INTO jobs (id, organization_id, job_type, payload, status, queue, priority, "
            "progress, attempts, max_attempts, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,datetime('now'))",
            (job_id, org_id, "TEST_W14H_NO_HANDLER", "{}", "QUEUED", "default", 50, 0, 0, 1, user_id))
    failed = wait_for(lambda: db_rows("SELECT status FROM jobs WHERE id=?", (job_id,))[0][0] == "FAILED",
                      timeout=90)
    check("H11.1 job без обработчика → FAILED (DLQ-состояние, JOB_FAILED-алерт)", bool(failed))
    st, body = api.try_req("GET", f"{ROOT}/health")
    check("H11.2 API жив после отказа: /health 200", st == 200, f"st={st}")
    st, _ = api.try_req("GET", "/projects?page_size=1")
    check("H11.3 бизнес-API продолжает работать", st == 200, f"st={st}")
    evt = db_rows("SELECT COUNT(*) FROM outbox_events WHERE event_type='JOB_FAILED'")[0][0]
    check("H11.4 технический алерт JOB_FAILED ушёл в outbox (ТЗ 10.65)", evt >= 1, f"n={evt}")


# ----------------------------------------------------------------- H12

def h12_dashboard(api: Api) -> None:
    print("\n▶ H12. Dashboard/correlation/regression/capacity/slo (ТЗ 14.64-14.66, 14.74-14.82)")
    st, body = api.try_req("GET", "/admin/observability/dashboard")
    d = body.get("data") or {}
    check("H12.1 dashboard: агрегат одним ответом (http/jobs/integrations/security/business/breakers)",
          st == 200 and {"http", "jobs", "integrations", "security", "business",
                         "incident_correlation", "breakers"} <= set(d), f"st={st} keys={sorted(d)}")
    corr = d.get("incident_correlation") or {}
    check("H12.2 бизнес-корреляция: TECHNICAL SIGNAL→ROOT CAUSE→BUSINESS IMPACT→ACTION",
          "TECHNICAL SIGNAL → ROOT CAUSE → BUSINESS IMPACT → ACTION" in (corr.get("correlation_model") or "")
          and isinstance(corr.get("chains"), list), f"{str(corr)[:160]}")
    st, body = api.try_req("GET", "/admin/observability/regression")
    d = body.get("data") or {}
    check("H12.3 regression: current/previous окна + delta + правило",
          st == 200 and {"current", "previous", "delta", "regression_detected"} <= set(d), f"keys={sorted(d)}")
    st, body = api.try_req("GET", "/admin/observability/capacity")
    d = body.get("data") or {}
    check("H12.4 capacity: ряды по дням + прогноз помечен как прогноз (ТЗ 14.82)",
          st == 200 and "series" in d and "forecast" in d
          and all("FORECAST" in (v.get("kind") or "") for v in d.get("forecast", {}).values()),
          f"st={st}")
    st, body = api.try_req("GET", "/admin/observability/slo")
    d = body.get("data") or {}
    check("H12.5 SLO: цели + фактические измерения + error budget (ТЗ 14.74-14.75)",
          st == 200 and "api_availability" in (d.get("targets") or {})
          and "measured" in d and "error_budget" in d, f"st={st}")


# ----------------------------------------------------------------- H13

def h13_fsm(api: Api) -> None:
    print("\n▶ H13. Integration state machine (ТЗ 14.54, R-14-045)")
    st, body = api.try_req("POST", "/integrations",
                           {"provider": "crm_mock", "integration_type": "CRM",
                            "name": f"W14H crm {TAG}", "is_sandbox": True})
    integ_id = (body.get("data") or {}).get("id")
    check("H13.1 интеграция создана (DISCONNECTED)", st == 200 and integ_id, f"st={st}")
    st, body = api.try_req("POST", f"/integrations/{integ_id}/sync-sdk", {"strategy": "FULL"})
    d = body.get("data") or {}
    check("H13.2 SDK sync выполнен (mock, честно)", st == 200 and d.get("ok") is True, f"st={st} {str(body)[:160]}")
    st, body = api.try_req("GET", "/integrations")
    row = next((i for i in (body.get("data") or []) if i.get("id") == integ_id), {})
    check("H13.3 FSM: фактический результат sync → CONNECTED (DISCONNECTED→SYNCING→CONNECTED)",
          row.get("status") == "CONNECTED", f"status={row.get('status')}")
    audit = db_rows("SELECT old_value, new_value FROM audit_logs WHERE entity_type='integration' "
                    "AND entity_id=? AND action='CONNECTOR_STATE' ORDER BY created_at", (integ_id,))
    states_path = [((json.loads(a[1]) if isinstance(a[1], str) else (a[1] or {})).get("state"))
                   for a in audit if a[1]]
    check("H13.4 переходы аудируются (CONNECTOR_STATE, путь SYNCING→CONNECTED)",
          "SYNCING" in states_path and "CONNECTED" in states_path, f"path={states_path}")
    st, body = api.try_req("GET", "/admin/observability/metrics")
    integ = ((body.get("data") or {}).get("taxonomy") or {}).get("INTEGRATION") or {}
    check("H13.5 машина задокументирована в API (states + allowed_transitions, ТЗ 14.54)",
          (integ.get("state_machine") or {}).get("states")
          and set(integ["state_machine"]["states"]) == {"CONFIGURED", "CONNECTING", "CONNECTED",
                                                        "SYNCING", "DEGRADED", "AUTH_ERROR",
                                                        "RATE_LIMITED", "DISCONNECTED"},
          f"sm={integ.get('state_machine')}")
    st, body = api.try_req("GET", "/admin/observability/circuit-breakers")
    names = [b.get("name") for b in (body.get("data") or {}).get("breakers") or []]
    check("H13.6 connector-guard применён к фактическим вызовам (breaker ключ connector:crm_mock)",
          "connector:crm_mock" in names, f"breakers={names}")


# ----------------------------------------------------------------- H14

def h14_health_composition(api: Api) -> None:
    print("\n▶ H14. Deep health состав API/DATABASE/QUEUE/STORAGE/AI/OCR (R-03-079, ТЗ 14.32-14.33)")
    st, body = api.try_req("GET", f"{ROOT}/health")
    comps = body.get("components") or {}
    check("H14.1 /health 200 + обязательные компоненты", st == 200
          and {"API", "DATABASE", "QUEUE", "STORAGE", "AI_PROVIDER", "OCR"} <= set(comps),
          f"st={st} comps={sorted(comps)}")
    check("H14.2 OCR-провайдер фактически разрешён (или честный UNKNOWN)",
          comps.get("OCR") in ("OK", "UNKNOWN"), f"ocr={comps.get('OCR')}")


def h15_statement_limit(api: Api) -> None:
    print("\n▶ H15. DB protection: safety statement limit (R-14-040, ТЗ 14.48)")
    # 1) Факт конфигурации в /admin/observability/metrics → DATABASE.protection
    st, body = api.try_req("GET", "/admin/observability/metrics")
    prot = ((body.get("data") or {}).get("taxonomy") or {}).get("DATABASE", {}).get("protection", {})
    sl = prot.get("statement_limit") or {}
    check("H15.1 protection.statement_limit в metrics (механизм+лимит)",
          st == 200 and sl.get("enabled") is True and int(sl.get("limit_steps") or 0) > 0
          and "progress handler" in str(sl.get("mechanism")),
          f"st={st} enabled={sl.get('enabled')} limit={sl.get('limit_steps')}")
    # 2) Механизм: тот же production-код (db.install_statement_guard) с малым лимитом
    #    прерывает runaway-запрос; соединение остаётся рабочим (честный эквивалент
    #    statement_timeout для SQLite; нативного нет).
    from sqlalchemy import create_engine, text
    from app.core.db import install_statement_guard

    eng = create_engine("sqlite://")
    check("H15.2 install_statement_guard: лимит 0 → False (опция честная)",
          install_statement_guard(create_engine("sqlite://"), limit_steps=0) is False)
    install_statement_guard(eng, limit_steps=300000)
    interrupted, alive = False, False
    with eng.connect() as conn:
        conn.execute(text("CREATE TABLE t15 (x INTEGER)"))
        conn.execute(text("INSERT INTO t15 VALUES (1)"))
        try:
            conn.execute(text("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) "
                              "SELECT SUM(x) FROM c"))
        except Exception:  # noqa: BLE001 — ожидаемое прерывание (MC-SQL-LIMIT/interrupted)
            interrupted = True
        alive = conn.execute(text("SELECT 1")).scalar() == 1
    check("H15.3 runaway-запрос (бесконечный recursive CTE) прерван лимитом", interrupted)
    check("H15.4 соединение работоспособно после прерывания", alive)
    # 3) Живой API после гард-теста (гард на app-движке не задевает обычные запросы)
    st2, _ = api.try_req("GET", "/admin/observability/metrics")
    check("H15.5 API жив после установки гарда (повторный metrics 200)", st2 == 200, f"st={st2}")


def main() -> int:
    api = Api(register_or_login(Api()))
    viewer = _viewer_api(api)
    check("H0.1 VIEWER-сессия для проверок прав", bool(viewer.http.headers.get("Authorization")))
    h1_trace(api)
    h2_metrics(api)
    h3_sla(api)
    h4_breakers(api)
    h5_self_heal(api, viewer)
    h6_consistency(api)
    h7_incidents(api)
    h8_maintenance(api, viewer)
    h9_ai_observability(api)
    h10_synthetic(api)
    h11_dependency_failure(api)
    h12_dashboard(api)
    h13_fsm(api)
    h14_health_composition(api)
    h15_statement_limit(api)
    print()
    if failures:
        print(f"W14 BLOCK H: {len(failures)} FAIL из {CHECKS['n']}")
        for f in failures:
            print("  -", f)
        return 1
    print(f"W14 BLOCK H: ALL PASS ({CHECKS['n']} проверок)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
