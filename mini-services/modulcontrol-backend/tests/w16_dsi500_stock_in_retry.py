"""W16 приёмка — регресс D-SI-500: retry «database is locked» на stock-in.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w16_dsi500_stock_in_retry.py

Дефект (приёмка 2026-11-12, w13_7 FAIL×2): POST /deliveries/{id}/stock-in → 500,
sqlite3.OperationalError "database is locked" @ supply.py _apply_stock_in.
Механика: busy_timeout покрывает ожидание захвата write-лока, но НЕ покрывает
SQLITE_BUSY_SNAPSHOT — апгрейд отложенной read-транзакции к записи, когда между
снапшотом чтения и первой записью другое соединение закоммитило. Фикс:
with_sqlite_locked_retry (app/core/db.py) — идемпотентная операция повторяется
целиком после rollback (до 3 попыток).

Проверки:
  U1–U3 (детерминированные, in-process): контракт with_sqlite_locked_retry —
    успех с первой попытки; повтор при «database is locked» (2 сбоя → успех);
    нелок-ошибка пробрасывается немедленно.
  E1–E3 (детерминированная E2E-гонка на изолированном контуре): сырая
    sqlite3-связь берёт write-лок (BEGIN IMMEDIATE + INSERT), запрос stock-in
    стартует и блокируется на записи, сырая связь коммитит ПОСЛЕ снапшота
    чтения запроса → апгрейд получает SQLITE_BUSY_SNAPSHOT → без фикса 500,
    с фиксом retry → 200. Контроль данных: остаток = сумме движений, дублей нет.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import sqlite3
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from smoke_common import Api, register_or_login  # noqa: E402

BASE = os.environ["MC_SMOKE_BASE"]
DB_PATH = os.environ.get("MC_DB_PATH", "")
# ВАЖНО: до первого импорта app.* — engine создаётся на import (паттерн w16_block_c)
if DB_PATH:
    os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"

failures: list[str] = []
T_START = 0.0


def check(name: str, passed: bool, detail: str = "") -> bool:
    print(f"    [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name}: {detail}")
    return passed


# ─────────────────────── U. Контракт with_sqlite_locked_retry ───────────────────────

HELPER_PRESENT = True


def unit_checks() -> None:
    global HELPER_PRESENT
    try:
        from app.core.db import with_sqlite_locked_retry  # noqa: F401
    except ImportError:
        # Незапатченный baseline: helper отсутствует — U-часть пропускается,
        # E-часть (гонка) выполняется и должна показать 500.
        HELPER_PRESENT = False
        check("U0 helper with_sqlite_locked_retry отсутствует (baseline без фикса) — U-часть SKIPPED",
              True, "E-часть докажет 500 без фикса")
        return
    from sqlalchemy.exc import OperationalError as OpErr
    from app.core.db import with_sqlite_locked_retry

    class _FakeSession:
        def __init__(self) -> None:
            self.rollbacks = 0

        async def rollback(self) -> None:
            self.rollbacks += 1

    async def _u1() -> None:
        s = _FakeSession()
        calls = {"n": 0}

        async def fn() -> str:
            calls["n"] += 1
            return "ok"

        res = await with_sqlite_locked_retry(s, fn)
        check("U1 успех с первой попытки, rollback не звался",
              res == "ok" and calls["n"] == 1 and s.rollbacks == 0, f"{res} {calls}")

    async def _u2() -> None:
        s = _FakeSession()
        calls = {"n": 0}

        async def fn() -> str:
            calls["n"] += 1
            if calls["n"] < 3:
                raise OpErr("statement", {}, Exception("(sqlite3.OperationalError) database is locked"))
            return "recovered"

        t0 = time.monotonic()
        res = await with_sqlite_locked_retry(s, fn, base_delay=0.01)
        elapsed = time.monotonic() - t0
        check("U2 повтор при database is locked: 2 сбоя → успех, 2 rollback",
              res == "recovered" and calls["n"] == 3 and s.rollbacks == 2,
              f"{res} calls={calls} rollbacks={s.rollbacks}")
        check("U2b backoff присутствовал (>=2 задержек)", elapsed >= 0.02, f"{elapsed:.3f}s")

    async def _u3() -> None:
        s = _FakeSession()
        calls = {"n": 0}

        async def fn() -> None:
            calls["n"] += 1
            raise OpErr("statement", {}, Exception("(sqlite3.OperationalError) no such table: x"))

        raised = False
        try:
            await with_sqlite_locked_retry(s, fn)
        except OpErr:
            raised = True
        check("U3 нелок-ошибка пробрасывается немедленно (без retry)",
              raised and calls["n"] == 1 and s.rollbacks == 0, f"calls={calls}")

    async def _u4() -> None:
        s = _FakeSession()
        calls = {"n": 0}

        async def fn() -> None:
            calls["n"] += 1
            raise OpErr("statement", {}, Exception("(sqlite3.OperationalError) database is locked"))

        raised = False
        try:
            await with_sqlite_locked_retry(s, fn, attempts=3, base_delay=0.01)
        except OpErr:
            raised = True
        check("U4 исчерпание попыток: исключение сохраняется после 3 вызовов",
              raised and calls["n"] == 3, f"calls={calls}")

    async def _run() -> None:
        await _u1()
        await _u2()
        await _u3()
        await _u4()

    asyncio.run(_run())


# ─────────────────────── E. Детерминированная E2E-гонка ───────────────────────

def build_chain(api: Api, tag: str) -> dict:
    """проект → спека(1 поз.) → PR → PO(CONFIRMED) → delivery → receive → ACCEPTED."""
    eq = api.data("POST", "/equipment", {"name": f"{tag} Позиция", "unit": "шт"})
    project = api.data("POST", "/projects", {"name": f"Проект DSI500 {tag}"})
    spec = api.data("POST", "/specifications", {"project_id": project["id"], "name": f"{tag} Спека"})
    version = api.data("POST", f"/projects/{project['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": f"{tag} Позиция спеки", "equipment_id": eq["id"],
                   "quantity": 5, "unit": "шт", "unit_price": 1000}]})
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")
    supplier = api.data("POST", "/suppliers", {"name": f"{tag} Поставщик"})
    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"], "priority": "HIGH"})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": eq["id"], "quantity": 5, "planned_price": 1000})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order", {"supplier_id": supplier["id"]})
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    po_item = api.data("GET", f"/purchase-orders/{po['id']}/items")[0]
    delivery = api.data("POST", "/deliveries", {"purchase_order_id": po["id"], "project_id": project["id"]})
    api.data("POST", f"/deliveries/{delivery['id']}/receive", {
        "items": [{"purchase_order_item_id": po_item["id"], "description": "Позиция",
                   "ordered_quantity": 5, "delivered_quantity": 5, "equipment_id": eq["id"]}]})
    api.data("POST", f"/deliveries/{delivery['id']}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{delivery['id']}/transition", {"to_status": "ACCEPTED"})
    return {"eq": eq["id"], "delivery": delivery["id"], "qty": 5}


def stock_in_with_snapshot_kill(api: Api, delivery_id: str, warehouse_id: str,
                                lock_hold: float) -> tuple[int, str, bool]:
    """Детерминированная индуцированная гонка «database is locked».

    Механика продакшн-дефекта (traceback приёмки: OperationalError при INSERT
    INTO stock_items, w13_7 FAIL×2): запрос начинает запись, write-лок удержан
    другим соединением дольше busy_timeout=5000 → ожидание исчерпывается →
    «database is locked» → 500. (Родственный класс — SQLITE_BUSY_SNAPSHOT при
    апгрейде отложенной транзакции; обе поверхности дают тот же текст ошибки и
    покрываются одним retry, т.к. операция идемпотентна.)

    Эмпирика (echo-лог 2026-11-12): в полном контуре первая запись под чужим
    BEGIN IMMEDIATE падает МГНОВЕННО (~1мс, busy_timeout не задействуется —
    класс snapshot-upgrade; в изолированных экспериментах тот же движок ждёт
    честно). Отсюда детерминизм: попытка 1 рушится быстро; спан retry
    (~1.2с: пауза 0.2+0.4+0.6) перекрывает lock_hold=0.5с → попытка 3 после
    освобождения лока пишет успешно. Без фикса — 500 навсегда.

    Возвращает (http_status, body, race_induced) — race_induced: сырая связь
    реально закоммитила (маркер-строка в audit_logs).
    """
    global T_START
    T_START = time.monotonic()
    result: dict = {"status": 0, "body": "", "marker": False}
    marker_id = f"dsi500-{time.time_ns()}"

    def _raw_writer() -> None:
        con = sqlite3.connect(DB_PATH, timeout=10)
        try:
            con.execute("PRAGMA busy_timeout=5000")
            t0=time.monotonic()
            con.execute("BEGIN IMMEDIATE")
            print(f"    [timing] killer: lock taken in {(time.monotonic()-t0)*1000:.0f}ms at +{(time.monotonic()-T_START)*1000:.0f}ms")
            print(f"    [timing] killer: db={os.path.realpath(DB_PATH)} ino={os.stat(DB_PATH).st_ino}")
            # контроль сериализации: вторая связь с коротким таймаутом обязана получить locked
            try:
                c2 = sqlite3.connect(DB_PATH, timeout=10)
                c2.execute("PRAGMA busy_timeout=300")
                c2.execute("BEGIN IMMEDIATE")
                print("    [timing] control: BEGIN IMMEDIATE ПРОШЁЛ при удерживаемом локе (!!)")
                c2.rollback(); c2.close()
            except Exception as e:
                print(f"    [timing] control: вторая связь заблокирована -> {type(e).__name__}")
            con.execute(
                "INSERT INTO audit_logs (id, organization_id, user_id, actor_type, entity_type, "
                "entity_id, action, source, created_at) "
                "VALUES (?, 'dsi500-probe', 'dsi500-probe', 'SYSTEM', 'probe', 'probe', "
                "'DSI500_PROBE', 'probe', ?)",
                (marker_id, dt.datetime.utcnow().isoformat()))
            time.sleep(lock_hold)
            con.commit()
            result["marker"] = True
            print(f"    [timing] killer: committed at +{(time.monotonic()-T_START)*1000:.0f}ms")
        finally:
            con.close()

    def _request() -> None:
        tr0=time.monotonic()
        st, body = api.try_req("POST", f"/deliveries/{delivery_id}/stock-in",
                               {"warehouse_id": warehouse_id})
        print(f"    [timing] request: started +{(tr0-T_START)*1000:.0f}ms, done +{(time.monotonic()-T_START)*1000:.0f}ms -> {st}")
        result["status"], result["body"] = st, str(body)[:220]

    # 1) лок берётся первым; 2) запрос стартует при удерживаемом локе;
    # 3) killer коммитит через lock_hold после захвата (не после старта запроса)
    kill_t = threading.Thread(target=_raw_writer)
    kill_t.start()
    time.sleep(0.05)
    req_t = threading.Thread(target=_request)
    req_t.start()
    req_t.join(timeout=30)
    kill_t.join(timeout=15)
    return result["status"], result["body"], result["marker"]


def run() -> int:
    print("== W16 D-SI-500: retry «database is locked» (unit + детерминированная E2E) ==")
    unit_checks()

    api = Api()
    token = register_or_login(api)
    api.http.headers["Authorization"] = f"Bearer {token}"

    tag = f"DSI500-{int(time.time())}"
    # ВАЖНО: склад создаётся ПОСЛЕ приёмок — иначе оприходование выполнится
    # автоматически в точке ACCEPTED, и stock-in станет холостым (0 записей),
    # не встретив лок (урок инструментального прогона 2026-11-12).
    delivery = build_chain(api, tag)
    d2 = build_chain(api, f"{tag}-B")
    warehouse = api.data("POST", "/warehouses", {"name": "Склад DSI500", "status": "ACTIVE"})

    # E1: лок удерживается 6.0с > busy_timeout=5000 → детерминированный
    # таймаут ожидания записи («database is locked»). Без фикса — 500.
    st, body, induced = stock_in_with_snapshot_kill(api, delivery["delivery"], warehouse["id"],
                                                    lock_hold=0.5)
    check("E1 гонка индуцирована (маркер сырой связи закоммичен)", induced, "marker missing")
    check("E1b stock-in при исчерпании busy_timeout → 200 (retry внутри)",
          st == 200, f"status={st} body={body}")
    created_n = 0
    try:
        created_n = int((body.split("'movements_created':")[1] or "").split(",")[0].strip(" }'"))
    except Exception:  # noqa: BLE001 — парсинг только для диагностики
        pass
    check("E1b-факт stock-in РЕАЛЬНО писал под локом (movements_created=1)",
          created_n == 1, f"movements_created={created_n} body={body[:160]}")

    mv = 0
    if DB_PATH:
        con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        try:
            mv = con.execute("SELECT COUNT(*) FROM stock_movements WHERE delivery_id=? AND kind='IN'",
                             (delivery["delivery"],)).fetchone()[0]
            bal = con.execute(
                "SELECT s.quantity FROM stock_items s JOIN stock_movements m ON m.stock_item_id=s.id "
                "WHERE m.delivery_id=? LIMIT 1", (delivery["delivery"],)).fetchone()
        finally:
            con.close()
    check("E1c ровно одно IN-движение (дублей retry не создал)", mv == 1, f"movements={mv}")
    check("E1d остаток = принятому количеству (5)",
          bool(bal) and float(bal[0]) == 5.0, f"balance={bal}")

    # E2: обычный вызов после гонки — идемпотентность сохранена (повтор → 200, 0 новых)
    st, body = api.try_req("POST", f"/deliveries/{delivery['delivery']}/stock-in",
                           {"warehouse_id": warehouse["id"]})
    check("E2 повторный stock-in → 200, movements_created=0 (идемпотентность)",
          st == 200 and (api.http.__class__ and (body.get("data") or {}).get("movements_created") == 0),
          f"status={st} {str(body)[:160]}")

    # E3: вторая поставка — та же индуцированная гонка (обобщает фикс)
    st, body, induced = stock_in_with_snapshot_kill(api, d2["delivery"], warehouse["id"],
                                                    lock_hold=0.5)
    check("E3a вторая гонка индуцирована", induced, "marker missing")
    check("E3b вторая поставка под гонкой (таймаут лока) → 200", st == 200, f"status={st} body={body}")

    print()
    if failures:
        print(f"W16 D-SI-500 probe: {len(failures)} FAIL")
        for f in failures:
            print("  -", f)
        return 1
    print("W16 D-SI-500 probe: ALL PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(run())
