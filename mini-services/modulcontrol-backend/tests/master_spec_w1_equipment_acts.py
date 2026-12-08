#!/usr/bin/env python3
"""MASTER SPEC W1 — ворота актов на оборудование, F-6 (MASTER SPEC PROMPT 2).

Пробел из карты соответствия: акты типа EQUIPMENT/INSTALLATION не сверялись
с реестром установки (ТЗ 36-38 ч.2) — утверждать приёмку оборудования можно было
без единой смонтированной позиции. Реализовано: evaluate_equipment_act_gate
(дополнение к D-1, только на переходе SUBMITTED→APPROVED):
  1. Реестр установки в объёме пакета работ не пуст;
  2. Нет позиций REJECTED/CONFLICT (неразрешённые материальные расхождения);
  3. Есть ≥1 верифицированная позиция (факт подтверждён проверкой монтажа).
Отказ 409 BUSINESS_RULE_BLOCKED (gate=ACT_EQUIPMENT_REGISTRY) не меняет
акт/Revenue/аудит; устранение конфликта повторной верификацией открывает путь.
WORKS-акты воротами не затрагиваются (их факт — as-built + WP ACCEPTED, D-1).

Изолированный контур (isolated_backend, tempdir БД/storage; живой :3010 не
используется; lockdown live не затрагивается).
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)
if STANDALONE:
    from isolated_backend import isolated_backend  # noqa: E402

TAG = f"W1-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_q(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def register(api, email: str, org: str) -> None:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "w1-pass-1", "first_name": "W1",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "w1-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"


def grant(db_path: str, role_name: str, *codes: str) -> None:
    """Выдача прав роли в ИЗОЛИРОВАННОЙ тестовой БД (владелец теста)."""
    con = sqlite3.connect(db_path)
    try:
        role = con.execute(
            "SELECT id FROM roles WHERE name=? ORDER BY (organization_id IS NULL) DESC LIMIT 1",
            (role_name,)).fetchone()
        if role is None:
            raise RuntimeError(f"роль {role_name} не найдена")
        for code in codes:
            row = con.execute("SELECT id FROM permissions WHERE code=?", (code,)).fetchone()
            pid = row[0] if row else str(uuid.uuid4())
            if not row:
                con.execute("INSERT INTO permissions (id, code, name, description) VALUES (?,?,?,?)",
                            (pid, code, f"W1 test grant: {code}", "W1 test grant"))
            con.execute("INSERT OR IGNORE INTO role_permissions (role_id, permission_id) VALUES (?,?)",
                        (role[0], pid))
        con.commit()
    finally:
        con.close()


TODAY = dt.date.today().isoformat()


def full_chain(api, db_path: str, suffix: str) -> dict:
    """Клиент→оборудование→проект→поставка принята (5 шт) + WP ACCEPTED + as-built CHECKED."""
    code = f"{TAG}-{suffix}"
    client = api.data("POST", "/clients", {"name": f"{code} Клиент"})
    equipment = api.data("POST", "/equipment", {
        "name": f"{code} Шкаф", "part_number": code, "category": "ELECTRICAL"})
    prj = api.data("POST", "/projects", {"name": f"{code} Проект", "number": code,
                                         "client_id": client["id"]})
    api.data("PATCH", f"/projects/{prj['id']}", {"status": "ACTIVE"})
    supplier = api.data("POST", "/suppliers", {"name": f"{code} Поставщик"})
    pr_req = api.data("POST", "/procurement-requests", {"project_id": prj["id"]})
    api.data("POST", f"/procurement-requests/{pr_req['id']}/items",
             {"equipment_id": equipment["id"], "quantity": 5, "planned_price": 10000})
    api.data("PATCH", f"/procurement-requests/{pr_req['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr_req['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr_req['id']}/place-order",
                  {"supplier_id": supplier["id"]})
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    dlv = api.data("POST", "/deliveries", {"purchase_order_id": po["id"],
                                           "supplier_id": supplier["id"],
                                           "delivery_date": TODAY})
    api.data("POST", f"/deliveries/{dlv['id']}/receive", {
        "delivery_date": TODAY,
        "items": [{"equipment_id": equipment["id"], "ordered_quantity": 5,
                   "delivered_quantity": 5}]})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "ACCEPTED"})
    # W17-FINAL: execution gate (W16) — документ проекта + permit до WP-переходов
    for _dt, _fn in (("CONTRACT", "msw1-contract.txt"), ("PERMIT", "msw1-permit.txt")):
        api.http.post("/documents/upload",
                    files={"file": (_fn, f"gate doc {_dt}".encode(), "text/plain")},
                    data={"document_type": _dt, "entity_type": "PROJECT",
                          "entity_id": prj["id"]})
    wp = api.data("POST", "/work-packages", {"project_id": prj["id"],
                                             "name": f"{code} Монтаж"})
    ab = api.data("POST", "/as-built-documents", {"project_id": prj["id"]})
    st, _ = api.try_req("POST", f"/as-built/{ab['id']}/check", {"items": []})
    assert st == 200, f"as-built check failed: {st}"
    return {"prj": prj, "wp": wp, "equipment": equipment, "ab": ab}


def wp_to_accepted(api, wp_id: str, override_reason: str | None = None) -> None:
    """READY→IN_PROGRESS→COMPLETED→ACCEPTED; COMPLETED с неверифицированным
    монтажом — только с явным override_reason (P1-6: override пакета не
    продлевается молча на акт — это проверяют E2/E4)."""
    for target in ("READY", "IN_PROGRESS"):
        api.data("POST", f"/work-packages/{wp_id}/transition", {"to_status": target})
    payload = {"to_status": "COMPLETED"}
    if override_reason:
        payload["override_reason"] = override_reason
    api.data("POST", f"/work-packages/{wp_id}/transition", payload)
    api.data("POST", f"/work-packages/{wp_id}/transition", {"to_status": "ACCEPTED"})


def mk_equipment_act(api, prj_id: str, wp_id: str, amount: float = 9000.0,
                     act_type: str = "EQUIPMENT") -> dict:
    act = api.data("POST", "/acts", {"project_id": prj_id, "work_package_id": wp_id,
                                     "type": act_type, "amount": amount,
                                     "act_date": TODAY})
    api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "SUBMITTED"})
    return act


def install(api, prj_id: str, wp_id: str, eq_id: str, qty: float = 2.0) -> dict:
    return api.data("POST", "/installed-equipment", {
        "project_id": prj_id, "equipment_id": eq_id, "work_package_id": wp_id,
        "quantity": qty, "model": f"{TAG} Шкаф", "location": "Цех 1"})


def act_revenue_count(api, act_id: str) -> int:
    rows = api.data("GET", "/revenues?page_size=100")
    items = rows if isinstance(rows, list) else rows.get("items") or rows.get("data") or []
    return len([r for r in items if r.get("source_type") == "ACT"
                and r.get("source_id") == act_id])


def run_suite(api, db_path: str) -> None:
    grant(db_path, "OWNER", "execution.submit", "execution.approve")

    print("\n▶ E. Акт EQUIPMENT без реестра установки → отказ")
    ch1 = full_chain(api, db_path, "empty")
    wp_to_accepted(api, ch1["wp"]["id"])
    act1 = mk_equipment_act(api, ch1["prj"]["id"], ch1["wp"]["id"])
    st, body = api.try_req("POST", f"/acts/{act1['id']}/transition",
                           {"to_status": "APPROVED"})
    err = (body.get("error") or {})
    check("E1. EQUIPMENT-акт при пустом реестре → 409 BUSINESS_RULE_BLOCKED",
          st == 409 and err.get("code") == "BUSINESS_RULE_BLOCKED",
          f"st={st} code={err.get('code')}")
    check("E1b. gate=ACT_EQUIPMENT_REGISTRY в деталях отказа",
          (err.get("details") or {}).get("gate") == "ACT_EQUIPMENT_REGISTRY",
          f"details={str(err.get('details'))[:160]}")
    check("E1c. Реестр пуст упомянут в причине",
          "реестр установки" in str(err.get("message", "")),
          f"msg={str(err.get('message'))[:160]}")
    check("E1d. Акт остался SUBMITTED, Revenue не создана",
          api.data("GET", f"/acts/{act1['id']}").get("status") == "SUBMITTED"
          and act_revenue_count(api, act1["id"]) == 0)

    print("\n▶ E2. Монтаж есть, верификации нет → отказ (нечего подтверждать)")
    ch2 = full_chain(api, db_path, "pending")
    inst2 = install(api, ch2["prj"]["id"], ch2["wp"]["id"], ch2["equipment"]["id"])
    wp_to_accepted(api, ch2["wp"]["id"],
                   override_reason="Пакет закрывается распоряжением ГИПа, верификация отдельным визитом")
    act2 = mk_equipment_act(api, ch2["prj"]["id"], ch2["wp"]["id"])
    st, body = api.try_req("POST", f"/acts/{act2['id']}/transition",
                           {"to_status": "APPROVED"})
    check("E2. INSTALLED без верификации → 409 (нет верифицированных позиций)",
          st == 409 and "ни одной верифицированной" in str((body.get("error") or {}).get("message", "")),
          f"st={st} msg={str((body.get('error') or {}).get('message'))[:160]}")

    print("\n▶ E3. Верифицированный монтаж → акт утверждается, Revenue создаётся")
    st_v, _ = api.try_req("POST", f"/installed-equipment/{inst2['id']}/verify",
                          {"approved": True})
    check("E3a. Верификация монтажа — 200", st_v == 200, f"st={st_v}")
    st, body = api.try_req("POST", f"/acts/{act2['id']}/transition",
                           {"to_status": "APPROVED"})
    check("E3b. EQUIPMENT-акт после верификации → 200 APPROVED",
          st == 200 and (body.get("data") or {}).get("status") == "APPROVED",
          f"st={st} body={str(body)[:140]}")
    check("E3c. Revenue (ACTUAL, ACT) создана утверждением",
          act_revenue_count(api, act2["id"]) == 1)

    print("\n▶ E4. Отклонённая позиция монтажа блокирует приёмку до устранения")
    ch4 = full_chain(api, db_path, "rejected")
    inst4 = install(api, ch4["prj"]["id"], ch4["wp"]["id"], ch4["equipment"]["id"])
    st_r, _ = api.try_req("POST", f"/installed-equipment/{inst4['id']}/verify",
                          {"approved": False})
    check("E4a. Отклонение монтажа зафиксировано — 200", st_r == 200, f"st={st_r}")
    wp_to_accepted(api, ch4["wp"]["id"],
                   override_reason="Пакет закрывается с зафиксированным конфликтом монтажа")
    act4 = mk_equipment_act(api, ch4["prj"]["id"], ch4["wp"]["id"])
    st, body = api.try_req("POST", f"/acts/{act4['id']}/transition",
                           {"to_status": "APPROVED"})
    check("E4b. REJECTED/CONFLICT позиция → 409 (материальное расхождение)",
          st == 409 and "REJECTED/CONFLICT" in str((body.get("error") or {}).get("message", "")),
          f"st={st} msg={str((body.get('error') or {}).get('message'))[:160]}")
    st_v, _ = api.try_req("POST", f"/installed-equipment/{inst4['id']}/verify",
                          {"approved": True})
    st, _ = api.try_req("POST", f"/acts/{act4['id']}/transition",
                        {"to_status": "APPROVED"})
    check("E4c. Повторная верификация устраняет конфликт → 200 APPROVED",
          st_v == 200 and st == 200, f"verify={st_v} approve={st}")

    print("\n▶ E5. INSTALLATION-акты охвачены теми же воротами")
    ch5 = full_chain(api, db_path, "install")
    wp_to_accepted(api, ch5["wp"]["id"])
    act5 = mk_equipment_act(api, ch5["prj"]["id"], ch5["wp"]["id"],
                            act_type="INSTALLATION")
    st, _ = api.try_req("POST", f"/acts/{act5['id']}/transition",
                        {"to_status": "APPROVED"})
    check("E5. INSTALLATION-акт без реестра → 409", st == 409, f"st={st}")

    print("\n▶ E6. WORKS-акты воротами оборудования не затронуты")
    ch6 = full_chain(api, db_path, "works")
    wp_to_accepted(api, ch6["wp"]["id"])
    act6 = mk_equipment_act(api, ch6["prj"]["id"], ch6["wp"]["id"],
                            act_type="WORKS", amount=5000.0)
    st, body = api.try_req("POST", f"/acts/{act6['id']}/transition",
                           {"to_status": "APPROVED"})
    check("E6. WORKS-акт (D-1 выполнен, реестр пуст) → 200 APPROVED",
          st == 200 and (body.get("data") or {}).get("status") == "APPROVED",
          f"st={st} body={str(body)[:140]}")

    print("\n▶ E7. Отказ ворот не меняет аудит-след переходов")
    trans = db_q(db_path, """
        SELECT COUNT(*) FROM audit_logs
        WHERE entity_type='act' AND entity_id=? AND action='TRANSITION'""",
                 (act1["id"],))[0][0]
    check("E7. У отклонённого акта только SUBMIT-переход (1)",
          trans == 1, f"transitions={trans}")


if __name__ == "__main__":
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_SMOKE_HEALTH"] = mc.health
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api  # noqa: E402
            api = Api()
            register(api, f"owner-{TAG.lower()}@w1.example.com", f"{TAG}-org")
            run_suite(api, mc.db_path)
    else:
        from smoke_common import Api  # noqa: E402
        api = Api()
        register(api, f"owner-{TAG.lower()}@w1.example.com", f"{TAG}-org")
        run_suite(api, MC_DB)

    print(f"\n=== W1 equipment acts: {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASS ===")
    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    print("W1 EQUIPMENT ACTS ALL PASS")
