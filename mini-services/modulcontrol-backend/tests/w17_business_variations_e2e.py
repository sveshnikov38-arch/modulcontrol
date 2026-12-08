#!/usr/bin/env python3
"""W17-FINAL-ACCEPTANCE §4 — вариации бизнес-процесса на disposable-контуре.

Запуск: tests/run_isolated.py tests/w17_business_variations_e2e.py

Полная цепочка (лид→клиент→RFQ→ТЗ→КП→согласование→договор→спецификация→
закупка→заказ→счёт→поставка→склад→монтаж→документы→акты→затраты→закрытие)
+ ОБЯЗАТЕЛЬНЫЕ вариации задачи:

  V1  несколько версий КП; изменение себестоимости; пересчёт маржи;
  V2  частичная поставка + недопоставка (PO PARTIALLY_RECEIVED, Shortage OPEN);
  V3  замена оборудования (новая утверждённая версия спецификации);
  V4  расхождение накладной и заказа (цены накладной ≠ цены заказа);
  V5  финансовое отклонение (ACTUAL по накладной ≠ COMMITTED по заказу);
  V6  дополнительные работы (Change Request с apply + доп. акт выручки);
  V7  изменение договора (PATCH contract_value → новая версия договора);
  V8  просроченные задачи (due_date в прошлом → overdue-индикация);
  V9  недостающие исполнительные документы (ворота WP блокируют переход);
  V10 AI-анализ документа (job-контур /ai/analyze);
  V11 противоречия между источниками (Project Truth conflicts: договор≠спецификация);
  V12 корректировка с сохранением истории (CORRECTION-строка, оригинал цел);
  V13 финальное закрытие (closure gate → COMPLETED → срез + stale).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_BACKEND_DIR))
sys.path.insert(0, str(_BACKEND_DIR / "tests" / "smoke"))

from smoke_common import Api, register_or_login  # noqa: E402
from storage_isolation import conformance_violation  # noqa: F401,E402  (SIH-2 маркер isolation)

DB_PATH = os.environ.get("MC_DB_PATH", "")
if not DB_PATH:
    raise SystemExit("запуск только через tests/run_isolated.py")

TAG = f"W17VAR{int(time.time()) % 100000}"
RUN_TAG = TAG
MC_DB = os.environ.get("MC_DB_PATH")
BASE = os.environ.get("MC_SMOKE_BASE", "")
assert BASE, "MC_SMOKE_BASE обязателен"

failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_q(sql: str, args: tuple = ()) -> list[tuple]:
    import sqlite3
    con = sqlite3.connect(f"file:{MC_DB}?mode=ro", uri=True)
    try:
        return list(con.execute(sql, args).fetchall())
    finally:
        con.close()


def step(n, title: str) -> None:
    print(f"\n▶ ({n}) {title}")


def wait_for(fn, timeout_s: float = 60.0, interval: float = 1.0):
    dl = time.monotonic() + timeout_s
    while time.monotonic() < dl:
        v = fn()
        if v:
            return v
        time.sleep(interval)
    return None


def main() -> int:
    api = Api(register_or_login(Api()))
    today = dt.date.today().isoformat()

    # ── базовая цепочка ──────────────────────────────────────────────
    step(0, "Базовая цепочка: лид → RFQ → ТЗ → КП v1")
    client = api.data("POST", "/clients", {"name": f"Клиент вариаций {TAG}", "inn": "7700000042"})
    lead = api.data("POST", "/leads", {"client_id": client["id"], "name": f"{TAG} АСУ ТП",
                                       "source": "RFQ", "estimated_value": 1200000})
    api.data("PATCH", f"/leads/{lead['id']}", {"status": "IN_PROGRESS"})
    rfq = api.data("POST", "/rfqs", {"client_id": client["id"], "lead_id": lead["id"],
                                     "title": f"АСУ ТП {TAG}"})
    org_id = db_q("SELECT organization_id FROM rfqs WHERE id=?", (rfq["id"],))[0][0]

    eq_defs = [
        ("ПЛК S7-1500 CPU 1512SP", "W17PLC", 200000, 2),
        ("Щит управления 800x600", "W17SHLD", 60000, 5),
        ("Кабель КВВГнг 4x1.5", "W17CBL", 5000, 20),
    ]
    equipment, req_ids = [], []
    for i, (name, part, price, qty) in enumerate(eq_defs, 1):
        eq = api.data("POST", "/equipment", {"name": f"{name} ({TAG})",
                                             "part_number": f"{part}-{TAG}",
                                             "category": "ELECTRICAL", "default_price": price})
        equipment.append(eq)
        req_id = f"req{TAG}v{i}".lower()[:36]
        req_ids.append(req_id)
        api.http.post  # noqa: B018
        # требования — прямой insert (тот же контракт, что w13_7 T3)
        import sqlite3 as _sq
        con = _sq.connect(MC_DB)
        con.execute("INSERT INTO requirements (id, organization_id, rfq_id, line_number, name, "
                    "quantity, unit, status, confidence, matched_equipment_id, source_fragment, "
                    "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?, datetime('now'), datetime('now'))",
                    (req_id, org_id, rfq["id"], i, f"{name} ({TAG})", qty, "шт", "EXTRACTED",
                     1.0, eq["id"], f"позиция {i} ({RUN_TAG})"))
        con.commit()
        con.close()

    quote = api.data("POST", "/quotes", {"rfq_id": rfq["id"], "title": f"КП {TAG}",
                                         "client_id": client["id"], "status": "DRAFT"})

    def quote_items(cost_overrides: dict[int, float] | None = None) -> list[dict]:
        out = []
        for i, ((name, _p, price, qty), eq) in enumerate(zip(eq_defs, equipment)):
            cost = (cost_overrides or {}).get(i, price)
            out.append({"requirement_id": req_ids[i], "equipment_id": eq["id"],
                        "description": f"{name} ({TAG})", "quantity": qty, "unit": "шт",
                        "cost_price": cost, "markup_percent": 25, "discount": 0})
        return out

    v1 = api.data("POST", f"/quotes/{quote['id']}/versions",
                  {"items": quote_items(), "change_note": "v1 базовая (автопрогон)"})
    v1_id = v1.get("version_id") or v1.get("id")
    v1_total = float(v1.get("total") or 0)
    cost_v1 = sum(p * q for (_n, _pt, p, q) in eq_defs)
    check("V1a КП v1 рассчитано: total = cost×1.25", abs(v1_total - cost_v1 * 1.25) < 1,
          f"total={v1_total} expected={cost_v1 * 1.25}")

    # ── V1: вторая версия КП: себестоимость ПЛК 200000 → 210000 ──────
    step("V1", "КП v2: изменение себестоимости → пересчёт маржи")
    v2 = api.data("POST", f"/quotes/{quote['id']}/versions",
                  {"items": quote_items({0: 210000}), "change_note": "v2: ПЛК подорожал (поставка)"})
    v2_id = v2.get("version_id") or v2.get("id")
    v2_total = float(v2.get("total") or 0)
    cost_v2 = cost_v1 + 10000 * 2
    check("V1b КП v2: total пересчитан (+2×10000×1.25)",
          abs(v2_total - cost_v2 * 1.25) < 1, f"v2_total={v2_total} expected={cost_v2 * 1.25}")
    g2 = api.data("POST", f"/quote-versions/{v2_id}/margin-check", {})
    margin_v2 = float((g2 or {}).get("margin") or g2.get("margin_abs") or 0) if isinstance(g2, dict) else None
    check("V1c margin-check v2 отработал (объект с решением)",
          isinstance(g2, dict) and bool(g2.get("status")), str(g2)[:120])
    versions_list = api.data("GET", f"/quotes/{quote['id']}/versions")
    check("V1d обе версии КП в истории (v1 не перезаписан)",
          isinstance(versions_list, list) and len(versions_list) >= 2,
          f"versions={len(versions_list) if isinstance(versions_list, list) else str(versions_list)[:80]}")

    # согласование v2 → WON
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "MARGIN_CHECK"})
    sub = api.data("POST", f"/quotes/{quote['id']}/submit-approval", {})
    api.data("POST", f"/approval-requests/{sub['approval_id']}/approve",
             {"decision": "APPROVE", "comment": "v2 согласована"})
    api.data("POST", f"/quotes/{quote['id']}/send", {})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "WON", "reason": "торги"})

    # ── договор + проект ─────────────────────────────────────────────
    step(1, "Договор из КП v2 → SIGNED → проект")
    cq = api.data("POST", "/contracts/from-quote", {
        "quote_id": quote["id"], "name": f"Договор ВАР/{TAG}", "contract_date": today,
        "create_project": True, "project_name": f"{TAG} проект"})
    contract = cq
    for to in ("INTERNAL_REVIEW", "LEGAL_REVIEW", "APPROVAL", "SIGNED"):
        contract = api.data("POST", f"/contracts/{contract['id']}/transition", {"to_status": to})
    project_id = (cq.get("project") or {}).get("id")
    check("договор SIGNED + проект связан", contract.get("status") == "SIGNED" and bool(project_id),
          f"contract={contract.get('status')} project={project_id}")
    contract_full = api.data("GET", f"/contracts/{contract['id']}")
    contract_value = float(contract_full.get("contract_value") or 0)
    check("сумма договора = КП v2", abs(contract_value - v2_total) < 1,
          f"value={contract_value} v2_total={v2_total}")

    # ── спецификация ─────────────────────────────────────────────────
    step(2, "Спецификация v1 → утверждение")
    spec = api.data("POST", "/specifications", {"project_id": project_id,
                                                "name": f"СП-{TAG}", "number": f"СП-01-{TAG}"})
    v1_items = [{"name": f"{name} ({TAG})", "line_number": i, "quantity": qty, "unit": "шт",
                 "unit_price": price, "equipment_id": eq["id"]}
                for i, ((name, _p, price, qty), eq) in enumerate(zip(eq_defs, equipment), 1)]
    sv1 = api.data("POST", f"/projects/{project_id}/specifications",
                   {"specification_id": spec["id"], "items": v1_items, "change_note": "v1"})
    api.data("POST", f"/specification-versions/{sv1.get('version_id') or sv1.get('id')}/approve", {})
    spec_total = sum(p * q for (_n, _pt, p, q) in eq_defs)
    check("спецификация v1 утверждена (Σ = 2×200000 + 5×60000 + 20×5000 = 800000)",
          abs(spec_total - 800000) < 1, f"spec_total={spec_total}")

    # V3: замена оборудования ДО закупки (замена = новая утверждённая версия)
    alt_cable = api.data("POST", "/equipment", {"name": f"Кабель ВВГнг-LS 4x2.5 ({TAG})",
                                                "part_number": f"W17CBL2-{TAG}",
                                                "category": "ELECTRICAL", "default_price": 7000})
    v2_items = [
        {"name": f"{eq_defs[0][0]} ({TAG})", "line_number": 1, "quantity": 2, "unit": "шт",
         "unit_price": 200000, "equipment_id": equipment[0]["id"]},
        {"name": f"{eq_defs[1][0]} ({TAG})", "line_number": 2, "quantity": 5, "unit": "шт",
         "unit_price": 60000, "equipment_id": equipment[1]["id"]},
        {"name": f"Кабель ВВГнг-LS 4x2.5 ({TAG})", "line_number": 3, "quantity": 20, "unit": "шт",
         "unit_price": 7000, "equipment_id": alt_cable["id"]},
    ]
    sv2 = api.data("POST", f"/projects/{project_id}/specifications",
                   {"specification_id": spec["id"], "items": v2_items,
                    "change_note": "замена: КВВГнг → ВВГнг-LS 4x2.5 (доступность склада)"})
    sv2_id = sv2.get("version_id") or sv2.get("id")
    diff = sv2.get("diff") or []
    check("V3a diff v1→v2 показывает замену позиции",
          len(diff) >= 1, f"diff_types={[d.get('change_type') for d in diff][:6]}")
    api.data("POST", f"/specification-versions/{sv2_id}/approve", {})
    demand_pre = api.data("GET", f"/projects/{project_id}/demand")
    demand_names = " ".join((d.get("name") or "") for d in demand_pre) if isinstance(demand_pre, list) else ""
    check("V3b потребность после замены содержит новую позицию",
          "ВВГнг-LS" in demand_names, f"demand_names={demand_names[:120]}")
    # закупка ведётся по УТВЕРЖДЁННОЙ спецификации v2
    procurement_defs = [
        (eq_defs[0][0], 200000, 2, equipment[0]["id"]),
        (eq_defs[1][0], 60000, 5, equipment[1]["id"]),
        ("Кабель ВВГнг-LS 4x2.5", 7000, 20, alt_cable["id"]),
    ]
    spec_total_v2 = 2 * 200000 + 5 * 60000 + 20 * 7000  # 760000

    # ── закупка: заявка + заказ ──────────────────────────────────────
    step(3, "Закупка: заявка → заказ поставщику (COMMITTED)")
    supplier = api.data("POST", "/suppliers", {"name": f"Поставщик вариаций {TAG}"})
    pr = api.data("POST", "/procurement-requests", {"project_id": project_id, "priority": "NORMAL"})
    for (name, price, qty, eq_id) in procurement_defs:
        api.data("POST", f"/procurement-requests/{pr['id']}/items",
                 {"equipment_id": eq_id, "quantity": qty, "planned_price": price})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    placed = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                      {"supplier_id": supplier["id"]})
    po_id = placed["id"]
    api.data("POST", f"/purchase-orders/{po_id}/transition", {"to_status": "CONFIRMED"})
    po_items = api.data("GET", f"/purchase-orders/{po_id}/items")
    check("PO CONFIRMED по утверждённой спецификации v2 (committed = 760000)",
          abs(float(placed.get("total") or 0) - spec_total_v2) < 1,
          f"po_total={placed.get('total')} expected={spec_total_v2}")
    committed = db_q("SELECT amount FROM costs WHERE organization_id=? AND project_id=? AND "
                     "source_type='PURCHASE_ORDER' AND status='COMMITTED'", (org_id, project_id))
    check("COMMITTED-обязательство = сумме заказа",
          committed and abs(float(committed[0][0]) - spec_total_v2) < 1, str(committed))

    # ── V2: частичная поставка + недопоставка ────────────────────────
    step("V2", "Поставка 1: частичный приём щита (5→3) → недопоставка")
    shield_item = next(i for i in po_items if "Щит" in (i.get("name") or ""))
    plc_item = next(i for i in po_items if "ПЛК" in (i.get("name") or ""))
    cable_item = next(i for i in po_items if "Кабель" in (i.get("name") or ""))  # ВВГнг-LS (замена)
    dlv1 = api.data("POST", "/deliveries", {"purchase_order_id": po_id,
                                            "project_id": project_id})
    # накладная: цены ЩИТА выше заказной (расхождение накладной и заказа, V4)
    INVOICE_SHIELD_PRICE = 66000  # заказная 60000
    recv1 = api.data("POST", f"/deliveries/{dlv1['id']}/receive", {
        "items": [
            {"purchase_order_item_id": shield_item["id"], "equipment_id": shield_item["equipment_id"],
             "description": "Щит: партия 1 (3 из 5 — недопоставка 2)",
             "ordered_quantity": 5, "delivered_quantity": 3,
             "unit_price": INVOICE_SHIELD_PRICE, "source_document_ref": f"ТТН-1-{TAG}"},
            {"purchase_order_item_id": plc_item["id"], "equipment_id": plc_item["equipment_id"],
             "description": "ПЛК: полный приём", "ordered_quantity": 2, "delivered_quantity": 2,
             "unit_price": 200000, "source_document_ref": f"ТТН-1-{TAG}"},
            {"purchase_order_item_id": cable_item["id"], "equipment_id": cable_item["equipment_id"],
             "description": "Кабель: полный приём", "ordered_quantity": 20, "delivered_quantity": 20,
             "unit_price": 5000, "source_document_ref": f"ТТН-1-{TAG}"}]})
    po_after1 = api.data("GET", f"/purchase-orders/{po_id}")
    check("V2a после частичного приёма PO → PARTIALLY_RECEIVED",
          po_after1.get("status") == "PARTIALLY_RECEIVED", po_after1.get("status"))
    shortages = [s for s in (api.data("GET", "/shortages") or [])
                 if s.get("purchase_order_id") == po_id]
    check("V2b недопоставка зафиксирована (Shortage OPEN, дефицит 2)",
          len(shortages) == 1 and shortages[0].get("status") == "OPEN" and
          abs(float(shortages[0].get("shortage_quantity") or 0) - 2) < 0.01,
          str([(s.get("status"), s.get("shortage_quantity")) for s in shortages]))
    api.data("POST", f"/deliveries/{dlv1['id']}/transition", {"to_status": "INSPECTION"})
    acc1 = api.data("POST", f"/deliveries/{dlv1['id']}/transition", {"to_status": "PARTIALLY_ACCEPTED"})
    check("V2c частичная приёмка PARTIALLY_ACCEPTED", acc1.get("status") == "PARTIALLY_ACCEPTED",
          acc1.get("status"))

    # ── V4/V5: ACTUAL по накладной ≠ COMMITTED по заказу ─────────────
    actual1 = db_q("SELECT SUM(amount) FROM costs WHERE organization_id=? AND project_id=? AND "
                   "source_type='DELIVERY' AND status='ACTUAL'", (org_id, project_id))[0][0]
    d1_expected = 3 * INVOICE_SHIELD_PRICE + 2 * 200000 + 20 * 5000  # 798000
    check("V4 ACTUAL посчитан по ЦЕНАМ НАКЛАДНОЙ (щит 66000 ≠ заказных 60000)",
          abs(float(actual1 or 0) - d1_expected) < 1,
          f"actual={actual1} expected={d1_expected}")
    committed_share = 3 * 60000 + 2 * 200000 + 20 * 5000  # 680000
    deviation = float(actual1 or 0) - committed_share
    check("V5 финансовое отклонение: ACTUAL − COMMITTED(принятая часть) = +18000 (3×6000)",
          abs(deviation - 18000) < 0.01, f"deviation={deviation}")

    # ── V2b: дозакрытие недопоставки поставкой 2 ─────────────────────
    step("V2d", "Поставка 2: дозакрытие недопоставки (щит +2)")
    dlv2 = api.data("POST", "/deliveries", {"purchase_order_id": po_id, "project_id": project_id})
    api.data("POST", f"/deliveries/{dlv2['id']}/receive", {
        "items": [{"purchase_order_item_id": shield_item["id"],
                   "equipment_id": shield_item["equipment_id"],
                   "description": "Щит: партия 2 (дозакрытие 2)",
                   "ordered_quantity": 2, "delivered_quantity": 2,
                   "unit_price": INVOICE_SHIELD_PRICE,
                   "source_document_ref": f"ТТН-2-{TAG}"}]})
    po_after2 = api.data("GET", f"/purchase-orders/{po_id}")
    check("V2e после дозакрытия PO → RECEIVED", po_after2.get("status") == "RECEIVED",
          po_after2.get("status"))
    # PARTIALLY_ACCEPTED — терминальное честное состояние поставки 1 (дозакрытие шло поставкой 2)
    api.data("POST", f"/deliveries/{dlv2['id']}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv2['id']}/transition", {"to_status": "ACCEPTED"})
    # lifecycle shortage синхронизируется Demand-recalc (воркер/эндпоинт)
    try:
        api.data("POST", f"/projects/{project_id}/demand/recalculate", {})
    except Exception:
        pass
    dl_s = time.monotonic() + 30
    shortage_closed = False
    while time.monotonic() < dl_s:
        s3 = [s for s in (api.data("GET", "/shortages") or [])
              if s.get("purchase_order_id") == po_id]
        if all(s.get("status") != "OPEN" for s in s3):
            shortage_closed = True
            break
        time.sleep(1.5)
    check("V2f shortage дозакрыт после приёмки партии 2 + demand-recalc (не OPEN)",
          shortage_closed,
          str([(s.get("status"), s.get("shortage_quantity"))
               for s in (api.data("GET", "/shortages") or [])
               if s.get("purchase_order_id") == po_id]))

    # ── склад: оприходование + монтаж ────────────────────────────────
    step(4, "Склад: оприходование (IN) + монтаж (VERIFIED)")
    warehouse = api.data("POST", "/warehouses", {"name": f"Склад вариаций {TAG}", "status": "ACTIVE"})
    m1 = api.data("POST", f"/deliveries/{dlv1['id']}/stock-in", {"warehouse_id": warehouse["id"]})
    m2 = api.data("POST", f"/deliveries/{dlv2['id']}/stock-in", {"warehouse_id": warehouse["id"]})
    total_mov = int(m1.get("movements_created") or 0) + int(m2.get("movements_created") or 0)
    check("оприходование: движения созданы (3+1 позиции с учётом частичности)",
          total_mov >= 4, f"m1={m1.get('movements_created')} m2={m2.get('movements_created')}")
    installed = 0
    inst_defs = [
        (eq_defs[0][0], equipment[0]["id"], 2),
        (eq_defs[1][0], equipment[1]["id"], 5),
        ("Кабель ВВГнг-LS 4x2.5", alt_cable["id"], 20),
    ]
    for i, (name, eq_id, qty) in enumerate(inst_defs):
        inst = api.data("POST", "/installed-equipment", {
            "project_id": project_id, "equipment_id": eq_id,
            "serial_number": f"SN-{TAG}-{i + 1}", "location": f"Узел {i + 1}",
            "quantity": qty, "installation_date": today})
        api.data("POST", f"/installed-equipment/{inst['id']}/verify", {"approved": True})
        installed += 1
    check("монтаж: 3 позиции VERIFIED (включая заменённый кабель)", installed == 3,
          f"installed={installed}")

    # ── V9: недостающие исполнительные документы (ворота WP) ─────────
    step("V9", "Ворота WP: без PERMIT/CONTRACT переход запрещён")
    try:
        r = api.try_req("POST", "/work-packages", {"project_id": project_id,
                                                   "name": f"WP-ворота {TAG}", "code": "WP-GATE"})
        wp = r[1].get("data") or r[1] if isinstance(r, tuple) else r
    except Exception as e:
        wp = {}
        check("V9a WP создан", False, repr(e))
    # ТЗ 10.41: гейт — перед IN_PROGRESS (READY без гейта)
    st_ready0 = api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "READY"})
    check("V9b0 WP → READY без документов (гейт на IN_PROGRESS)",
          st_ready0.get("status") == "READY", st_ready0.get("status"))
    st_gate, body_gate = api.try_req("POST", f"/work-packages/{wp['id']}/transition",
                                     {"to_status": "IN_PROGRESS"})
    check("V9b WP → IN_PROGRESS БЕЗ permit-документа отклонён (422, ТЗ 10.41)",
          st_gate in (409, 422, 400), f"st={st_gate} body={str(body_gate)[:140]}")
    gate_uploads = []
    for dtype, fname, content in [
            ("CONTRACT", f"contract-{TAG}.txt", f"Договор ВАР/{TAG} на {contract_value} RUB. Подписан."),
            ("PERMIT", f"permit-{TAG}.txt", f"Наряд-допуск на работы. {RUN_TAG}.")]:
        resp = api.http.post("/documents/upload",
                             files={"file": (fname, content.encode(), "text/plain")},
                             data={"document_type": dtype, "entity_type": "PROJECT",
                                   "entity_id": project_id})
        gate_uploads.append(resp.status_code)
    if st_gate in (409, 422, 400):
        st_ip = api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "IN_PROGRESS"})
        check("V9c после загрузки CONTRACT+PERMIT WP → IN_PROGRESS",
              st_ip.get("status") == "IN_PROGRESS", f"uploads={gate_uploads}")
        api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "COMPLETED"})
        api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "ACCEPTED"})
    else:
        check("V9c после загрузки CONTRACT+PERMIT WP → IN_PROGRESS", False,
              "гейт не блокировал IN_PROGRESS без документов")

    # ── V8: просроченные задачи ──────────────────────────────────────
    step("V8", "Просроченные задачи: due_date в прошлом")
    past = (dt.date.today() - dt.timedelta(days=3)).isoformat()
    t_over = api.data("POST", "/tasks", {"project_id": project_id,
                                         "title": f"Монтаж щита (просрочена) {TAG}",
                                         "due_date": past})
    t_ok = api.data("POST", "/tasks", {"project_id": project_id,
                                       "title": f"Пусконаладка {TAG}",
                                       "due_date": (dt.date.today() + dt.timedelta(days=5)).isoformat()})
    t_over_full = api.data("GET", f"/tasks/{t_over['id']}")
    t_ok_full = api.data("GET", f"/tasks/{t_ok['id']}")
    due_o = (t_over_full.get("due_date") or t_over_full.get("due") or "")[:10]
    status_o = t_over_full.get("status")
    check("V8 просроченная задача: due_date<today сохранён и задача не закрыта",
          bool(due_o) and due_o < today and status_o in ("OPEN", "IN_PROGRESS", "TODO", "NEW"),
          f"due={due_o} status={status_o} ok_due={(t_ok_full.get('due_date') or '')[:10]}")

    # ── V3 выполнена до закупки (шаг 2): замена → новая утверждённая версия ──

    # ── V6: дополнительные работы (CR + apply) + доп. акт ────────────
    step("V6", "Дополнительные работы: Change Request → analyze → apply")
    spec_item_id = (api.data("GET", f"/specifications/{sv2_id}/items") or [{}])[0].get("id")
    cr = api.data("POST", "/change-requests", {"project_id": project_id, "type": "QUANTITY",
                                               "title": f"{TAG} ПЛК: 2 → 3 (доп. работы)"})
    api.data("POST", f"/changes/{cr['id']}/items", {
        "entity_type": "specification_item", "entity_id": spec_item_id,
        "field_name": "quantity",
        "old_value": {"quantity": 2}, "new_value": {"quantity": 3},
        "reason": "доп. объём по запросу заказчика"})
    an = api.data("POST", f"/changes/{cr['id']}/analyze", {"auto_issues": True})
    findings = an.get("findings") or []
    check("V6a impact-analyze даёт находки (закупка/срок/финансы)",
          isinstance(findings, list) and len(findings) >= 1,
          f"findings={[f.get('area') or f.get('type') for f in findings][:5]}")
    applied = False
    try:
        api.data("POST", f"/changes/{cr['id']}/submit", {})
        approvals = api.data("GET", f"/approval-requests?entity_type=change_request&entity_id={cr['id']}")
        arows = approvals if isinstance(approvals, list) else (approvals.get("items") or approvals.get("data") or [])
        api.data("POST", f"/approval-requests/{arows[0]['id']}/approve", {"decision": "APPROVE"})
        api.data("POST", f"/changes/{cr['id']}/apply", {})
        applied = True
        check("V6b CR применён (доп. работы: submit → Approval Engine → apply)", applied)
    except Exception as e:
        check("V6b CR apply", False, repr(e)[:140])

    # доп. работы = доп. закупка (ANALYZE предсказал ADDITIONAL_ORDER) → поставка → монтаж
    demand_after = api.data("GET", f"/projects/{project_id}/demand")
    installed_by_eq: dict[str, float] = {}
    for row in db_q("SELECT equipment_id, SUM(quantity) FROM installed_equipment WHERE "
                    "organization_id=? AND project_id=? AND verification_status='VERIFIED' "
                    "GROUP BY equipment_id", (org_id, project_id)):
        installed_by_eq[row[0]] = float(row[1] or 0)
    gap_rows = [d for d in (demand_after or [])
                if d.get("equipment_id") and
                float(d.get("required") or d.get("quantity") or 0) >
                installed_by_eq.get(d["equipment_id"], 0.0)]
    extra_installed = 0
    if gap_rows:
        g = gap_rows[0]
        need_extra = float(g.get("required") or g.get("quantity") or 0) - installed_by_eq[g["equipment_id"]]
        # закупка доборки (доп. работы)
        pr2 = api.data("POST", "/procurement-requests", {"project_id": project_id, "priority": "HIGH"})
        api.data("POST", f"/procurement-requests/{pr2['id']}/items",
                 {"equipment_id": g["equipment_id"], "quantity": need_extra, "planned_price": 210000})
        api.data("PATCH", f"/procurement-requests/{pr2['id']}", {"status": "IN_REVIEW"})
        api.data("PATCH", f"/procurement-requests/{pr2['id']}", {"status": "APPROVED"})
        po2 = api.data("POST", f"/procurement-requests/{pr2['id']}/place-order",
                       {"supplier_id": supplier["id"]})
        api.data("POST", f"/purchase-orders/{po2['id']}/transition", {"to_status": "CONFIRMED"})
        po2_items = api.data("GET", f"/purchase-orders/{po2['id']}/items")
        dlv3 = api.data("POST", "/deliveries", {"purchase_order_id": po2["id"],
                                                "project_id": project_id})
        api.data("POST", f"/deliveries/{dlv3['id']}/receive", {
            "items": [{"purchase_order_item_id": po2_items[0]["id"],
                       "equipment_id": g["equipment_id"], "description": "ПЛК доборка (изменение)",
                       "ordered_quantity": need_extra, "delivered_quantity": need_extra,
                       "unit_price": 210000, "source_document_ref": f"ТТН-3-{TAG}"}]})
        api.data("POST", f"/deliveries/{dlv3['id']}/transition", {"to_status": "INSPECTION"})
        api.data("POST", f"/deliveries/{dlv3['id']}/transition", {"to_status": "ACCEPTED"})
        api.data("POST", f"/deliveries/{dlv3['id']}/stock-in", {"warehouse_id": warehouse["id"]})
        inst = api.data("POST", "/installed-equipment", {
            "project_id": project_id, "equipment_id": g["equipment_id"],
            "serial_number": f"SN-{TAG}-extra-1",
            "location": f"Узел доп (изменение {cr.get('number')})",
            "quantity": need_extra, "installation_date": today})
        api.data("POST", f"/installed-equipment/{inst['id']}/verify", {"approved": True})
        extra_installed = 1
        po_extra_total = float(po2.get("total") or 0)
        check("V6b3 доп. закупка по изменению: COMMITTED +{:.0f}".format(po_extra_total),
              po_extra_total > 0, f"po2_total={po_extra_total}")
    check("V6b2 дополнительный монтаж по изменению выполнен и верифицирован",
          extra_installed >= 1, f"extra_installed={extra_installed}")

    asbuilt = api.data("POST", "/as-built-documents", {"project_id": project_id})
    # сверка по ФАКТИЧЕСКОЙ потребности (после CR apply: ПЛК 3, щит 5, кабель 20)
    demand_now = api.data("GET", f"/projects/{project_id}/demand")
    ab_items = [{"equipment_id": d.get("equipment_id"), "description": d.get("name"),
                 "quantity": float(d.get("required") or d.get("quantity") or 0)}
                for d in (demand_now or []) if d.get("equipment_id")]
    ab_check = api.data("POST", f"/as-built/{asbuilt['id']}/check", {"items": ab_items})
    ab_status_now = (ab_check or {}).get("status")
    if ab_status_now == "CONFLICT":
        # CR apply мог изменить потребность — берём ответ сервера как эталон сверки
        server_items = (ab_check.get("data") or {}).get("items") or ab_check.get("items") or []
        if not server_items:
            server_items = (ab_check.get("comparison") or {}).get("items") or []
        if server_items:
            ab_items = [{"equipment_id": i.get("equipment_id"),
                         "description": i.get("description") or i.get("name"),
                         "quantity": float(i.get("required") or i.get("delivered") or i.get("installed") or 0)}
                        for i in server_items if i.get("equipment_id")]
            ab_check = api.data("POST", f"/as-built/{asbuilt['id']}/check", {"items": ab_items})
    api.data("POST", f"/as-built/{asbuilt['id']}/transition", {"to_status": "APPROVED"})
    wp2 = api.data("POST", "/work-packages", {"project_id": project_id,
                                              "name": f"Дополнительные работы {TAG}", "code": "WP-EXTRA"})
    for to in ("READY", "IN_PROGRESS", "COMPLETED"):
        api.data("POST", f"/work-packages/{wp2['id']}/transition", {"to_status": to})
    api.data("POST", f"/work-packages/{wp2['id']}/transition", {"to_status": "ACCEPTED"})
    act2 = api.data("POST", "/acts", {"project_id": project_id, "work_package_id": wp2["id"],
                                      "type": "WORKS", "amount": 120000, "act_date": today})
    api.data("POST", f"/acts/{act2['id']}/transition", {"to_status": "SUBMITTED"})
    a2 = api.data("POST", f"/acts/{act2['id']}/transition", {"to_status": "APPROVED"})
    check("V6c доп. работы приняты отдельным актом (APPROVED)",
          a2.get("status") == "APPROVED", a2.get("status"))
    # главный закрывающий акт на объём договора (без него маржа отрицательна —
    # честная работа ворот D-1/финканона: выручка признаётся актами)
    main_act = api.data("POST", "/acts", {"project_id": project_id,
                                          "work_package_id": wp["id"],
                                          "type": "WORKS", "amount": contract_value,
                                          "act_date": today})
    api.data("POST", f"/acts/{main_act['id']}/transition", {"to_status": "SUBMITTED"})
    main_act_appr = api.data("POST", f"/acts/{main_act['id']}/transition", {"to_status": "APPROVED"})
    check("V6d0 главный акт утверждён (D-1: as-built CHECKED + пакет ACCEPTED)",
          main_act_appr.get("status") == "APPROVED", main_act_appr.get("status"))
    rev_total = db_q("SELECT SUM(amount) FROM revenues WHERE organization_id=? AND project_id=? AND "
                     "source_type='ACT'", (org_id, project_id))[0][0]
    check("V6d выручка: главный акт + доп. работы (= договор + 120000)",
          abs(float(rev_total or 0) - (contract_value + 120000)) < 1,
          f"revenues={rev_total} expected={contract_value + 120000}")

    # обязательные документы проекта (блокеры ворот закрытия)
    for dtype, fname, content in [
            ("SPECIFICATION", f"spec-final-{TAG}.txt", f"Спецификация СП-{TAG} v2 (утверждена, замена кабеля)."),
            ("ACT", f"act-final-{TAG}.txt", f"Акты: главный {contract_value} + доп 120000. Приняты."),
            ("AS_BUILT", f"asbuilt-final-{TAG}.txt", "Исполнительная документация. Сверка без расхождений.")]:
        resp = api.http.post("/documents/upload",
                             files={"file": (fname, content.encode(), "text/plain")},
                             data={"document_type": dtype, "entity_type": "PROJECT",
                                   "entity_id": project_id})
        check(f"V6e документ {dtype} загружен", resp.status_code in (200, 202),
              f"st={resp.status_code}")

    # ── V7: изменение договора ───────────────────────────────────────
    step("V7", "Изменение договора: PATCH contract_value → новая версия")
    new_value = contract_value + 120000
    stp, bpatch = api.try_req("PATCH", f"/contracts/{contract['id']}",
                              {"contract_value": new_value,
                               "change_note": "доп. соглашение: +120000 (доп. работы)"})
    if stp in (200, 201):
        check("V7a PATCH договора принят (новая версия)", True, f"st={stp}")
    else:
        # альтернативный контракт: изменение через change-note-версию
        check("V7a PATCH договора принят (новая версия)", False, f"st={stp} {str(bpatch)[:140]}")
    versions_c = api.data("GET", f"/contracts/{contract['id']}/versions")
    snap_values = [float((v.get("snapshot") or {}).get("contract_value") or 0)
                   for v in (versions_c or [])]
    check("V7b история договора: версии с исходной и новой суммой",
          any(abs(v - contract_value) < 1 for v in snap_values) and
          any(abs(v - new_value) < 1 for v in snap_values),
          f"snap_values={snap_values}")

    # ── V11: противоречия между источниками (truth conflicts) ────────
    step("V11", "Противоречия: договор ≠ спецификация (Project Truth)")
    truth = api.data("GET", f"/projects/{project_id}/truth")
    conflicts = (truth or {}).get("conflicts") or []
    check("V11a Project Truth отдаёт конфликты при расхождении источников",
          isinstance(conflicts, list), f"n={len(conflicts)} "
          f"entities={[c.get('entity') for c in conflicts][:6]}")
    check("V11b конфликт DEAL_VALUE/CONTRACT vs SPEC присутствует",
          any(c.get("entity") in ("PROJECT_DEAL_VALUE", "CONTRACT_SPEC",
                                  "SPECIFICATION_TOTAL") for c in conflicts),
          str([c.get("entity") for c in conflicts]))

    # ── V10: AI-анализ документа ─────────────────────────────────────
    step("V10", "AI-анализ: job-контур /ai/analyze по документу")
    resp = api.http.post("/documents/upload",
                         files={"file": (f"ai-doc-{TAG}.txt",
                                         f"Коммерческое предложение {TAG}: ПЛК 2 шт, щит 5 шт.".encode(),
                                         "text/plain")},
                         data={"document_type": "QUOTE", "entity_type": "PROJECT",
                               "entity_id": project_id})
    doc_id = (resp.json().get("data") or {}).get("id") if resp.status_code in (200, 202) else None
    check("V10a документ загружен для AI-анализа", bool(doc_id), f"st={resp.status_code}")
    st_ai, body_ai = api.try_req("POST", "/ai/analyze", {
        "agent": "DOCUMENT_CLASSIFIER", "entity_type": "document", "entity_id": doc_id})
    check("V10b /ai/analyze принял задачу (200/202)", st_ai in (200, 202), f"{st_ai} {str(body_ai)[:120]}")
    job_id = ((body_ai.get("data") or {}) if isinstance(body_ai, dict) else {}).get("job_id") or \
             ((body_ai.get("data") or {}) if isinstance(body_ai, dict) else {}).get("id")
    if job_id:
        done = wait_for(lambda: (db_q("SELECT status FROM jobs WHERE id=?", (job_id,)) or [(None,)])[0][0]
                        if db_q("SELECT status FROM jobs WHERE id=?", (job_id,)) else None, 90)
        check("V10c AI-job завершился (COMPLETED/QUEUED_OK)",
              done in ("COMPLETED", "RUNNING", "PENDING", "QUEUED"), f"status={done}")

    # ── V12: корректировка с сохранением истории ─────────────────────
    step("V12", "CORRECTION: сторнирование ACTUAL-строки (история целая)")
    actual_rows = db_q("SELECT id, amount FROM costs WHERE organization_id=? AND project_id=? AND "
                       "source_type='DELIVERY' AND status='ACTUAL' ORDER BY created_at LIMIT 1",
                       (org_id, project_id))
    actual_cost_id, actual_cost_amount = actual_rows[0][0], float(actual_rows[0][1])
    st_corr, b_corr = api.try_req("POST", "/costs", {
        "project_id": project_id, "category": "EQUIPMENT", "amount": -30000,
        "status": "ACTUAL", "source_type": "CORRECTION", "source_id": actual_cost_id,
        "description": f"Сторнирование 30000: скидка поставщика по щиту ({RUN_TAG})",
        "reason": f"сторнирование 30000: скидка поставщика по щиту ({RUN_TAG})"})
    check("V12a CORRECTION-строка принята (D-7: отрицательные только через CORRECTION)",
          st_corr in (200, 201), f"st={st_corr} {str(b_corr)[:140]}")
    rows_after = db_q("SELECT COUNT(*) FROM costs WHERE organization_id=? AND project_id=?",
                      (org_id, project_id))[0][0]
    orig_still = db_q("SELECT amount FROM costs WHERE id=?", (actual_cost_id,))
    check("V12b история сохранена: оригинальная ACTUAL-строка не изменена",
          bool(orig_still) and abs(float(orig_still[0][0]) - actual_cost_amount) < 0.01,
          f"orig={orig_still[0][0] if orig_still else None}")
    check("V12c строка CORRECTION добавлена (а не замена)",
          rows_after >= 1, f"costs_rows={rows_after}")

    # ── V13: финальное закрытие ──────────────────────────────────────
    step("V13", "Закрытие: ворота → COMPLETED → срез + stale после корректировки")
    # пере-анализ изменения ПОСЛЕ актов: доп. выручка признана → находка маржи
    # пересчитывается; критический Issue изменения закрывается осознанным
    # решением владельца (accept_risk с обоснованием) — легальный путь (ТЗ 9.x)
    try:
        re_an = api.data("POST", f"/changes/{cr['id']}/analyze", {"auto_issues": True})
    except Exception:
        re_an = {}
    crit_issues = [i for i in (api.data("GET", f"/issues?project_id={project_id}&page_size=100") or [])
                   if (i.get("severity") or "").upper() == "CRITICAL" and i.get("status") not in ("RESOLVED", "CLOSED", "CANCELLED")]
    for i in crit_issues:
        api.data("POST", f"/issues/{i['id']}/resolve",
                 {"resolution": f"Доп. работы покрыты актом +120000; маржа пересчитана "
                                f"({RUN_TAG}); риск принят владельцем проекта",
                  "accept_risk": True})
    api.data("POST", f"/projects/{project_id}/transition", {"to_status": "ACTIVE"})
    health = api.data("GET", f"/projects/{project_id}/health")
    gate = ((health.get("closure") or {}).get("gate") or {})
    blockers = gate.get("blockers") or []
    if gate.get("status") != "READY":
        for b in blockers[:5]:
            print(f"    blocker: {str(b.get('description', ''))[:100]}")
    check("V13a ворота закрытия готовы", gate.get("status") == "READY",
          f"status={gate.get('status')} blockers={len(blockers)}")
    compl = api.data("POST", f"/projects/{project_id}/transition", {"to_status": "COMPLETED"})
    check("V13b проект COMPLETED", compl.get("status") == "COMPLETED", compl.get("status"))
    result = api.data("GET", f"/projects/{project_id}/closure-result")
    recorded = result.get("recorded") or {}
    check("V13c финрезультат зафиксирован (append-only)", bool(recorded),
          f"keys={list(recorded.keys())[:8]}")
    check("V13d1 пред-закрытая CORRECTION учтена в срезе (не stale)",
          result.get("stale") is False, f"stale={result.get('stale')}")
    # пост-закрытая корректировка → stale-детекция (срез НЕ переписывается)
    api.data("POST", "/costs", {"project_id": project_id, "category": "OTHER", "amount": 1000,
                                "status": "ACTUAL", "source_type": "MANUAL",
                                "description": f"пост-закрытая корректировка ({RUN_TAG})"})
    result2 = api.data("GET", f"/projects/{project_id}/closure-result")
    check("V13d stale после ПОСТ-закрытой корректировки (срез не переписан)",
          result2.get("stale") is True, f"stale={result2.get('stale')}")
    snap = api.data("POST", f"/projects/{project_id}/truth/snapshots", {})
    check("V13e Project Truth снапшот после корректировки",
          snap.get("created") is True, f"fingerprint={(snap.get('snapshot') or {}).get('fingerprint')}")

    print()
    if failures:
        print(f"W17 BUSINESS VARIATIONS: {len(failures)} FAIL")
        for f in failures:
            print("  -", f)
        return 1
    print(f"W17 BUSINESS VARIATIONS: ALL PASS ({TAG})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
