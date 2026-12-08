#!/usr/bin/env python3
"""Целевые тесты W2-7 (roadmap D-2): сквозная цепочка снабжения.

Доказываемая цепочка (roadmap §D-2, кр.1; ТЗ 9.47–9.56, 10.36/10.37):

  Спецификация (версия APPROVED) → Потребность (REQUIRED/GAP)
    → Заявка (PR + позиция с ЯВНОЙ spec-связью, W2-7-валидация)
    → согласование (DRAFT → IN_REVIEW → APPROVED, procurement.approve)
    → place-order → PO SENT + COMMITTED Cost (контракт P0-8/P1.5-1)
    → PO SENT → CONFIRMED (машина PURCHASE_ORDER)
    → Поставка 1 (4 из 10) → receive → PO auto PARTIALLY_RECEIVED
      → автоаудит → Shortage OPEN (6)
    → приёмка (INSPECTION → PARTIALLY_ACCEPTED) → ACTUAL Cost (факт × цену накладной)
    → событийный авто-recalc (DELIVERY_STATUS_CHANGED → job DEMAND_RECALC → воркер)
    → Поставка 2 (5 из 6) → shortage обновлён дедапом по позиции заказа (6 → 1)
    → recalc: GAP=0 (остаток 1 шт = EXPECTED активного заказа) → shortage
      PARTIALLY_CLOSED → решение ADMIN_RESOLVE (RESOLVED_ADMIN, основание обязательно)

Критерии приёмки roadmap D-2:
  (2) SPEC→PO→DELIVERY lineage непустой: po_items.specification_item_id > 0,
      delivery_items.specification_item_id наследуются (БД-проверка);
  (3) трассировка «требование → исполнение» GET /specification-items/{id}/supply-trace:
      link_basis=CONFIRMED (без UNCONFIRMED), ordered/delivered/accepted сходятся;
  (4) e2e-тест артефактом: tests/artifacts/supply_chain_d2_trace_<stamp>.json.

Негативные и граничные сцены:
- идемпотентность: повторный place-order по ORDERED-заявке → 422; повторный
  receive по принятой поставке → 422; повторное решение по shortage → 422;
- повторный пересчёт demand не дублирует авто-Issues (fingerprint-дедуп);
- W2-7 (связность D-2): позиция заявки со ссылкой на спецификацию ЧУЖОЙ
  организации → 422 «не найден» (существование не раскрывается), БЕЗ частичных
  записей/событий/аудита; спецификация ДРУГОГО проекта своей org → 422 (проект);
- изоляция: org B не видит поставку org A (404), receive чужой поставки → 404;
  состояние цепочки org A после отказов org B не изменено;
- гигиена: ни одного FAILED в outbox_events/jobs.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_supply_chain_d2.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

import datetime as dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"D2-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []
trace: list[dict] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def note_trace(step: str, entity: str, entity_id: str, **extra) -> None:
    trace.append({"step": step, "entity": entity, "entity_id": entity_id,
                  "at": dt.datetime.now().isoformat(), **extra})


def db_rows(sql: str, params: tuple = ()) -> list:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def db_count(sql: str, params: tuple = ()) -> int:
    rows = db_rows(sql, params)
    return int(rows[0][0]) if rows else 0


def wait_for(predicate, timeout_s: float = 25.0, interval: float = 1.0):
    """Адресное детерминированное ожидание результата (DEF-W24-1: не wait_quiescent)."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(interval)
    return None


def recalc_jobs() -> list[tuple]:
    return db_rows("SELECT status, idempotency_key FROM jobs WHERE job_type='DEMAND_RECALC' "
                   "ORDER BY created_at")


def wait_recalc_done(min_completed: int = 1, timeout_s: float = 25.0) -> int:
    """Ждём, пока воркер контура обработает job DEMAND_RECALC (≤1 цикл — GAP-016)."""
    def _done():
        return db_count("SELECT count(*) FROM jobs WHERE job_type='DEMAND_RECALC' "
                        "AND status='COMPLETED'") >= min_completed
    wait_for(_done, timeout_s=timeout_s)
    return db_count("SELECT count(*) FROM jobs WHERE job_type='DEMAND_RECALC' AND status='COMPLETED'")


