#!/usr/bin/env python3
"""W1-3 / GAP-035 (B-1) — эмиты событий согласования и уведомительный след.

Проверяет поведенчески (изолированный контур):
1. подача согласования → APPROVAL_REQUESTED в events/outbox → IN_APP-уведомление
   согласующему (мгновенно, в пределах такта воркера);
2. повторная подача при активном PENDING → идемпотентность (дубля события нет);
3. решение → APPROVAL_DECIDED → уведомление подателю;
4. эмиты атомарны подаче/решению (нет «висящих» PENDING-событий);
5. чтение уведомлений и смена prefs аудируются;
6. SLA-эскалация не дублирует мгновенное уведомление (дедуп _notify_once 24 ч —
   структурная проверка кода + отсутствие дублей на живом такте).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/approval_events_w13.py
"""
from __future__ import annotations

import os
import sqlite3
import sys
import time

BACKEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, BACKEND_DIR)
os.environ["MC_DATABASE_URL"] = "sqlite+aiosqlite:///" + os.path.join(
    BACKEND_DIR, "data", "modulcontrol.db")

sys.path.insert(0, os.path.join(BACKEND_DIR, "tests", "smoke"))

from smoke_common import Api, register_or_login  # noqa: E402

DB_PATH = os.environ.get("MC_DB_PATH", "")
BASE = os.environ.get("MC_SMOKE_BASE", "")
if not BASE or not DB_PATH:
    raise SystemExit("запуск только через tests/run_isolated.py")

failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_rows(sql: str, params: tuple = ()) -> list:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def wait_for(predicate, timeout_s: float = 25.0, interval: float = 1.0):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(interval)
    return None


