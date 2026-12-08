#!/usr/bin/env python3
"""C-13 (roadmap «Finance UI: ввод и визуализация», REQ-152 + GAP-037):
изолированный регресс финансового UI-контура — контракт данных, права, негативные пути.

Доказываемые критерии приёмки C-13 (roadmap, Часть 2 §11 задания):

  кр.1 — ввод/редактирование бюджета и ручных Cost/Revenue из UI:
         серверный контракт форм (POST/PATCH/DELETE /costs /revenues /budgets
         — тот же generic CRUD, что вызывает FinanceTab) работает по D-3/D-7:
         основание ACTUAL обязательна, ручной COMMITTED запрещён, производные
         источники не создаются руками, CORRECTION — со ссылкой и отрицательной
         суммой, гарды производных 409 сохранены.
  кр.2 — waterfall-вид (C-8) согласован: Σ шагов == /margin.cost ==
         actual_cost + committed_open; Planned не смешивается с Actual.
  кр.3 — err-контракт: серверные ошибки честны (422 с маш. кодами/деталями),
         UI-поверхность (Alert) проверяется браузерным E2E read-only на live.
  кр.4 — права finance.read/create/update/delete: 403 без права, 404 чужая
         организация (tenant isolation, существование не раскрывается),
         аудит CREATE/UPDATE/DELETE, идемпотентность GET (0 записей аудита).

Границы среза: семантика канона и валидаторы D-3/D-7 не изменяются
(e2e_financial_write_guards — отдельный набор); Группа B / В8 не затрагивается;
мобильная вёрстка и ошибки консоли — браузерный E2E (живой контур, read-only).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_finance_ui_c13.py
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"C13-{dt.datetime.now():%Y%m%d-%H%M%S}"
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


def db_exec(sql: str, params: tuple = ()) -> None:
    """Фабричное действие ТОЛЬКО на изолированной БД (сценарий C-13 §11.6:
    расхождение header/позиций создаётся контролируемо на СОБСТВЕННОМ заказе
    теста — валидация generic PATCH total с позициями честно блокирует API-путь)."""
    con = sqlite3.connect(f"file:{DB_PATH}?mode=rwc", uri=True, timeout=30)
    try:
        con.execute("PRAGMA busy_timeout=30000")
        con.execute(sql, params)
        con.commit()
    finally:
        con.close()


def db_count(sql: str, params: tuple = ()) -> int:
    rows = db_rows(sql, params)
    return int(rows[0][0]) if rows else 0


def money(x) -> float:
    return round(float(x or 0), 2)


def make_po(api: Api, project_id: str, supplier_id: str, equipment_id: str,
            qty: float, price: float) -> dict:
    """Легальный путь заявки → PO (SENT) → CONFIRMED (тот же, что в C-8)."""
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

    print("\n▶ S0. Стенд: проект, оборудование, поставщик")
    prj = api.data("POST", "/projects", {"name": f"{TAG} Финансы UI"})
    eq = api.data("POST", "/equipment", {"name": f"{TAG} Насос", "unit": "шт"})
    sup = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик Ф"})
    check("проект/оборудование/поставщик созданы", bool(prj.get("id") and eq.get("id") and sup.get("id")), "")

    print("\n▶ S1. Контракт данных UI: формы финтаба читают эти поля (GAP-037 кр.1)")
    st, body = api.try_req("GET", f"/projects/{prj['id']}/costs")
    check("GET /costs 200, список", st == 200 and isinstance(body.get("data"), list), f"st={st}")
    st, body = api.try_req("GET", f"/projects/{prj['id']}/revenues")
    check("GET /revenues 200, список", st == 200 and isinstance(body.get("data"), list), f"st={st}")
    st, body = api.try_req("GET", f"/projects/{prj['id']}/budget")
    check("GET /budget 200, список (UI-бюджетная секция)", st == 200 and isinstance(body.get("data"), list), f"st={st}")
    margin = api.data("GET", f"/projects/{prj['id']}/margin")
    check("GET /margin: ключи FinanceTab на месте (revenue/cost/margin/warnings)",
          all(k in margin for k in ("revenue", "cost", "margin")), str(list(margin)[:8]))
    check("GET /margin: warnings — список (PO_TOTAL_MISMATCH-контракт D-10)",
          isinstance(margin.get("warnings"), list), str(margin.get("warnings"))[:100])

    print("\n▶ S2. Бюджет: создание/редактирование (кр.1), ACTIVE = базис waterfall")
    st, body = api.try_req("POST", "/budgets", {"name": None})  # без project_id
    check("POST /budgets без project_id → 422", st == 422, f"st={st}")
    b1 = api.data("POST", "/budgets", {
        "project_id": prj["id"], "name": f"{TAG} Базлайн v1",
        "planned_revenue": 100000, "planned_cost": 70000, "planned_margin": 30000,
        "currency": "RUB", "status": "DRAFT"})
    check("POST /budgets DRAFT создан", b1.get("status") == "DRAFT", str(b1)[:120])
    budgets = api.data("GET", f"/projects/{prj['id']}/budget")
    check("бюджет виден в GET /budget (секция UI)", any(b["id"] == b1["id"] for b in budgets), str(budgets)[:120])
    fm_before = (api.data("GET", f"/projects/{prj['id']}/margin").get("forecast_margin") or {})
    check("DRAFT-бюджет НЕ базис (forecast basis ≠ BASELINE)", fm_before.get("revenue_basis") != "BASELINE",
          str(fm_before.get("revenue_basis")))
    st, body = api.try_req("PATCH", f"/budgets/{b1['id']}", {"status": "ARCHIVED"})
    check("PATCH бюджета недопустимым статусом → 422 (контракт DRAFT/ACTIVE/SUPERSEDED)",
          st == 422, f"st={st} {str(body)[:120]}")
    api.data("PATCH", f"/budgets/{b1['id']}", {"status": "ACTIVE"})
    fm_active = (api.data("GET", f"/projects/{prj['id']}/margin").get("forecast_margin") or {})
    check("ACTIVE-бюджет стал базисом (forecast basis = BASELINE — честная пометка UI)",
          fm_active.get("revenue_basis") == "BASELINE", str(fm_active.get("revenue_basis")))
    api.data("PATCH", f"/budgets/{b1['id']}", {"status": "SUPERSEDED"})
    fm_after = (api.data("GET", f"/projects/{prj['id']}/margin").get("forecast_margin") or {})
    check("SUPERSEDED-бюджет больше не базис", fm_after.get("revenue_basis") != "BASELINE",
          str(fm_after.get("revenue_basis")))

    print("\n▶ S3. Затраты через UI-путь: D-3/D-7 контракт форм (кр.1)")
    st, body = api.try_req("POST", "/costs", {
        "project_id": prj["id"], "category": "LOGISTICS", "amount": -500,
        "source_type": "MANUAL", "status": "PLANNED", "description": "минус"})
    check("POST /costs amount<0 → 422 (D-7: отрицательные — только CORRECTION)", st == 422, f"st={st}")
    st, body = api.try_req("POST", "/costs", {
        "project_id": prj["id"], "category": "LOGISTICS", "amount": 5000,
        "source_type": "MANUAL", "status": "ACTUAL", "description": "   "})
    check("POST /costs ACTUAL без основания → 422 (D-3: основание обязательна)", st == 422, f"st={st}")
    st, body = api.try_req("POST", "/costs", {
        "project_id": prj["id"], "category": "EQUIPMENT", "amount": 1000,
        "source_type": "MANUAL", "status": "COMMITTED", "description": "ручное обязательство"})
    check("POST /costs ручной COMMITTED → 422 (D-10: обязательства — из заказа)", st == 422, f"st={st}")
    st, body = api.try_req("POST", "/costs", {
        "project_id": prj["id"], "category": "EQUIPMENT", "amount": 1000,
        "source_type": "PURCHASE_ORDER", "status": "PLANNED", "description": "производная руками"})
    check("POST /costs source_type=PURCHASE_ORDER → 422 (производные не создаются руками)", st == 422, f"st={st}")
    planned = api.data("POST", "/costs", {
        "project_id": prj["id"], "category": "OTHER", "amount": 3000,
        "currency": "RUB", "source_type": "MANUAL", "status": "PLANNED",
        "description": f"{TAG} план прочее"})
    check("POST /costs PLANNED создана", planned.get("status") == "PLANNED", str(planned)[:120])
    st, body = api.try_req("POST", "/costs", {
        "project_id": prj["id"], "category": "LABOR", "amount": 8000,
        "currency": "RUB", "source_type": "MANUAL", "status": "ACTUAL",
        "description": f"{TAG} работы, факт"})
    check("POST /costs ACTUAL с основанием создана", st == 200 and body["data"].get("status") == "ACTUAL",
          f"st={st} {str(body)[:150]}")
    actual_cost = body["data"]
    rows = api.data("GET", f"/projects/{prj['id']}/costs")
    row = next((r for r in rows if r["id"] == actual_cost["id"]), {})
    check("GET /costs отдаёт поля строки FinanceTab (category/amount/status/source_type/description/date/currency)",
          all(k in row for k in ("category", "amount", "status", "source_type", "description", "currency")),
          str(row)[:150])
    # PATCH: правило ACTUAL → PLANNED (расконсервация) и immutable source_type
    st, body = api.try_req("PATCH", f"/costs/{actual_cost['id']}", {"status": "PLANNED"})
    check("PATCH ACTUAL → PLANNED → 422 (факт не расконсервируется)", st == 422, f"st={st}")
    st, body = api.try_req("PATCH", f"/costs/{actual_cost['id']}", {"source_type": "AI"})
    check("PATCH source_type → 422 (идентичность события неизменяема)", st == 422, f"st={st}")
    st, body = api.try_req("PATCH", f"/costs/{actual_cost['id']}", {"amount": 9000})
    check("PATCH суммы ручной ACTUAL разрешён (редактирование из UI)", st == 200, f"st={st}")
    st, body = api.try_req("PATCH", f"/costs/{planned['id']}", {"description": ""})
    check("PATCH: основание нельзя стереть у ACTUAL — на PLANNED пустое описание допустимо",
          st == 200, f"st={st} {str(body)[:120]}")
    # DELETE ручной строки
    api.data("DELETE", f"/costs/{planned['id']}")
    rows = api.data("GET", f"/projects/{prj['id']}/costs")
    check("DELETE ручной PLANNED-затраты: строка удалена (аудируемо)",
          all(r["id"] != planned["id"] for r in rows), "")
    audit_del = db_rows("SELECT action FROM audit_logs WHERE entity_type='costs' AND entity_id=? "
                        "ORDER BY created_at DESC LIMIT 1", (planned["id"],))
    check("аудит DELETE затраты записан (D-3 трассировка)", bool(audit_del) and audit_del[0][0] in ("DELETE", "SOFT_DELETE"),
          str(audit_del))

    print("\n▶ S4. Сторнирование (CORRECTION): D-7 контракт действия «Сторнировать»")
    st, body = api.try_req("POST", "/costs", {
        "project_id": prj["id"], "source_type": "CORRECTION", "source_id": actual_cost["id"],
        "category": "LABOR", "amount": 1000, "description": "положительная корректировка"})
    check("CORRECTION с положительной суммой → 422", st == 422, f"st={st}")
    st, body = api.try_req("POST", "/costs", {
        "project_id": prj["id"], "source_type": "CORRECTION", "source_id": actual_cost["id"],
        "amount": -1000, "description": ""})
    check("CORRECTION без причины → 422 (основание обязательна)", st == 422, f"st={st}")
    corr = api.data("POST", "/costs", {
        "project_id": prj["id"], "source_type": "CORRECTION", "source_id": actual_cost["id"],
        "amount": -1000, "description": f"{TAG} двойной ввод работ"})
    check("CORRECTION −1000 создана, статус/категория наследуются (UI-диалог посылает −N)",
          corr.get("status") == "ACTUAL" and corr.get("category") == "LABOR" and money(corr.get("amount")) == -1000.0,
          str(corr)[:150])
    st, body = api.try_req("POST", "/costs", {
        "project_id": prj["id"], "source_type": "CORRECTION", "source_id": corr["id"],
        "amount": -1, "description": "корректировка корректировки"})
    check("корректировка корректировки → 422", st == 422, f"st={st}")
    st, body = api.try_req("POST", "/costs", {
        "project_id": prj["id"], "source_type": "CORRECTION", "source_id": actual_cost["id"],
        "amount": -9000, "description": "избыточное сторнирование"})
    check("избыточное сторнирование → 422 (факт нельзя сторнировать больше суммы)", st == 422, f"st={st}")

    print("\n▶ S5. Поступления: MANUAL/CONTRACT, ACT — производная (кр.1)")
    st, body = api.try_req("POST", "/revenues", {
        "project_id": prj["id"], "amount": 0, "source_type": "MANUAL",
        "status": "PLANNED", "description": "ноль"})
    check("POST /revenues amount=0 → 422", st == 422, f"st={st}")
    st, body = api.try_req("POST", "/revenues", {
        "project_id": prj["id"], "amount": 20000, "source_type": "ACT", "status": "ACTUAL",
        "description": "выручка акта руками"})
    check("POST /revenues source_type=ACT → 422 (выручку создаёт утверждение акта)", st == 422, f"st={st}")
    st, body = api.try_req("POST", "/revenues", {
        "project_id": prj["id"], "amount": 20000, "source_type": "CONTRACT",
        "status": "ACTUAL", "description": ""})
    check("POST /revenues ACTUAL без основания → 422", st == 422, f"st={st}")
    rev = api.data("POST", "/revenues", {
        "project_id": prj["id"], "amount": 20000, "currency": "RUB",
        "source_type": "CONTRACT", "status": "ACTUAL", "description": f"{TAG} аванс по договору"})
    check("POST /revenues CONTRACT ACTUAL создано", rev.get("status") == "ACTUAL", str(rev)[:120])
    rc = api.data("POST", "/revenues", {
        "project_id": prj["id"], "source_type": "CORRECTION", "source_id": rev["id"],
        "amount": -5000, "description": f"{TAG} возврат части аванса"})
    check("сторнирование поступления −5000 создано", money(rc.get("amount")) == -5000.0, str(rc)[:120])
    st, body = api.try_req("PATCH", f"/revenues/{rev['id']}", {"status": "PLANNED"})
    check("PATCH ACTUAL → PLANNED (поступление) → 422", st == 422, f"st={st}")

    print("\n▶ S6. Согласованность сумм: Planned ≠ Actual, Σ = факт + обязательства (кр.2)")
    eq2 = api.data("POST", "/equipment", {"name": f"{TAG} Кабель", "unit": "м"})
    prj2 = api.data("POST", "/projects", {"name": f"{TAG} Сходимость UI"})
    po2 = make_po(api, prj2["id"], sup["id"], eq2["id"], 10, 1000)
    po2_items = api.data("GET", f"/purchase-orders/{po2['id']}/items")
    accept_delivery(api, po2["id"], prj2["id"], eq2["id"], po2_items[0]["id"],
                    6, 1000.0, f"{TAG} накладная частичная")
    api.data("POST", "/costs", {
        "project_id": prj2["id"], "category": "LABOR", "amount": 5000,
        "source_type": "MANUAL", "status": "ACTUAL", "description": f"{TAG} работы факт"})
    api.data("POST", "/costs", {
        "project_id": prj2["id"], "category": "OTHER", "amount": 777,
        "source_type": "MANUAL", "status": "PLANNED", "description": f"{TAG} план"})
    margin2 = api.data("GET", f"/projects/{prj2['id']}/margin")
    check("PLANNED-затрата (777) НЕ в факте; факт = DELIVERY 6000 + ручная ACTUAL 5000 = 11 000",
          money(margin2.get("actual_cost")) == 11000.0, f"actual={margin2.get('actual_cost')}")
    check("committed_open = 4000 (незакрытая часть заказа, нетто по поставкам)",
          money(margin2.get("committed_open")) == 4000.0, str(margin2.get("committed_open")))
    check("cost = actual + committed_open (согласованность составляющих в UI-подписи)",
          money(margin2.get("cost")) == money(margin2.get("actual_cost")) + money(margin2.get("committed_open")),
          f"cost={margin2.get('cost')}")
    steps = api.data("GET", f"/projects/{prj2['id']}/margin-waterfall") or []
    result = next((s for s in steps if s.get("kind") == "PROJECT_FORECAST_MARGIN" or s.get("basis")), {})
    steps_sum = round(sum(money(s["amount"]) for s in steps if s.get("kind") == "cost"), 2)
    check("waterfall: Σ шагов == current_cost == /margin.cost (C-8 сходимость сохранена; Planned не входит)",
          result.get("converges") is True and steps_sum == money(margin2.get("cost")) == 15000.0,
          f"Σ={steps_sum}, cost={margin2.get('cost')}, converges={result.get('converges')}")

    print("\n▶ S7. PO_TOTAL_MISMATCH: предупреждение канона (D-10) не исправляется молча (§11.6)")
    eq3 = api.data("POST", "/equipment", {"name": f"{TAG} Станок", "unit": "шт"})
    prj3 = api.data("POST", "/projects", {"name": f"{TAG} Расхождение"})
    po3 = make_po(api, prj3["id"], sup["id"], eq3["id"], 15, 1000)
    # Фабричное действие C-13 (изолированная БД, СОБСТВЕННЫЙ заказ теста): header
    # 15 000 → 5 000 (−10 000, зеркально канону PO-2025-0192). Generic PATCH total
    # с позициями честно блокируется валидацией — потому прямое обновление.
    db_exec("UPDATE purchase_orders SET total = total - 10000 WHERE id = ?", (po3["id"],))
    margin3 = api.data("GET", f"/projects/{prj3['id']}/margin")
    warn = next((w for w in (margin3.get("warnings") or []) if w.get("type") == "PO_TOTAL_MISMATCH"), None)
    check("GET /margin содержит PO_TOTAL_MISMATCH (UI выводит предупреждение канона)",
          warn is not None, str(margin3.get("warnings"))[:200])
    check("разница в предупреждении = −10000 (UI-подпись D-10: header < Σ позиций)",
          warn is not None and money(warn.get("difference")) == -10000.0, str(warn))
    po3_now = api.data("GET", f"/purchase-orders/{po3['id']}")
    tc = api.data("GET", f"/purchase-orders/{po3['id']}/total-check")
    check("данные заказа НЕ исправлены автоматически (D-10: контролируемое исправление)",
          money(po3_now.get("total")) == 5000.0 and tc.get("match") is not True, str(tc)[:150])

    print("\n▶ S8. Производные записи: гард 409 сохранён при вводе из UI (кр.1)")
    del_cost = db_rows("SELECT id FROM costs WHERE project_id=? AND source_type='DELIVERY' "
                       "AND status='ACTUAL' LIMIT 1", (prj2["id"],))
    check("DELIVERY-производная существует (создана приёмкой)", bool(del_cost), "")
    if del_cost:
        st_p, _ = api.try_req("PATCH", f"/costs/{del_cost[0][0]}", {"amount": 1})
        st_d, _ = api.try_req("DELETE", f"/costs/{del_cost[0][0]}")
        check("PATCH производной → 409 (форма UI не открывается для неё)", st_p == 409, f"st={st_p}")
        check("DELETE производной → 409 (снятие делает синхронизатор)", st_d == 409, f"st={st_d}")
        st_c, body_c = api.try_req("POST", "/costs", {
            "project_id": prj2["id"], "source_type": "CORRECTION", "source_id": del_cost[0][0],
            "amount": -1, "description": "предсуществующее поведение API: корректировка производной"})
        check("CORRECTION на производную: UI действие НЕ предлагает (замок), API-поведение "
              "— предсуществующее (создаёт отдельную CORRECTION-строку, производная не меняется)",
              st_c == 200, f"st={st_c} {str(body_c)[:120]}")
        if st_c == 200:
            margin_after_corr = api.data("GET", f"/projects/{prj2['id']}/margin")
            steps_ac = api.data("GET", f"/projects/{prj2['id']}/margin-waterfall") or []
            res_ac = next((s for s in steps_ac if s.get("kind") == "PROJECT_FORECAST_MARGIN" or s.get("basis")), {})
            check("канон остаётся сходящимся после CORRECTION производной (защитная проверка консистентности)",
                  res_ac.get("converges") is True and money(margin_after_corr.get("cost")) == 14999.0,
                  f"cost={margin_after_corr.get('cost')}, converges={res_ac.get('converges')}")

    print("\n▶ S9. RBAC: права finance.* (кр.4)")
    roles = api.data("GET", "/roles")
    viewer_role = next((r for r in (roles if isinstance(roles, list) else roles.get("rows", []))
                        if r.get("name") == "VIEWER"), None)
    check("роль VIEWER существует", bool(viewer_role), str(roles)[:120])
    if viewer_role:
        uname = f"c13viewer{dt.datetime.now():%H%M%S}"
        member = api.data("POST", "/users", {
            "username": uname, "password": "c13-viewer-2026",
            "email": f"{uname}@fin.modulcontrol.ru",
            "first_name": "Только", "last_name": "Чтение", "role_id": viewer_role["id"]})
        viewer = Api(api.req("POST", "/auth/login", {
            "email": member["email"], "password": "c13-viewer-2026"})[1]["data"]["access_token"])
        st, _ = viewer.try_req("GET", f"/projects/{prj['id']}/costs")
        check("VIEWER: чтение затрат разрешено (finance.read)", st == 200, f"st={st}")
        st, _ = viewer.try_req("POST", "/costs", {
            "project_id": prj["id"], "category": "OTHER", "amount": 1,
            "source_type": "MANUAL", "status": "PLANNED", "description": "нет права"})
        check("VIEWER: POST /costs → 403 (finance.create)", st == 403, f"st={st}")
        st, _ = viewer.try_req("PATCH", f"/costs/{actual_cost['id']}", {"amount": 2})
        check("VIEWER: PATCH /costs → 403 (finance.update)", st == 403, f"st={st}")
        st, _ = viewer.try_req("DELETE", f"/costs/{actual_cost['id']}")
        check("VIEWER: DELETE /costs → 403 (finance.delete)", st == 403, f"st={st}")
        st, _ = viewer.try_req("POST", "/budgets", {"project_id": prj["id"], "status": "DRAFT"})
        check("VIEWER: POST /budgets → 403", st == 403, f"st={st}")

    print("\n▶ S10. Tenant isolation: чужая организация не видит и не пишет (кр.4)")
    reg_b = api.req("POST", "/auth/register", {
        "email": f"{TAG.lower()}@otherfin.modulcontrol.ru", "password": "c13-other-2026",
        "first_name": "Другая", "last_name": "Финансовая",
        "organization_name": f"{TAG} Другая Финансовая ООО"})[1]["data"]
    api_b = Api(reg_b["access_token"])
    st, _ = api_b.try_req("GET", f"/projects/{prj['id']}/costs")
    check("чужой проект: GET /costs → 404 (существование не раскрывается)", st == 404, f"st={st}")
    st, _ = api_b.try_req("GET", f"/projects/{prj['id']}/budget")
    check("чужой проект: GET /budget → 404", st == 404, f"st={st}")
    st, body = api_b.try_req("POST", "/costs", {
        "project_id": prj["id"], "category": "OTHER", "amount": 1,
        "source_type": "MANUAL", "status": "PLANNED", "description": "чужой проект"})
    check("чужой проект: POST /costs → 422/404 (org-валидация GAP-082, запись не создаётся)",
          st in (404, 422), f"st={st} {str(body)[:120]}")
    cnt = db_count("SELECT count(*) FROM costs WHERE project_id=? AND description LIKE '%чужой проект%'",
                   (prj["id"],))
    check("чужая запись НЕ создана (0)", cnt == 0, str(cnt))

    print("\n▶ S11. Идемпотентность чтения и аудит ввода (§11.8, D-3)")
    audit_before = db_count("SELECT count(*) FROM audit_logs")
    for path in (f"/projects/{prj['id']}/costs", f"/projects/{prj['id']}/revenues",
                 f"/projects/{prj['id']}/budget", f"/projects/{prj['id']}/margin",
                 f"/projects/{prj['id']}/margin-waterfall"):
        api.data("GET", path)
        api.data("GET", path)
    audit_after = db_count("SELECT count(*) FROM audit_logs")
    check("чтение UI-эндпоинтов не пишет аудит (0 новых записей)", audit_before == audit_after,
          f"before={audit_before}, after={audit_after}")
    audit_create = db_rows("SELECT action, user_id IS NOT NULL FROM audit_logs "
                           "WHERE entity_type='costs' AND entity_id=? AND action='CREATE'",
                           (actual_cost["id"],))
    check("аудит CREATE затраты связан с пользователем (D-3)", bool(audit_create) and audit_create[0][1] == 1,
          str(audit_create))
    audit_upd = db_rows("SELECT count(*) FROM audit_logs WHERE entity_type='costs' AND entity_id=? "
                        "AND action='UPDATE'", (actual_cost["id"],))
    check("аудит UPDATE затраты записан (PATCH суммы из UI)", bool(audit_upd) and audit_upd[0][0] >= 1, str(audit_upd))

    print()
    if failures:
        print(f"ИТОГО: FAIL ({len(failures)}): {failures}")
        return 1
    print("ИТОГО: PASS — C-13 Finance UI: контракт ввода бюджета/Cost/Revenue (D-3/D-7), "
          "гарды производных 409, права finance.*, tenant isolation, аудит и сходимость канона сохранены")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
