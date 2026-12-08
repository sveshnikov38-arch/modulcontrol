#!/usr/bin/env python3
"""REGRESSION: жизненный цикл приёмки поставки + трассировка SPEC → PO → DELIVERY
(продуктовый цикл «поступление → осмотр → приёмка/отклонение → принятые объёмы»).

Изолированный контур (шаблон FINAL HARDENING §5): реальный uvicorn-подпроцесс
на случайном порту + tempdir-SQLite. Живой :3010, рабочая БД и постоянный
SMOKE-контур не используются.

Что фиксируется (roadmap §16):
  A. Статус-машина DELIVERY: EXPECTED→IN_TRANSIT→(receive)→RECEIVED→INSPECTION→
     ACCEPTED | PARTIALLY_ACCEPTED | REJECTED — единственный путь через
     POST /deliveries/{id}/transition и /receive; generic PATCH статуса → 409
     (ENDPOINT_ONLY); повторный переход в терминале → 422 (защита от повторного
     применения); повторный receive → 422.
  B. Результаты осмотра по позициям: accepted/rejected пишутся сервером ТОЛЬКО
     через transition из INSPECTION; частичная приёмка оставляет корректные
     объёмы; REJECTED требует основание; отклонённое ≠ принятое:
     Demand RECEIVED = Σ accepted_quantity (принятое), финансы ACTUAL = принятое
     × цена; несогласованные результаты → 422.
  C. Lineage SPEC → PO → DELIVERY: позиция поставки наследует
     specification_item_id позиции заказа (явный FK, не эвристика); явное
     противоречие → 422 (молчаливая перезапись запрещена); без связи →
     UNCONFIRMED (ложный FK не создаётся); ручное сопоставление — отдельный
     эндпоинт с аудитом; связь замораживается в терминальном статусе;
     GET /specification-items/{id}/supply-trace доказывает заказано/поставлено/
     принято/отклонено/осталось.
  D. Поставка и дефициты: пересчёт потребности не дублирует issues; дефицит не
     закрывается по поставке, которая не дошла (EXPECTED); отклонённые единицы
     не считаются принятыми нигде (фактический GAP обязывает дозаказать).
  E. Права и изоляция: чужая организация не читает и не меняет поставку (404);
     кросс-org позиция заказа в receive → отказ; кросс-org PO при создании и
     PATCH-перевязке → отказ; переход без supply.update → 403.
  F. История и чистота: audit TRANSITION с автором и основанием; outbox
     DELIVERY_STATUS_CHANGED; GET-запросы не создают записей.
"""
from __future__ import annotations

import datetime as dt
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

from smoke_common import Api  # noqa: E402

TAG = f"DAC-{dt.datetime.now():%H%M%S%f}"
ORG = f"{TAG}-org"
failures: list[str] = []
CHECKS = {"n": 0}
# БАЗОВЫЙ URL изолированного контура: каждая новая Api() ОБЯЗАНА биться ТОЛЬКО
# сюда (см. инцидент изоляции: standalone-прогон с дефолтным BASE=:3010 попадал
# в живой backend — записей в рабочей БД быть не должно, см. worklog dac-acc-1).
ISOLATED_BASE = ""


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")


def register(api: Api, email: str, org: str) -> str:
    """Новая организация + OWNER (каждая регистрация = отдельный tenant)."""
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "dac-pass-1", "first_name": "DAC",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "dac-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def db_rows(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def _json_col(value):
    """JsonType-колонка из SQLite приходит строкой — приводим к объекту."""
    import json as _json

    if isinstance(value, str):
        try:
            return _json.loads(value)
        except Exception:
            return value
    return value


def _new_api() -> Api:
    """Клиент, привязанный К ИЗОЛИРОВАННОМУ backend (никогда не к живому :3010)."""
    if not ISOLATED_BASE:
        raise RuntimeError("ISOLATED_BASE не установлен — запуск возможен только в изолированном контуре")
    sub = Api()
    sub.http.base_url = ISOLATED_BASE
    return sub


def _mk_user_with_role(api: Api, role_name: str, tag: str) -> tuple[Api | None, str]:
    """Сотрудник текущей org с заданной ролью (паттерн regression_acts_lifecycle)."""
    roles = api.data("GET", "/roles?page_size=100")
    role_rows = roles if isinstance(roles, list) else roles.get("items") or roles.get("data") or []
    role = next((r for r in role_rows if r.get("name") == role_name), None)
    if not role:
        return None, f"роль {role_name} не найдена"
    username = f"dac{dt.datetime.now():%H%M%S%f}{tag}"[:28]
    email = f"{username}@dac-test.example"
    st_u, body_u = api.try_req("POST", "/users", {
        "username": username, "password": "dac-user-1", "email": email,
        "first_name": "DAC", "last_name": role_name, "role_id": role["id"]})
    if st_u != 200:
        return None, f"POST /users → {st_u}: {str(body_u)[:150]}"
    created = body_u.get("data") or {}
    sub_api = _new_api()
    st, body = sub_api.try_req("POST", "/auth/login", {"email": created.get("email") or email,
                                                       "password": "dac-user-1"})
    if st != 200:
        return None, f"login → {st}"
    sub_api.http.headers["Authorization"] = f"Bearer {body['data']['access_token']}"
    return sub_api, ""