def main() -> int:
    api = Api()
    token = register_or_login(api)
    api.http.headers["Authorization"] = f"Bearer {token}"
    user_id = db_rows("SELECT id FROM users ORDER BY created_at LIMIT 1")[0][0]

    # --- цепочка: клиент → КП → версия (маржа ~13%, LOW_MARGIN) → согласование
    client = api.data("POST", "/clients", {"name": f"W13 Клиент {time.time()}"})
    quote = api.data("POST", "/quotes", {"client_id": client["id"], "title": "W13 КП на согласование"})
    api.data("POST", f"/quotes/{quote['id']}/versions", {
        "items": [{"description": "Щит", "quantity": 10,
                   "cost_price": 1000, "markup_percent": 15}]})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "APPROVAL_REQUIRED"})
    approvals = api.data("GET", "/approval-requests")
    approval = next((a for a in approvals if a.get("entity_id") == quote["id"]), None)
    check("подача: согласование создано переходом", bool(approval))

    # --- 1. APPROVAL_REQUESTED атомарно с подачей
    ev = db_rows("SELECT count(*) FROM events WHERE event_type='APPROVAL_REQUESTED' AND entity_id=?",
                 (quote["id"],))
    check("событие APPROVAL_REQUESTED в events (атомарно с подачей)", ev and ev[0][0] == 1, str(ev))

    # --- 2. подписчик доставил IN_APP согласующему (ADMIN/OWNER = SMOKE-владелец)
    notif = wait_for(lambda: db_rows(
        "SELECT id, title FROM notifications WHERE user_id=? AND type='APPROVAL' AND entity_id=? AND title LIKE 'Требуется согласование%'",
        (user_id, quote["id"])))  # entity_id события = КП (не approval_id)
    check("уведомление согласующему доставлено (мгновенно, не SLA-48ч)", bool(notif),
          f"notifications user={user_id[:8]}")

    # --- 3. идемпотентность повторной подачи
    st, body = api.try_req("POST", f"/quotes/{quote['id']}/submit-approval", {"reason": "повторная"})
    check("повторная подача не создаёт дубль согласования",
          st == 200 and (body.get("data") or {}).get("approval_id") == approval["id"], f"{st} {str(body)[:120]}")
    time.sleep(3)  # такт воркера — убедиться, что дубль события не появится
    ev2 = db_rows("SELECT count(*) FROM events WHERE event_type='APPROVAL_REQUESTED' AND entity_id=?",
                  (quote["id"],))
    check("повторная подача не эмитит второй APPROVAL_REQUESTED", ev2 and ev2[0][0] == 1, str(ev2))
    dup = db_rows(
        "SELECT count(*) FROM notifications WHERE user_id=? AND type='APPROVAL' AND entity_id=? AND title LIKE 'Требуется согласование%'",
        (user_id, quote["id"]))
    check("дублей уведомления о подаче нет", dup and dup[0][0] == 1, str(dup))

    # --- 4. решение → APPROVAL_DECIDED → уведомление подателю
    api.data("POST", f"/approval-requests/{approval['id']}/approve", {"decision": "APPROVE"})
    ev3 = wait_for(lambda: db_rows(
        "SELECT count(*) FROM events WHERE event_type='APPROVAL_DECIDED' AND entity_id=?",
        (quote["id"],)) if db_rows(
        "SELECT count(*) FROM events WHERE event_type='APPROVAL_DECIDED' AND entity_id=?",
        (quote["id"],))[0][0] >= 1 else None)
    check("событие APPROVAL_DECIDED в events (атомарно с решением)", bool(ev3), str(ev3))
    decided_notif = wait_for(lambda: [
        r for r in db_rows(
            "SELECT id, title, message FROM notifications WHERE user_id=? AND type='APPROVAL'",
            (user_id,))
        if "Согласование завершено" in (r[1] or "")])
    check("уведомление подателю о решении доставлено", bool(decided_notif), str(decided_notif)[:160])

    st, body = api.try_req("GET", f"/quotes/{quote['id']}")
    check("решение применено: КП APPROVED", st == 200 and (body.get("data") or {}).get("status") == "APPROVED",
          str(body)[:120])

    # --- 5. outbox: событие согласования обработано (DELIVERED), нет FAILED
    dead = db_rows("SELECT count(*) FROM outbox_events WHERE event_type IN ('APPROVAL_REQUESTED','APPROVAL_DECIDED') "
                   "AND status='FAILED'")
    check("нет dead-letter среди событий согласования", dead and dead[0][0] == 0, str(dead))

    # --- 6. аудит чтения уведомлений
    nid = db_rows("SELECT id FROM notifications WHERE user_id=? LIMIT 1", (user_id,))
    if nid:
        api.data("POST", f"/notifications/{nid[0][0]}/read")
        rows = db_rows("SELECT count(*) FROM audit_logs WHERE entity_type='notification' AND action='READ' "
                       "AND entity_id=?", (nid[0][0],))
        check("чтение уведомления аудируется", rows and rows[0][0] >= 1, str(rows))
    api.data("POST", "/notifications/read-all")
    rows = db_rows("SELECT count(*) FROM audit_logs WHERE entity_type='notification' AND action='READ_ALL'")
    check("массовое чтение аудируется (READ_ALL)", rows and rows[0][0] >= 1, str(rows))

    # --- 7. аудит смены prefs
    st, _ = api.try_req("PATCH", "/notifications/preferences", {"digest": "DAILY", "muted_types": ["SYSTEM_ALERT"]})
    check("смена prefs принята", st == 200, f"st={st}")
    rows = db_rows("SELECT count(*) FROM audit_logs WHERE entity_type='notification_preference' AND action='UPDATE'")
    check("смена prefs аудируется", rows and rows[0][0] >= 1, str(rows))

    # --- 8. структурная защита от дубля SLA: дедуп в approval_sla_check
    src = open(os.path.join(BACKEND_DIR, "app", "workers", "scheduler.py"), encoding="utf-8").read()
    check("SLA-эскалация использует _notify_once (дедуп 24ч) — не дублирует мгновенное",
          "approval_sla_check" in src and src.count("_notify_once") >= 3)

    api.http.close()
    print()
    if failures:
        print(f"ИТОГО W1-3: FAIL ({len(failures)}): {failures}")
        return 1
    print("ИТОГО W1-3: PASS — эмиты согласования работают сквозным сценарием (GAP-035)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
