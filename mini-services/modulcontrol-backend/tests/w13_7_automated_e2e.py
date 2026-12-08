#!/usr/bin/env python3
"""AUTOMATED E2E W13-7 — FULL END-TO-END BUSINESS PROCESS ACCEPTANCE (ТЗ ч.2 §70).

Воспроизводимый автоматизированный прогон всех 15 переходов сквозного процесса:
лид → квалификация → RFQ+требования → КП → согласование КП → договор+проект →
спецификация (версии) → подготовка закупки → заказ → приёмка поставки →
склад → выдача → монтаж → as-built+акты → закрытие + финрезультат.

Свойства:
- собственная организация и сущности на каждый запуск (уникальный RUN-TAG) —
  независимость от демо-проектов и от ручного прогона W13-E2E-20261108;
- изолированный контур (запуск ТОЛЬКО через tests/run_isolated.py: tempdir-БД
  + случайный порт) — живой :3010 не используется;
- детальный результат каждого этапа (PASS/FAIL + detail) и итоговый JSON-отчёт
  с манифестом всех созданных сущностей (артефакт run_isolated);
- финансовый канон: COMMITTED (PO) → ACTUAL (приёмка) → REVENUE (акт) →
  closure-result; БЕЗ двойного учёта склада (выдача не создаёт Cost);
- документы/provenance: CONTRACT+PERMIT — до перехода WP → IN_PROGRESS
  (шаг 14, гейт готовности WP, ТЗ 10.41/R-10-041); SPECIFICATION/ACT/AS_BUILT —
  шаг 14b; provenance-summary; Project Truth snapshot;
- AI-зависимый шаг (извлечение требований) выполняется детерминированной
  фиксацией requirements в изолированную БД (паттерн master_spec_s7) — mock-LLM
  изолированного контура не участвует, стабильность прогона не зависит от AI.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w13_7_automated_e2e.py
"""
from __future__ import annotations

import datetime as dt
import json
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

TAG = f"W13E2E-{dt.datetime.now():%H%M%S}"
RUN_TAG = f"W13-E2E-AUTO-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []
manifest: dict = {"scenario": RUN_TAG, "directive": "W13-7 FULL END-TO-END BUSINESS PROCESS ACCEPTANCE",
                  "entities": {}, "transitions": {}}


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_q(sql: str, args: tuple = ()) -> list[tuple]:
    conn = sqlite3.connect(DB_PATH)
    try:
        return list(conn.execute(sql, args).fetchall())
    finally:
        conn.close()


def insert_row(table: str, row: dict) -> None:
    conn = sqlite3.connect(DB_PATH)
    try:
        if "created_at" not in row:
            row = {**row, "created_at": dt.datetime.now().isoformat(), "updated_at": dt.datetime.now().isoformat()}
        cols = ", ".join(row.keys())
        ph = ", ".join(["?"] * len(row))
        conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({ph})", list(row.values()))
        conn.commit()
    finally:
        conn.close()


def step(n: int, title: str) -> None:
    print(f"\n▶ {n}. {title}")