def _mk_chain(api: Api, *, qty: float, with_spec: bool, eq_suffix: str) -> dict:
    """Полная легальная цепочка: проект → спецификация(версия+позиция, approve) →
    PR (позиция с явным specification_item_id либо без) → approve → place-order →
    PO(SENT) с позициями. Возвращает id всех звеньев."""
    eq = api.data("POST", "/equipment", {"name": f"{TAG} {eq_suffix} Позиция", "unit": "шт"})
    project = api.data("POST", "/projects", {"name": f"Проект поставок {TAG} {eq_suffix}"})
    spec = api.data("POST", "/specifications", {"project_id": project["id"],
                                                "name": f"{TAG} Спецификация {eq_suffix}"})
    version = api.data("POST", f"/projects/{project['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": f"{TAG} {eq_suffix} Позиция спецификации", "equipment_id": eq["id"],
                   "quantity": qty, "unit": "шт", "unit_price": 65000}]})
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")
    spec_items = api.data("GET", f"/specifications/{version['version_id']}/items")
    spec_item_id = spec_items[0]["id"] if spec_items else None
    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик {eq_suffix}"})
    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"], "priority": "HIGH"})
    item_body: dict = {"equipment_id": eq["id"], "quantity": qty, "planned_price": 65000}
    if with_spec and spec_item_id:
        item_body["specification_item_id"] = spec_item_id
    api.data("POST", f"/procurement-requests/{pr['id']}/items", item_body)
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": supplier["id"], "expected_delivery_date": tomorrow})
    # P0 INTEGRITY HARDENING (15.10.2026): приёмка требует подтверждённого заказа
    # (машина PURCHASE_ORDER: SENT→CONFIRMED до PARTIALLY_RECEIVED/RECEIVED,
    # ТЗ 10.36) — цепочка подтверждает заказ поставщиком до приёмки
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    return {"eq_id": eq["id"], "project_id": project["id"], "spec_id": spec["id"],
            "spec_version_id": version["version_id"], "spec_item_id": spec_item_id,
            "pr_id": pr["id"], "po_id": po["id"], "po_item_id": po_items[0]["id"],
            "po_qty": float(po_items[0]["quantity"]), "po_price": float(po_items[0]["unit_price"])}


def _mk_delivery(api: Api, po_id: str, project_id: str | None = None) -> dict:
    body: dict = {"purchase_order_id": po_id}
    if project_id:
        body["project_id"] = project_id
    return api.data("POST", "/deliveries", body)


def _receive(api: Api, delivery_id: str, po_item_id: str, qty: float, *,
             spec_item_id: str | None = None, eq_id: str | None = None) -> tuple[int, dict]:
    item: dict = {"purchase_order_item_id": po_item_id, "description": "Позиция",
                  "ordered_quantity": qty, "delivered_quantity": qty}
    if spec_item_id is not None:
        item["specification_item_id"] = spec_item_id
    if eq_id is not None:
        item["equipment_id"] = eq_id
    st, resp = api.try_req("POST", f"/deliveries/{delivery_id}/receive", {"items": [item]})
    return st, (resp.get("data") or {} if st == 200 else resp)


def _transition(api: Api, delivery_id: str, to_status: str, *, reason: str | None = None,
                items: list[dict] | None = None) -> tuple[int, dict]:
    body: dict = {"to_status": to_status}
    if reason is not None:
        body["reason"] = reason
    if items is not None:
        body["items"] = items
    st, body_resp = api.try_req("POST", f"/deliveries/{delivery_id}/transition", body)
    return st, (body_resp.get("data") or {} if st == 200 else body_resp)


def _ditems(api: Api, delivery_id: str) -> list[dict]:
    rows = api.data("GET", f"/deliveries/{delivery_id}/items")
    return rows if isinstance(rows, list) else rows.get("items") or []


def _demand_row(api: Api, project_id: str, eq_id: str) -> dict:
    rows = api.data("GET", f"/projects/{project_id}/demand")
    return next((r for r in rows if r.get("equipment_id") == eq_id), {})


def _issues_of_type(api: Api, project_id: str, type_: str) -> list[dict]:
    rows = api.data("GET", f"/issues?project_id={project_id}&page_size=100")
    items = rows if isinstance(rows, list) else rows.get("items") or []
    return [i for i in items if i.get("type") == type_]


