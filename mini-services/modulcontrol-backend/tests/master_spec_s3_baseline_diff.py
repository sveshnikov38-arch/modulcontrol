#!/usr/bin/env python3
"""MASTER SPEC S3 — baseline vs current как расчёт первого класса (группа D).

Новый промпт §8.2: показывать разницу между согласованным состоянием и текущим,
с влиянием на количество/стоимость/потребность; §8.1: baseline не изменяется
незаметно. Решение о SUPERSEDED для версий спецификации НЕ принимается осознанно:
модель не предусматривает статус, а исторические APPROVED-версии — основа
трассировки initial-vs-current (FINALIZATION §5) и детекции конфликтов (W29).

Изолированный контур (FINAL HARDENING §5). Фиксируется:
  A. Без утверждённого baseline → 422 (сравнивать не с чем).
  B. Согласованный проект: все строки UNCHANGED, сделка delta=0.
  C. CR X 10→14 → apply: INCREASED +4; открытых CR нет после IMPLEMENTED.
  D. Новая версия с добавленной позицией → ADDED; lines_summary.changed.
  E. Baseline-immutable: повторное чтение не меняет baseline (id/снимок).
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)
if STANDALONE:
    from isolated_backend import isolated_backend  # noqa: E402

TAG = f"MS3-{dt.datetime.now():%H%M%S%f}"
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
        "email": email, "password": "ms3-pass-1", "first_name": "MS3",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "ms3-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"


def run_suite(api, db_path: str) -> None:
    print("\n▶ A. Без baseline — честный отказ")
    prj0 = api.data("POST", "/projects", {"name": f"Проект MS3-0 {TAG}", "planned_revenue": 5000})
    st, body = api.try_req("GET", f"/projects/{prj0['id']}/baseline-vs-current")
    check("A1. baseline-vs-current без baseline → 422", st == 422, f"status={st}")

    print("\n▶ B. Согласованный проект: UNCHANGED")
    eq = api.data("POST", "/equipment", {"name": f"{TAG} X", "unit": "шт"})
    prj = api.data("POST", "/projects", {"name": f"Проект MS3 {TAG}", "planned_revenue": 20000})
    spec = api.data("POST", "/specifications", {"project_id": prj["id"], "name": f"{TAG} Спека"})
    ver1 = api.data("POST", f"/projects/{prj['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": "X", "equipment_id": eq["id"], "quantity": 10,
                   "unit": "шт", "unit_price": 1000}]})
    api.data("POST", f"/specification-versions/{ver1['version_id']}/approve")
    spec_item = api.data("GET", f"/specifications/{ver1['version_id']}/items")[0]
    api.data("POST", f"/projects/{prj['id']}/baselines", {"notes": f"{TAG} baseline"})
    bl = api.data("GET", f"/projects/{prj['id']}/baselines")[0]
    api.data("POST", f"/baselines/{bl['id']}/approve", {})

    d0 = api.data("GET", f"/projects/{prj['id']}/baseline-vs-current")
    check("B1. Baseline v1 в ответе", d0["baseline"]["version_number"] == 1, str(d0["baseline"]))
    check("B2. Строка X UNCHANGED (baseline 10 == current 10)",
          len(d0["lines"]) == 1 and d0["lines"][0]["status"] == "UNCHANGED"
          and d0["lines"][0]["baseline_qty"] == 10.0 and d0["lines"][0]["current_qty"] == 10.0,
          f"lines={d0['lines']}")
    check("B3. Сделка delta=0 (20 000 = 20 000)",
          d0["deal"]["baseline_value"] == 20000.0 and d0["deal"]["delta"] == 0.0,
          f"deal={d0['deal']}")
    check("B4. Честные ограничения указаны (сроки/маржа не выдуманы)",
          bool(d0.get("limitations")), f"limitations={d0.get('limitations')}")

    print("\n▶ C. CR X 10→14 → apply: INCREASED, открытых CR нет")
    cr = api.data("POST", "/change-requests", {
        "project_id": prj["id"], "type": "QUANTITY", "title": f"{TAG} X: 10 → 14"})
    api.data("POST", f"/changes/{cr['id']}/items", {
        "entity_type": "specification_item", "entity_id": spec_item["id"],
        "field_name": "quantity",
        "old_value": {"quantity": 10}, "new_value": {"quantity": 14},
        "reason": "доп. объём"})
    api.data("POST", f"/changes/{cr['id']}/submit", {})
    # W2-4: решение — через Approval Engine (прямое approve заблокировано при
    # активной заявке): находим заявку CR и утверждаем её
    approvals = api.data("GET", f"/approval-requests?entity_type=change_request&entity_id={cr['id']}")
    arows = approvals if isinstance(approvals, list) else (approvals.get("items") or approvals.get("data") or [])
    approval_id = arows[0]["id"]
    api.data("POST", f"/approval-requests/{approval_id}/approve", {"decision": "APPROVE"})
    api.data("POST", f"/changes/{cr['id']}/apply", {})
    d1 = api.data("GET", f"/projects/{prj['id']}/baseline-vs-current")
    x1 = next(l for l in d1["lines"] if l["equipment_id"] == eq["id"])
    check("C1. Строка X INCREASED +4 (baseline 10 vs current 14)",
          x1["status"] == "INCREASED" and x1["qty_delta"] == 4.0, f"line={x1}")
    check("C2. lines_summary.changed=1", d1["lines_summary"]["changed"] == 1,
          f"summary={d1['lines_summary']}")
    check("C3. Открытых CR нет после IMPLEMENTED", d1["open_changes"] == [],
          f"open={d1['open_changes']}")

    print("\n▶ D. ADDED-строка через новую версию")
    ver2 = api.data("POST", f"/projects/{prj['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": "X", "equipment_id": eq["id"], "quantity": 14,
                   "unit": "шт", "unit_price": 1000},
                  {"name": "Y", "equipment_id": None, "quantity": 2, "unit": "шт",
                   "unit_price": 500}]})
    # Y без equipment_id не свяжется по equipment_id — добавляем связываемую позицию
    eq_y = api.data("POST", "/equipment", {"name": f"{TAG} Y", "unit": "шт"})
    ver3 = api.data("POST", f"/projects/{prj['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": "X", "equipment_id": eq["id"], "quantity": 14,
                   "unit": "шт", "unit_price": 1000},
                  {"name": "Y", "equipment_id": eq_y["id"], "quantity": 2,
                   "unit": "шт", "unit_price": 500}]})
    api.data("POST", f"/specification-versions/{ver3['version_id']}/approve")
    d2 = api.data("GET", f"/projects/{prj['id']}/baseline-vs-current")
    added = [l for l in d2["lines"] if l["status"] == "ADDED"]
    check("D1. Новая позиция Y → ADDED (baseline её не содержит)",
          len(added) == 1 and added[0]["name"] == "Y" and added[0]["baseline_qty"] is None,
          f"added={added}")
    check("D2. X по-прежнему INCREASED, Y ADDED → changed=2",
          d2["lines_summary"]["changed"] == 2, f"summary={d2['lines_summary']}")

    print("\n▶ E. Baseline неизменен (immutable)")
    bl_after = db_q(db_path, "SELECT id, version_number, status FROM project_baselines WHERE project_id=?",
                    (prj["id"],))
    snap_now = db_q(db_path, "SELECT COUNT(*) FROM project_baseline_items WHERE baseline_id=?",
                    (bl["id"],))[0][0]
    check("E1. Ровно один APPROVED baseline, id не изменился",
          [b for b in bl_after if b[2] == "APPROVED"] == [(bl["id"], 1, "APPROVED")],
          f"baselines={bl_after}")
    api.data("GET", f"/projects/{prj['id']}/baseline-vs-current")
    snap_after = db_q(db_path, "SELECT COUNT(*) FROM project_baseline_items WHERE baseline_id=?",
                      (bl["id"],))[0][0]
    check("E2. Снимок baseline не растёт от чтений (immutable)",
          snap_now == snap_after, f"{snap_now} vs {snap_after}")


if __name__ == "__main__":
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_SMOKE_HEALTH"] = mc.health
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api  # noqa: E402
            api = Api()
            register(api, f"owner-{TAG.lower()}@ms3.example.com", f"{TAG}-org")
            run_suite(api, mc.db_path)
    else:
        from smoke_common import Api  # noqa: E402
        api = Api()
        register(api, f"owner-{TAG.lower()}@ms3.example.com", f"{TAG}-org")
        run_suite(api, MC_DB)

    print(f"\n=== MS3 S3: {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASS ===")
    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    print("MS3 S3 ALL PASS")
