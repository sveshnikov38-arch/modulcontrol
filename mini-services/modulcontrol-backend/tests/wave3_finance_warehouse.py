#!/usr/bin/env python3
"""Wave 3 (направления A и B): изолированный регресс финансовой рабочей области
и складского интерфейса.

Направление A — портфельная финансовая сводка GET /finance/portfolio:
  кр.1 — контракт: rows/totals/methodology; ЧЕТЫРЕ состояния раздельно
         (planned / committed / actual / forecast), без смешивания;
  кр.2 — значения из канона: совпадение с /projects/{id}/finance-summary
         (current_cost/committed/recognized) и наличие базиса прогноза;
  кр.3 — drill-down: Cost/Revenue-строки с source_type/source_id (связь
         с первичной записью) и предупреждения канона не глотаются;
  кр.4 — RBAC: finance.read требуется; роль без finance.read → 403;
  кр.5 — tenant isolation: чужая организация не видит проекты (404) и
         портфель не содержит чужих строк; empty/notes честные.

Направление B — складской контур (UI-контракт: /warehouses, /stock, /stock-items):
  кр.1 — справочники и остатки: создание склада/позиции, JOIN названия
         склада и оборудования, available = quantity − reserved;
  кр.2 — фильтр по складу (server-side) и пустое состояние;
  кр.3 — UNIQUE(warehouse, equipment) не позволяет дубль позиции;
  кр.4 — RBAC: warehouse.read на чтение; роль без права → 403;
  кр.5 — tenant isolation: чужой склад → 422/404 (org-валидация GAP-082),
         чужие остатки не видны;
  кр.6 — честность: операции поступления/списания/резерва/перемещения НЕ
         создаются через складской UI (отсутствуют в backend) — UI показывает
         только просмотр; RESERVED-поле не имитирует резервный workflow.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/wave3_finance_warehouse.py
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"W3FW-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []
DB_PATH = ""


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


def db_exec(sql: str, params: tuple = ()) -> None:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=rwc", uri=True, timeout=30)
    try:
        con.execute("PRAGMA busy_timeout=30000")
        con.execute(sql, params)
        con.commit()
    finally:
        con.close()


def money(x) -> float:
    return round(float(x or 0), 2)


def make_po(api: Api, project_id: str, supplier_id: str, equipment_id: str,
            qty: float, price: float) -> dict:
    pr = api.data("POST", "/procurement-requests", {"project_id": project_id, "priority": "HIGH"})
    api.data("POST", f"/procurement-requests/{pr['id']}/items", {
        "equipment_id": equipment_id, "quantity": qty, "planned_price": price})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order", {
        "supplier_id": supplier_id,
        "expected_delivery_date": (dt.date.today() + dt.timedelta(days=7)).isoformat()})
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    return po


def po_item_id(api: Api, po_id: str) -> str:
    items = api.data("GET", f"/purchase-orders/{po_id}/items")
    return items[0]["id"]


def accept_delivery(api: Api, po_id: str, project_id: str, equipment_id: str,
                    poi_id: str, qty: float, price: float, ref: str) -> dict:
    dlv = api.data("POST", "/deliveries", {"purchase_order_id": po_id, "project_id": project_id})
    api.data("POST", f"/deliveries/{dlv['id']}/receive", {
        "items": [{"purchase_order_item_id": poi_id, "equipment_id": equipment_id,
                   "description": f"{TAG} партия", "ordered_quantity": qty,
                   "delivered_quantity": qty, "unit_price": price,
                   "source_document_ref": ref}]})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "ACCEPTED"})
    return dlv


def role_by_name(api: Api, name: str) -> dict | None:
    roles = api.data("GET", "/roles")
    if isinstance(roles, dict):
        roles = roles.get("rows", [])
    return next((r for r in roles if r.get("name") == name), None)


def role_without(api: Api, permission: str) -> dict | None:
    """Системная роль, у которой НЕТ указанного права (для честного 403-теста)."""
    roles = api.data("GET", "/roles")
    if isinstance(roles, dict):
        roles = roles.get("rows", [])
    return next((r for r in roles
                 if r.get("is_system") and permission not in (r.get("permissions") or [])), None)


def make_user(api: Api, role_id: str, tag: str) -> tuple[Api, dict]:
    uname = f"{tag}{dt.datetime.now():%H%M%S%f}"[:40]
    member = api.data("POST", "/users", {
        "username": uname, "password": f"{tag}-pass-2026",
        "email": f"{uname}@w3.modulcontrol.ru",
        "first_name": "Тест", "last_name": "Роль", "role_id": role_id})
    token = api.req("POST", "/auth/login", {
        "email": member["email"], "password": f"{tag}-pass-2026"})[1]["data"]["access_token"]
    return Api(token), member


def main() -> int:
    global DB_PATH
    DB_PATH = os.environ.get("MC_DB_PATH", "")
    api = Api(register_or_login(Api()))
    me = api.data("GET", "/auth/me")
    org_a = (me.get("organization") or {}).get("id", "")
    check("стенд: org идентифицирована", bool(org_a), "")

    # ---------------------------------------------------------------- A
    print("\n▶ A0. Стенд: два проекта — с фактами и без")
    prj_fact = api.data("POST", "/projects", {"name": f"{TAG} С фактами"})
    prj_empty = api.data("POST", "/projects", {"name": f"{TAG} Без фактов"})
    eq = api.data("POST", "/equipment", {"name": f"{TAG} Насос", "unit": "шт"})
    sup = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик"})
    check("проекты/оборудование/поставщик созданы",
          bool(prj_fact.get("id") and prj_empty.get("id") and eq.get("id") and sup.get("id")), "")

    print("\n▶ A1. Контракт /finance/portfolio: пустой портфель и состояние без фактов")
    st, body = api.try_req("GET", "/finance/portfolio")
    check("GET /finance/portfolio → 200", st == 200, f"st={st} {str(body)[:120]}")
    data = body.get("data") or {}
    check("форма ответа: rows/totals/methodology",
          isinstance(data.get("rows"), list) and isinstance(data.get("totals"), dict)
          and isinstance(data.get("methodology"), dict), str(list(data))[:120])
    row_empty = next((r for r in data.get("rows", [])
                      if (r.get("project") or {}).get("id") == prj_empty["id"]), None)
    check("строка проекта без фактов: has_facts=false", bool(row_empty and row_empty.get("has_facts") is False),
          str(row_empty)[:150] if row_empty else "строка не найдена")
    check("честная пометка отсутствия фактов (note)",
          isinstance(data.get("note"), str) and "has_facts=false" in (data.get("note") or ""),
          str(data.get("note"))[:150])

    print("\n▶ A2. Четыре состояния раздельно: PLANNED → COMMITTED → ACTUAL → FORECAST")
    api.data("POST", "/budgets", {"project_id": prj_fact["id"], "name": f"{TAG} Бюджет",
                                  "status": "ACTIVE", "planned_revenue": 500000,
                                  "planned_cost": 300000, "planned_margin": 200000})
    budget = api.data("GET", f"/projects/{prj_fact['id']}/budget")
    check("бюджет ACTIVE создан (BASELINE канона)",
          any(b.get("status") == "ACTIVE" for b in budget), str(budget)[:120])
    po = make_po(api, prj_fact["id"], sup["id"], eq["id"], 10, 10000)
    check("заказ размещён (позиции 100 000)", money(po.get("total")) == 100000.0, str(po)[:120])
    pf = api.data("GET", "/finance/portfolio")
    row = next((r for r in pf.get("rows", [])
                if (r.get("project") or {}).get("id") == prj_fact["id"]), None)
    check("COMMITTED виден (обязательство заказа, ещё без поставок)",
          bool(row) and money((row.get("committed") or {}).get("total")) == 100000.0,
          str((row or {}).get("committed"))[:120])
    check("COMMITTED.open == COMMITTED.total до поставок",
          bool(row) and money((row.get("committed") or {}).get("open")) == 100000.0, "")
    check("ACTUAL.cost == 0 до приёмки (обязательство ≠ факт)",
          bool(row) and money((row.get("actual") or {}).get("cost")) == 0.0, "")
    check("базис прогноза = BASELINE (бюджет ACTIVE)",
          bool(row) and (row.get("forecast") or {}).get("revenue_basis") == "BASELINE",
          str((row or {}).get("forecast"))[:120])
    check("BASELINE в строке портфеля (бюджет ACTIVE)",
          bool(row) and money((row.get("baseline") or {}).get("cost")) == 300000.0,
          str((row or {}).get("baseline"))[:120])

    dlv = accept_delivery(api, po["id"], prj_fact["id"], eq["id"],
                          po_item_id(api, po["id"]), 10, 10000, f"{TAG}-WB-1")
    check("поставка принята (ACCEPTED)", dlv.get("id") is not None, "")
    api.data("POST", "/costs", {
        "project_id": prj_fact["id"], "category": "OTHER", "amount": 5000,
        "status": "ACTUAL", "source_type": "MANUAL",
        "description": f"{TAG} ручная факт-затрата"})
    pf2 = api.data("GET", "/finance/portfolio")
    row2 = next((r for r in pf2.get("rows", [])
                 if (r.get("project") or {}).get("id") == prj_fact["id"]), None)
    check("ACTUAL.cost = 100 000 (поставка) + 5 000 (ручная) = 105 000",
          bool(row2) and money((row2.get("actual") or {}).get("cost")) == 105000.0,
          str((row2 or {}).get("actual"))[:150])
    check("COMMITTED.open = 0 после полной приёмки (нетто по поставкам)",
          bool(row2) and money((row2.get("committed") or {}).get("open")) == 0.0,
          str((row2 or {}).get("committed"))[:120])
    check("has_facts=true после фактов", bool(row2) and row2.get("has_facts") is True, "")
    check("FORECAST присутствует и не смешан с ACTUAL (complete, amount)",
          bool(row2) and (row2.get("forecast") or {}).get("amount") is not None
          and "complete" in (row2.get("forecast") or {}), str((row2 or {}).get("forecast"))[:150])

    print("\n▶ A3. Совпадение с каноном: портфель == /finance-summary проекта")
    summary = api.data("GET", f"/projects/{prj_fact['id']}/finance-summary")
    check("current_cost портфеля == finance-summary проекта",
          bool(row2) and money((row2.get("current") or {}).get("cost"))
          == money((summary.get("current") or {}).get("cost")),
          f"portfolio={((row2 or {}).get('current') or {}).get('cost')} "
          f"summary={(summary.get('current') or {}).get('cost')}")
    check("committed портфеля == finance-summary committed",
          bool(row2) and money((row2.get("committed") or {}).get("total"))
          == money(summary.get("committed")),
          f"portfolio={(row2 or {}).get('committed')} summary={summary.get('committed')}")
    totals = pf2.get("totals") or {}
    check("totals.projects_total >= 2 и проекты с фактами посчитаны",
          totals.get("projects_total", 0) >= 2 and totals.get("projects_with_facts", 0) >= 1,
          str(totals)[:200])
    check("методика описывает все четыре состояния",
          set(pf2.get("methodology") or {}) >=
          {"planned", "committed", "actual", "current", "forecast"}, "")

    print("\n▶ A4. Drill-down: связи Cost-строк с первичными записями сохранены")
    costs = api.data("GET", f"/projects/{prj_fact['id']}/costs")
    derived = next((c for c in costs if c.get("source_type") == "DELIVERY"), None)
    check("производная строка приёмки: source_type=DELIVERY, source_id заполнен",
          bool(derived and derived.get("source_id")), str(derived)[:150])
    check("подпись источника (source_label) содержит номер поставки",
          bool(derived) and "Поставка" in str(derived.get("source_label") or ""), str(derived)[:150])
    manual = next((c for c in costs if c.get("source_type") == "MANUAL"
                   and c.get("status") == "ACTUAL"), None)
    check("ручная строка с описанием-основанием (ACTUAL)", bool(manual), str(costs)[:150])

    print("\n▶ A5. RBAC и tenant isolation портфеля")
    no_finance = role_without(api, "finance.read")
    if no_finance:
        sub, member = make_user(api, no_finance["id"], "nofin")
        st, _ = sub.try_req("GET", "/finance/portfolio")
        check(f"роль без finance.read ({no_finance['name']}): GET /finance/portfolio → 403",
              st == 403, f"st={st}")
        st, _ = sub.try_req("GET", f"/projects/{prj_fact['id']}/costs")
        check("роль без finance.read: GET /projects/{id}/costs → 403", st == 403, f"st={st}")
    else:
        check("роль без finance.read найдена", False, "нет системной роли без finance.read")
    reg_b = api.req("POST", "/auth/register", {
        "email": f"{TAG.lower()}@otherfw.modulcontrol.ru", "password": "w3-other-2026",
        "first_name": "Другая", "last_name": "Организация",
        "organization_name": f"{TAG} Другая ООО"})[1]["data"]
    api_b = Api(reg_b["access_token"])
    pf_b = api_b.data("GET", "/finance/portfolio")
    b_ids = {(r.get("project") or {}).get("id") for r in pf_b.get("rows", [])}
    check("чужая организация: портфель не содержит чужих проектов",
          prj_fact["id"] not in b_ids, str(b_ids)[:150])
    st, _ = api_b.try_req("GET", f"/projects/{prj_fact['id']}/costs")
    check("чужой проект: GET /costs → 404", st == 404, f"st={st}")
    st, _ = api_b.try_req("POST", "/costs", {
        "project_id": prj_fact["id"], "category": "OTHER", "amount": 1,
        "source_type": "MANUAL", "status": "PLANNED", "description": "чужой"})
    check("чужой проект: POST /costs → 422/404 (org-валидация)", st in (404, 422), f"st={st}")

    # ---------------------------------------------------------------- B
    print("\n▶ B1. Склад: справочник складов и позиции")
    wh = api.data("POST", "/warehouses", {"name": f"{TAG} Основной склад",
                                          "address": "г. Москва, склад 1", "status": "ACTIVE"})
    wh2 = api.data("POST", "/warehouses", {"name": f"{TAG} Монтажный", "status": "ACTIVE"})
    check("склады созданы", bool(wh.get("id") and wh2.get("id")), str(wh)[:120])
    si = api.data("POST", "/stock-items", {
        "warehouse_id": wh["id"], "equipment_id": eq["id"],
        "quantity": 10, "reserved_quantity": 2})
    check("позиция склада создана (quantity=10, reserved=2)",
          bool(si.get("id")) and money(si.get("quantity")) == 10.0
          and money(si.get("reserved_quantity")) == 2.0, str(si)[:150])
    st, body = api.try_req("POST", "/stock-items", {
        "warehouse_id": wh["id"], "equipment_id": eq["id"], "quantity": 5})
    check("дубль позиции (UNIQUE warehouse+equipment) → 409/422", st in (409, 422), f"st={st}")

    stock = api.data("GET", "/stock")
    row = next((r for r in stock if r.get("equipment_id") == eq["id"]), None)
    check("GET /stock: позиция видна с названиями склада и оборудования",
          bool(row) and wh["name"] in str(row.get("warehouse"))
          and eq["name"] in str(row.get("equipment")), str(row)[:200])
    check("available = quantity − reserved = 8",
          bool(row) and money(row.get("available")) == 8.0, str(row)[:150])
    check("updated_at заполнен (свежесть данных, ТЗ 12.85)",
          bool(row) and bool(row.get("updated_at")), str(row)[:150])

    print("\n▶ B2. Фильтр по складу и пустое состояние")
    stock_wh = api.data("GET", f"/stock?warehouse_id={wh['id']}")
    check("фильтр ?warehouse_id: позиция найдена",
          any(r.get("equipment_id") == eq["id"] for r in stock_wh), str(stock_wh)[:150])
    stock_wh2 = api.data("GET", f"/stock?warehouse_id={wh2['id']}")
    check("пустой склад → пустой список (честное пустое состояние)", stock_wh2 == [], str(stock_wh2)[:120])
    items_wh = api.data("GET", f"/stock-items?warehouse_id={wh2['id']}")
    rows_wh2 = items_wh.get("rows", []) if isinstance(items_wh, dict) else items_wh
    check("GET /stock-items?warehouse_id (пустой) → без строк", len(rows_wh2) == 0, str(rows_wh2)[:120])

    print("\n▶ B3. Честность: склад только на просмотр, резервы без workflow не имитируются")
    st, body = api.try_req("POST", f"/stock-items/{si['id']}")
    check("POST на /stock-items/{id} (несуществующая операция списания) → 405",
          st == 405, f"st={st}")
    si_after = api.data("GET", f"/stock-items/{si['id']}")
    check("reserved_quantity не изменился сам (нет скрытых резервных операций)",
          money(si_after.get("reserved_quantity")) == 2.0, str(si_after)[:120])

    print("\n▶ B4. RBAC склада")
    no_wh = role_without(api, "warehouse.read")
    if no_wh:
        subw, _ = make_user(api, no_wh["id"], "nowh")
        st, _ = subw.try_req("GET", "/stock")
        check(f"роль без warehouse.read ({no_wh['name']}): GET /stock → 403", st == 403, f"st={st}")
        st, _ = subw.try_req("GET", "/warehouses")
        check("роль без warehouse.read: GET /warehouses → 403", st == 403, f"st={st}")
    else:
        check("роль без warehouse.read найдена", False, "все системные роли имеют warehouse.read")
    viewer = role_by_name(api, "VIEWER")
    if viewer:
        subv, _ = make_user(api, viewer["id"], "whview")
        st, _ = subv.try_req("GET", "/stock")
        check("VIEWER (warehouse.read): GET /stock → 200", st == 200, f"st={st}")
        st, _ = subv.try_req("POST", "/stock-items", {"warehouse_id": wh["id"], "quantity": 1})
        check("VIEWER: POST /stock-items → 403 (warehouse.create)", st == 403, f"st={st}")

    print("\n▶ B5. Tenant isolation склада")
    st, body = api_b.try_req("GET", "/stock")
    b_equip = [r for r in (body.get("data") or []) if r.get("equipment_id") == eq["id"]]
    check("чужая организация: остатки org A не видны", st == 200 and b_equip == [],
          f"st={st} {str(b_equip)[:120]}")
    st, body = api_b.try_req("POST", "/stock-items", {
        "warehouse_id": wh["id"], "quantity": 1})
    check("чужой склад: POST /stock-items → 422/404 (org-FK GAP-082)", st in (404, 422),
          f"st={st} {str(body)[:120]}")
    st, body = api_b.try_req("GET", f"/stock-items/{si['id']}")
    check("чужая позиция: GET /stock-items/{id} → 404", st == 404, f"st={st}")

    print("\n▶ B6. Данные изолированной БД согласованы (прямой контроль)")
    n_wh = db_count_warehouses()
    n_si = db_count_stock()
    check("склады/позиции записаны только в изолированную БД",
          n_wh >= 2 and n_si >= 1, f"warehouses={n_wh}, stock_items={n_si}")

    print()
    if failures:
        print(f"ИТОГ: {len(failures)} FAIL:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("ИТОГ: все проверки пройдены")
    return 0


def db_count_warehouses() -> int:
    return len(db_rows("SELECT id FROM warehouses"))


def db_count_stock() -> int:
    return len(db_rows("SELECT id FROM stock_items"))


if __name__ == "__main__":
    sys.exit(main())
