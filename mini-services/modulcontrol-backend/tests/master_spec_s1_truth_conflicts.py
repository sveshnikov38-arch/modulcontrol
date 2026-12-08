#!/usr/bin/env python3
"""MASTER SPEC S1 — Source Priority реестр, конфликты Truth, changed/unknown, as-built.

Новый промпт §5 (группа A): Truth использует взаимосвязанные источники; приоритет
зависит от типа утверждения; противоречия показываются явно (обе стороны, версии,
влияние, следующий шаг) и не «молча не выбираются»; измерения включают changed и
unknown; исполнительная документация — измерение Truth.

Изолированный контур (FINAL HARDENING §5). Фиксируется:
  A. changed: initial vs current (qty/цена) заполняется из фактов (раньше мёртвое);
     unknown: UNMATCHED-позиции считаются неизвестными.
  B. as-built сводка в truth (документы по статусам, позиции с расхождениями).
  C. PO_TOTAL_MISMATCH → конфликт Truth (заголовок заказа vs Σ позиций) с обеими
     сторонами, влиянием, действием; значения НЕ исправляются (D-10).
  D. APPROVED_QUOTE_VERSION vs CONTRACT конфликт сделки (фикстура КП через прямую
     запись — тестируется детекция Truth, не поток КП).
  E. GET /truth — чистое чтение при наличии новых конфликтов.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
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

TAG = f"MS1-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_q(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def db_exec(db_path: str, sql: str, args: tuple = ()) -> None:
    """Прямая запись в ИЗОЛИРОВАННУЮ БД — только симуляция легаси/фикстур."""
    con = sqlite3.connect(db_path)
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()


def register(api, email: str, org: str) -> None:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "ms1-pass-1", "first_name": "MS1",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "ms1-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"


def truth(api, project_id: str) -> dict:
    return api.data("GET", f"/projects/{project_id}/truth")


def _spec_version(api, prj_id: str, spec_id: str, items: list[dict]) -> str:
    body = api.data("POST", f"/projects/{prj_id}/specifications", {
        "specification_id": spec_id, "items": items})
    ver_id = body["version_id"]
    api.data("POST", f"/specification-versions/{ver_id}/approve")
    return ver_id


def run_suite(api, db_path: str) -> None:
    print("\n▶ A. changed/unknown из фактов")
    prj = api.data("POST", "/projects", {"name": f"Проект MS1-A {TAG}", "planned_revenue": 800000})
    eq = api.data("POST", "/equipment", {"name": f"{TAG} Позиция X1", "unit": "шт",
                                         "part_number": f"PN-{TAG}"})
    spec = api.data("POST", "/specifications", {"project_id": prj["id"], "name": f"{TAG} Спека"})
    _spec_version(api, prj["id"], spec["id"], [
        {"name": "X1", "equipment_id": eq["id"], "quantity": 10, "unit": "шт", "unit_price": 100000},
    ])
    # вторая APPROVED-версия: только qty 10 → 12 (цена та же — изолируем измерение
    # количества); позиция без equipment/part_number → UNMATCHED → unknown
    _spec_version(api, prj["id"], spec["id"], [
        {"name": "X1", "equipment_id": eq["id"], "quantity": 12, "unit": "шт", "unit_price": 100000},
        {"name": f"Свободная позиция {TAG}", "quantity": 3, "unit": "шт"},
    ])
    t = truth(api, prj["id"])
    lines = t.get("lines") or []
    x1 = next((l for l in lines if l.get("equipment_id") == eq["id"]), None)
    check("A1. changed=1 для изменённой по количеству позиции (initial 10 → current 12)",
          x1 is not None and int(x1.get("changed") or 0) == 1,
          f"changed={x1.get('changed') if x1 else None} lines={len(lines)}")
    check("A2. initial_quantity=10 (исходная утверждённая версия)",
          x1 is not None and abs(float(x1.get("initial_quantity") or 0) - 10.0) < 1e-9,
          f"initial_quantity={x1.get('initial_quantity') if x1 else None}")
    un = next((l for l in lines if l.get("match_basis") == "UNMATCHED"), None)
    check("A3. UNMATCHED-строка помечена unknown=1",
          un is not None and int(un.get("unknown") or 0) == 1,
          f"unknown={un.get('unknown') if un else None}")
    check("A4. totals.unknown суммирует неизвестные (≥1)",
          int(((t.get("totals") or {}).get("unknown")) or 0) >= 1,
          f"totals={json.dumps(t.get('totals'), ensure_ascii=False)[:120]}")

    print("\n▶ B. as-built — измерение Truth")
    # doc на проекте со спекой: MISSING-расхождения → CONFLICT
    ab2 = api.data("POST", "/as-built-documents", {"project_id": prj["id"]})
    api.data("POST", f"/as-built/{ab2['id']}/check", {"items": [
        {"description": f"Внепроектная позиция {TAG}", "quantity": 2, "status": "EXTRA"},
    ]})
    # doc на проекте БЕЗ спецификации (нет ожидаемых позиций) → CHECKED
    prj_b = api.data("POST", "/projects", {"name": f"Проект MS1-B {TAG}", "planned_revenue": 100000})
    ab1 = api.data("POST", "/as-built-documents", {"project_id": prj_b["id"]})
    api.data("POST", f"/as-built/{ab1['id']}/check", {"items": []})
    tb = truth(api, prj_b["id"])
    asb_b = tb.get("as_built") or {}
    check("B1. truth.as_built присутствует и считает документы",
          asb_b.get("documents") == 1, f"as_built={asb_b}")
    check("B2. Документ без расхождений → CHECKED",
          asb_b.get("checked") == 1 and asb_b.get("approved") == 0 and asb_b.get("conflict") == 0,
          f"as_built={asb_b}")
    t2 = truth(api, prj["id"])
    asb = t2.get("as_built") or {}
    check("B3. Конфликт as-built (EXTRA-позиция) виден в truth проекта",
          asb.get("conflict") == 1 and int(asb.get("items_deviation") or 0) >= 1,
          f"as_built={asb}")

    print("\n▶ C. PO_TOTAL_MISMATCH → конфликт Truth (значения не исправляются)")
    sup = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик"})
    prj_d = api.data("POST", "/projects", {"name": f"Проект MS1-C {TAG}", "planned_revenue": 900000})
    eq_a = api.data("POST", "/equipment", {"name": f"{TAG} C-Позиция A", "unit": "шт",
                                           "part_number": f"PN-A-{TAG}"})
    pr = api.data("POST", "/procurement-requests", {"project_id": prj_d["id"]})
    api.data("POST", f"/procurement-requests/{pr['id']}/items", {
        "equipment_id": eq_a["id"], "quantity": 2, "planned_price": 300000})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order", {
        "supplier_id": sup["id"],
        "expected_delivery_date": (dt.date.today() + dt.timedelta(days=5)).isoformat()})
    db_exec(db_path, "UPDATE purchase_orders SET total=593340.0 WHERE id=?", (po["id"],))
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    tc = truth(api, prj_d["id"])
    po_conflicts = [c for c in (tc.get("conflicts") or []) if c.get("entity") == "PURCHASE_ORDER_TOTAL"]
    check("C1. Конфликт PURCHASE_ORDER_TOTAL поднят в Truth",
          len(po_conflicts) == 1, f"n={len(po_conflicts)} conflicts={[c.get('entity') for c in tc.get('conflicts') or []]}")
    if po_conflicts:
        c = po_conflicts[0]
        sa, sb = c.get("source_a") or {}, c.get("source_b") or {}
        check("C2. Обе стороны: заголовок 593 340 vs Σ позиций 600 000",
              {sa.get("source_type"), sb.get("source_type")} == {"PURCHASE_ORDER", "PURCHASE_ORDER_ITEMS"}
              and abs(float(sa.get("value") or 0) + float(sb.get("value") or 0) - 1193340.0) < 0.01,
              f"a={sa.get('source_type')}:{sa.get('value')} b={sb.get('source_type')}:{sb.get('value')}")
        check("C3. UNRESOLVED + влияние + действие + стабильный conflict_id",
              c.get("resolution_status") == "UNRESOLVED" and bool(c.get("impact"))
              and bool(c.get("action_required")) and str(c.get("conflict_id", "")).startswith("TC-"))
        check("C4. authoritative_value = Σ позиций (D-10), данные заказа не тронуты",
              abs(float(c.get("authoritative_value") or 0) - 600000.0) < 0.01
              and db_q(db_path, "SELECT total FROM purchase_orders WHERE id=?", (po["id"],))[0][0] == 593340.0)

    print("\n▶ D. APPROVED_QUOTE_VERSION vs CONTRACT конфликт сделки")
    contract = api.data("POST", "/contracts", {"name": f"{TAG} Договор сделки",
                                               "contract_value": 1200000})
    for st_ in ("INTERNAL_REVIEW", "LEGAL_REVIEW", "APPROVAL", "SIGNED"):
        api.data("POST", f"/contracts/{contract['id']}/transition", {"to_status": st_})
    prj_s = api.data("POST", "/projects", {"name": f"Проект MS1-D {TAG}",
                                           "contract_id": contract["id"],
                                           "planned_revenue": 1500000})
    # Фикстура КП (прямая запись в изолированную БД): Quote + APPROVED-версия
    # 1 100 000 ≠ договор 1 200 000. Детекция Truth, не поток КП (его покрывают
    # e2e_p1_5/regression_approvals). Набор колонок — по фактической схеме.
    org_id = db_q(db_path, "SELECT organization_id FROM projects WHERE id=?", (prj_s["id"],))[0][0]
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat(sep=" ")
    quote_id = "ms1q" + TAG.lower().replace("-", "")[:20]
    ver_id = "ms1qv" + TAG.lower().replace("-", "")[:20]
    con = sqlite3.connect(db_path)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(quotes)")}
        qrow = {"id": quote_id, "organization_id": org_id, "number": f"Q-{TAG}",
                "title": f"{TAG} КП", "status": "WON", "currency": "RUB",
                "total": 1100000.0, "subtotal": 1100000.0, "discount": 0.0,
                "cost": 800000.0, "margin": 300000.0, "margin_percent": 27.27,
                "created_at": now, "updated_at": now}
        qrow = {k: v for k, v in qrow.items() if k in cols}
        placeholders = ",".join("?" * len(qrow))
        con.execute(f"INSERT INTO quotes ({','.join(qrow)}) VALUES ({placeholders})",
                    tuple(qrow.values()))
        vcols = {r[1] for r in con.execute("PRAGMA table_info(quote_versions)")}
        vrow = {"id": ver_id, "organization_id": org_id, "quote_id": quote_id,
                "version_number": 1, "status": "APPROVED", "total": 1100000.0,
                "subtotal": 1100000.0, "discount": 0.0, "cost": 800000.0,
                "margin": 300000.0, "margin_percent": 27.27,
                "created_at": now}
        vrow = {k: v for k, v in vrow.items() if k in vcols}
        placeholders = ",".join("?" * len(vrow))
        con.execute(f"INSERT INTO quote_versions ({','.join(vrow)}) VALUES ({placeholders})",
                    tuple(vrow.values()))
        con.execute("UPDATE contracts SET quote_id=? WHERE id=?", (quote_id, contract["id"]))
        con.commit()
    finally:
        con.close()
    td = truth(api, prj_s["id"])
    deal_conflicts = [c for c in (td.get("conflicts") or []) if c.get("entity") == "PROJECT_DEAL_VALUE"]
    check("D1. Конфликт PROJECT_DEAL_VALUE поднят в Truth",
          len(deal_conflicts) == 1,
          f"n={len(deal_conflicts)} entities={[c.get('entity') for c in td.get('conflicts') or []]}")
    if deal_conflicts:
        c = deal_conflicts[0]
        sa, sb = c.get("source_a") or {}, c.get("source_b") or {}
        check("D2. Стороны: APPROVED_QUOTE_VERSION 1 100 000 vs CONTRACT 1 200 000",
              {sa.get("source_type"), sb.get("source_type")} == {"APPROVED_QUOTE_VERSION", "CONTRACT"}
              and {round(float(sa.get("value") or 0)), round(float(sb.get("value") or 0))} == {1100000, 1200000},
              f"a={sa.get('source_type')}:{sa.get('value')} b={sb.get('source_type')}:{sb.get('value')}")
        check("D3. UNRESOLVED + влияние + действие", c.get("resolution_status") == "UNRESOLVED"
              and bool(c.get("impact")) and bool(c.get("action_required")))

    print("\n▶ E. GET /truth остаётся чистым чтением при новых конфликтах")
    before = db_q(db_path, "SELECT COUNT(*) FROM project_truth_snapshots")[0][0]
    t_first = truth(api, prj_s["id"])
    t_second = truth(api, prj_s["id"])
    after = db_q(db_path, "SELECT COUNT(*) FROM project_truth_snapshots")[0][0]
    check("E1. Повторные чтения детерминированы (одинаковое число конфликтов)",
          len(t_first.get("conflicts") or []) == len(t_second.get("conflicts") or []),
          f"{len(t_first.get('conflicts') or [])} vs {len(t_second.get('conflicts') or [])}")
    check("E2. GET не создаёт снапшоты/записи", before == after, f"{before} vs {after}")


if __name__ == "__main__":
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_SMOKE_HEALTH"] = mc.health
            os.environ["MC_DB_PATH"] = mc.db_path
            from smoke_common import Api  # noqa: E402
            api = Api()
            register(api, f"owner-{TAG.lower()}@ms1.example.com", f"{TAG}-org")
            run_suite(api, mc.db_path)
    else:
        from smoke_common import Api  # noqa: E402
        api = Api()
        register(api, f"owner-{TAG.lower()}@ms1.example.com", f"{TAG}-org")
        run_suite(api, MC_DB)

    print(f"\n=== MS1 S1: {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASS ===")
    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        sys.exit(1)
    print("MS1 S1 ALL PASS")