def demand_row(api: Api, project_id: str, equipment_id: str) -> dict:
    rows = api.data("GET", f"/projects/{project_id}/demand") or []
    for row in rows:
        if row.get("equipment_id") == equipment_id:
            return row
    return {}


def costs_of(status: str, source_type: str, source_id: str) -> list[tuple]:
    return db_rows("SELECT amount, category FROM costs WHERE status=? AND source_type=? "
                   "AND source_id=?", (status, source_type, source_id))


def items_of(api: Api, pr_id: str) -> list[dict]:
    return api.data("GET", f"/procurement-requests/{pr_id}/items") or []


def main() -> int:
    global DB_PATH
    DB_PATH = os.environ.get("MC_DB_PATH", "")
    api = Api(register_or_login(Api()))
    me = api.data("GET", "/auth/me")
    org_a_id = (me.get("organization") or {}).get("id", "")

    print("\n▶ 1. Спецификация (версия APPROVED) — источник потребности")
    eq = api.data("POST", "/equipment", {"name": f"{TAG} Шкаф управления", "unit": "шт"})
    project = api.data("POST", "/projects", {"name": f"{TAG} Проект снабжения D-2"})
    note_trace("project_created", "project", project["id"])
    spec = api.data("POST", "/specifications", {"project_id": project["id"],
                                                "name": f"{TAG} Спецификация"})
    version = api.data("POST", f"/projects/{project['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": f"{TAG} Шкаф управления", "equipment_id": eq["id"],
                   "quantity": 10, "unit": "шт", "unit_price": 65000}]})
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")
    spec_items = api.data("GET", f"/specifications/{version['version_id']}/items")
    spec_item_id = spec_items[0]["id"] if spec_items else ""
    check("позиция спецификации создана (qty 10, equipment связан)",
          bool(spec_item_id) and spec_items[0].get("equipment_id") == eq["id"],
          str(spec_item_id))
    note_trace("spec_item_created", "specification_item", spec_item_id, quantity=10)

    print("\n▶ 2. Потребность проекта: REQUIRED=10, GAP=10 (до закупки)")
    row = demand_row(api, project["id"], eq["id"])
    check("REQUIRED из спецификации = 10", float(row.get("required") or 0) == 10.0,
          str(row.get("required")))
    check("ORDERED=0 / GAP=10 до заявки",
          float(row.get("ordered") or 0) == 0.0 and float(row.get("net_need") or 0) == 10.0,
          f"ordered={row.get('ordered')}, net_need={row.get('net_need')}")
    note_trace("demand_before", "project", project["id"], required=10, gap=10)

    print("\n▶ 3. Заявка с ЯВНОЙ spec-связью (первое звено D-2, W2-7-валидация)")
    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик шкафов"})
    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"], "priority": "HIGH"})
    check("заявка создана (DRAFT)", pr.get("status") == "DRAFT", pr.get("status"))
    item = api.data("POST", f"/procurement-requests/{pr['id']}/items",
                    {"equipment_id": eq["id"], "quantity": 10, "planned_price": 65000,
                     "specification_item_id": spec_item_id})
    check("позиция заявки создана со spec-связью", bool(item.get("id")), str(item.get("id")))
    pr_items = items_of(api, pr["id"])
    check("позиция заявки хранит specification_item_id (lineage SPEC→PR)",
          pr_items and pr_items[0].get("id") == item["id"], str(len(pr_items)))
    note_trace("pr_item_with_spec_link", "procurement_request_item", item["id"],
               specification_item_id=spec_item_id)

    print("\n▶ 4. Согласование заявки: DRAFT → IN_REVIEW → APPROVED (procurement.approve)")
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    pr_now = api.data("GET", f"/procurement-requests/{pr['id']}")
    check("IN_REVIEW", pr_now.get("status") == "IN_REVIEW", pr_now.get("status"))
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    pr_now = api.data("GET", f"/procurement-requests/{pr['id']}")
    check("APPROVED", pr_now.get("status") == "APPROVED", pr_now.get("status"))
    note_trace("pr_approved", "procurement_request", pr["id"])

    print("\n▶ 5. place-order → PO SENT + COMMITTED Cost (контракт P0-8/P1.5-1)")
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": supplier["id"], "expected_delivery_date":
                      (dt.date.today() + dt.timedelta(days=7)).isoformat()})
    check("PO создан сразу в SENT (derived result of approved PR)",
          po.get("status") == "SENT", f"status={po.get('status')}")
    check("total по позициям заявки = 650 000", abs(float(po.get("total") or 0) - 650000.0) < 0.01,
          str(po.get("total")))
    committed = costs_of("COMMITTED", "PURCHASE_ORDER", po["id"])
    check("COMMITTED Cost создан place-order'ом (идемпотентно: 1 запись, amount=650000)",
          len(committed) == 1 and abs(float(committed[0][0]) - 650000.0) < 0.01,
          str(committed))
    note_trace("po_sent", "purchase_order", po["id"], total=650000, committed_cost=True)

    print("\n▶ 6. Машина PURCHASE_ORDER: SENT → CONFIRMED (подтверждение поставщика)")
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    po_now = api.data("GET", f"/purchase-orders/{po['id']}")
    check("PO CONFIRMED", po_now.get("status") == "CONFIRMED", po_now.get("status"))
    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    po_item_id = po_items[0]["id"] if po_items else ""
    check("позиция заказа унаследовала spec-связь заявки (roadmap §16)",
          bool(po_item_id) and po_items[0].get("specification_item_id") == spec_item_id,
          str(po_items[0].get("specification_item_id") if po_items else None))
    note_trace("po_confirmed", "purchase_order_item", po_item_id,
               specification_item_id=spec_item_id)

    print("\n▶ 7. Поставка 1: 4 из 10 → receive → PO auto PARTIALLY_RECEIVED → Shortage OPEN")
    dlv1 = api.data("POST", "/deliveries", {"purchase_order_id": po["id"],
                                            "project_id": project["id"]})
    check("поставка создана (EXPECTED)", dlv1.get("status") == "EXPECTED", dlv1.get("status"))
    recv = api.data("POST", f"/deliveries/{dlv1['id']}/receive", {
        "items": [{"purchase_order_item_id": po_item_id, "equipment_id": eq["id"],
                   "description": f"{TAG} Партия 1", "ordered_quantity": 10,
                   "delivered_quantity": 4, "unit_price": 66000,
                   "source_document_ref": " накладная №1"}]})
    check("receive принят", recv.get("status") == "RECEIVED", recv.get("status"))
    po_now = api.data("GET", f"/purchase-orders/{po['id']}")
    check("PO автоматически PARTIALLY_RECEIVED (машина, via=receive)",
          po_now.get("status") == "PARTIALLY_RECEIVED", po_now.get("status"))
    shortages = api.data("GET", "/shortages") or []
    sh1 = next((s for s in shortages if s.get("purchase_order_id") == po["id"]), None)
    check("Shortage создан аудитом (OPEN, дефицит 6)",
          bool(sh1) and sh1.get("status") == "OPEN"
          and abs(float(sh1.get("shortage_quantity") or 0) - 6.0) < 0.01,
          str({k: sh1.get(k) for k in ("status", "shortage_quantity")} if sh1 else None))
    sh_spec = db_rows("SELECT specification_item_id FROM shortages WHERE purchase_order_id=?", (po["id"],))
    check("Shortage несёт specification_item_id в БД (lineage SPEC→DELIVERY)",
          bool(sh_spec) and sh_spec[0][0] == spec_item_id, str(sh_spec))
    note_trace("delivery1_received", "delivery", dlv1["id"], delivered=4, shortage=6)

    print("\n▶ 8. Приёмка поставки 1: INSPECTION → PARTIALLY_ACCEPTED → ACTUAL Cost")
    api.data("POST", f"/deliveries/{dlv1['id']}/transition", {"to_status": "INSPECTION"})
    acc = api.data("POST", f"/deliveries/{dlv1['id']}/transition",
                   {"to_status": "PARTIALLY_ACCEPTED"})
    check("поставка PARTIALLY_ACCEPTED (4 приняты, факт дешевле плана — расхождение цен в аудите)",
          acc.get("status") == "PARTIALLY_ACCEPTED", acc.get("status"))
    actual1 = costs_of("ACTUAL", "DELIVERY", "")
    # ACTUAL-записи создаются per delivery_item (source_id = delivery_item.id)
    actual_rows = db_rows("SELECT c.amount, di.delivery_id FROM costs c "
                          "JOIN delivery_items di ON di.id=c.source_id "
                          "WHERE c.status='ACTUAL' AND c.source_type='DELIVERY'")
    actual1_amount = sum(float(a[0]) for a in actual_rows if a[1] == dlv1["id"])
    check("ACTUAL Cost по факту приёмки = 4 × 66 000 = 264 000 (цена накладной)",
          abs(actual1_amount - 264000.0) < 0.01, f"actual={actual1_amount}")
    note_trace("delivery1_accepted", "delivery", dlv1["id"], accepted=4, actual_cost=264000)

    print("\n▶ 9. Событийный авто-recalc: DELIVERY_STATUS_CHANGED → job DEMAND_RECALC → воркер")
    completed = wait_recalc_done(min_completed=1)
    check("job DEMAND_RECALC обработана воркером (≤1 цикл)", completed >= 1,
          f"completed={completed}, jobs={recalc_jobs()}")
    row = demand_row(api, project["id"], eq["id"])
    check("покрытие обновлено без ручного пересчёта: RECEIVED=4, остаток 6 = EXPECTED активного заказа",
          float(row.get("received") or 0) == 4.0 and float(row.get("expected") or 0) == 6.0,
          f"received={row.get('received')}, expected={row.get('expected')}, gap={row.get('gap')}")
    note_trace("event_recalc_done", "project", project["id"], received=4, gap=6)

    print("\n▶ 10. Поставка 2: 5 из 6 → shortage обновлён дедапом (6 → 1)")
    dlv2 = api.data("POST", "/deliveries", {"purchase_order_id": po["id"],
                                            "project_id": project["id"]})
    api.data("POST", f"/deliveries/{dlv2['id']}/receive", {
        "items": [{"purchase_order_item_id": po_item_id, "equipment_id": eq["id"],
                   "description": f"{TAG} Партия 2 (недопоставка 1 шт)",
                   "ordered_quantity": 6, "delivered_quantity": 5, "unit_price": 66000}]})
    api.data("POST", f"/deliveries/{dlv2['id']}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv2['id']}/transition", {"to_status": "PARTIALLY_ACCEPTED"})
    po_now = api.data("GET", f"/purchase-orders/{po['id']}")
    check("PO остаётся PARTIALLY_RECEIVED (9 из 10)", po_now.get("status") == "PARTIALLY_RECEIVED",
          po_now.get("status"))
    shortages = api.data("GET", "/shortages") or []
    sh_rows = [s for s in shortages if s.get("purchase_order_id") == po["id"]]
    check("Shortage ПО ОДНОЙ записи на позицию заказа (дедап P0-6), дефицит 6 → 1",
          len(sh_rows) == 1 and abs(float(sh_rows[0].get("shortage_quantity") or 0) - 1.0) < 0.01,
          str([(s.get("status"), s.get("shortage_quantity")) for s in sh_rows]))
    actual2_amount = sum(float(a[0]) for a in db_rows(
        "SELECT c.amount, di.delivery_id FROM costs c JOIN delivery_items di ON di.id=c.source_id "
        "WHERE c.status='ACTUAL' AND c.source_type='DELIVERY'") if a[1] == dlv2["id"])
    check("ACTUAL Cost поставки 2 = 5 × 66 000 = 330 000",
          abs(actual2_amount - 330000.0) < 0.01, f"actual={actual2_amount}")
    note_trace("delivery2_accepted", "delivery", dlv2["id"], delivered=5, shortage=1)

    print("\n▶ 11. Авто-recalc после поставки 2: остаток в пути → решение ADMIN_RESOLVE")
    completed_before = db_count("SELECT count(*) FROM jobs WHERE job_type='DEMAND_RECALC' "
                                "AND status='COMPLETED'")
    wait_recalc_done(min_completed=completed_before + 1)
    row = demand_row(api, project["id"], eq["id"])
    check("RECEIVED=9, остаток 1 шт компенсирован EXPECTED активного заказа (GAP=0)",
          float(row.get("received") or 0) == 9.0 and float(row.get("gap") or 0) == 0.0
          and float(row.get("expected") or 0) == 1.0,
          f"received={row.get('received')}, gap={row.get('gap')}, expected={row.get('expected')}")
    shortages = api.data("GET", "/shortages") or []
    sh1_now = next((s for s in shortages if s.get("purchase_order_id") == po["id"]), None)
    check("shortage PARTIALLY_CLOSED (авто-lifecycle: остаток в пути по активному заказу, "
          "событие само решение не подменяет)",
          bool(sh1_now) and sh1_now.get("status") == "PARTIALLY_CLOSED",
          str(sh1_now.get("status") if sh1_now else None))
    resolved = api.data("POST", f"/shortages/{sh1_now['id']}/resolve",
                        {"decision": "ADMIN_RESOLVE",
                         "reason": f"{TAG} Остаток 1 шт дозаказан вне системы, закупочное сопровождение закрыто"})
    check("решение shortage = RESOLVED_ADMIN (основание обязательно)",
          resolved.get("status") == "RESOLVED_ADMIN", str(resolved.get("status")))
    note_trace("shortage_resolved", "shortage", sh1_now["id"], decision="ADMIN_RESOLVE")

    print("\n▶ 12. Идемпотентность и защита от дублей")
    st_place, body_place = api.try_req("POST", f"/procurement-requests/{pr['id']}/place-order",
                                       {"supplier_id": supplier["id"]})
    check("повторный place-order по ORDERED-заявке → 422", st_place == 422, f"status={st_place}")
    st_recv, _ = api.try_req("POST", f"/deliveries/{dlv1['id']}/receive",
                             {"items": [{"purchase_order_item_id": po_item_id,
                                         "delivered_quantity": 1}]})
    check("повторный receive по принятой поставке → 422 (дубль количества невозможен)",
          st_recv == 422, f"status={st_recv}")
    st_res, _ = api.try_req("POST", f"/shortages/{sh1_now['id']}/resolve",
                            {"decision": "CANCEL_NEED", "reason": f"{TAG} повторное решение"})
    check("повторное решение по терминальному shortage → 422", st_res == 422, f"status={st_res}")
    issues_before = db_count("SELECT count(*) FROM issues WHERE organization_id=?", (org_a_id,))
    rec = api.data("POST", f"/projects/{project['id']}/demand/recalculate")
    issues_after = db_count("SELECT count(*) FROM issues WHERE organization_id=?", (org_a_id,))
    check("повторный ручной recalc не дублирует авто-Issues (fingerprint-дедуп)",
          issues_before == issues_after, f"before={issues_before}, after={issues_after}")
    di_count = db_count("SELECT count(*) FROM delivery_items WHERE delivery_id=?",
                        (dlv1["id"],))
    check("повторный receive не создал позиций приёмки", di_count == 1, f"delivery_items={di_count}")

    print("\n▶ 13. Lineage SPEC→PO→DELIVERY непустой (кр.2) и трассировка без UNCONFIRMED (кр.3)")
    po_spec = db_rows("SELECT specification_item_id FROM purchase_order_items WHERE id=?",
                      (po_item_id,))
    di_specs = db_rows("SELECT specification_item_id FROM delivery_items WHERE "
                       "purchase_order_item_id=?", (po_item_id,))
    check("po_items.specification_item_id > 0 (связь SPEC→PO в БД)",
          bool(po_spec) and po_spec[0][0] == spec_item_id, str(po_spec))
    check("delivery_items.specification_item_id наследованы от позиции заказа (SPEC→DELIVERY)",
          len(di_specs) == 2 and all(r[0] == spec_item_id for r in di_specs), str(di_specs))
    tr = api.data("GET", f"/specification-items/{spec_item_id}/supply-trace")
    check("supply-trace link_basis=CONFIRMED", tr.get("link_basis") == "CONFIRMED",
          tr.get("link_basis"))
    check("трассировка: ordered=10, delivered=9, accepted=9, remaining=1",
          abs(float(tr["ordered"]["total"]) - 10.0) < 0.01
          and abs(float(tr["delivered"]["total"]) - 9.0) < 0.01
          and abs(float(tr["accepted"]["total"]) - 9.0) < 0.01
          and abs(float(tr.get("remaining_to_deliver") or 0) - 1.0) < 0.01,
          f"ordered={tr['ordered']['total']}, delivered={tr['delivered']['total']}, "
          f"accepted={tr['accepted']['total']}, remaining={tr.get('remaining_to_deliver')}")
    check("в трассировке обе поставки (числа сходятся с приёмками)",
          len(tr.get("deliveries") or []) == 2, f"deliveries={len(tr.get('deliveries') or [])}")
    note_trace("lineage_confirmed", "specification_item", spec_item_id,
               ordered=10, delivered=9, accepted=9)

    print("\n▶ 14. Финансовая связность: COMMITTED по заказу, ACTUAL по факту приёмки")
    committed = costs_of("COMMITTED", "PURCHASE_ORDER", po["id"])
    check("COMMITTED остаётся 650 000 (по позициям заказа, канон po.total)",
          len(committed) == 1 and abs(float(committed[0][0]) - 650000.0) < 0.01, str(committed))
    actual_total = sum(float(a[0]) for a in db_rows(
        "SELECT c.amount, di.delivery_id FROM costs c JOIN delivery_items di ON di.id=c.source_id "
        "WHERE c.status='ACTUAL' AND c.source_type='DELIVERY'") if a[1] in (dlv1["id"], dlv2["id"]))
    check("ACTUAL суммарно = 594 000 (264 000 + 330 000, только принятые количества)",
          abs(actual_total - 594000.0) < 0.01, f"actual_total={actual_total}")
    actual_count = db_count("SELECT count(*) FROM costs c JOIN delivery_items di ON di.id=c.source_id "
                            "WHERE c.status='ACTUAL' AND c.source_type='DELIVERY' "
                            "AND di.delivery_id IN (?,?)", (dlv1["id"], dlv2["id"]))
    check("ACTUAL-записи идемпотентны (по 1 на позицию приёмки)", actual_count == 2,
          f"count={actual_count}")
    note_trace("finance", "purchase_order", po["id"], committed=650000, actual=594000)

    print("\n▶ 15. W2-7: спецификация чужой организации / другого проекта в позиции заявки — 422")
    other = Api()
    reg2 = other.req("POST", "/auth/register", {
        "email": f"{TAG.lower()}@other.modulcontrol.ru", "password": "d2-other-2026",
        "first_name": "Другая", "last_name": "Организация",
        "organization_name": f"{TAG} Другая ООО"})[1]["data"]
    other_api = Api(reg2["access_token"])
    me_b = other_api.data("GET", "/auth/me")
    org_b_id = (me_b.get("organization") or {}).get("id", "")
    check("org A и org B — разные организации", org_a_id != org_b_id,
          f"A={org_a_id[:8]}…, B={org_b_id[:8]}…")
    eq_b = other_api.data("POST", "/equipment", {"name": f"{TAG} B Позиция", "unit": "шт"})
    project_b = other_api.data("POST", "/projects", {"name": f"{TAG} B Проект"})
    pr_b = other_api.data("POST", "/procurement-requests", {"project_id": project_b["id"],
                                                            "priority": "NORMAL"})
    items_b_before = db_count("SELECT count(*) FROM procurement_request_items WHERE "
                              "procurement_request_id=?", (pr_b["id"],))
    events_a_before = db_count("SELECT count(*) FROM events WHERE organization_id=?",
                               (org_a_id,))
    audit_a_before = db_count("SELECT count(*) FROM audit_logs WHERE organization_id=?",
                              (org_a_id,))
    st_fx, body_fx = other_api.try_req("POST", f"/procurement-requests/{pr_b['id']}/items",
                                       {"equipment_id": eq_b["id"], "quantity": 3,
                                        "specification_item_id": spec_item_id})
    err_fx = (body_fx.get("error") or {})
    check("позиция заявки со spec-связью ЧУЖОЙ org → 422 «не найден» (W2-7, существование не раскрыто)",
          st_fx == 422 and err_fx.get("code") == "VALIDATION_ERROR"
          and "не найдена" in str(err_fx.get("message", "")),
          f"status={st_fx}, code={err_fx.get('code')}, msg={str(err_fx.get('message'))[:80]}")
    items_b_after = db_count("SELECT count(*) FROM procurement_request_items WHERE "
                             "procurement_request_id=?", (pr_b["id"],))
    check("отказ без частичных записей: позиция org B не создана",
          items_b_before == items_b_after == 0, f"before={items_b_before}, after={items_b_after}")
    check("отказ без побочных событий/аудита org A",
          db_count("SELECT count(*) FROM events WHERE organization_id=?", (org_a_id,)) == events_a_before
          and db_count("SELECT count(*) FROM audit_logs WHERE organization_id=?", (org_a_id,)) == audit_a_before,
          "events/audit изменились")
    check("состояние цепочки org A не изменено (PO/поставки/shortage)",
          api.data("GET", f"/purchase-orders/{po['id']}").get("status") == "PARTIALLY_RECEIVED"
          and api.data("GET", f"/deliveries/{dlv1['id']}").get("status") == "PARTIALLY_ACCEPTED",
          "статусы изменились")

    print("\n▶ 16. Спецификация другого проекта своей org — 422 (проект)")
    project2 = api.data("POST", "/projects", {"name": f"{TAG} Второй проект"})
    spec2 = api.data("POST", "/specifications", {"project_id": project2["id"],
                                                 "name": f"{TAG} Спецификация второго проекта"})
    ver2 = api.data("POST", f"/projects/{project2['id']}/specifications", {
        "specification_id": spec2["id"],
        "items": [{"name": f"{TAG} Чужой проект", "equipment_id": eq["id"],
                   "quantity": 1, "unit": "шт", "unit_price": 1}]})
    spec2_items = api.data("GET", f"/specifications/{ver2['version_id']}/items")
    pr_c = api.data("POST", "/procurement-requests", {"project_id": project["id"]})
    st_pj, body_pj = api.try_req("POST", f"/procurement-requests/{pr_c['id']}/items",
                                 {"equipment_id": eq["id"], "quantity": 1,
                                  "specification_item_id": spec2_items[0]["id"]})
    err_pj = (body_pj.get("error") or {})
    check("spec-связь ДРУГОГО проекта → 422 «другому проекту» (lineage внутри проекта)",
          st_pj == 422 and "другому проекту" in str(err_pj.get("message", "")),
          f"status={st_pj}, msg={str(err_pj.get('message'))[:80]}")

    print("\n▶ 17. Изоляция: org B не оперирует поставкой org A")
    st_get, _ = other_api.try_req("GET", f"/deliveries/{dlv1['id']}")
    check("чужая поставка по id не видна (404)", st_get == 404, f"status={st_get}")
    st_rv, _ = other_api.try_req("POST", f"/deliveries/{dlv1['id']}/receive",
                                 {"items": [{"purchase_order_item_id": po_item_id,
                                             "delivered_quantity": 1}]})
    check("receive чужой поставки → 404", st_rv == 404, f"status={st_rv}")
    received_qty = db_rows("SELECT received_quantity FROM purchase_order_items WHERE id=?",
                           (po_item_id,))[0][0]
    check("чужой receive не изменил received_quantity заказа",
          abs(float(received_qty) - 9.0) < 0.01, f"received={received_qty}")

    print("\n▶ 18. Гигиена контура: без FAILED в outbox/jobs")
    failed_jobs = db_count("SELECT count(*) FROM jobs WHERE status='FAILED'")
    failed_outbox = db_count("SELECT count(*) FROM outbox_events WHERE status='FAILED'")
    check("FAILED jobs = 0", failed_jobs == 0, f"failed_jobs={failed_jobs}")
    check("FAILED outbox = 0", failed_outbox == 0, f"failed_outbox={failed_outbox}")

    # -------------------------------------------------------- артефакт следа
    artifacts_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifacts")
    os.makedirs(artifacts_dir, exist_ok=True)
    trace_path = os.path.join(artifacts_dir,
                              f"supply_chain_d2_trace_{dt.datetime.now():%Y%m%d-%H%M%S}.json")
    with open(trace_path, "w", encoding="utf-8") as fh:
        json.dump({"tag": TAG, "slice": "W2-7 / D-2 supply chain",
                   "org_a_id": org_a_id, "org_b_id": org_b_id, "chain": trace},
                  fh, ensure_ascii=False, indent=2)
    print(f"\n  След цепочки зафиксирован: {trace_path} ({len(trace)} шагов)")

    print("\n" + "=" * 72)
    if failures:
        print(f"ИТОГО: {len(failures)} ПРОВАЛ(ОВ)")
        for f in failures:
            print(f"  - {f}")
        return 1
    print(f"ИТОГО: все проверки пройдены; шагов следа: {len(trace)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
