#!/usr/bin/env python3
"""W1-5 / GAP-049 (DEF-027) — UNIQUE(delivery_id, purchase_order_item_id) приёмки.

Проверяет:
1. БД-уровень: повторная вставка DeliveryItem той же (delivery_id, po_item_id)
   в изолированной БД → IntegrityError (констрейнт ux_delivery_items_delivery_po_item);
2. межпроцессная гонка receive (2 процесса, файловое рандеву): ровно одна приёмка
   успешна, дублей DeliveryItem нет, received_quantity позиции заказа не удвоен
   (атомарный инкремент P0-F3 сохранён);
2b. W1-FINAL-HARDENING: N=5 независимых раундов гонки — проигравший НИКОГДА
   не получает 500 (детерминированный 409/422; autoflush-IntegrityError из
   отчёта FINAL RELEASE BLOCKER CLOSURE §5.5 закрыт фиксом в supply.py:
   явный flush до инкремента + классификатор ожидаемого UNIQUE-нарушения);
3. миграция b2c3d4e5f6a7 в цепочке (head);
4. канонический пример PO-2025-0192 не затрагивается (живая БД в тесте не участвует).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/delivery_unique_w15.py
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import time

BACKEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, BACKEND_DIR)
os.environ["MC_DATABASE_URL"] = "sqlite+aiosqlite:///" + os.path.join(
    BACKEND_DIR, "data", "modulcontrol.db")
sys.path.insert(0, os.path.join(BACKEND_DIR, "tests", "smoke"))

import httpx  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402
import datetime as dt  # noqa: E402

DB_PATH = os.environ.get("MC_DB_PATH", "")
BASE = os.environ.get("MC_SMOKE_BASE", "")
if not BASE or not DB_PATH:
    raise SystemExit("запуск только через tests/run_isolated.py")

TAG = f"W15-{int(time.time())}"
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
import sys, time, httpx
base, delivery_id, po_item_id, qty, eq_id, rdv, token = sys.argv[1:8]
# рандеву: оба воркера готовы → одновременный запуск
flag = rdv + "/go"
open(rdv + f"/ready-{sys.argv[8]}", "w").close()
while not __import__("os").path.exists(flag):
    time.sleep(0.01)
client = httpx.Client(base_url=base, timeout=30)
r = client.post(f"/deliveries/{delivery_id}/receive",
                headers={"Authorization": f"Bearer {token}"},
                json={"items": [{"purchase_order_item_id": po_item_id, "description": "Позиция",
                                 "ordered_quantity": float(qty), "delivered_quantity": float(qty),
                                 "equipment_id": eq_id}]})
print(f"RACE_STATUS={r.status_code}")
'''


def build_chain(api, tag: str) -> dict:
    """цепочка: проект → спека → PR → place-order → CONFIRMED → delivery."""
    eq = api.data("POST", "/equipment", {"name": f"{tag} Позиция", "unit": "шт"})
    project = api.data("POST", "/projects", {"name": f"Проект W15 {tag}"})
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


def race_two_workers(base: str, token: str, delivery_id: str, po_item_id: str,
                     eq_id: str, qty: int = 10) -> list[int]:
    """межпроцессная гонка 2 receive (файловое рандеву) → отсортированные коды."""
    with tempfile.TemporaryDirectory(prefix="mc-w15-") as rdv:
        worker = os.path.join(rdv, "worker.py")
        open(worker, "w").write(WORKER_SRC)
        env = os.environ.copy()
        procs = [subprocess.Popen(
            ["/home/z/.venv/bin/python3", worker, base, delivery_id, po_item_id, str(qty),
             eq_id, rdv, token, str(i)], env=env, stdout=subprocess.PIPE, text=True)
            for i in range(2)]
        deadline = time.time() + 10
        while time.time() < deadline and len([f for f in os.listdir(rdv) if f.startswith("ready")]) < 2:
            time.sleep(0.02)
        open(os.path.join(rdv, "go"), "w").close()
        outs = [p.communicate(timeout=60)[0].strip() for p in procs]
        return sorted(int(o.split("=")[1]) for o in outs if "RACE_STATUS=" in o)


def main() -> int:
    api = Api()
    token = register_or_login(api)
    api.http.headers["Authorization"] = f"Bearer {token}"

    # --- 1. БД-уровень: UNIQUE-констрейнт (цепочка под него строится ниже)
    ch = build_chain(api, TAG)
    eq, po_item_id, delivery = ch["eq"], ch["po_item"], ch["delivery"]
    idx = db_rows("SELECT name FROM sqlite_master WHERE type='index' AND name='ux_delivery_items_delivery_po_item'")
    check("UNIQUE-индекс ux_delivery_items_delivery_po_item существует", bool(idx))
    con = sqlite3.connect(DB_PATH)
    dup_blocked = False
    try:
        con.execute("INSERT INTO delivery_items (id, delivery_id, purchase_order_item_id, description, "
                    "ordered_quantity, delivered_quantity) VALUES ('w15-dup-test', ?, ?, 'dup', 1, 1)",
                    (delivery, po_item_id))
        # первая вставка той же пары — эмулируем существующую позицию приёмки
        con.execute("INSERT INTO delivery_items (id, delivery_id, purchase_order_item_id, description, "
                    "ordered_quantity, delivered_quantity) VALUES ('w15-dup-test-2', ?, ?, 'dup2', 1, 1)",
                    (delivery, po_item_id))
        con.commit()
    except sqlite3.IntegrityError:
        dup_blocked = True
        con.rollback()
    finally:
        con.execute("DELETE FROM delivery_items WHERE id IN ('w15-dup-test','w15-dup-test-2')")
        con.commit()
        con.close()
    check("повторная вставка (delivery_id, po_item_id) → IntegrityError (БД-уровень)", dup_blocked)

    # --- 2. межпроцессная гонка receive
    codes = race_two_workers(BASE, token, delivery, po_item_id, eq)
    check("гонка: ровно одна приёмка успешна (200), вторая отклонена (409/422)",
          codes and codes[0] == 200 and codes[1] in (409, 422), f"codes={codes}")
    items = db_rows("SELECT count(*) FROM delivery_items WHERE delivery_id=?", (delivery,))
    check("гонка: ровно ОДИН DeliveryItem (не два)", items and items[0][0] == 1, str(items))
    rq = db_rows("SELECT received_quantity FROM purchase_order_items WHERE id=?", (po_item_id,))
    check("атомарный инкремент: received_quantity = 10 (не удвоен)", rq and float(rq[0][0]) == 10.0, str(rq))
    dlv = db_rows("SELECT status FROM deliveries WHERE id=?", (delivery,))
    check("поставка в RECEIVED", dlv and dlv[0][0] == "RECEIVED", str(dlv))

    # --- 2b. W1-FINAL-HARDENING: N=5 независимых раундов — проигравший НИКОГДА
    #     не получает 500 (детерминированный 409/422; дефект autoflush-500 из
    #     отчёта FINAL RELEASE BLOCKER CLOSURE §5.5 закрыт фиксом в supply.py)
    never500 = True
    for r in range(1, 6):
        ch_r = build_chain(api, f"{TAG}R{r}")
        codes_r = race_two_workers(BASE, token, ch_r["delivery"], ch_r["po_item"], ch_r["eq"])
        loser_ok = bool(codes_r) and codes_r[0] == 200 and codes_r[1] in (409, 422)
        it_r = db_rows("SELECT count(*) FROM delivery_items WHERE delivery_id=?", (ch_r["delivery"],))
        rq_r = db_rows("SELECT received_quantity FROM purchase_order_items WHERE id=?", (ch_r["po_item"],))
        inv_ok = bool(it_r) and it_r[0][0] == 1 and bool(rq_r) and float(rq_r[0][0]) == 10.0
        if not (loser_ok and inv_ok and 500 not in codes_r):
            never500 = False
        check(f"раунд {r}/5: коды={codes_r}, проигравший 409/422 (без 500), 1 item, rq=10",
              loser_ok and inv_ok and 500 not in codes_r)
    check("5 раундов: 500 ни разу не получен (фикс детерминированного 409 работает)", never500)

    # --- 3. повторный receive после приёмки → 422 (статус-машина)
    st, _ = api.try_req("POST", f"/deliveries/{delivery}/receive",
                        {"items": [{"purchase_order_item_id": po_item_id, "description": "x",
                                    "ordered_quantity": 1, "delivered_quantity": 1}]})
    check("повторный receive по принятой поставке → 422", st == 422, f"st={st}")
    items2 = db_rows("SELECT count(*) FROM delivery_items WHERE delivery_id=?", (delivery,))
    check("дублей после повторной попытки нет", items2 and items2[0][0] == 1, str(items2))

    # (цепочка миграций с b2c3d4e5f6a7 проверяется tests/migrations_apply_from_zero.py;
    #  изолированный контур создаёт схему через create_all — индекс объявлен в модели)

    api.http.close()
    print()
    if failures:
        print(f"ИТОГО W1-5: FAIL ({len(failures)}): {failures}")
        return 1
    print("ИТОГО W1-5: PASS — уникальность приёмки на уровне БД + гонка закрыта (GAP-049); "
          "5/5 раундов без 500 (W1-FINAL-HARDENING)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
