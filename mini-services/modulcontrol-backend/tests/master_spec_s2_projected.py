#!/usr/bin/env python3
"""MASTER SPEC S2 — PROJECTED как полноценное финансовое измерение (группа B).

Новый промпт §6.1: однозначная семантика PLANNED/COMMITTED/ACTUAL/PROJECTED,
«каждый финансовый показатель должен иметь понятное происхождение»;
§6.2: изменения объёма → актуальный прогноз. Решение P1-4 сохраняется:
PROJECTED не смешивается с ACTUAL — проекция строится из фактического расчёта
системы (последний Change Impact прогон), всегда со ссылкой на источник.

Изолированный контур (FINAL HARDENING §5). Фиксируется:
  A. Без прогонов анализа — projected.available=False с честной причиной
     (без выдуманных чисел).
  B. CR X 10→14 + analyze (Δcost=4000) → /finance-summary:
     projected.available=True, projected_cost = current_cost + delta_cost,
     источники (run_id/change_request_id), revenue_delta остаётся UNKNOWN,
     ACTUAL не изменился (нет смешивания).
"""
from __future__ import annotations

import datetime as dt
import os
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

TAG = f"MS2-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def register(api, email: str, org: str) -> None:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "ms2-pass-1", "first_name": "MS2",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "ms2-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"


def summary(api, project_id: str) -> dict:
    return api.data("GET", f"/projects/{project_id}/finance-summary")


def run_suite(api, db_path: str) -> None:
    eq = api.data("POST", "/equipment", {"name": f"{TAG} Позиция X", "unit": "шт"})
    prj = api.data("POST", "/projects", {"name": f"Проект MS2 {TAG}", "planned_revenue": 20000})
    spec = api.data("POST", "/specifications", {"project_id": prj["id"], "name": f"{TAG} Спека"})
    ver1 = api.data("POST", f"/projects/{prj['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": "X", "equipment_id": eq["id"], "quantity": 10,
                   "unit": "шт", "unit_price": 1000}]})
    api.data("POST", f"/specification-versions/{ver1['version_id']}/approve")
    spec_item = api.data("GET", f"/specifications/{ver1['version_id']}/items")[0]

    print("\n▶ A. PROJECTED без фактов — честный отказ")
    s0 = summary(api, prj["id"])
    p0 = s0.get("projected") or {}
    check("A1. projected.available=False без прогонов анализа",
          p0.get("available") is False, f"projected={p0}")
    check("A2. Без выдуманных чисел (все значения None/текст)",
          all(v is None or isinstance(v, (str, bool)) for k, v in p0.items()
              if k not in ("semantics", "basis", "available")),
          f"projected={p0}")

    print("\n▶ B. PROJECTED из фактического impact-прогона")
    cr = api.data("POST", "/change-requests", {
        "project_id": prj["id"], "type": "QUANTITY", "title": f"{TAG} X: 10 → 14"})
    api.data("POST", f"/changes/{cr['id']}/items", {
        "entity_type": "specification_item", "entity_id": spec_item["id"],
        "field_name": "quantity",
        "old_value": {"quantity": 10}, "new_value": {"quantity": 14},
        "reason": "доп. объём"})
    an = api.data("POST", f"/changes/{cr['id']}/analyze", {"auto_issues": False})
    delta_cost = an["totals"]["delta_cost"]
    check("B1. Impact-прогон дал Δcost=4000", abs(float(delta_cost or 0) - 4000.0) < 0.01,
          f"delta_cost={delta_cost}")

    s1 = summary(api, prj["id"])
    p1 = s1.get("projected") or {}
    current_cost = float(s1["current"]["cost"])
    check("B2. projected.available=True после анализа",
          p1.get("available") is True, f"projected={str(p1)[:200]}")
    check("B3. projected_cost = current_cost + delta_cost (0 + 4000)",
          abs(float(p1.get("projected_cost") or 0) - (current_cost + 4000.0)) < 0.01,
          f"projected_cost={p1.get('projected_cost')} current={current_cost}")
    check("B4. Источник указан (run_id + change_request_id)",
          bool(p1.get("run_id")) and p1.get("change_request_id") == cr["id"],
          f"run={p1.get('run_id')} cr={p1.get('change_request_id')}")
    check("B5. Прогноз выручки — честный UNKNOWN (не смешивается с ACTUAL)",
          p1.get("revenue_delta") is None and float(s1["actual"]["revenue"]) == 0.0,
          f"revenue_delta={p1.get('revenue_delta')}")
    check("B6. ACTUAL/PLANNED не изменились проекцией (P1-4)",
          float(s1["actual"]["cost"]) == 0.0 and float(s1["planned"]["revenue"]) == 20000.0,
          f"actual.cost={s1['actual']['cost']} planned={s1['planned']['revenue']}")


if __name__ == "__main__":
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_SMOKE_HEALTH"] = mc.health
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api  # noqa: E402
            api = Api()
            register(api, f"owner-{TAG.lower()}@ms2.example.com", f"{TAG}-org")
            run_suite(api, mc.db_path)
    else:
        from smoke_common import Api  # noqa: E402
        api = Api()
        register(api, f"owner-{TAG.lower()}@ms2.example.com", f"{TAG}-org")
        run_suite(api, MC_DB)

    print(f"\n=== MS2 S2: {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASS ===")
    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    print("MS2 S2 ALL PASS")
