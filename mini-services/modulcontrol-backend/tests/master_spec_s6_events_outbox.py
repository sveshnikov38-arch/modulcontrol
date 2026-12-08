#!/usr/bin/env python3
"""MASTER SPEC S6 — подписчики доменных событий и операционка outbox (группа H).

Новый промпт §12: надёжное прохождение события до обработчиков и уведомлений;
события, которые раньше только писались в аудит, получают исполнителей;
dead-letter получает операционный requeue.

Изолированный контур (FINAL HARDENING §5). Фиксируется:
  A. Сквозная доставка ISSUE_MERGED через process_outbox → уведомление владельцу.
  B. ACT_STATUS_CHANGED(APPROVED) → FINANCE-уведомление (акт по D-1 воротам).
  C. CHANGE_IMPLEMENTED → дедуплицированная job DEMAND_RECALC проекта
     (unit-level вызов подписчика на реальном CR; полный apply-цепочка — e2e_p07).
  D. Admin outbox: GET /admin/outbox/events?status=FAILED, POST requeue
     (FAILED→PENDING, retry_count=0, аудит; PENDING/PROCESSED → 422).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import sqlite3
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "tests"))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)
if STANDALONE:
    from isolated_backend import isolated_backend  # noqa: E402

TAG = f"MS6-{dt.datetime.now():%H%M%S%f}"
ORG = f"{TAG}-org"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")


def register(api, email: str, org: str) -> None:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "ms6-pass-1", "first_name": "MS6",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "ms6-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"


def db_rows(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def _mk_project(api) -> dict:
    return api.data("POST", "/projects", {"name": f"Проект MS6 {TAG}"})


def _mk_issue(api, project_id: str, itype: str, severity: str = "MEDIUM") -> dict:
    return api.data("POST", "/issues", {
        "project_id": project_id, "type": itype, "severity": severity,
        "title": f"Проблема MS6 {itype} {TAG}"})


async def _drain_outbox(db_path: str) -> int:
    """Обработать пачку outbox в тест-процессе (тот же конвейер, что у воркера).

    ВАЖНО: импорт app.events.subscribers ОБЯЗАТЕЛЕН до process_outbox —
    иначе событие обработается без хендлеров и будет помечено PROCESSED
    (украдено у реальной доставки — подписчики регистрируются side-effect
    импортом, как это делает воркер)."""
    os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
    os.environ.setdefault("MODULCONTROL_TEST_STORAGE_ROOT", str(Path(db_path).parent))
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.events.subscribers  # noqa: F401 — регистрация хендлеров (side-effect)
    from app.core.events import process_outbox

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        processed = await process_outbox(s, batch_size=100)
    await engine.dispose()
    return processed


def run_suite(api, db_path: str) -> None:
    from pkt_grants import grant

    grant(db_path, "OWNER", "execution.submit", "execution.approve")
    me = api.data("GET", "/auth/me")
    me_id = (me.get("user") or me)["id"]

    print("\n▶ A. Сквозная доставка ISSUE_MERGED → уведомление")
    project = _mk_project(api)
    primary = _mk_issue(api, project["id"], "QUANTITY_MISMATCH", "HIGH")
    api.data("PATCH", f"/issues/{primary['id']}", {"owner_user_id": me_id})
    dup = _mk_issue(api, project["id"], "PRICE_DEVIATION", "HIGH")
    st, body = api.try_req("POST", f"/issues/{dup['id']}/merge", {"primary_issue_id": primary["id"]})
    check("A1. Merge выполнен", st == 200, f"status={st}")

    processed = asyncio.run(_drain_outbox(db_path))
    merged_notifs = db_rows(db_path, "SELECT title FROM notifications WHERE type='ISSUE' AND entity_id=?",
                            (primary["id"],))
    # Воркер изолированного backend мог дренировать outbox раньше probe-вызова —
    # атрибут проверки: уведомление доставлено И событие не осталось висеть.
    ev_status = db_rows(db_path, "SELECT status FROM outbox_events WHERE event_type='ISSUE_MERGED'")
    check("A2. Событие ISSUE_MERGED доставлено конвейером (PROCESSED)",
          bool(ev_status) and all(r[0] == "PROCESSED" for r in ev_status),
          f"statuses={ev_status} processed={processed}")
    check("A3. Уведомление о merge доставлено владельцу первичной",
          any("объединён" in (r[0] or "") for r in merged_notifs),
          f"titles={[r[0] for r in merged_notifs]}")
    statuses = db_rows(db_path, "SELECT status, COUNT(*) FROM outbox_events GROUP BY status")
    check("A4. Нет застрявших FAILED-событий (конвейер чист)",
          all(s != "FAILED" for s, _ in statuses), f"statuses={statuses}")

    print("\n▶ B. ACT_STATUS_CHANGED(APPROVED) → FINANCE-уведомление")
    # адресация: у OWNER-only org нет роли FINANCE — назначаем текущего владельца
    # PM проекта (легальный канал адресации подписчика: PM + FINANCE)
    api.data("PATCH", f"/projects/{project['id']}", {"project_manager_id": me_id})
    # W17-FINAL: execution gate (W16) — документ проекта + permit до WP-переходов
    for _dt, _fn in (("CONTRACT", "ms6-contract.txt"), ("PERMIT", "ms6-permit.txt")):
        api.http.post("/documents/upload",
                    files={"file": (_fn, f"gate doc {_dt}".encode(), "text/plain")},
                    data={"document_type": _dt, "entity_type": "PROJECT",
                          "entity_id": project["id"]})
    wp = api.data("POST", "/work-packages", {"project_id": project["id"], "name": "Монтаж MS6"})
    for t in ("READY", "IN_PROGRESS", "COMPLETED", "ACCEPTED"):
        api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": t})
    ab = api.data("POST", "/as-built-documents", {"project_id": project["id"]})
    api.data("POST", f"/as-built/{ab['id']}/check", {"items": []})
    act = api.data("POST", "/acts", {"project_id": project["id"], "type": "WORKS",
                                     "amount": 25000.0, "act_date": dt.date.today().isoformat(),
                                     "work_package_id": wp["id"]})
    api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "SUBMITTED"})
    st, body = api.try_req("POST", f"/acts/{act['id']}/transition", {"to_status": "APPROVED"})
    check("B1. Акт утверждён (D-1 ворота пройдены)", st == 200 and body["data"]["status"] == "APPROVED",
          f"status={st} body={str(body)[:120]}")

    asyncio.run(_drain_outbox(db_path))
    fin_notifs = db_rows(db_path, "SELECT title, user_id FROM notifications WHERE type='FINANCE' AND entity_id=?",
                         (act["id"],))
    check("B2. FINANCE-уведомление об утверждённом акте доставлено",
          len(fin_notifs) >= 1 and fin_notifs[0][1] == me_id,
          f"notifs={fin_notifs}")

    print("\n▶ C. CHANGE_IMPLEMENTED → job DEMAND_RECALC (подписчик на реальном CR)")
    cr = api.data("POST", "/change-requests", {
        "project_id": project["id"], "title": f"CR MS6 {TAG}", "type": "QUANTITY",
        "description": "проверка подписчика пересчёта"})
    from app.events.demand_recalc import schedule_demand_recalc_on_change

    org_id = db_rows(db_path, "SELECT organization_id FROM projects WHERE id=?", (project["id"],))[0][0]

    async def _fire_change(cr_id: str, org: str) -> int:
        """Вызвать подписчика как process_outbox (org-контекст) и вернуть число job."""
        from sqlalchemy import select
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from app.core import db as mc_db
        from app.models.system import Job

        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as s:
            token = mc_db.current_organization_id.set(org)
            try:
                await schedule_demand_recalc_on_change(
                    s, org, "CHANGE_IMPLEMENTED", "change_request", cr_id, {})
                jobs = (await s.execute(
                    select(Job).where(Job.job_type == "DEMAND_RECALC",
                                      Job.organization_id == org))).scalars().all()
                await s.commit()
            finally:
                mc_db.current_organization_id.reset(token)
        await engine.dispose()
        return len([j for j in jobs if (j.payload or {}).get("entity_id") == cr_id])

    jobs_n = asyncio.run(_fire_change(cr["id"], org_id))
    check("C1. Подписчик поставил job DEMAND_RECALC проекта", jobs_n == 1, f"jobs={jobs_n}")
    jobs_n2 = asyncio.run(_fire_change(cr["id"], org_id))
    check("C2. Повторное событие дедуплицируется (одна активная job)",
          jobs_n2 == 1, f"jobs={jobs_n2}")

    print("\n▶ D. Admin outbox: список и requeue dead-letter")
    bad_id = str(uuid.uuid4())
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "INSERT INTO outbox_events (id, organization_id, event_type, aggregate_type, "
            "aggregate_id, payload, status, retry_count, last_error, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,datetime('now'))",
            (bad_id, cr["organization_id"], "TEST_DEAD_LETTER", "issue", primary["id"],
             "{}", "FAILED", 3, "handler boom (fixture)"))
        con.commit()
    finally:
        con.close()

    st, body = api.try_req("GET", "/outbox/events?status=FAILED")
    data = body.get("data") if st == 200 else []
    items = data.get("items") if isinstance(data, dict) else (data or [])
    check("D1. GET /outbox/events?status=FAILED видит dead-letter",
          st == 200 and any(i["id"] == bad_id for i in items), f"status={st} n={len(items)}")

    st, body = api.try_req("POST", f"/outbox/events/{bad_id}/requeue")
    check("D2. Requeue FAILED → PENDING (retry_count=0)",
          st == 200 and body["data"]["status"] == "PENDING" and body["data"]["retry_count"] == 0,
          f"status={st} body={str(body)[:120]}")

    st, body = api.try_req("POST", f"/outbox/events/{bad_id}/requeue")
    check("D3. Повторный requeue PENDING → 422", st == 422, f"status={st}")

    st, body = api.try_req("POST", f"/outbox/events/{uuid.uuid4()}/requeue")
    check("D4. Requeue несуществующего → 404", st == 404, f"status={st}")

    requeues = db_rows(db_path, "SELECT action FROM audit_logs WHERE action='REQUEUE'")
    check("D5. Requeue аудируется (REQUEUE)", len(requeues) == 1, f"n={len(requeues)}")


if __name__ == "__main__":
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_SMOKE_HEALTH"] = mc.health
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api  # noqa: E402
            api = Api()
            register(api, f"owner-{TAG.lower()}@ms6.example.com", ORG)
            run_suite(api, mc.db_path)
    else:
        from smoke_common import Api  # noqa: E402
        api = Api()
        register(api, f"owner-{TAG.lower()}@ms6.example.com", ORG)
        run_suite(api, MC_DB)

    print(f"\n=== MS6 S6: {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASS ===")
    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    print("MS6 S6 ALL PASS")