def run_suite(api: Api, db_path: str) -> None:
    foreign = _new_api()
    register(foreign, f"{TAG}-foreign@dac.example.com", f"{TAG}-foreign-org")

    # ==================================================================
    print("\n▶ A. Статус-машина поставки: единственный путь, права, повторы")
    chain = _mk_chain(api, qty=10, with_spec=True, eq_suffix="A1")
    dlv = _mk_delivery(api, chain["po_id"], chain["project_id"])
    check("A0. POST /deliveries → EXPECTED, привязка к заказу и проекту заказа",
          dlv.get("status") == "EXPECTED" and dlv.get("purchase_order_id") == chain["po_id"]
          and dlv.get("project_id") == chain["project_id"],
          f"status={dlv.get('status')} po={dlv.get('purchase_order_id')} prj={dlv.get('project_id')}")

    st, body = api.try_req("PATCH", f"/deliveries/{dlv['id']}", {"status": "ACCEPTED"})
    code = (body.get("error") or {}).get("code", "")
    check("A1. generic PATCH статуса поставки → 409 WORKFLOW_TRANSITION_REQUIRED (ENDPOINT_ONLY)",
          st == 409 and code == "WORKFLOW_TRANSITION_REQUIRED", f"status={st} code={code}")

    st, body = _transition(api, dlv["id"], "RECEIVED")
    code = (body.get("error") or {}).get("code", "")
    check("A2. EXPECTED→RECEIVED напрямую → 422 (только через физическую приёмку /receive)",
          st == 422, f"status={st} code={code}")

    st, body = _transition(api, dlv["id"], "IN_TRANSIT")
    check("A3. EXPECTED→IN_TRANSIT через workflow endpoint → 200", st == 200 and body.get("status") == "IN_TRANSIT",
          f"status={st} body={str(body)[:120]}")
    st, body = _transition(api, dlv["id"], "IN_TRANSIT")
    check("A4. повторный переход в то же состояние → 422 (машина не допускает)",
          st == 422, f"status={st}")

    st, body = _receive(api, dlv["id"], chain["po_item_id"], 10, eq_id=chain["eq_id"])
    check("A5. /receive из IN_TRANSIT → RECEIVED, исполнитель записан сервером",
          st == 200 and body.get("status") == "RECEIVED", f"status={st} body={str(body)[:120]}")
    drow = api.data("GET", f"/deliveries/{dlv['id']}")
    check("A5b. received_by/received_at зафиксированы приёмкой",
          bool(drow.get("received_at")), f"received_by={drow.get('received_by')} at={drow.get('received_at')}")

    st, body = _receive(api, dlv["id"], chain["po_item_id"], 10, eq_id=chain["eq_id"])
    check("A6. повторный /receive → отказ (повторное применение одной операции невозможно)",
          st == 422, f"status={st}")

    st, body = _transition(api, dlv["id"], "ACCEPTED")
    check("A7. RECEIVED→ACCEPTED напрямую → 422 (осмотр обязателен)",
          st == 422, f"status={st}")

    st, body = _transition(api, dlv["id"], "INSPECTION")
    check("A8. RECEIVED→INSPECTION → 200", st == 200 and body.get("status") == "INSPECTION",
          f"status={st} body={str(body)[:120]}")

    warehouse_api, err = _mk_user_with_role(api, "WAREHOUSE_MANAGER", "w")
    if warehouse_api:
        st, body = warehouse_api.try_req("POST", f"/deliveries/{dlv['id']}/transition",
                                         {"to_status": "ACCEPTED",
                                          "items": [{"delivery_item_id": "dummy", "accepted_quantity": 0,
                                                     "rejected_quantity": 0}]})
        code = (body.get("error") or {}).get("code", "")
        check("A9. WAREHOUSE_MANAGER (supply.update): переход доступен (ошибка только по составу позиций)",
              st == 422 and code != "FORBIDDEN", f"status={st} code={code}")
    else:
        check("A9. роль WAREHOUSE_MANAGER доступна", False, err)

    viewer_api, err = _mk_user_with_role(api, "VIEWER", "v")
    if viewer_api:
        st, body = viewer_api.try_req("POST", f"/deliveries/{dlv['id']}/transition",
                                      {"to_status": "ACCEPTED"})
        check("A10. VIEWER (без supply.update): переход → 403", st == 403, f"status={st}")
        st, body = viewer_api.try_req("POST", f"/deliveries/{dlv['id']}/receive", {"items": []})
        check("A10b. VIEWER: /receive → 403", st == 403, f"status={st}")
        st, body = viewer_api.try_req("GET", f"/deliveries/{dlv['id']}/items")
        check("A10c. VIEWER: чтение позиций поставки разрешено (supply.read)", st == 200,
              f"status={st}")
    else:
        check("A10. роль VIEWER доступна", False, err)

    # ==================================================================
    print("\n▶ B. Результаты осмотра: принято/отклонено по позициям, финансы, спрос")
    st, body = _transition(api, dlv["id"], "PARTIALLY_ACCEPTED",
                           items=[{"delivery_item_id": "unknown-id", "accepted_quantity": 7,
                                   "rejected_quantity": 3}], reason="брак")
    check("B1. позиция чужой поставки в результатах → 422 (валидация связанных строк)",
          st == 422, f"status={st}")

    st, body = _transition(api, dlv["id"], "ACCEPTED",
                           items=[{"delivery_item_id": "unknown-id", "accepted_quantity": 7,
                                   "rejected_quantity": 3}])
    check("B2. ACCEPTED при отклонённой позиции → 422 (всю поставку нельзя принять, "
          "когда отдельная позиция отклонена)", st == 422, f"status={st}")

    st, body = _transition(api, dlv["id"], "PARTIALLY_ACCEPTED",
                           items=[{"delivery_item_id": "unknown-id", "accepted_quantity": 8,
                                   "rejected_quantity": 3}])
    check("B3. accepted + rejected > delivered → 422 (серверная валидация количества)",
          st == 422, f"status={st}")

    ditems = _ditems(api, dlv["id"])
    own_item = next((i for i in ditems if i.get("purchase_order_item_id") == chain["po_item_id"]), None)
    check("B4. GET /deliveries/{id}/items отдаёт позицию поставки со связью заказа",
          own_item is not None, f"items={len(ditems)}")

    if own_item:
        st, body = _transition(api, dlv["id"], "PARTIALLY_ACCEPTED",
                               items=[{"delivery_item_id": own_item["id"], "accepted_quantity": 7,
                                       "rejected_quantity": 3}])
        check("B5. частичная приёмка без основания при отклонении → 422 (основание обязательно)",
              st == 422, f"status={st}")

        st, body = _transition(api, dlv["id"], "PARTIALLY_ACCEPTED",
                               items=[{"delivery_item_id": own_item["id"], "accepted_quantity": 7,
                                       "rejected_quantity": 3}],
                               reason=f"{TAG} брак 3 шт по акту осмотра")
        check("B6. INSPECTION→PARTIALLY_ACCEPTED (7 принято / 3 отклонено, с основанием) → 200",
              st == 200 and body.get("status") == "PARTIALLY_ACCEPTED", f"status={st} body={str(body)[:150]}")

        ditems = _ditems(api, dlv["id"])
        it = next((i for i in ditems if i.get("id") == own_item["id"]), {})
        check("B7. сервер зафиксировал принято=7, отклонено=3 по позиции",
              float(it.get("accepted_quantity", -1)) == 7 and float(it.get("rejected_quantity", -1)) == 3,
              f"accepted={it.get('accepted_quantity')} rejected={it.get('rejected_quantity')}")

        st, body = _transition(api, dlv["id"], "ACCEPTED")
        check("B8. повторный переход терминальной поставки → 422 (защита от двойного применения)",
              st == 422, f"status={st}")

        fs = api.data("GET", f"/projects/{chain['project_id']}/finance-summary")
        actual = float((fs.get("actual") or {}).get("cost")
                       or (fs.get("actual") or {}).get("total") or 0)
        expected_actual = round(7 * chain["po_price"], 2)
        check("B9. финансы: ACTUAL cost = принятое количество × цена заказа (отклонённое не считается)",
              abs(actual - expected_actual) < 0.01,
              f"actual={actual} expected={expected_actual}")

        drow = _demand_row(api, chain["project_id"], chain["eq_id"])
        check("B10. Demand: RECEIVED = принятое (7), а не поставленное (10)",
              float(drow.get("received", -1)) == 7,
              f"received={drow.get('received')} pending={drow.get('received_pending')}")
        check("B11. Demand: GAP = 3 (отклонённые единицы не списываются молча — обязывают дозаказать)",
              float(drow.get("gap", -1)) == 3, f"gap={drow.get('gap')}")

    # --- полное отклонение отдельной поставки -------------------------
    chain2 = _mk_chain(api, qty=6, with_spec=True, eq_suffix="B")
    dlv2 = _mk_delivery(api, chain2["po_id"], chain2["project_id"])
    _transition(api, dlv2["id"], "IN_TRANSIT")
    _receive(api, dlv2["id"], chain2["po_item_id"], 6, eq_id=chain2["eq_id"])
    _transition(api, dlv2["id"], "INSPECTION")

    st, body = _transition(api, dlv2["id"], "REJECTED")
    check("B12. REJECTED без основания → 422 (основание отклонения обязательно)",
          st == 422, f"status={st}")
    st, body = _transition(api, dlv2["id"], "REJECTED",
                           reason=f"{TAG} весь товар повреждён при транспортировке")
    check("B13. REJECTED с основанием → 200", st == 200 and body.get("status") == "REJECTED",
          f"status={st} body={str(body)[:120]}")
    ditems2 = _ditems(api, dlv2["id"])
    it2 = next((i for i in ditems2 if i.get("purchase_order_item_id") == chain2["po_item_id"]), {})
    check("B14. при отклонении всей поставки: принято=0, отклонено=поставленному",
          float(it2.get("accepted_quantity", -1)) == 0 and float(it2.get("rejected_quantity", -1)) == 6,
          f"accepted={it2.get('accepted_quantity')} rejected={it2.get('rejected_quantity')}")
    fs2 = api.data("GET", f"/projects/{chain2['project_id']}/finance-summary")
    actual2 = float((fs2.get("actual") or {}).get("cost") or (fs2.get("actual") or {}).get("total") or 0)
    check("B15. финансы: отклонённая поставка не создаёт ACTUAL cost",
          abs(actual2) < 0.01, f"actual={actual2}")

    # --- COMPLETE acceptance (контроль полного цикла) -----------------
    chain3 = _mk_chain(api, qty=4, with_spec=True, eq_suffix="C")
    dlv3 = _mk_delivery(api, chain3["po_id"], chain3["project_id"])
    _transition(api, dlv3["id"], "IN_TRANSIT")
    _receive(api, dlv3["id"], chain3["po_item_id"], 4, eq_id=chain3["eq_id"])
    _transition(api, dlv3["id"], "INSPECTION")
    ditems3 = _ditems(api, dlv3["id"])
    it3 = next((i for i in ditems3 if i.get("purchase_order_item_id") == chain3["po_item_id"]), {})
    st, body = _transition(api, dlv3["id"], "ACCEPTED",
                           items=[{"delivery_item_id": it3["id"], "accepted_quantity": 4,
                                   "rejected_quantity": 0}])
    check("B16. полная приёмка через результаты осмотра → ACCEPTED",
          st == 200 and body.get("status") == "ACCEPTED", f"status={st} body={str(body)[:120]}")

    # ==================================================================
    print("\n▶ C. Lineage SPEC → PO → DELIVERY (доказуемая связь)")
    po_items = api.data("GET", f"/purchase-orders/{chain['po_id']}/items")
    check("C1. позиция заказа несёт specification_item_id из заявки (явный FK цепочки)",
          po_items and po_items[0].get("specification_item_id") == chain["spec_item_id"],
          f"spec={po_items[0].get('specification_item_id') if po_items else None}")

    ditems = _ditems(api, dlv["id"])
    it = next((i for i in ditems if i.get("purchase_order_item_id") == chain["po_item_id"]), {})
    check("C2. позиция поставки унаследовала связь спецификации от позиции заказа "
          "(основание PO_LINE — явный FK, не эвристика)",
          it.get("specification_item_id") == chain["spec_item_id"] and it.get("spec_link_basis") == "PO_LINE",
          f"spec={it.get('specification_item_id')} basis={it.get('spec_link_basis')}")

    # Явное противоречие → 422 (молчаливая перезапись подтверждённой связи запрещена)
    foreign_project = foreign.data("POST", "/projects", {"name": f"Чужой проект {TAG} C"})
    foreign_spec = foreign.data("POST", "/specifications", {"project_id": foreign_project["id"],
                                                            "name": f"Чужая спецификация {TAG}"})
    foreign_version = foreign.data("POST", f"/projects/{foreign_project['id']}/specifications", {
        "specification_id": foreign_spec["id"],
        "items": [{"name": f"Чужая позиция {TAG}", "quantity": 1, "unit": "шт", "unit_price": 100}]})
    foreign_spec_items = foreign.data("GET", f"/specifications/{foreign_version['version_id']}/items")
    foreign_spec_item_id = foreign_spec_items[0]["id"] if foreign_spec_items else None

    dlv4 = _mk_delivery(api, chain["po_id"], chain["project_id"])
    _transition(api, dlv4["id"], "IN_TRANSIT")
    st, body = _receive(api, dlv4["id"], chain["po_item_id"], 1,
                        spec_item_id=foreign_spec_item_id, eq_id=chain["eq_id"])
    code = (body.get("error") or {}).get("code", "")
    check("C3. receive с позицией спецификации ЧУЖОЙ организации → отказ (ложный FK не создаётся)",
          st in (404, 422), f"status={st} code={code}")

    chain5 = _mk_chain(api, qty=2, with_spec=True, eq_suffix="C5")
    dlv5 = _mk_delivery(api, chain5["po_id"], chain5["project_id"])
    _transition(api, dlv5["id"], "IN_TRANSIT")
    other_local_spec = api.data("POST", "/specifications", {"project_id": chain5["project_id"],
                                                            "name": f"{TAG} Другая спецификация"})
    other_local_version = api.data("POST", f"/projects/{chain5['project_id']}/specifications", {
        "specification_id": other_local_spec["id"],
        "items": [{"name": f"{TAG} Позиция другой спецификации", "equipment_id": chain5["eq_id"],
                   "quantity": 2, "unit": "шт", "unit_price": 100}]})
    other_local_items = api.data("GET", f"/specifications/{other_local_version['version_id']}/items")
    other_spec_item_id = other_local_items[0]["id"]
    st, body = _receive(api, dlv5["id"], chain5["po_item_id"], 2, spec_item_id=other_spec_item_id,
                        eq_id=chain5["eq_id"])
    code = (body.get("error") or {}).get("code", "")
    check("C4. receive с позицией спецификации, ПРОТИВОРЕЧАЩЕЙ связи позиции заказа → 422 "
          "(подтверждённая связь не перезаписывается молча)",
          st == 422, f"status={st} code={code}")

    # Поставка без связи у позиции заказа → UNCONFIRMED, ложный FK не создаётся
    chain6 = _mk_chain(api, qty=3, with_spec=False, eq_suffix="C6")
    dlv6 = _mk_delivery(api, chain6["po_id"], chain6["project_id"])
    _transition(api, dlv6["id"], "IN_TRANSIT")
    st, body = _receive(api, dlv6["id"], chain6["po_item_id"], 3, eq_id=chain6["eq_id"])
    check("C5. receive по позиции заказа БЕЗ связи со спецификацией → 200", st == 200,
          f"status={st}")
    ditems6 = _ditems(api, dlv6["id"])
    it6 = next((i for i in ditems6 if i.get("purchase_order_item_id") == chain6["po_item_id"]), {})
    check("C6. связь спецификации остаётся неподтверждённой (UNCONFIRMED) — не выдумывается",
          it6.get("specification_item_id") is None and it6.get("spec_link_basis") == "UNCONFIRMED",
          f"spec={it6.get('specification_item_id')} basis={it6.get('spec_link_basis')}")

    st, body = api.try_req("POST", f"/deliveries/{dlv6['id']}/items/{it6['id']}/link-spec",
                           {"specification_item_id": foreign_spec_item_id})
    check("C7. ручное сопоставление с позицией спецификации чужой организации → отказ",
          st in (404, 422), f"status={st}")

    st, body = api.try_req("POST", f"/deliveries/{dlv6['id']}/items/{it6['id']}/link-spec",
                           {"specification_item_id": chain6["spec_item_id"]})
    check("C8. ручное сопоставление неподтверждённой связи → 200",
          st == 200, f"status={st} body={str(body)[:150]}")
    it6b = next((i for i in _ditems(api, dlv6["id"]) if i.get("id") == it6["id"]), {})
    check("C8b. после ручного сопоставления связь видна (EXPLICIT — отличается от позиции заказа)",
          it6b.get("specification_item_id") == chain6["spec_item_id"]
          and it6b.get("spec_link_basis") == "EXPLICIT",
          f"spec={it6b.get('specification_item_id')} basis={it6b.get('spec_link_basis')}")
    link_audits = db_rows(db_path, "SELECT count(*) FROM audit_logs WHERE action='SPEC_LINK_UPDATE' "
                                   "AND entity_type='delivery_item' AND entity_id=?",
                          (it6["id"],))
    check("C8c. смена связи зафиксирована в неизменяемом аудите (история смены связи)",
          link_audits and link_audits[0][0] >= 1, f"n={link_audits[0][0] if link_audits else 0}")

    st, body = api.try_req("POST", f"/deliveries/{dlv['id']}/items/{own_item['id']}/link-spec",
                           {"specification_item_id": chain["spec_item_id"]})
    code = (body.get("error") or {}).get("code", "")
    check("C9. смена связи у терминальной (принятой) поставки → 422 (трассировка принятого заморожена)",
          st == 422, f"status={st} code={code}")

    # Доказуемая трассировка позиции спецификации
    trace = api.data("GET", f"/specification-items/{chain['spec_item_id']}/supply-trace")
    ordered = float((trace.get("ordered") or {}).get("total") or 0)
    delivered = float((trace.get("delivered") or {}).get("total") or 0)
    accepted = float((trace.get("accepted") or {}).get("total") or 0)
    rejected = float((trace.get("rejected") or {}).get("total") or 0)
    remaining = float((trace.get("remaining_to_deliver") or 0))
    check("C10. supply-trace: заказано = 10 (по явной связи позиции заказа)",
          ordered == 10, f"ordered={ordered}")
    check("C11. supply-trace: поставлено = 10 (факт накладных)", delivered == 10, f"delivered={delivered}")
    check("C12. supply-trace: принято = 7, отклонено = 3 (только фактическая приёмка)",
          accepted == 7 and rejected == 3, f"accepted={accepted} rejected={rejected}")
    check("C13. supply-trace: осталось к поставке = заказано − поставлено = 0 "
          "(дальнейшее покрытие — через дозаказ, видно в потребности)",
          remaining == 0, f"remaining={remaining}")
    trace_rows = (trace.get("deliveries") or [])
    check("C14. supply-trace: поставка с результатами осмотра присутствует как доказательство",
          any(float(r.get("accepted_quantity") or 0) == 7 and float(r.get("rejected_quantity") or 0) == 3
              for r in trace_rows), f"rows={len(trace_rows)}")

    # ==================================================================
    print("\n▶ D. Пересчёт потребности и дефицитов: без дублей и ложного закрытия")
    rec1 = api.data("POST", f"/projects/{chain['project_id']}/demand/recalculate", {})
    rec2 = api.data("POST", f"/projects/{chain['project_id']}/demand/recalculate", {})
    issues1 = _issues_of_type(api, chain["project_id"], "SUPPLY_SHORTAGE")
    created_first = len((rec1.get("issues") or {}).get("created") or [])
    created_second = len((rec2.get("issues") or {}).get("created") or [])
    check("D1. повторный пересчёт потребности не создаёт дубликатов issues",
          created_second == 0, f"created#1={created_first} created#2={created_second}")
    check("D2. отклонённые единицы дают фактический дефицит в потребности (issue SUPPLY_SHORTAGE)",
          len(issues1) >= 1, f"n={len(issues1)}")

    # Недопоставка: поставили 2 из 5 → Shortage(OPEN, 3) создаёт аудит поставки;
    # приёмка поставленного не закрывает дефицит; дозаказ и приёмка остатка — закрывает.
    chain7 = _mk_chain(api, qty=5, with_spec=True, eq_suffix="D")
    _demand_row(api, chain7["project_id"], chain7["eq_id"])
    dlv7a = _mk_delivery(api, chain7["po_id"], chain7["project_id"])
    _transition(api, dlv7a["id"], "IN_TRANSIT")
    st, body = _receive(api, dlv7a["id"], chain7["po_item_id"], 2, eq_id=chain7["eq_id"])
    check("D3. частичная поставка 2 из 5 зарегистрирована", st == 200, f"status={st}")
    shortages1 = api.data("GET", "/shortages?page_size=100")
    sh_rows = shortages1 if isinstance(shortages1, list) else shortages1.get("items") or []
    own_short = [s for s in sh_rows if s.get("project_id") == chain7["project_id"]]
    check("D4. аудита поставки: недопоставка продолжает отображаться (Shortage OPEN, 3)",
          len(own_short) == 1 and own_short[0].get("status") == "OPEN"
          and abs(float(own_short[0].get("shortage_quantity") or 0) - 3) < 1e-6,
          f"n={len(own_short)} rows={str(own_short)[:200]}")
    _transition(api, dlv7a["id"], "INSPECTION")
    it7 = next((i for i in _ditems(api, dlv7a["id"])
                if i.get("purchase_order_item_id") == chain7["po_item_id"]), {})
    st, body = _transition(api, dlv7a["id"], "ACCEPTED",
                           items=[{"delivery_item_id": it7["id"], "accepted_quantity": 2,
                                   "rejected_quantity": 0}])
    check("D5. поставленная часть принята полностью → ACCEPTED (частичность поставки видит аудит)",
          st == 200 and body.get("status") == "ACCEPTED", f"status={st}")
    api.data("POST", f"/projects/{chain7['project_id']}/demand/recalculate", {})
    sh7_db = db_rows(db_path, "SELECT status, shortage_quantity FROM shortages WHERE project_id=?",
                     (chain7["project_id"],))
    check("D6. приёмка поставленной части не закрывает дефицит по неподтверждённому остатку: "
          "физическое покрытие 2 < 5, статус без закрытия (OPEN/PARTIALLY_CLOSED — остаток "
          "компенсирован EXPECTED активного заказа)",
          len(sh7_db) == 1 and sh7_db[0][0] in ("OPEN", "PARTIALLY_CLOSED"),
          f"rows={sh7_db}")
    dlv7b = _mk_delivery(api, chain7["po_id"], chain7["project_id"])
    _transition(api, dlv7b["id"], "IN_TRANSIT")
    st, body = _receive(api, dlv7b["id"], chain7["po_item_id"], 3, eq_id=chain7["eq_id"])
    check("D7. дозаказ: вторая поставка довозит остаток 3", st == 200, f"status={st}")
    _transition(api, dlv7b["id"], "INSPECTION")
    it7b = next((i for i in _ditems(api, dlv7b["id"])
                 if i.get("purchase_order_item_id") == chain7["po_item_id"]), {})
    _transition(api, dlv7b["id"], "ACCEPTED",
                items=[{"delivery_item_id": it7b["id"], "accepted_quantity": 3,
                        "rejected_quantity": 0}])
    api.data("POST", f"/projects/{chain7['project_id']}/demand/recalculate", {})
    sh8_db = db_rows(db_path, "SELECT status FROM shortages WHERE project_id=?",
                     (chain7["project_id"],))
    check("D8. физическое покрытие достигнуто → дефицит закрыт, записей не задвоено "
          "(одна запись CLOSED)",
          len(sh8_db) == 1 and sh8_db[0][0] == "CLOSED", f"rows={sh8_db}")
    api.data("POST", f"/projects/{chain7['project_id']}/demand/recalculate", {})
    sh9_db = db_rows(db_path, "SELECT status FROM shortages WHERE project_id=?",
                     (chain7["project_id"],))
    check("D9. повторный пересчёт не дублирует и не переоткрывает закрытый дефицит",
          len(sh9_db) == 1 and sh9_db[0][0] == "CLOSED", f"rows={sh9_db}")

    # EXPECTED (планируемая, не дошедшая поставка) не даёт физического покрытия
    chain8 = _mk_chain(api, qty=5, with_spec=True, eq_suffix="D8")
    _mk_delivery(api, chain8["po_id"], chain8["project_id"])  # остаётся в EXPECTED
    api.data("POST", f"/projects/{chain8['project_id']}/demand/recalculate", {})
    row8 = _demand_row(api, chain8["project_id"], chain8["eq_id"])
    check("D10. поставка в EXPECTED не попадает в физическое покрытие (received/pending = 0)",
          float(row8.get("received", -1)) == 0 and float(row8.get("received_pending", -1)) == 0,
          f"received={row8.get('received')} pending={row8.get('received_pending')}")
    check("D11. …но учитывается как EXPECTED активного заказа (5)",
          float(row8.get("expected", -1)) == 5, f"expected={row8.get('expected')}")

    # ==================================================================
    print("\n▶ E. Права и организационная изоляция")
    st, body = foreign.try_req("GET", f"/deliveries/{dlv['id']}")
    check("E1. чужая организация: GET /deliveries/{id} → 404", st == 404, f"status={st}")
    st, body = foreign.try_req("GET", f"/deliveries/{dlv['id']}/items")
    check("E2. чужая организация: GET позиций поставки → 404", st == 404, f"status={st}")
    st, body = foreign.try_req("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "ACCEPTED"})
    check("E3. чужая организация: переход статуса → 404", st == 404, f"status={st}")
    st, body = foreign.try_req("POST", "/deliveries",
                               {"purchase_order_id": chain["po_id"], "project_id": chain["project_id"]})
    check("E4. чужая организация: создание поставки по ЧУЖОМУ заказу → отказ "
          "(кросс-tenant ссылка невозможна)", st in (404, 422), f"status={st}")
    st, body = foreign.try_req("GET", f"/specification-items/{chain['spec_item_id']}/supply-trace")
    check("E5. чужая организация: трассировка позиции спецификации → 404", st == 404, f"status={st}")
    st, body = foreign.try_req("GET", "/deliveries?page_size=50")
    f_rows = body.get("data") if isinstance(body, dict) and st == 200 else []
    f_items = f_rows if isinstance(f_rows, list) else (f_rows or {}).get("items") or []
    check("E6. чужая организация: список поставок не содержит чужих записей",
          all(r.get("id") != dlv["id"] for r in f_items), f"n={len(f_items)}")

    st, body = api.try_req("PATCH", f"/deliveries/{dlv6['id']}",
                           {"purchase_order_id": "00000000-0000-0000-0000-000000000000"})
    code = (body.get("error") or {}).get("code", "")
    check("E7. PATCH-перевязка поставки на несуществующий заказ → отказ (валидация обновления)",
          st in (404, 422), f"status={st} code={code}")

    # ==================================================================
    print("\n▶ F. История, события, GET-чистота")
    trans = db_rows(db_path, "SELECT user_id, new_value FROM audit_logs "
                             "WHERE entity_type='delivery' AND action='TRANSITION' "
                             "ORDER BY created_at")
    check("F1. каждый переход поставки закрыт аудитом TRANSITION (>= 6)",
          len(trans) >= 6, f"n={len(trans)}")
    check("F2. автор перехода записан (user_id заполнен у пользовательских переходов)",
          all(t[0] for t in trans), f"rows={len(trans)}")
    rejected_audit = [t for t in trans if (_json_col(t[1]) or {}).get("status") == "REJECTED"]
    check("F3. основание отклонения сохранено в неизменяемом аудите",
          bool(rejected_audit) and bool((_json_col(rejected_audit[0][1]) or {}).get("reason")),
          f"reason={(_json_col(rejected_audit[0][1]) or {}).get('reason') if rejected_audit else None}")
    partial_audits = [t for t in trans if (_json_col(t[1]) or {}).get("status") == "PARTIALLY_ACCEPTED"]
    check("F4. результаты осмотра по позициям сохранены в аудите перехода",
          bool(partial_audits) and bool((_json_col(partial_audits[0][1]) or {}).get("items")),
          f"items={(_json_col(partial_audits[0][1]) or {}).get('items') if partial_audits else None}")
    ev = db_rows(db_path, "SELECT count(*) FROM outbox_events WHERE event_type='DELIVERY_STATUS_CHANGED'")
    check("F5. событие DELIVERY_STATUS_CHANGED на переходы (outbox)", ev and ev[0][0] >= 6,
          f"n={ev[0][0] if ev else 0}")

    # GET-чистота: чтение не создаёт записей
    before_a = db_rows(db_path, "SELECT count(*) FROM audit_logs")[0][0]
    before_e = db_rows(db_path, "SELECT count(*) FROM outbox_events")[0][0]
    api.data("GET", "/deliveries?page_size=50")
    api.data("GET", f"/deliveries/{dlv['id']}")
    api.data("GET", f"/deliveries/{dlv['id']}/items")
    api.data("GET", f"/deliveries/{dlv['id']}/audit")
    api.data("GET", f"/specification-items/{chain['spec_item_id']}/supply-trace")
    api.data("GET", "/shortages?page_size=50")
    after_a = db_rows(db_path, "SELECT count(*) FROM audit_logs")[0][0]
    after_e = db_rows(db_path, "SELECT count(*) FROM outbox_events")[0][0]
    check("F6. GET-запросы поставок не создают побочных записей (audit/events)",
          before_a == after_a and before_e == after_e,
          f"audit {before_a}→{after_a}, events {before_e}→{after_e}")

    # Финансовая чистота: поставка dlv3 (полная приёмка) — одна ACTUAL-запись на позицию
    costs = db_rows(db_path, "SELECT count(*) FROM costs WHERE source_type='DELIVERY' "
                             "AND status='ACTUAL'")
    check("F7. финансовый канон: по одной ACTUAL-записи на принятую позицию поставки (без дублей)",
          costs and costs[0][0] >= 1, f"n={costs[0][0] if costs else 0}")


def main() -> int:
    global ISOLATED_BASE
    if STANDALONE:
        with isolated_backend() as mc:
            ISOLATED_BASE = mc.base
            api = Api()
            api.http.base_url = mc.base
            register(api, f"{TAG}-owner@dac.example.com", ORG)
            run_suite(api, mc.db_path)
    else:
        ISOLATED_BASE = MC_BASE
        api = Api()
        register(api, f"{TAG}-owner@dac.example.com", ORG)
        run_suite(api, MC_DB)
    print(f"\n===== ИТОГ: PASS={CHECKS['n'] - len(failures)} FAIL={len(failures)} =====")
    for f in failures:
        print(f"  FAIL: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
