#!/usr/bin/env python3
"""W1-FINAL-HARDENING (trace 1a14b8dbf96dca79) — целевой зонд конкурентной приёмки.

Закрывает раздел 3 задания FINAL HARDENING: не менее 10 независимых раундов
межпроцессной гонки receive на полностью изолированном контуре
(run_isolated.py: отдельный uvicorn, временная SQLite-БД, живой backend :3010
и постоянная БД не используются) с контролем:

  A. HTTP-коды: ровно одна приёмка 200; проигравший — детерминированный 409
     (ENTITY_CONFLICT / DELIVERY_DUPLICATE_ITEM) либо 422 (VALIDATION_ERROR,
     статус-машина: старт после победителя); 500 ЗАПРЕЩЁН (дефект
     autoflush-IntegrityError из отчёта FINAL RELEASE BLOCKER CLOSURE §5.5
     закрыт фиксом в supply.py — явный flush до инкремента).
  B. Записи: ровно 1 DeliveryItem на поставку; received_quantity = 10 (не удвоен).
  C. Откат проигравшей транзакции: артефакты ТОЛЬКО победителя —
     events(DELIVERY_RECEIVED)=1, audit_logs(RECEIVE)=1, delivery_audits=1.
  D. Idempotency-Key (ТЗ 5.48–5.51): повтор с тем же ключом → replay
     сохранённого ответа (Idempotency-Replayed: true), дублей нет.
  E. Ретрай после приёмки → 422 (повторная приёмка запрещена, ТЗ 10.37).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/delivery_race_hardening_probe.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time

BACKEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, BACKEND_DIR)
sys.path.insert(0, os.path.join(BACKEND_DIR, "tests", "smoke"))

import httpx  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402
import datetime as dt  # noqa: E402

DB_PATH = os.environ.get("MC_DB_PATH", "")
BASE = os.environ.get("MC_SMOKE_BASE", "")
if not BASE or not DB_PATH:
    raise SystemExit("запуск только через tests/run_isolated.py")

N_ROUNDS = 10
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


WORKER_SRC = '''#!/usr/bin/env python3
import sys, time, json, httpx
base, delivery_id, po_item_id, qty, eq_id, rdv, token, idx = sys.argv[1:9]
# минимизация разброса рандеву: клиент создаётся ДО флага, опрос 1мс
client = httpx.Client(base_url=base, timeout=30)
flag = rdv + "/go"
open(rdv + f"/ready-{idx}", "w").close()
while not __import__("os").path.exists(flag):
    time.sleep(0.001)
r = client.post(f"/deliveries/{delivery_id}/receive",
                headers={"Authorization": f"Bearer {token}"},
                json={"items": [{"purchase_order_item_id": po_item_id, "description": "Позиция",
                                 "ordered_quantity": float(qty), "delivered_quantity": float(qty),
                                 "equipment_id": eq_id}]})
try:
    body = r.json()
except Exception:
    body = {}
err = body.get("error") or {}
print(f"RACE_STATUS={r.status_code}")
print(f"RACE_CODE={err.get('code', 'OK')}")
print(f"RACE_HINT={(err.get('details') or {}).get('code_hint', '-')}")
'''


def build_chain(api, tag: str) -> dict:
    """проект → спека → PR → place-order → CONFIRMED → delivery."""
    eq = api.data("POST", "/equipment", {"name": f"{tag} Позиция", "unit": "шт"})
    project = api.data("POST", "/projects", {"name": f"Проект HARD {tag}"})
    spec = api.data("POST", "/specifications", {"project_id": project["id"], "name": f"{tag} Спека"})
    version = api.data("POST", f"/projects/{project['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": f"{tag} Позиция спеки", "equipment_id": eq["id"],
                   "quantity": 10, "unit": "шт", "unit_price": 65000}]})
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")
    supplier = api.data("POST", "/suppliers", {"name": f"{tag} Поставщик"})
    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"], "priority": "HIGH"})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": eq["id"], "quantity": 10, "planned_price": 65000})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": supplier["id"], "expected_delivery_date": tomorrow})
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    po_item_id = api.data("GET", f"/purchase-orders/{po['id']}/items")[0]["id"]
    delivery = api.data("POST", "/deliveries", {"purchase_order_id": po["id"], "project_id": project["id"]})
    return {"eq": eq["id"], "po": po["id"], "po_item": po_item_id, "delivery": delivery["id"]}


def run_race(delivery_id: str, po_item_id: str, eq_id: str, token: str, qty: int = 10) -> list[dict]:
    """2 процесса с файловым рандеву; возвращает [{status, code, hint}, ...]."""
    with tempfile.TemporaryDirectory(prefix="mc-hard-race-") as rdv:
        worker = os.path.join(rdv, "worker.py")
        open(worker, "w").write(WORKER_SRC)
        procs = [subprocess.Popen(
            ["/home/z/.venv/bin/python3", worker, BASE, delivery_id, po_item_id, str(qty),
             eq_id, rdv, token, str(i)], env=os.environ.copy(),
            stdout=subprocess.PIPE, text=True) for i in range(2)]
        deadline = time.time() + 10
        while time.time() < deadline and len([f for f in os.listdir(rdv) if f.startswith("ready")]) < 2:
            time.sleep(0.02)
        open(os.path.join(rdv, "go"), "w").close()
        results = []
        for p in procs:
            out, _ = p.communicate(timeout=60)
            d = {}
            for line in out.strip().splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    d[k] = v
            results.append({"status": int(d.get("RACE_STATUS", 0)),
                            "code": d.get("RACE_CODE", "?"),
                            "hint": d.get("RACE_HINT", "?")})
        return sorted(results, key=lambda r: r["status"])


def main() -> int:
    api = Api()
    token = register_or_login(api)
    api.http.headers["Authorization"] = f"Bearer {token}"
    rounds: list[dict] = []

    print(f"=== Зонд W1-FINAL-HARDENING: {N_ROUNDS} раундов конкурентной приёмки ===")
    for i in range(1, N_ROUNDS + 1):
        ch = build_chain(api, f"HARD{i}-{int(time.time())}")
        outs = run_race(ch["delivery"], ch["po_item"], ch["eq"], token)
        statuses = [o["status"] for o in outs]
        winners = [o for o in outs if o["status"] == 200]
        losers = [o for o in outs if o["status"] != 200]

        items = db_rows("SELECT COUNT(*) FROM delivery_items WHERE delivery_id=?", (ch["delivery"],))[0][0]
        rq = db_rows("SELECT received_quantity FROM purchase_order_items WHERE id=?", (ch["po_item"],))[0][0]
        dlv = db_rows("SELECT status FROM deliveries WHERE id=?", (ch["delivery"],))[0][0]
        ev = db_rows("SELECT COUNT(*) FROM events WHERE entity_id=? AND event_type='DELIVERY_RECEIVED'",
                     (ch["delivery"],))[0][0]
        au = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_id=? AND entity_type='delivery' AND action='RECEIVE'",
                     (ch["delivery"],))[0][0]
        da = db_rows("SELECT COUNT(*) FROM delivery_audits WHERE delivery_id=?", (ch["delivery"],))[0][0]

        ok_winner = len(winners) == 1
        ok_loser = all(o["status"] in (409, 422) for o in losers) and len(losers) == 1
        ok_409_contract = all(o["code"] == "ENTITY_CONFLICT" and o["hint"] == "DELIVERY_DUPLICATE_ITEM"
                              for o in losers if o["status"] == 409)
        ok_422_contract = all(o["code"] == "VALIDATION_ERROR" for o in losers if o["status"] == 422)
        ok_no500 = 500 not in statuses
        ok_records = items == 1 and float(rq) == 10.0 and dlv == "RECEIVED"
        ok_rollback = ev == 1 and au == 1 and da == 1

        round_ok = all([ok_winner, ok_loser, ok_409_contract, ok_422_contract,
                        ok_no500, ok_records, ok_rollback])
        check(f"раунд {i:2d}/{N_ROUNDS}: статусы={statuses}, "
              f"loser_code={[o['code'] for o in losers]}, hint={[o['hint'] for o in losers]}",
              round_ok,
              f"items={items} rq={rq} dlv={dlv} ev={ev} au={au} da={da}")
        rounds.append({"round": i, "statuses": statuses,
                       "loser": [{"code": o["code"], "hint": o["hint"]} for o in losers],
                       "delivery_items": items, "received_quantity": float(rq),
                       "delivery_status": dlv, "events": ev, "audit_logs": au,
                       "delivery_audits": da, "ok": round_ok})

        # E: ретрай после приёмки → 422, дублей нет (ТЗ 10.37)
        st, _ = api.try_req("POST", f"/deliveries/{ch['delivery']}/receive",
                            {"items": [{"purchase_order_item_id": ch["po_item"], "description": "retry",
                                        "ordered_quantity": 1, "delivered_quantity": 1}]})
        items_after = db_rows("SELECT COUNT(*) FROM delivery_items WHERE delivery_id=?",
                              (ch["delivery"],))[0][0]
        check(f"раунд {i:2d}: ретрай после приёмки → 422, дублей нет", st == 422 and items_after == 1,
              f"st={st} items={items_after}")
        rounds[-1]["retry_status"] = st

    # D: Idempotency-Key (ТЗ 5.48–5.51) — повтор с тем же ключом
    print("--- Idempotency-Key ---")
    ch = build_chain(api, f"HARDIDEM-{int(time.time())}")
    key = f"hard-idem-{int(time.time())}"
    body = {"items": [{"purchase_order_item_id": ch["po_item"], "description": "idem",
                       "ordered_quantity": 10, "delivered_quantity": 10, "equipment_id": ch["eq"]}]}
    h = {"Authorization": f"Bearer {token}", "Idempotency-Key": key}
    r1 = httpx.post(f"{BASE}/deliveries/{ch['delivery']}/receive", headers=h, json=body, timeout=30)
    r2 = httpx.post(f"{BASE}/deliveries/{ch['delivery']}/receive", headers=h, json=body, timeout=30)
    items = db_rows("SELECT COUNT(*) FROM delivery_items WHERE delivery_id=?", (ch["delivery"],))[0][0]
    rq = db_rows("SELECT received_quantity FROM purchase_order_items WHERE id=?", (ch["po_item"],))[0][0]
    idem_ok = (r1.status_code == 200 and r2.status_code == 200
               and str(r2.headers.get("idempotency-replayed", "")).lower() == "true"
               and r1.text == r2.text and items == 1 and float(rq) == 10.0)
    check("Idempotency-Key: replay 200 + Idempotency-Replayed:true + тело идентично + без дублей",
          idem_ok,
          f"r1={r1.status_code} r2={r2.status_code} hdr={r2.headers.get('idempotency-replayed')} "
          f"same={r1.text == r2.text} items={items} rq={rq}")

    # F: ДЕТЕРМИНИРОВАННЫЙ путь flush→IntegrityError→409: дубль позиции
    # заказа ВНУТРИ одного запроса приёмки — та же точка нарушения UNIQUE
    # (явный flush до инкремента), что и в гонке, но без зависимости от
    # таймингов процессов. ДО фикса этот же ввод давал 500 (autoflush вне try).
    print("--- Детерминированный 409 (дубль позиции в одном запросе) ---")
    ch = build_chain(api, f"HARDDUP-{int(time.time())}")
    st, body_dup = api.try_req("POST", f"/deliveries/{ch['delivery']}/receive",
                               {"items": [
                                   {"purchase_order_item_id": ch["po_item"], "description": "первая",
                                    "ordered_quantity": 10, "delivered_quantity": 10,
                                    "equipment_id": ch["eq"]},
                                   {"purchase_order_item_id": ch["po_item"], "description": "дубль",
                                    "ordered_quantity": 10, "delivered_quantity": 10,
                                    "equipment_id": ch["eq"]}]})
    items_dup = db_rows("SELECT COUNT(*) FROM delivery_items WHERE delivery_id=?", (ch["delivery"],))[0][0]
    rq_dup = db_rows("SELECT received_quantity FROM purchase_order_items WHERE id=?", (ch["po_item"],))[0][0]
    dlv_dup = db_rows("SELECT status FROM deliveries WHERE id=?", (ch["delivery"],))[0][0]
    err_dup = (body_dup or {}).get("error") or {}
    dup_ok = (st == 409 and err_dup.get("code") == "ENTITY_CONFLICT"
              and (err_dup.get("details") or {}).get("code_hint") == "DELIVERY_DUPLICATE_ITEM"
              and items_dup == 0 and float(rq_dup) == 0.0
              and dlv_dup not in ("RECEIVED", "ACCEPTED", "PARTIALLY_ACCEPTED"))
    check("дубль позиции в одном запросе → 409 DELIVERY_DUPLICATE_ITEM, полная откатка "
          "(0 позиций, инкремент снят, статус поставки не изменён)", dup_ok,
          f"st={st} code={err_dup.get('code')} hint={(err_dup.get('details') or {}).get('code_hint')} "
          f"items={items_dup} rq={rq_dup} dlv={dlv_dup}")

    # Сводка
    loser_codes = {}
    for r in rounds:
        for l in r["loser"]:
            loser_codes[l["code"]] = loser_codes.get(l["code"], 0) + 1
    summary = {
        "probe": "W1-FINAL-HARDENING race probe",
        "rounds": N_ROUNDS,
        "all_rounds_ok": all(r["ok"] for r in rounds),
        "loser_code_distribution": loser_codes,
        "no_500_in_any_round": all(500 not in r["statuses"] for r in rounds),
        "deterministic_409_ok": dup_ok,
        "idempotency_ok": idem_ok,
        "round_details": rounds,
    }
    print(json.dumps({k: v for k, v in summary.items() if k != "round_details"},
                     ensure_ascii=False, indent=1))

    api.http.close()
    if failures:
        print(f"\nИТОГО ЗОНД: FAIL ({len(failures)}): {failures}")
        return 1
    print("\nИТОГО ЗОНД: PASS — 10/10 раундов без 500; проигравший в гонке детерминированно "
          "409 (ENTITY_CONFLICT/DELIVERY_DUPLICATE_ITEM) или 422 (статус-машина); "
          "путь flush→IntegrityError→409 доказан детерминированной секцией дубля; "
          "откат проигравшего полон; Idempotency-Key работает")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
