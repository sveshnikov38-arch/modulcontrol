#!/usr/bin/env python3
"""REGRESSION: жизненный цикл заказа на закупку (PURCHASE_ORDER) — контракт
POST /purchase-orders/{id}/transition и данные UI-карточки заказа (roadmap §18, po-ui).

Изолированный контур (шаблон FINAL HARDENING §5, уроки инцидента dac-acc-1):
реальный uvicorn-подпроцесс на СЛУЧАЙНОМ порту + tempdir-SQLite. Живой :3010,
рабочая БД и постоянный SMOKE-контур не используются ни чтением, ни записью.

Двойная защита от молчаливого fallback на живой :3010:
  1) ISOLATED_BASE обязателен: Api() без явной привязки к изолированному контуру
     запрещён; пустой ISOLATED_BASE → RuntimeError ДО отправки любого запроса;
  2) структурные гарды: порт ≠ 3010, изолированная БД в tempdir и ≠ рабочей БД.

Что фиксируется (сценарии задачи po-ui PHASE 5; backend-контракт НЕ меняется):
  A. Данные UI: GET /purchase-orders (список), GET /{id} (карточка: связь с PR,
     проект, суммы), GET /{id}/items (quantity/received/remaining/цена/spec-link),
     GET /{id}/total-check (сверка D-10 на чистом заказе); GET не создаёт записей.
  B. Разрешённые переходы по workflow-эндпоинту (ручная машина
     DRAFT→REVIEW→APPROVAL→SENT), ответ {id,status}, статус реально меняется.
  C. Недопустимые переходы → 422 WORKFLOW_ERROR (DRAFT→SENT, CONFIRMED→CANCELLED,
     CLOSED→DRAFT, пустой to_status); создание сразу в SENT → 422 (create-guard).
  D. PATCH-семантика по ФАКТИЧЕСКОМУ контракту: PO не ENDPOINT_ONLY — легальный
     переход PATCH проходит, незаконный → 422, тот же статус — no-op 200.
  E. RBAC: VIEWER 403; PROJECT_MANAGER 403 (нет procurement.update); роль
     «update без approve» → 403 на APPROVAL→SENT (динамическое право перехода);
     PROCUREMENT_MANAGER → 200.
  F. Чужая организация → 404 (существование не раскрывается) на GET и transition.
  G. Повтор: SENT→CONFIRMED дважды → второй 422; self-loop
     PARTIALLY_RECEIVED→PARTIALLY_RECEIVED повторяется (фактический контракт),
     COMMITTED Cost при этом НЕ дублируется (одна строка на заказ).
  H. Ошибка backend не меняет статус (UI не имеет права показывать успех).
  I. Связь PR→PO→поставка: place-order проставляет procurement_request_id;
     частичный receive синхронизирует статус авто (SENT→PARTIALLY_RECEIVED),
     received_quantity/remaining в позициях отражаются.
  K. Аудит: TRANSITION old→new с автором; повтор не добавляет вторую запись.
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

TAG = f"PO-{dt.datetime.now():%H%M%S%f}"
ORG = f"{TAG}-org"
failures: list[str] = []
CHECKS = {"n": 0}

# Живой контур, в который write-тесту запрещено попадать (молчаливый fallback).
LIVE_BACKEND_BASE = "http://127.0.0.1:3010/api/v1"
LIVE_DB_SENTINELS = ("my-project/db", "/data/", "modulcontrol-backend/data")

# БАЗОВЫЙ URL изолированного контура. Каждая Api() ОБЯЗАНА биться ТОЛЬКО сюда.
ISOLATED_BASE = ""


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")


def db_rows(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def _new_api() -> Api:
    """Клиент, привязанный К ИЗОЛИРОВАННОМУ backend (никогда не к живому :3010)."""
    if not ISOLATED_BASE:
        raise RuntimeError("ISOLATED_BASE не установлен — запуск возможен только в изолированном контуре")
    sub = Api()
    sub.http.base_url = ISOLATED_BASE
    return sub


def _guard_isolation(base: str, db_path: str) -> None:
    """Доказательство отсутствия молчаливого fallback на живой :3010 / рабочую БД.

    Выполняется ДО отправки любых запросов; нарушение → RuntimeError (запуск
    прекращается, write-запросы не отправляются вовсе).
    """
    if not base:
        raise RuntimeError("ISOLATED_BASE пуст — write-тест запрещён")
    if ":3010" in base or base == LIVE_BACKEND_BASE:
        raise RuntimeError(f"запрещённый контур: {base} — живой backend не может быть fallback")
    if not db_path:
        raise RuntimeError("путь изолированной БД не передан (MC_DB_PATH)")
    resolved = str(Path(db_path).resolve())
    lowered = resolved.lower()
    if any(s.lower() in lowered for s in LIVE_DB_SENTINELS):
        raise RuntimeError(f"запрещённый путь БД: {resolved} — рабочая БД не может использоваться тестом")
    if not os.path.exists(db_path):
        raise RuntimeError(f"изолированная БД отсутствует: {db_path}")
    print(f"[iso] base={base}")
    print(f"[iso] db={resolved}")


def register(api: Api, email: str, org: str) -> str:
    """Новая организация + OWNER (каждая регистрация = отдельный tenant)."""
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "po-pass-1", "first_name": "PO",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "po-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def _mk_user_with_role(api: Api, role_name: str, tag: str, *, role_id: str | None = None) -> tuple[Api | None, str]:
    """Сотрудник текущей org с заданной ролью (системной или собственной)."""
    if role_id is None:
        roles = api.data("GET", "/roles?page_size=100")
        role_rows = roles if isinstance(roles, list) else roles.get("items") or roles.get("data") or []
        role = next((r for r in role_rows if r.get("name") == role_name), None)
        if not role:
            return None, f"роль {role_name} не найдена"
        role_id = role["id"]
    username = f"pou{dt.datetime.now():%H%M%S%f}{tag}"[:28]
    email = f"{username}@po-test.example"
    st_u, body_u = api.try_req("POST", "/users", {
        "username": username, "password": "po-user-1", "email": email,
        "first_name": "PO", "last_name": tag, "role_id": role_id})
    if st_u != 200:
        return None, f"POST /users → {st_u}: {str(body_u)[:150]}"
    created = body_u.get("data") or {}
    sub_api = _new_api()
    st, body = sub_api.try_req("POST", "/auth/login", {"email": created.get("email") or email,
                                                       "password": "po-user-1"})
    if st != 200:
        return None, f"login → {st}"
    sub_api.http.headers["Authorization"] = f"Bearer {body['data']['access_token']}"
    return sub_api, ""


def _mk_chain_po(api: Api, *, qty: float, price: float) -> dict:
    """Легальная цепочка: проект → PR (позиция) → approve → place-order → PO(SENT)
    с позициями и подтверждённой связью procurement_request_id."""
    eq = api.data("POST", "/equipment", {"name": f"{TAG} Позиция", "unit": "шт"})
    project = api.data("POST", "/projects", {"name": f"Проект заказов {TAG}"})
    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик"})
    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"], "priority": "HIGH"})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": eq["id"], "quantity": qty, "planned_price": price})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": supplier["id"]})
    items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    return {"eq_id": eq["id"], "project_id": project["id"], "supplier_id": supplier["id"],
            "pr_id": pr["id"], "po_id": po["id"], "po_item_id": items[0]["id"],
            "po_qty": float(items[0]["quantity"]), "po_price": float(items[0]["unit_price"]),
            "po_total": qty * price}


def _transition(api: Api, po_id: str, to_status: str) -> tuple[int, dict]:
    st, resp = api.try_req("POST", f"/purchase-orders/{po_id}/transition", {"to_status": to_status})
    return st, (resp.get("data") or {} if st == 200 else resp)


def _po_audit(api: Api, po_id: str, action: str | None = None) -> list[dict]:
    rows = api.data("GET", f"/audit-logs?entity_type=purchase_order&entity_id={po_id}&page_size=100")
    rows = rows if isinstance(rows, list) else rows.get("items") or rows.get("data") or []
    if action:
        rows = [r for r in rows if r.get("action") == action]
    return rows


def run_suite(api: Api, db_path: str, owner_email: str) -> None:
    # ---------- стенд: цепочка place-order (PO SENT с позициями) + ручные PO ----------
    print("\n▶ 0. Стенд: PO из place-order (SENT) + ручные DRAFT")
    chain = _mk_chain_po(api, qty=2, price=500)
    supplier_id = chain["supplier_id"]
    po2 = api.data("POST", "/purchase-orders", {"supplier_id": supplier_id})  # ручной DRAFT, без проекта
    po3 = api.data("POST", "/purchase-orders", {"supplier_id": supplier_id})  # для PATCH-сценариев
    check("цепочка place-order → PO SENT",
          api.data("GET", f"/purchase-orders/{chain['po_id']}").get("status") == "SENT",
          "place-order обязателен для PO с позициями")
    check("ручной заказ создан в DRAFT (create-guard)",
          po2.get("status") == "DRAFT" and po3.get("status") == "DRAFT",
          f"po2={po2.get('status')} po3={po3.get('status')}")
    st, body = api.try_req("POST", "/purchase-orders", {"supplier_id": supplier_id, "status": "SENT"})
    check("создание сразу в SENT → 422 (create-guard: initial_state=DRAFT)",
          st == 422 and body.get("error", {}).get("code") == "VALIDATION_ERROR",
          f"status={st} code={body.get('error', {}).get('code')}")
    owner_id = db_rows(db_path, "SELECT id FROM users WHERE email=?", (owner_email,))[0][0]

    # ---------- A. Данные UI: список, карточка, позиции, total-check ----------
    print("\n▶ A. GET-контракт UI (список/карточка/позиции/сверка D-10)")
    lst = api.data("GET", "/purchase-orders?page_size=50")
    lst_rows = lst if isinstance(lst, list) else lst.get("items") or []
    ids = {r.get("id") for r in lst_rows}
    check("A1. список содержит и цепочный, и ручной заказ",
          chain["po_id"] in ids and po2["id"] in ids, f"n={len(lst_rows)}")
    row = next((r for r in lst_rows if r.get("id") == chain["po_id"]), {})
    check("A2. строка списка несёт number/status/total/supplier/project (данные UI)",
          all(k in row for k in ("number", "status", "total", "supplier_id", "project_id")),
          f"keys={sorted(row.keys())[:12]}")
    card = api.data("GET", f"/purchase-orders/{chain['po_id']}")
    check("A3. карточка: связь с заявкой подтверждена (procurement_request_id)",
          card.get("procurement_request_id") == chain["pr_id"],
          f"pr={card.get('procurement_request_id')}")
    check("A4. карточка: проект и поставщик заполнены",
          card.get("project_id") == chain["project_id"] and card.get("supplier_id") == supplier_id,
          f"project={card.get('project_id')}")
    check("A5. карточка: сумма = Σ позиций (2×500=1000)",
          abs(float(card.get("total") or 0) - chain["po_total"]) < 0.01,
          f"total={card.get('total')}")
    items = api.data("GET", f"/purchase-orders/{chain['po_id']}/items")
    it = items[0]
    check("A6. позиции: quantity/remaining/unit_price/received_quantity (покрытие поставками)",
          it.get("quantity") == 2.0 and it.get("remaining") == 2.0
          and it.get("received_quantity") == 0.0 and it.get("unit_price") == 500.0,
          f"item={ {k: it.get(k) for k in ('quantity','remaining','received_quantity','unit_price')} }")
    tc = api.data("GET", f"/purchase-orders/{chain['po_id']}/total-check")
    check("A7. total-check: чистый заказ — total_mismatch=false, разница 0",
          tc.get("total_mismatch") is False and abs(float(tc.get("total_difference") or 0)) < 0.01
          and tc.get("items_count") == 1,
          f"mismatch={tc.get('total_mismatch')} diff={tc.get('total_difference')}")
    before_a = db_rows(db_path, "SELECT count(*) FROM audit_logs")[0][0]
    before_e = db_rows(db_path, "SELECT count(*) FROM outbox_events")[0][0]
    api.data("GET", "/purchase-orders?page_size=50")
    api.data("GET", f"/purchase-orders/{chain['po_id']}")
    api.data("GET", f"/purchase-orders/{chain['po_id']}/items")
    api.data("GET", f"/purchase-orders/{chain['po_id']}/total-check")
    after_a = db_rows(db_path, "SELECT count(*) FROM audit_logs")[0][0]
    after_e = db_rows(db_path, "SELECT count(*) FROM outbox_events")[0][0]
    check("A8. GET-запросы UI не создают записей (audit/outbox)",
          before_a == after_a and before_e == after_e,
          f"audit {before_a}→{after_a}, events {before_e}→{after_e}")

    # ---------- B. Разрешённые переходы ручного заказа по /transition ----------
    print("\n▶ B. workflow-эндпоинт: легальная машина DRAFT→REVIEW→APPROVAL")
    st, body = _transition(api, po2["id"], "REVIEW")
    check("B1. DRAFT→REVIEW → 200 {id,status}", st == 200 and body.get("status") == "REVIEW",
          f"st={st} body={str(body)[:120]}")
    st, body = _transition(api, po2["id"], "APPROVAL")
    check("B2. REVIEW→APPROVAL → 200", st == 200 and body.get("status") == "APPROVAL",
          f"st={st} body={str(body)[:120]}")
    check("B3. статус реально сохранён (GET карточки)",
          api.data("GET", f"/purchase-orders/{po2['id']}").get("status") == "APPROVAL",
          "GET после перехода")

    # ---------- E. RBAC переходов ----------
    print("\n▶ E. RBAC: кто может переводить статус заказа")
    viewer, err = _mk_user_with_role(api, "VIEWER", "vw")
    if viewer:
        st, body = _transition(viewer, po2["id"], "SENT")
        check("E1. VIEWER → 403 FORBIDDEN", st == 403 and body.get("error", {}).get("code") == "FORBIDDEN",
              f"st={st} code={body.get('error', {}).get('code')}")
    else:
        check("E1. роль VIEWER доступна", False, err)
    pm, err = _mk_user_with_role(api, "PROJECT_MANAGER", "pm")
    if pm:
        st, body = _transition(pm, po2["id"], "SENT")
        check("E2. PROJECT_MANAGER (read+create без update) → 403", st == 403,
              f"st={st} code={body.get('error', {}).get('code')}")
    else:
        check("E2. роль PROJECT_MANAGER доступна", False, err)
    st_role, body_role = api.try_req("POST", "/roles", {
        "name": f"{TAG}-upd-no-appr", "description": "update без approve",
        "permissions": ["procurement.read", "procurement.create", "procurement.update"]})
    if st_role == 200:
        limited, err = _mk_user_with_role(api, "", "lim", role_id=body_role["data"]["id"])
        if limited:
            st, body = _transition(limited, po2["id"], "SENT")
            check("E3. роль «update без approve» на APPROVAL→SENT → 403 (динамическое право)",
                  st == 403 and body.get("error", {}).get("code") == "FORBIDDEN",
                  f"st={st} code={body.get('error', {}).get('code')}")
        else:
            check("E3. пользователь ограниченной роли создан", False, err)
    else:
        check("E3. собственная роль создана", False, f"st={st_role} {str(body_role)[:150]}")
    pmgr, err = _mk_user_with_role(api, "PROCUREMENT_MANAGER", "pmg")
    if pmgr:
        st, body = _transition(pmgr, po2["id"], "SENT")
        check("E4. PROCUREMENT_MANAGER (update+approve) APPROVAL→SENT → 200",
              st == 200 and body.get("status") == "SENT", f"st={st} body={str(body)[:120]}")
        check("E5. статус po2 после RBAC-переходов = SENT",
              api.data("GET", f"/purchase-orders/{po2['id']}").get("status") == "SENT", "GET")
    else:
        check("E4. роль PROCUREMENT_MANAGER доступна", False, err)

    # ---------- C. Недопустимые переходы ----------
    print("\n▶ C. машина состояний: незаконные переходы отклоняются")
    st, body = _transition(api, po3["id"], "SENT")
    check("C1. DRAFT→SENT → 422 WORKFLOW_ERROR",
          st == 422 and body.get("error", {}).get("code") == "WORKFLOW_ERROR",
          f"st={st} code={body.get('error', {}).get('code')}")
    st, body = _transition(api, po2["id"], "CONFIRMED")
    check("C2. SENT→CONFIRMED po2 легален → 200 (ветка подтверждения)",
          st == 200 and body.get("status") == "CONFIRMED", f"st={st}")
    st, body = _transition(api, po2["id"], "CANCELLED")
    check("C3. CONFIRMED→CANCELLED → 422 (отмена только из SENT)",
          st == 422 and body.get("error", {}).get("code") == "WORKFLOW_ERROR",
          f"st={st} code={body.get('error', {}).get('code')}")
    st, body = _transition(api, chain["po_id"], "")
    check("C4. пустой to_status → 422", st == 422, f"st={st} code={body.get('error', {}).get('code')}")
    st, body = api.try_req("POST", f"/purchase-orders/{po2['id']}/transition", {})
    check("C5. тело без to_status → 422 (UI не может отправить пустое действие)",
          st == 422, f"st={st}")

    # ---------- D. PATCH-семантика (фактический контракт: PO не ENDPOINT_ONLY) ----------
    print("\n▶ D. PATCH статуса: машинно-гейтован, но не запрещён 409")
    st, body = api.try_req("PATCH", f"/purchase-orders/{po3['id']}", {"status": "REVIEW"})
    check("D1. PATCH легального перехода DRAFT→REVIEW → 200", st == 200, f"st={st}")
    st, body = api.try_req("PATCH", f"/purchase-orders/{po3['id']}", {"status": "SENT"})
    check("D2. PATCH незаконного REVIEW→SENT → 422 WORKFLOW_ERROR",
          st == 422 and body.get("error", {}).get("code") == "WORKFLOW_ERROR",
          f"st={st} code={body.get('error', {}).get('code')}")
    check("D3. после отказа статус не изменился (нет ложного успеха)",
          api.data("GET", f"/purchase-orders/{po3['id']}").get("status") == "REVIEW", "GET")
    st, body = api.try_req("PATCH", f"/purchase-orders/{po3['id']}", {"status": "REVIEW"})
    check("D4. PATCH того же статуса → 200 no-op", st == 200, f"st={st}")
    check("D5. PATCH-путь не пишет аудит TRANSITION (у перехода по эндпоинту свой маркер)",
          len([r for r in _po_audit(api, po3["id"]) if r.get("action") == "TRANSITION"]) == 0,
          "po3 переходы делались PATCH")

    # ---------- G/H. Повторы, self-loop, идемпотентность эффекта ----------
    print("\n▶ G. Повтор операций и производный COMMITTED Cost")
    st, body = _transition(api, chain["po_id"], "CONFIRMED")
    check("G1. цепочный заказ SENT→CONFIRMED → 200", st == 200 and body.get("status") == "CONFIRMED",
          f"st={st}")
    st, body = _transition(api, chain["po_id"], "CONFIRMED")
    check("G2. повтор SENT→CONFIRMED → 422 (повторная операция не применяется)",
          st == 422 and body.get("error", {}).get("code") == "WORKFLOW_ERROR", f"st={st}")
    check("H1. после отклонённого повтора статус неизменен (UI без ложного успеха)",
          api.data("GET", f"/purchase-orders/{chain['po_id']}").get("status") == "CONFIRMED", "GET")
    # частичная поставка: авто-синхронизация SENT-ветки подтверждённого заказа
    dlv = api.data("POST", "/deliveries", {"purchase_order_id": chain["po_id"],
                                           "project_id": chain["project_id"]})
    st_r, _ = api.try_req("POST", f"/deliveries/{dlv['id']}/receive", {"items": [{
        "purchase_order_item_id": chain["po_item_id"], "description": "Позиция",
        "ordered_quantity": chain["po_qty"], "delivered_quantity": chain["po_qty"] / 2}]})
    check("G3. частичный receive прошёл (факт поставки фиксируется)", st_r == 200, f"st={st_r}")
    check("G4. авто-синхронизация: CONFIRMED→PARTIALLY_RECEIVED после частичной поставки",
          api.data("GET", f"/purchase-orders/{chain['po_id']}").get("status") == "PARTIALLY_RECEIVED",
          "supply.py receive-sync")
    items_after = api.data("GET", f"/purchase-orders/{chain['po_id']}/items")
    check("G5. покрытие в позициях: received_quantity=1, remaining=1",
          items_after[0].get("received_quantity") == 1.0 and items_after[0].get("remaining") == 1.0,
          f"recv={items_after[0].get('received_quantity')} rem={items_after[0].get('remaining')}")
    st, body = _transition(api, chain["po_id"], "PARTIALLY_RECEIVED")
    check("G6. self-loop PARTIALLY_RECEIVED→PARTIALLY_RECEIVED → 200 (фактический контракт)",
          st == 200, f"st={st} code={body.get('error', {}).get('code') if st != 200 else ''}")
    st, _ = _transition(api, chain["po_id"], "PARTIALLY_RECEIVED")
    check("G7. повтор self-loop → 200 (не идемпотентен на уровне эндпоинта)",
          st == 200, f"st={st}")
    cost_n = db_rows(db_path, "SELECT count(*) FROM costs WHERE source_type='PURCHASE_ORDER' AND source_id=?",
                     (chain["po_id"],))[0][0]
    check("G8. COMMITTED Cost не дублируется повторами/self-loop (одна строка на заказ)",
          cost_n == 1, f"costs={cost_n}")
    st, body = _transition(api, chain["po_id"], "RECEIVED")
    check("G9. PARTIALLY_RECEIVED→RECEIVED → 200", st == 200, f"st={st}")
    st, body = _transition(api, chain["po_id"], "CLOSED")
    check("G10. RECEIVED→CLOSED → 200", st == 200, f"st={st}")
    st, body = _transition(api, chain["po_id"], "DRAFT")
    check("G11. терминальный CLOSED→DRAFT → 422 (выхода из терминала нет)",
          st == 422 and body.get("error", {}).get("code") == "WORKFLOW_ERROR",
          f"st={st} code={body.get('error', {}).get('code')}")

    # ---------- F. Чужая организация ----------
    print("\n▶ F. организационная изоляция")
    other = Api()
    other.http.base_url = ISOLATED_BASE
    register(other, f"{TAG}-other@po.example.com", f"{TAG}-org2")
    st, body = other.try_req("GET", f"/purchase-orders/{chain['po_id']}")
    check("F1. чужой GET заказа → 404 (существование не раскрывается)", st == 404, f"st={st}")
    st, body = other.try_req("POST", f"/purchase-orders/{chain['po_id']}/transition",
                             {"to_status": "CONFIRMED"})
    check("F2. чужой transition → 404", st == 404, f"st={st}")

    # ---------- K. Аудит переходов ----------
    print("\n▶ K. Аудит: TRANSITION old→new с автором")
    transitions = _po_audit(api, chain["po_id"], "TRANSITION")
    confirmed_rows = [r for r in transitions
                      if (r.get("new_value") or {}).get("status") == "CONFIRMED"]
    first = confirmed_rows[0] if confirmed_rows else {}
    check("K1. аудит TRANSITION содержит old→new статусы",
          (first.get("old_value") or {}).get("status") == "SENT"
          and (first.get("new_value") or {}).get("status") == "CONFIRMED",
          f"old={first.get('old_value')} new={first.get('new_value')}")
    check("K2. аудит фиксирует автора перехода",
          bool(first.get("user_id")), f"user_id={first.get('user_id')}")
    check("K3. повтор не создал вторую запись SENT→CONFIRMED",
          len(confirmed_rows) == 1, f"n={len(confirmed_rows)}")
    self_rows = [r for r in transitions
                 if (r.get("new_value") or {}).get("status") == "PARTIALLY_RECEIVED"
                 and (r.get("old_value") or {}).get("status") == "PARTIALLY_RECEIVED"]
    check("K4. self-loop оставил 2 записи (фактический контракт — задокументирован)",
          len(self_rows) == 2, f"n={len(self_rows)}")
    pmgr_sent = [r for r in _po_audit(api, po2["id"], "TRANSITION")
                 if (r.get("new_value") or {}).get("status") == "SENT"]
    check("K5. APPROVAL→SENT, выполненный PROCUREMENT_MANAGER, авторизован",
          len(pmgr_sent) == 1 and pmgr_sent[0].get("user_id") not in (None, owner_id),
          f"user_id={pmgr_sent[0].get('user_id') if pmgr_sent else None}")
    ev = db_rows(db_path, "SELECT count(*) FROM outbox_events WHERE event_type='PURCHASE_ORDER_STATUS_CHANGED' AND aggregate_id=?",
                 (chain["po_id"],))[0][0]
    check("K6. событие PURCHASE_ORDER_STATUS_CHANGED публикуется на переходы",
          ev >= 5, f"events={ev}")


def main() -> int:
    global ISOLATED_BASE
    if STANDALONE:
        with isolated_backend() as mc:
            ISOLATED_BASE = mc.base
            _guard_isolation(mc.base, mc.db_path)
            api = Api()
            api.http.base_url = mc.base
            owner_email = f"{TAG}-owner@po.example.com"
            register(api, owner_email, ORG)
            run_suite(api, mc.db_path, owner_email)
    else:
        # Изолированный контур, переданный harness'ом (run_isolated.py):
        # те же структурные гарды ДО любых запросов.
        ISOLATED_BASE = MC_BASE
        _guard_isolation(MC_BASE, MC_DB)
        api = Api()
        owner_email = f"{TAG}-owner@po.example.com"
        register(api, owner_email, ORG)
        run_suite(api, MC_DB, owner_email)
    print(f"\n===== ИТОГ: PASS={CHECKS['n'] - len(failures)} FAIL={len(failures)} =====")
    for f in failures:
        print(f"  FAIL: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
