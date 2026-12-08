#!/usr/bin/env python3
"""Целевые тесты C-8 (roadmap C-8 остаток / GAP-015, REQ-068/REQ-212):
сквозной расчётный trace финансовых значений (Margin Waterfall).

Доказываемые критерии GAP-015 (дорожная карта C-8, независимая часть —
без политики В8):

  1. Каждый шаг waterfall несёт источники слагаемых (sources[]:
     source_type/source_id/label/amount/status ACTUAL|COMMITTED) — ТЗ 15
     «Доказательства», 10.84 Calculation Trace: пользователь видит не только
     итог, но и расчёт с первоисточниками (кр.1).
  2. Сходимость: Σ шагов = канонические затраты (current_cost) и
     базис − Σ шагов = итог (кр.2). Доказывается на живом кейсе дефекта:
     PO 2000 + принятая поставка 2400 (перекрытие) + ручная ACTUAL — до C-8
     Σ by_category давала 12 400 ≠ 14 400 (покрытая часть терялась).
  3. Поверхности согласованы: /margin.cost == Σ шагов waterfall ==
     current_cost канона (кр.3).
  4. FACT/CALCULATED/FORECAST маркировка: composition ACTUAL|COMMITTED и
     value_kind на каждом шаге, result — kind PROJECT_FORECAST_MARGIN с
     basis=PLANNED_REVENUE (кр.4).

Границы среза (решения владельца): политика В8 (override
RESOLVED_BY_USER → authoritative, evidence-гейт для resolve критических
Issue сверх обязательного обоснования, reconcile-гейт закрытия) — НЕ
реализуется; тест фиксирует защитный контракт (канон не читает
RESOLVED_BY_USER; базис waterfall не зависит от резолюций).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_trace_waterfall_c8.py
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"C8-{dt.datetime.now():%Y%m%d-%H%M%S}"
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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


def db_count(sql: str, params: tuple = ()) -> int:
    rows = db_rows(sql, params)
    return int(rows[0][0]) if rows else 0


def money(x) -> float:
    return round(float(x or 0), 2)


def wf_steps(api: Api, project_id: str) -> list[dict]:
    return api.data("GET", f"/projects/{project_id}/margin-waterfall") or []


def wf_result(steps: list[dict]) -> dict:
    return next((s for s in steps if s.get("kind") == "PROJECT_FORECAST_MARGIN" or s.get("basis")), {})


def wf_cost_steps(steps: list[dict]) -> list[dict]:
    return [s for s in steps if s.get("kind") == "cost"]


def make_po(api: Api, project_id: str, supplier_id: str, equipment_id: str,
            qty: float, price: float) -> dict:
    """Легальный путь заявки → PO (SENT) → CONFIRMED; возвращает PO c items."""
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


def accept_delivery(api: Api, po_id: str, project_id: str, equipment_id: str,
                    po_item_id: str, qty: float, price: float, ref: str) -> dict:
    """Поставка → приёмка ACCEPTED (создаёт ACTUAL-затраты qty×price)."""
    dlv = api.data("POST", "/deliveries", {"purchase_order_id": po_id, "project_id": project_id})
    api.data("POST", f"/deliveries/{dlv['id']}/receive", {
        "items": [{"purchase_order_item_id": po_item_id, "equipment_id": equipment_id,
                   "description": f"{TAG} партия", "ordered_quantity": qty,
                   "delivered_quantity": qty, "unit_price": price,
                   "source_document_ref": ref}]})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "INSPECTION"})
    acc = api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "ACCEPTED"})
    assert acc.get("status") == "ACCEPTED", f"приёмка не прошла: {acc}"
    return dlv


def main() -> int:
    global DB_PATH
    DB_PATH = os.environ.get("MC_DB_PATH", "")
    api = Api(register_or_login(Api()))
    me = api.data("GET", "/auth/me")
    org_a = (me.get("organization") or {}).get("id", "")

    print("\n▶ S1. Кейс дефекта сходимости: перекрытие поставкой (2400 > 2000) + ручная ACTUAL")
    eq1 = api.data("POST", "/equipment", {"name": f"{TAG} Датчик", "unit": "шт"})
    prj1 = api.data("POST", "/projects", {"name": f"{TAG} Сходимость"})
    sup1 = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик С1"})
    po1 = make_po(api, prj1["id"], sup1["id"], eq1["id"], 1, 2000)
    po1_items = api.data("GET", f"/purchase-orders/{po1['id']}/items")
    accept_delivery(api, po1["id"], prj1["id"], eq1["id"], po1_items[0]["id"],
                    1, 2400.0, "накладная С1 (перекрытие)")
    po1_now = api.data("GET", f"/purchase-orders/{po1['id']}")
    check("PO RECEIVED после полного приёма (перекрытие цены)", po1_now.get("status") == "RECEIVED",
          str(po1_now.get("status")))
    # ручная ACTUAL-затрата (основание обязательна — ТЗ 10.56/D-3)
    st, body = api.try_req("POST", "/costs", {
        "project_id": prj1["id"], "category": "LOGISTICS", "amount": 12000,
        "currency": "RUB", "source_type": "MANUAL", "status": "ACTUAL",
        "description": f"{TAG} логистика ручная"})
    check("ручная ACTUAL-затрата создана (12 000, основание обязательна)", st == 200, f"st={st} {str(body)[:200]}")

    margin1 = api.data("GET", f"/projects/{prj1['id']}/margin")
    steps1 = wf_steps(api, prj1["id"])
    result1 = wf_result(steps1)
    cost_steps1 = wf_cost_steps(steps1)
    steps_sum1 = round(sum(money(s["amount"]) for s in cost_steps1), 2)
    canon_cost1 = money(margin1.get("cost"))
    check("канон current_cost = 14 400 (2400 + 12 000; перекрытая часть — факт)",
          canon_cost1 == 14400.0, f"cost={canon_cost1}")
    check("GAP-015 кр.3: Σ шагов waterfall == /margin.cost == current_cost (дефект C-8 исправлен)",
          steps_sum1 == canon_cost1 == 14400.0, f"Σ={steps_sum1}, /margin.cost={canon_cost1}")
    check("GAP-015 кр.2: базис − Σ шагов = итог (сходимость ответа)",
          result1.get("converges") is True
          and abs(money(result1.get("steps_sum")) - steps_sum1) < 0.01
          and abs(money(result1.get("current_cost")) - canon_cost1) < 0.01,
          str(result1))
    eq_step = next((s for s in cost_steps1 if s["label"] == "Закупка оборудования"), {})
    log_step = next((s for s in cost_steps1 if s["label"] == "Логистика"), {})
    check("шаг «Закупка оборудования» = 2400 (покрытая часть учтена, не 400/0)",
          money(eq_step.get("amount")) == 2400.0, str(eq_step.get("amount")))
    check("GAP-015 кр.1: источники шага EQUIPMENT — поставка с честной подписью и суммой 2400",
          any(s.get("source_type") == "DELIVERY" and money(s.get("amount")) == 2400.0
              and (s.get("label") or "").startswith("Поставка ")
              for s in (eq_step.get("sources") or [])),
          str(eq_step.get("sources")))
    check("GAP-015 кр.4: шаг LOGISTICS маркирован FACT (ручная подтверждённая затрата)",
          log_step.get("value_kind") == "FACT"
          and money((log_step.get("composition") or {}).get("ACTUAL")) == 12000.0,
          str(log_step.get("composition")))
    check("перекрытие: шаг EQUIPMENT FACT (open=0, обязательств нет)",
          eq_step.get("value_kind") == "FACT", str(eq_step.get("value_kind")))

    print("\n▶ S2. Частичное покрытие: PO 10 000, принято 6 000 → MIXED шаг")
    eq2 = api.data("POST", "/equipment", {"name": f"{TAG} Кабель", "unit": "м"})
    prj2 = api.data("POST", "/projects", {"name": f"{TAG} Частичное покрытие"})
    sup2 = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик С2"})
    po2 = make_po(api, prj2["id"], sup2["id"], eq2["id"], 10, 1000)
    po2_items = api.data("GET", f"/purchase-orders/{po2['id']}/items")
    accept_delivery(api, po2["id"], prj2["id"], eq2["id"], po2_items[0]["id"],
                    6, 1000.0, "накладная С2 (частичная)")
    st, body = api.try_req("POST", "/costs", {
        "project_id": prj2["id"], "category": "LABOR", "amount": 5000,
        "currency": "RUB", "source_type": "MANUAL", "status": "ACTUAL",
        "description": f"{TAG} работы ручные"})
    check("ручная ACTUAL-затрата S2 создана", st == 200, f"st={st} {str(body)[:200]}")
    po2_now = api.data("GET", f"/purchase-orders/{po2['id']}")
    check("PO PARTIALLY_RECEIVED", po2_now.get("status") == "PARTIALLY_RECEIVED",
          str(po2_now.get("status")))
    margin2 = api.data("GET", f"/projects/{prj2['id']}/margin")
    steps2 = wf_steps(api, prj2["id"])
    result2 = wf_result(steps2)
    cost_steps2 = wf_cost_steps(steps2)
    steps_sum2 = round(sum(money(s["amount"]) for s in cost_steps2), 2)
    canon_cost2 = money(margin2.get("cost"))
    check("канон S2: current_cost = 15 000 (ACTUAL 11 000 + незакрыто 4 000; нетто-схема)",
          canon_cost2 == 15000.0 and money(margin2.get("committed_open")) == 4000.0,
          f"cost={canon_cost2}, open={margin2.get('committed_open')}")
    check("GAP-015 кр.3 (S2): Σ шагов == current_cost == 15 000",
          steps_sum2 == canon_cost2 == 15000.0, f"Σ={steps_sum2}")
    eq2_step = next((s for s in cost_steps2 if s["label"] == "Закупка оборудования"), {})
    srcs2 = eq2_step.get("sources") or []
    delivery_srcs = [s for s in srcs2 if s.get("source_type") == "DELIVERY"]
    po_srcs = [s for s in srcs2 if s.get("source_type") == "PURCHASE_ORDER"]
    check("GAP-015 кр.1 (S2): источники шага — поставка 6000 (FACT) + заказ 4000 (COMMITTED)",
          any(money(s.get("amount")) == 6000.0 for s in delivery_srcs)
          and any(money(s.get("amount")) == 4000.0 and s.get("status") == "COMMITTED"
                  and (s.get("label") or "").startswith("Заказ ") for s in po_srcs),
          str(srcs2))
    check("GAP-015 кр.4 (S2): шаг MIXED с составом ACTUAL 6000 / COMMITTED 4000",
          eq2_step.get("value_kind") == "MIXED"
          and money((eq2_step.get("composition") or {}).get("ACTUAL")) == 6000.0
          and money((eq2_step.get("composition") or {}).get("COMMITTED")) == 4000.0,
          str(eq2_step.get("composition")))
    check("S2: базис source_id заказа разрешается (первоисточник указан, ТЗ 15)",
          all(s.get("source_id") for s in srcs2), str([(s.get("source_type"), s.get("source_id")) for s in srcs2]))
    check("S2: result PROJECT_FORECAST_MARGIN с basis=PLANNED_REVENUE и сходимостью",
          result2.get("kind") == "PROJECT_FORECAST_MARGIN"
          and result2.get("basis") == "PLANNED_REVENUE" and result2.get("converges") is True,
          str(result2))

    print("\n▶ S3. Изоляция организаций: чужой проект не виден (waterfall/margin)")
    reg_b = api.req("POST", "/auth/register", {
        "email": f"{TAG.lower()}@other.modulcontrol.ru", "password": "c8-other-2026",
        "first_name": "Другая", "last_name": "Организация",
        "organization_name": f"{TAG} Другая ООО"})[1]["data"]
    api_b = Api(reg_b["access_token"])
    st_w, _ = api_b.try_req("GET", f"/projects/{prj1['id']}/margin-waterfall")
    st_m, _ = api_b.try_req("GET", f"/projects/{prj1['id']}/margin")
    check("чужой проект: waterfall → 404, margin → 404 (существование не раскрывается)",
          st_w == 404 and st_m == 404, f"waterfall={st_w}, margin={st_m}")

    print("\n▶ S4. Обход через generic CRUD блокируется (производные записи не редактируются)")
    del_cost = db_rows("SELECT id FROM costs WHERE project_id=? AND source_type='DELIVERY' "
                       "AND status='ACTUAL' LIMIT 1", (prj1["id"],))
    check("DELIVERY-производная затрата существует (создана приёмкой, не руками)",
          bool(del_cost), "")
    if del_cost:
        st_p, body_p = api.try_req("PATCH", f"/costs/{del_cost[0][0]}", {"amount": 1})
        check("PATCH производной затраты через generic API → 409 (данные waterfall не подменяются)",
              st_p == 409, f"st={st_p} {str(body_p)[:200]}")

    print("\n▶ S5. Идемпотентность чтения: повторный GET не меняет состояние и ответ")
    audit_before = db_count("SELECT count(*) FROM audit_logs")
    steps1a = api.data("GET", f"/projects/{prj1['id']}/margin-waterfall")
    steps1b = api.data("GET", f"/projects/{prj1['id']}/margin-waterfall")
    audit_after = db_count("SELECT count(*) FROM audit_logs")
    check("повторные GET waterfall идентичны (чистое чтение)", steps1a == steps1b, "")
    check("GET waterfall не пишет аудит (0 новых записей)", audit_before == audit_after,
          f"before={audit_before}, after={audit_after}")
    canon1a = api.data("GET", f"/projects/{prj1['id']}/margin")
    canon1b = api.data("GET", f"/projects/{prj1['id']}/margin")
    check("повторные GET /margin идентичны (reconciliation без ложных изменений)",
          canon1a == canon1b, "")

    print("\n▶ S6. Честная пустота: проект без затрат — шаги честны, сходимость тривиальна")
    prj3 = api.data("POST", "/projects", {"name": f"{TAG} Пустой"})
    steps3 = wf_steps(api, prj3["id"])
    result3 = wf_result(steps3)
    check("без затрат: только «Стоимость договора» и итог (нет выдуманных шагов)",
          len(steps3) == 2 and steps3[0]["label"] == "Стоимость договора"
          and not wf_cost_steps(steps3), str([s["label"] for s in steps3]))
    check("пустой проект: итог = базис, сходимость true (0 = 0)",
          money(result3.get("amount")) == money(result3.get("steps_sum")) == 0.0
          and result3.get("converges") is True, str(result3))

    print("\n▶ S7. В8-защита: базис и канон не зависят от резолюций (политика не подтверждена)")
    canon_src = open(os.path.join(BACKEND_DIR, "app", "services", "finance_canon.py"),
                     encoding="utf-8").read()
    check("в коде канона нет чтения RESOLVED_BY_USER (защитный контракт В8, W2-9)",
          "RESOLVED_BY_USER" not in canon_src, "")
    check("базис waterfall — PLANNED_REVENUE во всех сценариях (никакого override)",
          all(wf_result(s).get("basis") == "PLANNED_REVENUE"
              for s in (steps1, steps2, steps3)), "")
    check("итоговый шаг честно назван (не «Фактическая маржа»)",
          all(wf_result(s).get("label") == "Маржа (плановая база)"
              for s in (steps1, steps2, steps3)), "")

    print(f"\n===== ИТОГ C-8: {'PASS' if not failures else 'FAIL'} =====")
    if failures:
        print(f"Провалено проверок: {len(failures)}")
        for f in failures:
            print(f"  - {f}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