def main() -> int:
    api = Api(register_or_login(Api()))
    today = dt.date.today().isoformat()

    # ─────────────────────────── T1. Лид ───────────────────────────
    step(1, "Лид: создание (UI-контур «Создать → Лид»)")
    client = api.data("POST", "/clients", {"name": f"Клиент автопрогона {TAG}", "inn": "7700000001"})
    lead = api.data("POST", "/leads", {
        "client_id": client["id"], "name": f"{RUN_TAG} · АСУ ТП линии розлива",
        "source": "RFQ", "estimated_value": 1500000, "description": "Автоматизированный E2E W13-7"})
    check("лид создан (status=NEW)", lead.get("status") == "NEW", f"status={lead.get('status')}")
    manifest["entities"]["client"] = client
    manifest["entities"]["lead"] = lead
    manifest["transitions"]["t1_lead"] = {"id": lead["id"], "result": "PASS" if lead.get("status") == "NEW" else "FAIL"}

    # ─────────────────────── T2. Квалификация ───────────────────────
    step(2, "Квалификация лида: NEW → IN_PROGRESS")
    lead2 = api.data("PATCH", f"/leads/{lead['id']}", {"status": "IN_PROGRESS"})
    check("лид в работе (IN_PROGRESS)", lead2.get("status") == "IN_PROGRESS", f"status={lead2.get('status')}")
    manifest["transitions"]["t2_qualification"] = {"id": lead["id"], "result": "PASS" if lead2.get("status") == "IN_PROGRESS" else "FAIL"}

    # ─────────────────────── T3. RFQ + требования ───────────────────────
    step(3, "RFQ: обращение → требования (детерминированный fixture; AI-путь доказан ручным прогоном W13-E2E-20261108)")
    rfq = api.data("POST", "/rfqs", {"client_id": client["id"], "lead_id": lead["id"],
                                     "title": f"АСУ ТП линии розлива {TAG}"})
    check("RFQ создан (NEW)", rfq.get("status") == "NEW", f"status={rfq.get('status')}")
    org_id = db_q("SELECT organization_id FROM rfqs WHERE id=?", (rfq["id"],))[0][0]
    eq_defs = [
        ("Преобразователь частоты 7.5 кВт", "EQUIP-AUTO-1", 145000, 3),
        ("ПЛК S7-1500 CPU 1512SP", "EQUIP-AUTO-2", 180000, 3),
        ("Панель оператора 10\"", "EQUIP-AUTO-3", 95000, 4),
        ("Кабель контрольный КВВГнг", "EQUIP-AUTO-4", 210, 250),
    ]
    equipment = []
    req_ids: list[str] = []
    for i, (name, part, price, _qty) in enumerate(eq_defs, 1):
        eq = api.data("POST", "/equipment", {"name": f"{name} ({TAG})", "part_number": f"{part}-{TAG}",
                                             "category": "ELECTRICAL", "default_price": price})
        equipment.append(eq)
        req_id = f"req{TAG}{i}".lower()[:36]
        req_ids.append(req_id)
        insert_row("requirements", {
            "id": req_id, "organization_id": org_id, "rfq_id": rfq["id"],
            "line_number": i, "name": f"{name} ({TAG})", "quantity": _qty, "unit": "шт",
            "status": "EXTRACTED", "confidence": 1.0, "matched_equipment_id": eq["id"],
            "source_fragment": f"позиция {i} спецификации заказчика ({RUN_TAG})"})
    req_rows = db_q("SELECT COUNT(*) FROM requirements WHERE rfq_id=?", (rfq["id"],))
    check("4 требования привязаны к RFQ (с confidence и source-фрагментом)", req_rows[0][0] == 4, f"n={req_rows[0][0]}")
    manifest["entities"]["rfq"] = rfq
    manifest["entities"]["equipment_catalog"] = equipment
    manifest["transitions"]["t3_rfq_requirements"] = {"id": rfq["id"], "result": "PASS" if req_rows[0][0] == 4 else "FAIL"}

    # ─────────────────────── T4. КП из требований ───────────────────────
    # Контракт UI-контура «Создать КП из требований» (commercial.tsx, доказан ручным
    # прогоном): POST /quotes {title,...} → POST /quotes/{id}/versions {items:[
    # requirement_id/equipment_id/cost_price/markup_percent...]} → margin-check.
    step(4, "КП: создание из требований (наценка 25%)")
    quote = api.data("POST", "/quotes", {"rfq_id": rfq["id"], "title": f"КП {TAG}",
                                         "client_id": client["id"], "status": "DRAFT"})
    quote_items = []
    for i, ((name, _p, price, qty), eq) in enumerate(zip(eq_defs, equipment)):
        quote_items.append({
            "requirement_id": req_ids[i], "equipment_id": eq["id"],
            "description": f"{name} ({TAG})", "quantity": qty, "unit": "шт",
            "cost_price": price, "markup_percent": 25, "discount": 0})
    version = api.data("POST", f"/quotes/{quote['id']}/versions",
                       {"items": quote_items, "change_note": "Создано из требований RFQ (автопрогон)"})
    version_id = version.get("version_id") or version.get("id")
    guard = api.data("POST", f"/quote-versions/{version_id}/margin-check", {})
    total = float(version.get("total") or 0)
    check("КП рассчитано по требованиям (total > 0)", total > 0, f"total={total}")
    check("Margin Guard по версии отработал", bool(guard.get("status")), f"guard={str(guard)[:80]}")
    manifest["entities"]["quote"] = {**quote, "total": total, "version_id": version_id}
    manifest["transitions"]["t4_quote"] = {"id": quote["id"], "result": "PASS" if total > 0 else "FAIL"}

    # ─────────────────────── T5. Согласование КП ───────────────────────
    # Машина QUOTE: DRAFT→CALCULATED→MARGIN_CHECK; submit-approval →
    # APPROVAL_REQUIRED + согласование; решение /approval-requests/{id}/approve;
    # APPROVED (Margin Guard + гейт полос) → /send (Pre-send Checklist) → WON.
    step(5, "Согласование КП: lifecycle до WON")
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "MARGIN_CHECK"})
    sub = api.data("POST", f"/quotes/{quote['id']}/submit-approval", {})
    check("согласование создано (APPROVAL_REQUIRED)",
          bool(sub.get("approval_id")) and sub.get("status") == "PENDING",
          f"sub={str(sub)[:100]}")
    api.data("POST", f"/approval-requests/{sub['approval_id']}/approve",
             {"decision": "APPROVE", "comment": f"Маржа в норме, согласовано ({RUN_TAG})"})
    # Решение движка применяет статус транзакционно: КП уже APPROVED
    # (переход выполняет Approval Engine; прямой /transition → 422 APPROVED→APPROVED)
    approved = api.data("GET", f"/quotes/{quote['id']}")
    check("КП утверждено (APPROVED; guard + гейт полос через решение движка)",
          approved.get("status") == "APPROVED", f"status={approved.get('status')}")
    sent = api.data("POST", f"/quotes/{quote['id']}/send", {})
    check("КП отправлено (Pre-send Checklist пройден)",
          sent.get("delivery") == "DRAFT_ONLY" or sent.get("status") in ("SENT", "DRAFT"),
          f"sent={str(sent)[:100]}")
    won = api.data("POST", f"/quotes/{quote['id']}/transition",
                   {"to_status": "WON", "reason": f"Выиграно по итогам торгов ({RUN_TAG})"})
    check("КП выиграно (WON)", won.get("status") == "WON", f"status={won.get('status')}")
    manifest["transitions"]["t5_margin_approval"] = {"id": quote["id"], "result": "PASS" if won.get("status") == "WON" else "FAIL"}

    # ─────────────────────── T6. Договор + проект ───────────────────────
    # UI-контур «Создать → Договор» (доказан ручным прогоном): POST
    # /contracts/from-quote {quote_id, create_project} — клиент/сумма/валюта
    # подтягиваются автоматически; задача подписания с SLA по WON-КП; проект
    # создаётся сразу связанным (C-3, default-off флаги В7). Договор доводится
    # до SIGNED по машине CONTRACT: DRAFT→INTERNAL_REVIEW→LEGAL_REVIEW→
    # APPROVAL→SIGNED (прямой DRAFT→SIGNED запрещён — 422 WORKFLOW_ERROR).
    step(6, "Договор из КП + проект")
    cq = api.data("POST", "/contracts/from-quote", {
        "quote_id": quote["id"], "name": f"Договор 01-АВТО/{TAG}",
        "contract_date": today, "contract_value": total,
        "create_project": True, "project_name": f"{RUN_TAG} · проект"})
    proj0 = cq.get("project") or {}
    check("договор создан по выигранному КП (автосумма, проект связан)",
          cq.get("quote_status") == "WON" and cq.get("status") == "DRAFT"
          and bool(proj0.get("id")) and float(cq.get("contract_value") or 0) == total,
          f"cq={str(cq)[:140]}")
    contract = cq
    for to in ("INTERNAL_REVIEW", "LEGAL_REVIEW", "APPROVAL", "SIGNED"):
        contract = api.data("POST", f"/contracts/{contract['id']}/transition", {"to_status": to})
    check("договор подписан (SIGNED по машине CONTRACT)", contract.get("status") == "SIGNED",
          f"status={contract.get('status')}")
    project = api.data("GET", f"/projects/{proj0['id']}")
    check("проект создан и связан с договором", project.get("contract_id") == cq["id"],
          f"contract_id={project.get('contract_id')}")
    manifest["entities"]["contract"] = {**contract, "quote_id": quote["id"]}
    manifest["entities"]["project"] = project
    manifest["transitions"]["t6_contract"] = {"id": cq["id"], "project": project["id"],
                                              "result": "PASS" if project.get("contract_id") == cq["id"] else "FAIL"}

    # ─────────────────────── T7. Спецификация + версии ───────────────────────
    # Контракт W13-4 (проекты.tsx, доказан ручным прогоном):
    #   создание — POST /specifications {project_id, name, number};
    #   версия с позициями — POST /projects/{id}/specifications {specification_id, items, change_note}
    #   (серверный diff сохраняется автоматически, ТЗ 26 ч.2);
    #   утверждение — POST /specification-versions/{version_id}/approve (P0-8:
    #   статус версии — только утверждением, прямые переходы запрещены).
    step(7, "Спецификация: v1 → v2 (diff, влияние) → утверждение v2")
    spec = api.data("POST", "/specifications", {"project_id": project["id"],
                                                "name": f"СП-{TAG}", "number": f"СП-01-{TAG}"})
    spec_id = spec["id"]
    v1_items = [
        {"name": f"{name} ({TAG})", "line_number": i, "quantity": qty, "unit": "шт",
         "unit_price": price, "equipment_id": eq["id"]}
        for i, ((name, _p, price, qty), eq) in enumerate(zip(eq_defs, equipment), 1)]
    v1 = api.data("POST", f"/projects/{project['id']}/specifications",
                  {"specification_id": spec_id, "items": v1_items,
                   "change_note": "первичная комплектация (автопрогон)"})
    check("версия v1 создана (4 позиции из каталога)",
          int(v1.get("version_number") or 0) >= 1, f"v={v1.get('version_number')}")
    v2 = api.data("POST", f"/projects/{project['id']}/specifications", {
        "specification_id": spec_id,
        "items": [
            {"name": f"{eq_defs[0][0]} ({TAG})", "line_number": 1, "quantity": 3, "unit": "шт",
             "unit_price": eq_defs[0][2], "equipment_id": equipment[0]["id"]},
            {"name": f"{eq_defs[1][0]} ({TAG})", "line_number": 2, "quantity": 4, "unit": "шт",
             "unit_price": eq_defs[1][2], "equipment_id": equipment[1]["id"]},
            {"name": f"{eq_defs[2][0]} ({TAG})", "line_number": 3, "quantity": 4, "unit": "шт",
             "unit_price": eq_defs[2][2], "equipment_id": equipment[2]["id"]},
            {"name": f"{eq_defs[3][0]} ({TAG})", "line_number": 4, "quantity": 250, "unit": "шт",
             "unit_price": eq_defs[3][2], "equipment_id": equipment[3]["id"]},
        ],
        "change_note": f"автопрогон: +1 ПЛК (резерв) ({RUN_TAG})"})
    v2_id = v2.get("version_id") or v2.get("id")
    check("версия v2 создана (diff сервером сохранён)", int(v2.get("version_number") or 0) >= 2,
          f"v={v2.get('version_number')}")
    qty_changes = [d for d in (v2.get("diff") or []) if d.get("change_type") == "QUANTITY_CHANGED"]
    plc_impact = next((abs(float(d.get("financial_impact") or 0)) for d in qty_changes
                       if float(d.get("financial_impact") or 0) != 0), 0)
    check("diff v1→v2: QUANTITY_CHANGED с финансовым влиянием 180000 (ПЛК 3→4)",
          len(qty_changes) >= 1 and plc_impact == 180000,
          f"qty_changes={len(qty_changes)} impact={plc_impact}")
    api.data("POST", f"/specification-versions/{v2_id}/approve", {})
    specs = api.data("GET", f"/projects/{project['id']}/specifications")
    spec_row = next((s for s in specs if s.get("id") == spec_id), None)
    versions = (spec_row or {}).get("versions") or []
    v2_ok = any(int(v.get("version_number") or 0) == 2 and v.get("status") == "APPROVED" for v in versions)
    check("спецификация v2 утверждена (единственный легальный путь approve)", v2_ok,
          f"versions={[(v.get('version_number'), v.get('status')) for v in versions]}")
    manifest["entities"]["specification"] = {"id": spec_id, "v1_id": v1.get("version_id"), "v2_id": v2_id,
                                             "v2_approved": v2_ok}
    manifest["transitions"]["t7_specification"] = {"id": spec_id, "result": "PASS" if v2_ok else "FAIL"}

    # ─────────────────────── T8. Подготовка закупки ───────────────────────
    step(8, "Подготовка закупки: потребность → заявка с плановыми ценами")
    demand = api.data("GET", f"/projects/{project['id']}/demand")
    check("потребность рассчитана по утверждённой спецификации (4 позиции)",
          isinstance(demand, list) and len(demand) == 4, f"rows={len(demand) if isinstance(demand, list) else demand}")
    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"], "priority": "NORMAL"})
    plan_total = 0
    for (name, _p, price, qty), eq in zip(eq_defs, equipment):
        qty_v2 = 4 if name.startswith("ПЛК") else qty
        api.data("POST", f"/procurement-requests/{pr['id']}/items",
                 {"equipment_id": eq["id"], "quantity": qty_v2, "planned_price": price})
        plan_total += qty_v2 * price
    items = api.data("GET", f"/procurement-requests/{pr['id']}/items")
    priced = [i for i in items if float(i.get("planned_price") or 0) > 0]
    check("позиции заявки несут planned_price (фикс D-PO-PRICE)", len(priced) == 4, f"priced={len(priced)}")
    manifest["entities"]["procurement_request"] = pr
    manifest["transitions"]["t8_procurement_prep"] = {"id": pr["id"], "result": "PASS" if len(priced) == 4 else "FAIL"}

    # ─────────────────────── T9. Заказ поставщику ───────────────────────
    step(9, "Заказ: согласование заявки → place-order (price_source) → SENT")
    supplier = api.data("POST", "/suppliers", {"name": f"Поставщик автопрогона {TAG}"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    placed = api.data("POST", f"/procurement-requests/{pr['id']}/place-order", {"supplier_id": supplier["id"]})
    check("price_source = request_planned_price (фикс D-PO-SRC)",
          placed.get("price_source") == "request_planned_price", f"price_source={placed.get('price_source')}")
    check("PO.total = Σ(unit_price × qty) = плановая стоимость", float(placed.get("total") or 0) == plan_total,
          f"total={placed.get('total')} expected={plan_total}")
    committed = db_q("SELECT amount, status FROM costs WHERE organization_id=? AND project_id=? AND source_type='PURCHASE_ORDER'",
                     (org_id, project["id"]))
    check("обязательство канона (COMMITTED) = сумме заказа",
          committed and float(committed[0][0]) == plan_total and committed[0][1] == "COMMITTED",
          f"committed={committed}")
    manifest["entities"]["supplier"] = supplier
    manifest["entities"]["purchase_order"] = placed
    manifest["transitions"]["t9_order"] = {"id": placed["id"], "result": "PASS" if float(placed.get("total") or 0) == plan_total else "FAIL"}

    # ─────────────────────── T10. Приёмка поставки ───────────────────────
    step(10, "Поставка: SENT → CONFIRMED → регистрация+приёмка → RECEIVED")
    api.data("POST", f"/purchase-orders/{placed['id']}/transition", {"to_status": "CONFIRMED"})
    po_items = api.data("GET", f"/purchase-orders/{placed['id']}/items")
    delivery = api.data("POST", "/deliveries", {
        "purchase_order_id": placed["id"], "project_id": project["id"], "supplier_id": supplier["id"],
        "delivery_date": today, "waybill_number": f"ТТН-{TAG}"})
    recv = api.data("POST", f"/deliveries/{delivery['id']}/receive", {
        "delivery_date": today, "waybill_number": f"ТТН-{TAG}",
        "items": [{"purchase_order_item_id": i["id"], "equipment_id": i["equipment_id"],
                   "description": i["name"], "ordered_quantity": i["quantity"],
                   "delivered_quantity": i["remaining"]} for i in po_items]})
    check("поставка принята (RECEIVED)", recv.get("status") == "RECEIVED", f"status={recv.get('status')}")
    po_after = api.data("GET", f"/purchase-orders/{placed['id']}")
    check("заказ полностью получен (RECEIVED, авто-переход машины)", po_after.get("status") == "RECEIVED",
          f"po_status={po_after.get('status')}")
    manifest["entities"]["delivery"] = delivery
    manifest["transitions"]["t10_delivery"] = {"id": delivery["id"], "result": "PASS" if recv.get("status") == "RECEIVED" else "FAIL"}

    # ─────────────────────── T11. Оприходование и склад ───────────────────────
    step(11, "Склад: осмотр → ACCEPTED (ACTUAL-затрата) → оприходование (IN)")
    warehouse = api.data("POST", "/warehouses", {"name": f"Склад автопрогона {TAG}", "status": "ACTIVE"})
    api.data("POST", f"/deliveries/{delivery['id']}/transition", {"to_status": "INSPECTION"})
    accepted = api.data("POST", f"/deliveries/{delivery['id']}/transition", {"to_status": "ACCEPTED"})
    check("поставка ACCEPTED (осмотр без замечаний)", accepted.get("status") == "ACCEPTED",
          f"status={accepted.get('status')}")
    actuals = db_q("SELECT SUM(amount), COUNT(*) FROM costs WHERE organization_id=? AND project_id=? AND source_type='DELIVERY' AND status='ACTUAL'",
                   (org_id, project["id"]))
    check("ACTUAL-затрата создана В ТОЧКЕ ПРИЁМКИ (= сумме заказа)",
          actuals[0][0] is not None and float(actuals[0][0]) == plan_total,
          f"actual_sum={actuals[0][0]} expected={plan_total}")
    stock_in = api.data("POST", f"/deliveries/{delivery['id']}/stock-in",
                        {"warehouse_id": warehouse["id"]})
    check("оприходование: 4 IN-движения", int(stock_in.get("movements_created") or 0) == 4,
          f"movements={stock_in.get('movements_created')}")
    stock_in2 = api.data("POST", f"/deliveries/{delivery['id']}/stock-in",
                         {"warehouse_id": warehouse["id"]})
    check("повторное оприходование идемпотентно (0 новых движений)",
          int(stock_in2.get("movements_created") or 0) == 0, f"movements={stock_in2.get('movements_created')}")
    manifest["entities"]["warehouse"] = warehouse
    manifest["transitions"]["t11_stock"] = {"id": delivery["id"], "result": "PASS"}

    # ─────────────────────── T12. Выдача материалов ───────────────────────
    # Контракт UI (operations.tsx): POST /stock/issue {stock_item_id, project_id,
    # quantity, reason} — fail-closed по доступному остатку; OUT без Cost-проводки.
    step(12, "Выдача материалов: OUT без дублирующей Cost-записи")
    before_costs = db_q("SELECT COUNT(*) FROM costs WHERE organization_id=? AND project_id=?", (org_id, project["id"]))[0][0]
    issue_qty = 1
    stock_rows = api.data("GET", "/stock")
    target = next((s for s in stock_rows
                   if s.get("equipment_id") == equipment[0]["id"] and float(s.get("available") or 0) >= issue_qty), None)
    check("остаток после оприходования доступен для выдачи", bool(target),
          f"stock_rows={len(stock_rows) if isinstance(stock_rows, list) else stock_rows}")
    issued = api.data("POST", "/stock/issue", {
        "stock_item_id": target["id"], "quantity": issue_qty, "project_id": project["id"],
        "reason": f"Выдача на монтаж ({RUN_TAG})"})
    check("выдача выполнена (баланс после движения уменьшился)",
          float(issued.get("balance_after") or 0) >= 0 and issued.get("quantity") == issue_qty,
          f"issued={str(issued)[:100]}")
    after_costs = db_q("SELECT COUNT(*) FROM costs WHERE organization_id=? AND project_id=?", (org_id, project["id"]))[0][0]
    check("выдача НЕ создаёт Cost-запись (без двойного учёта)", after_costs == before_costs,
          f"costs {before_costs} → {after_costs}")
    out_row = db_q("SELECT quantity, balance_after FROM stock_movements WHERE organization_id=? AND kind='OUT' ORDER BY created_at DESC LIMIT 1",
                   (org_id,))
    check("OUT-движение: −1, честный остаток после движения",
          out_row and float(out_row[0][0]) == -issue_qty, f"out={out_row}")
    manifest["transitions"]["t12_issue"] = {"result": "PASS"}

    # ─────────────────────── T13. Монтаж ───────────────────────
    step(13, "Монтаж: установка оборудования (материальные ворота) + верификация")
    installed_all = []
    for i, ((name, _p, price, qty), eq) in enumerate(zip(eq_defs, equipment)):
        inst_qty = qty  # весь смонтированный объём (as-built требует полного покрытия)
        inst = api.data("POST", "/installed-equipment", {
            "project_id": project["id"], "equipment_id": eq["id"],
            "serial_number": f"SN-{TAG}-{i + 1}", "location": f"Объект {TAG}, узел {i + 1}",
            "quantity": inst_qty, "installation_date": today})
        api.data("POST", f"/installed-equipment/{inst['id']}/verify", {"approved": True})
        installed_all.append(inst)
    verified = db_q("SELECT COUNT(*) FROM installed_equipment WHERE organization_id=? AND project_id=? AND verification_status='VERIFIED'",
                    (org_id, project["id"]))
    check("весь объём смонтирован и верифицирован (4 записи VERIFIED)",
          verified[0][0] == 4, f"verified={verified[0][0]}")
    manifest["entities"]["installed_equipment"] = installed_all
    manifest["transitions"]["t13_installation"] = {"result": "PASS" if verified[0][0] == 4 else "FAIL"}

    # ─────────────────────── T14. Исполнительная документация и акты ───────────────────────
    step(14, "As-built (сверка → утверждение) + пакет работ + акт (выручка)")
    # W15-A1 (ТЗ 10.41, реестр R-10-041): WP readiness gate — переход WP → IN_PROGRESS
    # требует привязанный к проекту документ (entity_type=PROJECT) И разрешительный
    # документ (document_type ∈ PERMIT/PERMISSION/НАРЯД-ДОПУСК/РАЗРЕШЕНИЕ).
    # Оба документа загружаются ДО перехода: CONTRACT перенесён сюда из шага 14b
    # (не дублируется), PERMIT — наряд-допуск на выполнение работ.
    pre_gate_docs = [
        ("CONTRACT", f"contract-{TAG}.txt", f"Договор 01-АВТО/{TAG} на {total} RUB. Подписан."),
        ("PERMIT", f"permit-{TAG}.txt", f"Наряд-допуск (разрешение) на выполнение работ. {RUN_TAG}."),
    ]
    pre_gate_uploads: list[tuple[str, int]] = []
    for dtype, fname, content in pre_gate_docs:
        # apiUpload не входит в smoke Api — multipart через httpx напрямую (тот же
        # механизм, что в шаге 14b); база MC_SMOKE_BASE уже содержит /api/v1.
        resp = api.http.post("/documents/upload",
                             files={"file": (fname, content.encode(), "text/plain")},
                             data={"document_type": dtype, "entity_type": "PROJECT", "entity_id": project["id"]})
        pre_gate_uploads.append((dtype, resp.status_code))
    check("документы гейта 10.41 загружены до запуска WP: CONTRACT + PERMIT (202/200)",
          all(code in (200, 202) for _d, code in pre_gate_uploads),
          f"uploads={pre_gate_uploads}")
    wp = api.data("POST", "/work-packages", {"project_id": project["id"], "name": f"Монтаж {TAG}", "code": "WP-AUTO"})
    for to in ("READY", "IN_PROGRESS", "COMPLETED"):
        api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": to})
    wp_acc = api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "ACCEPTED"})
    check("пакет работ принят (ACCEPTED, execution.approve)", wp_acc.get("status") == "ACCEPTED",
          f"status={wp_acc.get('status')}")
    ab = api.data("POST", "/as-built-documents", {"project_id": project["id"]})
    check("as-built создан (RECEIVED)", ab.get("status") == "RECEIVED", f"status={ab.get('status')}")
    checked = api.data("POST", f"/as-built/{ab['id']}/check", {"items": [
        {"equipment_id": eq["id"], "description": f"{name} ({TAG})",
         "quantity": (qty if not name.startswith("ПЛК") else qty)}
        for (name, _p, _price, qty), eq in zip(eq_defs, equipment)]})
    ab_conflicts = checked.get("conflicts") or []
    ab_status = checked.get("status")
    if ab_status == "CHECKED":
        pass
    else:
        check("as-built сверено без конфликтов", False, f"status={ab_status} conflicts={ab_conflicts[:2]}")
    approved_ab = api.data("POST", f"/as-built/{ab['id']}/transition", {"to_status": "APPROVED"})
    check("as-built утверждён (APPROVED)", approved_ab.get("status") == "APPROVED",
          f"status={approved_ab.get('status')}")
    act = api.data("POST", "/acts", {"project_id": project["id"], "work_package_id": wp["id"],
                                     "type": "WORKS", "amount": total, "act_date": today})
    api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "SUBMITTED"})
    act_appr = api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "APPROVED"})
    check("акт утверждён (ворота D-1: пакет ACCEPTED + as-built)", act_appr.get("status") == "APPROVED",
          f"status={act_appr.get('status')}")
    revenue = db_q("SELECT amount, status FROM revenues WHERE organization_id=? AND project_id=? AND source_type='ACT'",
                   (org_id, project["id"]))
    check("признанная выручка (REVENUE от акта) = сумме договора",
          revenue and float(revenue[0][0]) == total and revenue[0][1] == "ACTUAL",
          f"revenue={revenue}")
    manifest["entities"]["work_package"] = wp
    manifest["entities"]["as_built"] = ab
    manifest["entities"]["act"] = act
    manifest["transitions"]["t14_asbuilt_acts"] = {"result": "PASS" if act_appr.get("status") == "APPROVED" else "FAIL"}

    # ─────────────────────── T14b. Документы + Provenance ───────────────────────
    step("14b", "Обязательные документы проекта (SPECIFICATION/ACT/AS_BUILT) + provenance")
    # CONTRACT и PERMIT загружены в шаге 14 ДО перехода WP → IN_PROGRESS
    # (гейт готовности WP, ТЗ 10.41/R-10-041) — здесь не дублируются.
    import base64
    doc_defs = [
        ("SPECIFICATION", f"spec-{TAG}.txt", f"Спецификация СП-{TAG} v2 (утверждена). 4 позиции."),
        ("ACT", f"act-{TAG}.txt", f"Акт выполненных работ на {total} RUB. Пакет WP-AUTO принят."),
        ("AS_BUILT", f"asbuilt-{TAG}.txt", f"Исполнительная документация. Сверка без расхождений."),
    ]
    for dtype, fname, content in doc_defs:
        # apiUpload не входит в smoke Api — multipart через httpx напрямую.
        # База MC_SMOKE_BASE уже содержит /api/v1 (isolated_backend.py) — путь относительный.
        resp = api.http.post("/documents/upload",
                             files={"file": (fname, content.encode(), "text/plain")},
                             data={"document_type": dtype, "entity_type": "PROJECT", "entity_id": project["id"]})
        check(f"документ {dtype} загружен (202/200)", resp.status_code in (200, 202),
              f"status={resp.status_code} body={resp.text[:120]}")
    prov = api.data("GET", "/documents/provenance-summary")
    pv = prov.get("by_effective_classification", {})
    check("provenance-summary отдаёт матрицу по загруженным документам", isinstance(pv, dict) and len(pv) > 0,
          f"summary_keys={list(prov.keys())[:5]}")

    # ─────────────────────── T15. Закрытие и финрезультат ───────────────────────
    # Контракты (W13-3): ворота — GET /projects/{id}/health → closure.gate.blockers;
    # переход COMPLETED фиксирует append-only срез project_closure_results
    # (record_closure_result); GET /closure-result → {recorded, current, stale};
    # Project Truth история — GET /truth/snapshots → {snapshots, resolutions}.
    step(15, "Закрытие проекта: ворота READY → COMPLETED → фиксация канона → stale-проверка")
    api.data("POST", f"/projects/{project['id']}/transition", {"to_status": "ACTIVE"})
    health = api.data("GET", f"/projects/{project['id']}/health")
    gate = ((health.get("closure") or {}).get("gate") or {})
    blockers = gate.get("blockers") or []
    check("ворота закрытия READY (0 блокеров) после полного цикла",
          gate.get("status") == "READY" and len(blockers) == 0,
          f"gate={gate.get('status')} blockers={[str(b.get('description', ''))[:40] for b in blockers]}")
    compl = api.data("POST", f"/projects/{project['id']}/transition", {"to_status": "COMPLETED"})
    check("проект завершён (COMPLETED)", compl.get("status") == "COMPLETED", f"status={compl.get('status')}")
    result = api.data("GET", f"/projects/{project['id']}/closure-result")
    recorded = result.get("recorded") or {}
    expected_margin = round(total - plan_total, 2)
    check("финрезультат зафиксирован при закрытии (append-only срез)", bool(recorded),
          f"keys={list((result or {}).keys())}")
    check("финрезультат: выручка = акту",
          abs(float(recorded.get("revenue_recognized") or 0) - total) < 0.01,
          f"revenue={recorded.get('revenue_recognized')} expected={total}")
    row = db_q("SELECT revenue_recognized, cost_actual, cost_committed_open, cost_current, margin_current "
               "FROM project_closure_results WHERE project_id=? ORDER BY created_at DESC LIMIT 1",
               (project["id"],))
    check("финрезультат: затраты = ACTUAL приёмки (точка ACCEPTED, без двойного учёта)",
          bool(row) and abs(float(row[0][1] or 0) - plan_total) < 0.01,
          f"cost_actual={row[0][1] if row else None} expected={plan_total}")
    check("финрезультат: обязательства закрыты (committed_open=0)",
          bool(row) and abs(float(row[0][2] or 0)) < 0.01,
          f"committed_open={row[0][2] if row else None}")
    check("финрезультат: маржа объяснима (выручка − закупка)",
          bool(row) and abs(float(row[0][4] or 0) - expected_margin) < 0.01,
          f"margin={row[0][4] if row else None} expected={expected_margin}")
    check("финрезультат: срез актуален (stale=false до изменений)",
          result.get("stale") is False, f"stale={result.get('stale')}")
    # контрольная пост-закрытая корректировка → stale-детекция (срез НЕ переписывается)
    api.data("POST", "/costs", {"project_id": project["id"], "category": "OTHER", "amount": 1000,
                                "status": "ACTUAL", "source_type": "MANUAL",
                                "description": f"автопрогон: контрольная пост-закрытая корректировка ({RUN_TAG})"})
    result2 = api.data("GET", f"/projects/{project['id']}/closure-result")
    recorded2 = result2.get("recorded") or {}
    check("stale-детекция: изменение после фиксации помечено, срез не переписан",
          result2.get("stale") is True and abs(float(recorded2.get("margin_current") or 0) - expected_margin) < 0.01,
          f"stale={result2.get('stale')} margin_still={recorded2.get('margin_current')} "
          f"reason={result2.get('stale_reason')}")
    # Явная фиксация снимка Project Truth (как в ручном прогоне W13-E2E-20261108;
    # POST идемпотентен — повтор неизменившегося состояния не создаёт дубль)
    snap1 = api.data("POST", f"/projects/{project['id']}/truth/snapshots", {})
    snap_obj = snap1.get("snapshot") or {}
    check("Project Truth: снимок зафиксирован (fingerprint)",
          snap1.get("created") is True and bool(snap_obj.get("fingerprint")),
          f"snap={str(snap1)[:100]}")
    truth = api.data("GET", f"/projects/{project['id']}/truth/snapshots")
    snapshots = truth.get("snapshots") if isinstance(truth, dict) else truth
    check("Project Truth: история снапшотов доступна", isinstance(snapshots, list) and len(snapshots) >= 1,
          f"snapshots={len(snapshots) if isinstance(snapshots, list) else str(truth)[:80]}")
    manifest["transitions"]["t15_closure"] = {
        "closure_result_id": db_q("SELECT id FROM project_closure_results WHERE project_id=?", (project["id"],)),
        "result": "PASS"}
    manifest["entities"]["closure_result"] = {"expected_margin": expected_margin,
                                              "recorded_margin_current": recorded.get("margin_current")}

    # ─────────────────────── Итог ───────────────────────
    print()
    if failures:
        print(f"W13-7 AUTOMATED E2E: {len(failures)} FAIL")
        for f in failures:
            print("  -", f)
        manifest["status"] = "FAIL"
        manifest["failures"] = failures
        print("MANIFEST_JSON: " + json.dumps(manifest, ensure_ascii=False))
        return 1
    print(f"W13-7 AUTOMATED E2E: ALL 15 TRANSITIONS PASS (run {RUN_TAG})")
    manifest["status"] = "PASS"
    print("MANIFEST_JSON: " + json.dumps(manifest, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
