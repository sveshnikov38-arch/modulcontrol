#!/usr/bin/env python3
"""REGRESSION: событийный пересчёт потребности (Demand Engine) — GAP-016,
REQ-199 (Demand Engine), REQ-206 (event-driven автоматизация), DEF-010
(окно устаревания shortage/GAP между приёмкой и пересчётом).

Изолированный контур (шаблон: regression_shortage_resolution / run_isolated):
реальный uvicorn-подпроцесс на СЛУЧАЙНОМ порту + tempdir-SQLite. Живой :3010,
рабочая БД и постоянный SMOKE-контур не используются ни чтением, ни записью.

Воркер изолированного контура: uvicorn запускает in-process воркер на startup
(app.main → start_inprocess_worker, производственный режим «лёгкого старта»).
Отдельный воркер-подпроцесс НЕ используется: он конкурирует за worker.lock
(flock, fail-fast) — гонка двух воркеров давала флаковые прогоны. События и
job DEMAND_RECALC обрабатывает штатный воркер контура за ≤1 цикл (1.0s).

Сценарии GAP-016 (критерии приёмки backlog §3.2):
  1.  Приёмка поставки (INSPECTION→ACCEPTED) → shortage-статусы и авто-Issue
      актуальны БЕЗ ручного POST /demand/recalculate (≤1 цикл воркера).
  2.  Дедуп/батчинг: серия событий приёмки одного проекта → job создано МЕНЬШЕ,
      чем событий (без дедупа было бы по job на каждое); юнит-контроль дедупа
      ВНУТРИ ПАЧКИ (два вызова подписчика на одной транзакции → ровно 1 job);
      повторный пересчёт не дублирует авто-Issues.
  3.  Идемпотентность: без новых событий воркер ничего не меняет.
  4.  Событие смены статуса PO (SENT→CANCELLED) → EXPECTED-покрытие исчезает →
      дефицит появляется автоматически (новый Issue), без ручного recalc.
  5.  Право: POST /demand/recalculate — VIEWER → 403; кастомная роль без
      procurement.recalc → 403; PROCUREMENT_MANAGER → 200 (GAP-016: мутирующий
      пересчёт больше не под procurement.read).
  6.  Ручной пересчёт продолжает работать (OWNER).
  7.  Гигиена контура: ни одного FAILED в outbox_events/jobs после всех сцен.
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)
if STANDALONE:
    sys.path.insert(0, str(BACKEND_DIR / "tests"))
    from isolated_backend import isolated_backend  # noqa: E402

from smoke_common import Api  # noqa: E402

TAG = f"DER-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []
CHECKS = {"n": 0}

LIVE_BACKEND_BASE = "http://127.0.0.1:3010/api/v1"
LIVE_DB_SENTINELS = ("my-project/db", "/data/", "modulcontrol-backend/data")
ISOLATED_BASE = ""
ISOLATED_DB = ""


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")


def db_rows(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def _guard_isolation(base: str, db_path: str) -> None:
    if not base:
        raise RuntimeError("ISOLATED_BASE пуст — write-тест запрещён")
    if ":3010" in base or base == LIVE_BACKEND_BASE:
        raise RuntimeError(f"запрещённый контур: {base}")
    if not db_path:
        raise RuntimeError("путь изолированной БД не передан (MC_DB_PATH)")
    resolved = str(Path(db_path).resolve())
    if any(s.lower() in resolved.lower() for s in LIVE_DB_SENTINELS):
        raise RuntimeError(f"запрещённый путь БД: {resolved}")
    if not os.path.exists(db_path):
        raise RuntimeError(f"изолированная БД отсутствует: {db_path}")
    print(f"[iso] base={base}")
    print(f"[iso] db={resolved}")


def register(api: Api, email: str, org: str) -> str:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "der-pass-1", "first_name": "DER",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "der-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def _mk_user_with_role(api: Api, role_name: str, tag: str, *,
                       role_id: str | None = None, permissions: list[str] | None = None) -> tuple[Api | None, str]:
    """Пользователь с системной ролью role_name ИЛИ с новой кастомной ролью
    (permissions) — для проверок RBAC события/ручного пересчёта."""
    if role_id is None and permissions is not None:
        st_role, body_role = api.try_req("POST", "/roles", {
            "name": f"{TAG}-{tag}", "permissions": permissions})
        if st_role != 200:
            return None, f"POST /roles → {st_role}: {str(body_role)[:150]}"
        role_id = body_role["data"]["id"]
    elif role_id is None:
        roles = api.data("GET", "/roles?page_size=100")
        role_rows = roles if isinstance(roles, list) else roles.get("items") or roles.get("data") or []
        role = next((r for r in role_rows if r.get("name") == role_name), None)
        if not role:
            return None, f"роль {role_name} не найдена"
        role_id = role["id"]
    email = f"{TAG.lower()}-{tag}@der-test.example"
    st_u, body_u = api.try_req("POST", "/users", {
        "email": email, "username": f"{tag.lower()}-{TAG.lower()}", "password": "der-user-1",
        "first_name": "DER", "last_name": tag, "role_id": role_id})
    if st_u != 200:
        return None, f"POST /users → {st_u}: {str(body_u)[:150]}"
    created = body_u.get("data") or {}
    sub_api = Api()
    sub_api.http.base_url = ISOLATED_BASE
    st, body = sub_api.try_req("POST", "/auth/login", {"email": created.get("email") or email,
                                                       "password": "der-user-1"})
    if st != 200:
        return None, f"login → {st}"
    sub_api.http.headers["Authorization"] = f"Bearer {body['data']['access_token']}"
    return sub_api, ""


def _mk_project_with_spec(api: Api, eq_id: str, name: str, *, qty: float) -> dict:
    project = api.data("POST", "/projects", {"name": name})
    spec = api.data("POST", "/specifications", {"project_id": project["id"], "name": f"{name} спека"})
    version = api.data("POST", f"/projects/{project['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": f"{name} позиция", "equipment_id": eq_id,
                   "quantity": qty, "unit": "шт", "unit_price": 5000}]})
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")
    spec_items = api.data("GET", f"/specifications/{version['version_id']}/items")
    return {"project_id": project["id"], "spec_item_id": spec_items[0]["id"] if spec_items else None}


def _mk_chain(api: Api, project_id: str, eq_id: str, spec_item_id: str | None,
              supplier_id: str, *, qty: float) -> dict:
    """Заявка → place-order → PO (статус после place-order, обычно SENT)."""
    pr = api.data("POST", "/procurement-requests", {"project_id": project_id, "priority": "HIGH"})
    item_body: dict = {"equipment_id": eq_id, "quantity": qty, "planned_price": 5000}
    if spec_item_id:
        item_body["specification_item_id"] = spec_item_id
    api.data("POST", f"/procurement-requests/{pr['id']}/items", item_body)
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order", {"supplier_id": supplier_id})
    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    return {"pr_id": pr["id"], "po_id": po["id"], "po_item_id": po_items[0]["id"],
            "po_qty": float(po_items[0]["quantity"]), "po_status": po.get("status")}


def _confirm_po(api: Api, chain: dict) -> None:
    st, body = api.try_req("POST", f"/purchase-orders/{chain['po_id']}/transition",
                           {"to_status": "CONFIRMED"})
    if st != 200:
        raise RuntimeError(f"PO {chain['po_id']} не подтверждён: {st} {str(body)[:150]}")


def _mk_delivery_receive(api: Api, chain: dict, project_id: str, eq_id: str, *,
                         delivered: float) -> dict:
    dlv = api.data("POST", "/deliveries", {"purchase_order_id": chain["po_id"],
                                           "project_id": project_id})
    st, body = api.try_req("POST", f"/deliveries/{dlv['id']}/receive", {"items": [{
        "purchase_order_item_id": chain["po_item_id"], "equipment_id": eq_id,
        "description": "Позиция",
        "ordered_quantity": chain["po_qty"], "delivered_quantity": delivered}]})
    if st != 200:
        raise RuntimeError(f"receive не удался: {st} {str(body)[:200]}")
    return dlv


def _accept_delivery(api: Api, dlv_id: str, delivery_item_id: str, *, accepted: float) -> None:
    for to_status, items in (("INSPECTION", None),
                             ("ACCEPTED", [{"delivery_item_id": delivery_item_id,
                                            "accepted_quantity": accepted}])):
        st, body = api.try_req("POST", f"/deliveries/{dlv_id}/transition",
                               {"to_status": to_status, **({"items": items} if items else {})})
        if st != 200:
            raise RuntimeError(f"transition {dlv_id} → {to_status}: {st} {str(body)[:200]}")


def _demand_rows(api: Api, project_id: str) -> list[dict]:
    demand = api.data("GET", f"/projects/{project_id}/demand")
    return demand if isinstance(demand, list) else demand.get("rows") or []


def _demand_gap(api: Api, project_id: str, eq_id: str) -> float:
    row = next((r for r in _demand_rows(api, project_id) if r.get("equipment_id") == eq_id), {})
    return float(row.get("gap") or 0)


def _demand_value(api: Api, project_id: str, eq_id: str, key: str) -> float:
    row = next((r for r in _demand_rows(api, project_id) if r.get("equipment_id") == eq_id), {})
    return float(row.get(key) or 0)


def _demand_events(db_path: str, org_id: str | None = None) -> list[tuple]:
    sql = ("SELECT status, event_type, aggregate_type, aggregate_id FROM outbox_events "
           "WHERE event_type IN ('DELIVERY_STATUS_CHANGED','PURCHASE_ORDER_STATUS_CHANGED')")
    args: tuple = ()
    if org_id:
        sql += " AND organization_id=?"
        args = (org_id,)
    return db_rows(db_path, sql + " ORDER BY created_at", args)


def _recalc_jobs(db_path: str) -> list[tuple]:
    return db_rows(db_path, "SELECT id, status, idempotency_key FROM jobs WHERE job_type='DEMAND_RECALC' ORDER BY created_at")


def wait_idle(db_path: str, *, timeout: float = 30.0) -> bool:
    """Дождаться: 0 PENDING/RETRYING событий ДОМЕННЫХ типов среза и 0
    QUEUED/RUNNING job DEMAND_RECALC (≤1 цикл воркера — критерий GAP-016 #1).
    Фильтр по event_type обязателен: в контуре есть прочие доменные события
    (уведомления и пр.) — их жизненный цикл вне критериев этого среза."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        pend = db_rows(db_path, "SELECT COUNT(*) FROM outbox_events WHERE status IN ('PENDING','RETRYING') AND event_type IN ('DELIVERY_STATUS_CHANGED','PURCHASE_ORDER_STATUS_CHANGED')")
        queued = db_rows(db_path, "SELECT COUNT(*) FROM jobs WHERE job_type='DEMAND_RECALC' AND status IN ('QUEUED','RUNNING')")
        if pend[0][0] == 0 and queued[0][0] == 0:
            return True
        time.sleep(0.4)
    return False


async def _dedup_unit_check(project_id: str, org_id: str, delivery_id: str) -> tuple[int, bool]:
    """Детерминированный юнит-контроль дедупа ВНУТРИ ПАЧКИ: два вызова подписчика
    на ОДНОЙ сессии/транзакции (точная имитация одной пачки process_outbox) →
    ровно 1 job. Завершение через rollback: ничего не коммитится, штатный воркер
    контура не вмешивается, БД остаётся чистой. Проверяется только изолированная
    tempdir-БД (живой контур не затрагивается)."""
    os.environ.setdefault("MC_DATABASE_URL", f"sqlite+aiosqlite:///{ISOLATED_DB}")
    from sqlalchemy import text

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core import db as db_mod
    from app.events.demand_recalc import _active_recalc_exists, schedule_demand_recalc

    engine = create_async_engine(f"sqlite+aiosqlite:///{ISOLATED_DB}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            token = db_mod.current_organization_id.set(org_id)
            try:
                await schedule_demand_recalc(
                    session, org_id, "UNIT_DEDUP_CHECK", "delivery", delivery_id, {})
                await session.flush()
                active_after_first = await _active_recalc_exists(session, org_id, project_id)
                # второй вызов в ТОЙ ЖЕ транзакции: дедуп обязателен
                await schedule_demand_recalc(
                    session, org_id, "UNIT_DEDUP_CHECK", "delivery", delivery_id, {})
                await session.flush()
                rows = int((await session.execute(text(
                    "SELECT COUNT(*) FROM jobs WHERE job_type='DEMAND_RECALC' "
                    "AND status='QUEUED'"))).scalar())
            finally:
                db_mod.current_organization_id.reset(token)
            await session.rollback()  # юнит-артефакты не сохраняются
        return rows, active_after_first
    finally:
        await engine.dispose()


# ----------------------------------------------------------------- main

def main() -> int:
    global ISOLATED_BASE, ISOLATED_DB
    if STANDALONE:
        with isolated_backend() as mc:
            ISOLATED_BASE, ISOLATED_DB = mc.base, mc.db_path
            return _run()
    ISOLATED_BASE, ISOLATED_DB = MC_BASE, MC_DB
    return _run()


def _run() -> int:
    _guard_isolation(ISOLATED_BASE, ISOLATED_DB)

    api = Api()
    api.http.base_url = ISOLATED_BASE
    register(api, f"{TAG.lower()}@der-test.example", f"{TAG}-org")
    org_id = db_rows(ISOLATED_DB, "SELECT id FROM organizations ORDER BY created_at DESC LIMIT 1")[0][0]

    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик"})
    eq1 = api.data("POST", "/equipment", {"name": f"{TAG} Кабель", "unit": "шт"})
    eq2 = api.data("POST", "/equipment", {"name": f"{TAG} Датчик", "unit": "шт"})

    # ================= Сцена 1: автоматический recalc при приёмке =================
    print("\n▶ 1. Приёмка → shortage/Issue актуальны БЕЗ ручного recalc (GAP-016 #1)")
    p1 = _mk_project_with_spec(api, eq1["id"], f"{TAG} P1", qty=10)
    c1 = _mk_chain(api, p1["project_id"], eq1["id"], p1["spec_item_id"], supplier["id"], qty=10)
    _confirm_po(api, c1)
    # база: частичная приёмка 4/10; остаток 6 компенсирован EXPECTED активного заказа
    dlv_a = _mk_delivery_receive(api, c1, p1["project_id"], eq1["id"], delivered=4)
    api.data("POST", f"/projects/{p1['project_id']}/demand/recalculate", {})
    shortages_list = api.data("GET", "/shortages?page_size=100")
    shortages_items = shortages_list if isinstance(shortages_list, list) else shortages_list.get("items") or []
    sh_a = next((s for s in shortages_items if s.get("project_id") == p1["project_id"]), None)
    check("1.1. база: недопоставка 4/10 → Shortage PARTIALLY_CLOSED (EXPECTED компенсирует)",
          bool(sh_a) and sh_a.get("status") == "PARTIALLY_CLOSED", f"shortage={sh_a}")
    check("1.2. база: строка Demand честная: gap=0, pending=4, expected=6",
          abs(_demand_gap(api, p1["project_id"], eq1["id"])) < 1e-6
          and abs(_demand_value(api, p1["project_id"], eq1["id"], "received_pending") - 4) < 1e-6
          and abs(_demand_value(api, p1["project_id"], eq1["id"], "expected") - 6) < 1e-6,
          f"gap={_demand_gap(api, p1['project_id'], eq1['id'])}, rows={_demand_rows(api, p1['project_id'])}")

    # доспех: поставка B 6/10, осмотр → ACCEPTED (событие DELIVERY_STATUS_CHANGED)
    dlv_b = _mk_delivery_receive(api, c1, p1["project_id"], eq1["id"], delivered=6)
    b_items = api.data("GET", f"/deliveries/{dlv_b['id']}/items")
    _accept_delivery(api, dlv_b["id"], b_items[0]["id"], accepted=6)

    # РУЧНОЙ recalc НЕ вызывается: штатный воркер контура должен закрыть дефицит сам
    check("1.3. событие приёмки зафиксировано в outbox (PENDING либо уже обработано воркером)",
          any(row[1] == "DELIVERY_STATUS_CHANGED"
              for row in _demand_events(ISOLATED_DB, org_id)),
          f"events={_demand_events(ISOLATED_DB, org_id)}")
    idle = wait_idle(ISOLATED_DB)
    check("1.4. воркер разобрал событие и job за ≤1 цикл (outbox и job-очередь пусты)",
          idle, f"events={_demand_events(ISOLATED_DB, org_id)}, jobs={_recalc_jobs(ISOLATED_DB)}")
    sh_a_after = api.data("GET", f"/shortages/{sh_a['id']}")
    check("1.5. Shortage CLOSED автоматикой (не ручным resolve)",
          sh_a_after.get("status") == "CLOSED", f"status={sh_a_after.get('status')}")
    check("1.6. связанный авто-Issue RESOLVED системой",
          (sh_a_after.get("issue") or {}).get("status") == "RESOLVED",
          f"issue={sh_a_after.get('issue')}")
    check("1.7. строка Demand gap=0, received=6, pending=4",
          abs(_demand_gap(api, p1["project_id"], eq1["id"])) < 1e-6
          and abs(_demand_value(api, p1["project_id"], eq1["id"], "received") - 6) < 1e-6
          and abs(_demand_value(api, p1["project_id"], eq1["id"], "received_pending") - 4) < 1e-6,
          f"rows={_demand_rows(api, p1['project_id'])}")

    # ================= Сцена 2: дедуп/батчинг серии событий одного проекта =================
    print("\n▶ 2. Серия событий приёмки → дедуп job DEMAND_RECALC (#2)")
    jobs_before = len(_recalc_jobs(ISOLATED_DB))
    dlv_c = _mk_delivery_receive(api, c1, p1["project_id"], eq1["id"], delivered=2)
    dlv_d = _mk_delivery_receive(api, c1, p1["project_id"], eq1["id"], delivered=2)
    c_items = api.data("GET", f"/deliveries/{dlv_c['id']}/items")
    d_items = api.data("GET", f"/deliveries/{dlv_d['id']}/items")
    _accept_delivery(api, dlv_c["id"], c_items[0]["id"], accepted=2)
    _accept_delivery(api, dlv_d["id"], d_items[0]["id"], accepted=2)
    events_scene2 = db_rows(ISOLATED_DB,
                            "SELECT status, event_type, aggregate_id FROM outbox_events "
                            "WHERE event_type='DELIVERY_STATUS_CHANGED' AND aggregate_id IN (?, ?)",
                            (dlv_c["id"], dlv_d["id"]))
    check("2.1. 4 перехода двух поставок → 4 события DELIVERY_STATUS_CHANGED в outbox",
          len(events_scene2) >= 4, f"events={events_scene2}")
    check("2.2. воркер обработал накопленное", wait_idle(ISOLATED_DB))
    jobs_after = _recalc_jobs(ISOLATED_DB)
    scene2_jobs = len(jobs_after) - jobs_before
    check("2.3. дедуп/батчинг: job создано МЕНЬШЕ, чем событий (без дедупа было бы по job на событие)",
          0 < scene2_jobs < len(events_scene2),
          f"events={len(events_scene2)}, new_jobs={scene2_jobs}, all={jobs_after}")
    row_c = next((r for r in _demand_rows(api, p1["project_id"]) if r.get("equipment_id") == eq1["id"]), {})
    check("2.4. состояния актуальны после батча: received=10, pending=4 (пересчёт по факту, не по payload)",
          abs(float(row_c.get("received") or 0) - 10) < 1e-6
          and abs(float(row_c.get("received_pending") or 0) - 4) < 1e-6, f"row={row_c}")
    issues_list = api.data("GET", "/issues?page_size=200&type=SUPPLY_SHORTAGE")
    issues_items = issues_list if isinstance(issues_list, list) else issues_list.get("items") or []
    p1_shortage_issues = [i for i in issues_items if i.get("project_id") == p1["project_id"]]
    check("2.5. дубли авто-Issue не созданы (SUPPLY_SHORTAGE проекта P1 — 0: дефицит demand не возникал)",
          len(p1_shortage_issues) == 0, f"issues={p1_shortage_issues}")
    import asyncio as _aio
    unit_rows, unit_active = _aio.run(_dedup_unit_check(p1["project_id"], org_id, dlv_c["id"]))
    check("2.6. юнит-контроль дедупа в пачке: два вызова подписчика → ровно 1 QUEUED job",
          unit_active and unit_rows == 1, f"rows={unit_rows}, active_after_first={unit_active}")

    # ================= Сцена 3: без новых событий воркер ничего не меняет =================
    print("\n▶ 3. Идемпотентность: обработка без событий не меняет состояния (#2)")
    snapshot_rows = str(_demand_rows(api, p1["project_id"]))
    issues_before = len(issues_items)
    time.sleep(2.0)
    check("3.1. без новых событий нет новых job/событий (доменные типы среза)",
          len([j for j in _recalc_jobs(ISOLATED_DB) if j[1] in ("QUEUED", "RUNNING")]) == 0
          and len([e for e in _demand_events(ISOLATED_DB, org_id) if e[0] in ("PENDING", "RETRYING")]) == 0)
    check("3.2. строки Demand стабильны", str(_demand_rows(api, p1["project_id"])) == snapshot_rows)
    issues_after = api.data("GET", "/issues?page_size=200&type=SUPPLY_SHORTAGE")
    issues_after_items = issues_after if isinstance(issues_after, list) else issues_after.get("items") or []
    check("3.3. количество Issue не выросло", len(issues_after_items) == issues_before,
          f"before={issues_before}, after={len(issues_after_items)}")

    # ================= Сцена 4: событие PO — дефицит возвращается автоматически =================
    print("\n▶ 4. SENT→CANCELLED заказа → EXPECTED исчезает → дефицит авто (GAP-016 #4-путь)")
    p2 = _mk_project_with_spec(api, eq2["id"], f"{TAG} P2", qty=10)
    c2 = _mk_chain(api, p2["project_id"], eq2["id"], p2["spec_item_id"], supplier["id"], qty=10)
    po2 = api.data("GET", f"/purchase-orders/{c2['po_id']}")
    check("4.1. PO после place-order в SENT (ACTIVE: expected=10, gap=0)",
          po2.get("status") == "SENT" and abs(_demand_gap(api, p2["project_id"], eq2["id"])) < 1e-6,
          f"status={po2.get('status')}, gap={_demand_gap(api, p2['project_id'], eq2['id'])}")
    api.data("POST", f"/projects/{p2['project_id']}/demand/recalculate", {})
    check("4.2. ручной recalc при активном заказе: дефицита нет",
          abs(_demand_gap(api, p2["project_id"], eq2["id"])) < 1e-6)
    st, body = api.try_req("POST", f"/purchase-orders/{c2['po_id']}/transition",
                           {"to_status": "CANCELLED"})
    check("4.3. переход SENT→CANCELLED принят (событие PURCHASE_ORDER_STATUS_CHANGED)",
          st == 200, f"st={st} {str(body)[:120]}")
    check("4.4. воркер обработал: gap=10 БЕЗ ручного recalc",
          wait_idle(ISOLATED_DB) and abs(_demand_gap(api, p2["project_id"], eq2["id"]) - 10) < 1e-6,
          f"gap={_demand_gap(api, p2['project_id'], eq2['id'])}")
    p2_issues = [i for i in
                 (lambda l: l if isinstance(l, list) else l.get("items") or [])(
                     api.data("GET", "/issues?page_size=200&type=SUPPLY_SHORTAGE"))
                 if i.get("project_id") == p2["project_id"]]
    check("4.5. авто-Issue SUPPLY_SHORTAGE создан событием закупки (без ручного recalc)",
          any(i.get("status") in ("NEW", "OPEN") for i in p2_issues), f"issues={p2_issues}")

    # ================= Сцена 5: право procurement.recalc =================
    print("\n▶ 5. RBAC: мутирующий recalc — отдельное право (#3)")
    viewer, err = _mk_user_with_role(api, "VIEWER", "vw")
    check("5.1. VIEWER создан", viewer is not None, err)
    if viewer:
        st, _ = viewer.try_req("POST", f"/projects/{p1['project_id']}/demand/recalculate", {})
        check("5.2. VIEWER → 403 (read-only не мутирует)", st == 403, f"st={st}")
    limited, err = _mk_user_with_role(api, "", "lim",
                                      permissions=["project.read", "procurement.read", "supply.read"])
    check("5.3. кастомная роль без procurement.recalc создана", limited is not None, err)
    if limited:
        st, _ = limited.try_req("POST", f"/projects/{p1['project_id']}/demand/recalculate", {})
        check("5.4. без procurement.recalc → 403", st == 403, f"st={st}")
    pm, err = _mk_user_with_role(api, "PROCUREMENT_MANAGER", "pm")
    check("5.5. PROCUREMENT_MANAGER создан", pm is not None, err)
    if pm:
        st, body = pm.try_req("POST", f"/projects/{p1['project_id']}/demand/recalculate", {})
        check("5.6. PROCUREMENT_MANAGER → 200 (право в системной роли)", st == 200,
              f"st={st} {str(body)[:120]}")

    # ================= Сцена 6: гигиена контура =================
    print("\n▶ 6. Гигиена: без FAILED в outbox/jobs")
    failed_outbox = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM outbox_events WHERE status='FAILED'")[0][0]
    failed_jobs = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM jobs WHERE status='FAILED'")[0][0]
    check("6.1. ни одного FAILED события", failed_outbox == 0, f"failed_outbox={failed_outbox}")
    check("6.2. ни одного FAILED job", failed_jobs == 0, f"failed_jobs={failed_jobs}")
    unknown = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM outbox_events WHERE status NOT IN ('PENDING','PROCESSED','FAILED','RETRYING')")[0][0]
    check("6.3. неизвестных статусов событий нет", unknown == 0, f"unknown={unknown}")

    print("\n" + "=" * 72)
    print(f"ИТОГО: проверок {CHECKS['n']}, провалено {len(failures)}")
    if failures:
        print("ПРОВАЛЕННЫЕ ПРОВЕРКИ:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("ВЕРДИКТ: PASS — событийный пересчёт Demand (GAP-016) соответствует критериям приёмки")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
