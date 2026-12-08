#!/usr/bin/env python3
"""REGRESSION W13-7 (D-PO-PRICE): цены закупки не теряются на UI-пути
заявка → заказ (финансовый канон «обязательства» — D-10).

Дефект, найденный сквозной приёмкой W13-E2E-20261108:
  заявка, созданная из «Потребности проекта» через UI, не несла planned_price →
  place-order без предложения поставщика создавал PO с нулевыми ценами →
  обязательства канона (committed, basis=POSITIONS) = 0 → финансовый
  результат закрытия необъясним.

Контракт (ТЗ 30-31 ч.2, D-5/D-10):
  1. planned_price заявки = fallback цены заказа; источник цен заказа:
     предложение поставщика > planned_price заявки (price_source в ответе).
  2. PO.total = Σ(unit_price × quantity) позиций; PO-позиции получают цену.
  3. Заявка с planned_price → PO с ненулевыми ценами даже без КП поставщика.
  4. Ценовое источник честен: price_source=request_planned_price.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_pr_planned_price_w13_7.py
"""
from __future__ import annotations

import datetime as dt
import os
import sys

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

TAG = "W13E2E"
TODAY = dt.date.today().isoformat()
failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def main() -> int:
    api = Api(register_or_login(Api()))
    suffix = dt.datetime.now().strftime("%H%M%S%f")

    print("\n▶ 0. Подготовка: клиент → оборудование с ценой → поставщик → проект")
    client = api.data("POST", "/clients", {"name": f"{TAG} Клиент {suffix}"})
    equipment = api.data("POST", "/equipment", {
        "name": f"{TAG} Преобразователь {suffix}", "part_number": f"W13-7-{suffix}",
        "category": "ELECTRICAL", "default_price": 145000})
    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик {suffix}"})
    prj = api.data("POST", "/projects", {"name": f"{TAG} Проект {suffix}",
                                         "number": f"W13-7-{suffix}", "client_id": client["id"]})

    print("\n▶ 1. Заявка с плановой ценой (как из UI-потребности, W13-7 фикс)")
    pr = api.data("POST", "/procurement-requests", {"project_id": prj["id"]})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": equipment["id"], "quantity": 3, "planned_price": 145000})
    items = api.data("GET", f"/procurement-requests/{pr['id']}/items")
    row = next((i for i in items if i["equipment_id"] == equipment["id"]), None)
    check("позиция заявки хранит planned_price",
          row is not None and float(row.get("planned_price") or 0) == 145000.0,
          f"planned_price={row and row.get('planned_price')}")

    print("\n▶ 2. Согласование заявки → place-order БЕЗ предложения поставщика")
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    placed = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                      {"supplier_id": supplier["id"]})
    check("price_source = request_planned_price (честный источник)",
          placed.get("price_source") == "request_planned_price",
          f"price_source={placed.get('price_source')}")
    check("PO.total = Σ(unit_price × qty) = 435 000", float(placed.get("total") or 0) == 435000.0,
          f"total={placed.get('total')}")

    print("\n▶ 3. Позиции заказа несут цены — обязательства канона не нулевые")
    po_items = api.data("GET", f"/purchase-orders/{placed['id']}/items")
    pi = next((i for i in po_items if i["equipment_id"] == equipment["id"]), None)
    check("позиция PO имеет unit_price=145000",
          pi is not None and float(pi.get("unit_price") or 0) == 145000.0,
          f"unit_price={pi and pi.get('unit_price')}")
    total_check = api.data("GET", f"/purchase-orders/{placed['id']}/total-check")
    check("total-check: items_total=435000, mismatch=false",
          float(total_check.get("items_total") or 0) == 435000.0
          and total_check.get("total_mismatch") is False,
          f"items_total={total_check.get('items_total')}, mismatch={total_check.get('total_mismatch')}")

    print("\n▶ 4. Отрицательный контроль: заявка без planned_price → заказ по нулям (легально, задокументировано)")
    pr2 = api.data("POST", "/procurement-requests", {"project_id": prj["id"]})
    api.data("POST", f"/procurement-requests/{pr2['id']}/items",
             {"equipment_id": equipment["id"], "quantity": 1})
    api.data("PATCH", f"/procurement-requests/{pr2['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr2['id']}", {"status": "APPROVED"})
    placed2 = api.data("POST", f"/procurement-requests/{pr2['id']}/place-order",
                       {"supplier_id": supplier["id"]})
    check("без цены заказ = 0 (задокументированное поведение, UI предупреждает)",
          float(placed2.get("total") or 0) == 0.0, f"total={placed2.get('total')}")

    print()
    if failures:
        print(f"W13-7 REGRESSION: {len(failures)} FAIL")
        for f in failures:
            print("  -", f)
        return 1
    print("W13-7 REGRESSION: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
