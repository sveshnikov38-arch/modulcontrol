#!/usr/bin/env python3
"""REGRESSION: ручное сопоставление позиций поставки со спецификацией — контракт
POST /deliveries/{id}/items/{item_id}/link-spec и путь кандидатов UI (roadmap §16, msl).

Изолированный контур (шаблон FINAL HARDENING §5, уроки инцидента dac-acc-1):
реальный uvicorn-подпроцесс на СЛУЧАЙНОМ порту + tempdir-SQLite. Живой :3010,
рабочая БД и постоянный SMOKE-контур не используются ни чтением, ни записью.

Двойная защита от молчаливого fallback на живой :3010:
  1) ISOLATED_BASE обязателен: Api() без явной привязки к изолированному контуру
     запрещён (_new_api и основной клиент получают base только из ISOLATED_BASE);
     пустой ISOLATED_BASE → RuntimeError ДО отправки любого запроса;
  2) структурные гарды: порт изолированного контура ≠ 3010, изолированная БД в
     tempdir и ≠ рабочей БД; запросы на :3010 и в рабочую БД запрещены явно.

Что фиксируется (сценарии ручного сопоставления, msl PHASE 5):
  A. Разрешённое сопоставление: UNCONFIRMED → выбранная позиция спецификации
     проекта поставки; GET показывает фактически сохранённую связь (EXPLICIT);
     путь кандидатов UI (GET /projects/{id}/specifications → current_version →
     /specifications/{ver}/items) возвращает выбираемые позиции.
  B. Отказы без изменения связи: чужая организация (404); позиция спецификации
     другого проекта (422); несуществующая/чужая-org позиция (422, неотличимо);
     некорректное тело (422); позиция другой поставки (404).
  C. Подтверждённая связь позиции заказа не перезаписывается молча: PO_LINE
     наследование; link-spec на противоречащую позицию → 422; связь после
     отказа остаётся прежней; терминальная поставка заморожена (422).
  D. Идемпотентность и аудит: повторная идентичная операция → 200 changed=false
     БЕЗ второй аудиторной записи; успешная смена → SPEC_LINK_UPDATE с автором,
     old→new; история доступна существующим API (GET /audit-logs, admin.audit).
  E. Права и чистота: VIEWER может читать (supply.read), но не сопоставлять
     (403); GET-запросы не создают записей; ошибка backend не оставляет
     «ложного успеха» (связь после отказа не меняется).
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

TAG = f"MSL-{dt.datetime.now():%H%M%S%f}"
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
        "email": email, "password": "msl-pass-1", "first_name": "MSL",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "msl-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def _mk_user_with_role(api: Api, role_name: str, tag: str) -> tuple[Api | None, str]:
    """Сотрудник текущей org с заданной ролью (паттерн regression_acts_lifecycle)."""
    roles = api.data("GET", "/roles?page_size=100")
    role_rows = roles if isinstance(roles, list) else roles.get("items") or roles.get("data") or []
    role = next((r for r in role_rows if r.get("name") == role_name), None)
    if not role:
        return None, f"роль {role_name} не найдена"
    username = f"msl{dt.datetime.now():%H%M%S%f}{tag}"[:28]
    email = f"{username}@msl-test.example"
    st_u, body_u = api.try_req("POST", "/users", {
        "username": username, "password": "msl-user-1", "email": email,
        "first_name": "MSL", "last_name": role_name, "role_id": role["id"]})
    if st_u != 200:
        return None, f"POST /users → {st_u}: {str(body_u)[:150]}"
    created = body_u.get("data") or {}
    sub_api = _new_api()
    st, body = sub_api.try_req("POST", "/auth/login", {"email": created.get("email") or email,
                                                       "password": "msl-user-1"})
    if st != 200:
        return None, f"login → {st}"
    sub_api.http.headers["Authorization"] = f"Bearer {body['data']['access_token']}"
    return sub_api, ""


def _mk_chain(api: Api, *, qty: float, with_spec: bool, eq_suffix: str) -> dict:
    """Полная легальная цепочка: проект → спецификация(approve) → PR (позиция с
    явным specification_item_id либо без) → place-order → PO(SENT) с позициями."""
    eq = api.data("POST", "/equipment", {"name": f"{TAG} {eq_suffix} Позиция", "unit": "шт"})
    project = api.data("POST", "/projects", {"name": f"Проект сопоставления {TAG} {eq_suffix}"})
    spec_item_id = None
    spec_id = None
    version_id = None
    if with_spec:
        spec = api.data("POST", "/specifications", {"project_id": project["id"],
                                                    "name": f"{TAG} Спецификация {eq_suffix}"})
        version = api.data("POST", f"/projects/{project['id']}/specifications", {
            "specification_id": spec["id"],
            "items": [{"name": f"{TAG} {eq_suffix} Позиция спецификации", "equipment_id": eq["id"],
                       "quantity": qty, "unit": "шт", "unit_price": 65000}]})
        api.data("POST", f"/specification-versions/{version['version_id']}/approve")
        spec_items = api.data("GET", f"/specifications/{version['version_id']}/items")
        spec_item_id = spec_items[0]["id"] if spec_items else None
        spec_id = spec["id"]
        version_id = version["version_id"]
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
    # P0 INTEGRITY HARDENING: приёмка требует CONFIRMED-заказа (машина PURCHASE_ORDER)
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    return {"eq_id": eq["id"], "project_id": project["id"], "spec_id": spec_id,
            "spec_version_id": version_id, "spec_item_id": spec_item_id,
            "pr_id": pr["id"], "po_id": po["id"], "po_item_id": po_items[0]["id"],
            "po_qty": float(po_items[0]["quantity"]), "po_price": float(po_items[0]["unit_price"])}


def _mk_spec(api: Api, project_id: str, eq_id: str, name_suffix: str) -> dict:
    """Дополнительная спецификация в проекте поставки (альтернативный кандидат)."""
    spec = api.data("POST", "/specifications", {"project_id": project_id,
                                                "name": f"{TAG} {name_suffix}"})
    version = api.data("POST", f"/projects/{project_id}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": f"{TAG} {name_suffix} Позиция", "equipment_id": eq_id,
                   "quantity": 5, "unit": "шт", "unit_price": 60000}]})
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")
    items = api.data("GET", f"/specifications/{version['version_id']}/items")
    return {"spec_id": spec["id"], "version_id": version["version_id"],
            "spec_item_id": items[0]["id"] if items else None}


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


def _transition(api: Api, delivery_id: str, to_status: str, *, reason: str | None = None) -> tuple[int, dict]:
    body: dict = {"to_status": to_status}
    if reason is not None:
        body["reason"] = reason
    st, body_resp = api.try_req("POST", f"/deliveries/{delivery_id}/transition", body)
    return st, (body_resp.get("data") or {} if st == 200 else body_resp)


def _ditems(api: Api, delivery_id: str) -> list[dict]:
    rows = api.data("GET", f"/deliveries/{delivery_id}/items")
    return rows if isinstance(rows, list) else rows.get("items") or []


def _link(api: Api, delivery_id: str, item_id: str, spec_item_id) -> tuple[int, dict]:
    st, resp = api.try_req("POST", f"/deliveries/{delivery_id}/items/{item_id}/link-spec",
                           {"specification_item_id": spec_item_id})
    return st, (resp.get("data") or {} if st == 200 else resp)


def _candidates_via_ui_path(api: Api, project_id: str) -> list[dict]:
    """Путь загрузки кандидатов, который использует UI (msl): спецификации проекта →
    текущая версия → позиции версии. Возвращает плоский список позиций."""
    specs = api.data("GET", f"/projects/{project_id}/specifications")
    out: list[dict] = []
    for spec in specs:
        ver_id = spec.get("current_version_id") or (spec.get("versions") or [{}])[-1].get("id")
        if not ver_id:
            continue
        out.extend(api.data("GET", f"/specifications/{ver_id}/items"))
    return out


def run_suite(api: Api, db_path: str) -> None:
    foreign = _new_api()
    register(foreign, f"{TAG}-foreign@msl.example.com", f"{TAG}-foreign-org")

    # ==================================================================
    print("\n▶ A. Разрешённое сопоставление и путь кандидатов UI")
    chain = _mk_chain(api, qty=3, with_spec=False, eq_suffix="A")
    dlv = _mk_delivery(api, chain["po_id"], chain["project_id"])
    _transition(api, dlv["id"], "IN_TRANSIT")
    st, body = _receive(api, dlv["id"], chain["po_item_id"], 3, eq_id=chain["eq_id"])
    check("A0. поставка получена по позиции заказа БЕЗ связи со спецификацией", st == 200, f"status={st}")
    ditems = _ditems(api, dlv["id"])
    it = next((i for i in ditems if i.get("purchase_order_item_id") == chain["po_item_id"]), None)
    check("A1. связь UNCONFIRMED — не выдумывается автоматически",
          it is not None and it.get("specification_item_id") is None
          and it.get("spec_link_basis") == "UNCONFIRMED",
          f"basis={it.get('spec_link_basis') if it else None}")

    # Альтернативная спецификация в проекте поставки — кандидат для ручного сопоставления
    alt = _mk_spec(api, chain["project_id"], chain["eq_id"], "Кандидат A")
    check("A2. кандидат создан в проекте поставки (spec_item_id получен)",
          bool(alt["spec_item_id"]), f"spec_item={alt['spec_item_id']}")
    cands = _candidates_via_ui_path(api, chain["project_id"])
    check("A3. путь кандидатов UI (GET /projects/{id}/specifications → версия → позиции) "
          "возвращает выбираемые позиции", any(c.get("id") == alt["spec_item_id"] for c in cands),
          f"n={len(cands)}")

    st, body = _link(api, dlv["id"], it["id"], alt["spec_item_id"])
    check("A4. разрешённое сопоставление → 200, changed=true",
          st == 200 and (body.get("changed") is True), f"status={st} body={str(body)[:150]}")
    ditems = _ditems(api, dlv["id"])
    it_after = next((i for i in ditems if i.get("id") == it["id"]), {})
    check("A5. GET показывает фактически сохранённую связь (EXPLICIT: у позиции заказа "
          "связи нет, ссылка явная)",
          it_after.get("specification_item_id") == alt["spec_item_id"]
          and it_after.get("spec_link_basis") == "EXPLICIT",
          f"spec={it_after.get('specification_item_id')} basis={it_after.get('spec_link_basis')}")

    # ==================================================================
    print("\n▶ B. Отказы без изменения связи")
    # Чужая организация
    st, body = foreign.try_req("POST", f"/deliveries/{dlv['id']}/items/{it['id']}/link-spec",
                               {"specification_item_id": alt["spec_item_id"]})
    check("B1. чужая организация: link-spec → 404 (поставка не видна, существование не раскрывается)",
          st == 404, f"status={st}")
    # Позиция спецификации другого проекта (той же организации)
    chain_b = _mk_chain(api, qty=2, with_spec=True, eq_suffix="B")
    st, body = _link(api, dlv["id"], it["id"], chain_b["spec_item_id"])
    code = (body.get("error") or {}).get("code", "")
    check("B2. позиция спецификации ЧУЖОГО проекта → 422 (связь только внутри проекта поставки)",
          st == 422, f"status={st} code={code}")
    # Несуществующая позиция спецификации
    st, body = _link(api, dlv["id"], it["id"], "00000000-0000-0000-0000-000000000000")
    check("B3. несуществующая позиция спецификации → 422 (чужая org неотличима — "
          "существование не раскрывается)", st == 422, f"status={st}")
    # Некорректное тело
    st, body = _link(api, dlv["id"], it["id"], "")
    check("B4. пустая строка specification_item_id → 422", st == 422, f"status={st}")
    st, body = api.try_req("POST", f"/deliveries/{dlv['id']}/items/{it['id']}/link-spec",
                           {"specification_item_id": 12345})
    check("B5. specification_item_id не строка → 422", st == 422, f"status={st}")
    # Позиция другой поставки
    chain_b2 = _mk_chain(api, qty=1, with_spec=False, eq_suffix="B2")
    dlv_b2 = _mk_delivery(api, chain_b2["po_id"], chain_b2["project_id"])
    _transition(api, dlv_b2["id"], "IN_TRANSIT")
    _receive(api, dlv_b2["id"], chain_b2["po_item_id"], 1, eq_id=chain_b2["eq_id"])
    it_b2 = _ditems(api, dlv_b2["id"])[0]
    st, body = _link(api, dlv["id"], it_b2["id"], alt["spec_item_id"])
    check("B6. позиция ЧУЖОЙ поставки → 404 (результаты только по своим строкам)",
          st == 404, f"status={st}")
    # С9: после отказов связь A не изменилась (ложного успеха нет)
    it_now = next((i for i in _ditems(api, dlv["id"]) if i.get("id") == it["id"]), {})
    check("B7. после серии отказов связь остаётся сохранённой (ошибка не меняет данные)",
          it_now.get("specification_item_id") == alt["spec_item_id"],
          f"spec={it_now.get('specification_item_id')}")

    # ==================================================================
    print("\n▶ C. Подтверждённая связь позиции заказа не перезаписывается молча")
    # PO-линия имеет подтверждённую связь (chain_b: with_spec=True), поставка наследует её
    dlv_c = _mk_delivery(api, chain_b["po_id"], chain_b["project_id"])
    _transition(api, dlv_c["id"], "IN_TRANSIT")
    st, body = _receive(api, dlv_c["id"], chain_b["po_item_id"], 2, eq_id=chain_b["eq_id"])
    check("C0. поставка по позиции заказа С подтверждённой связью получена", st == 200, f"status={st}")
    it_c = next((i for i in _ditems(api, dlv_c["id"])
                 if i.get("purchase_order_item_id") == chain_b["po_item_id"]), {})
    check("C1. наследование явного FK позиции заказа: basis=PO_LINE, spec унаследован",
          it_c.get("spec_link_basis") == "PO_LINE"
          and it_c.get("specification_item_id") == chain_b["spec_item_id"],
          f"basis={it_c.get('spec_link_basis')} spec={it_c.get('specification_item_id')}")

    other = _mk_spec(api, chain_b["project_id"], chain_b["eq_id"], "Конфликт C")
    st, body = _link(api, dlv_c["id"], it_c["id"], other["spec_item_id"])
    code = (body.get("error") or {}).get("code", "")
    check("C2. link-spec на позицию, ПРОТИВОРЕЧАЩУЮ связи строки заказа → 422 "
          "(молчаливая перезапись запрещена)", st == 422, f"status={st} code={code}")
    it_c_now = next((i for i in _ditems(api, dlv_c["id"]) if i.get("id") == it_c["id"]), {})
    check("C3. связь после отказа не изменилась (PO_LINE, прежняя позиция спецификации)",
          it_c_now.get("spec_link_basis") == "PO_LINE"
          and it_c_now.get("specification_item_id") == chain_b["spec_item_id"],
          f"basis={it_c_now.get('spec_link_basis')} spec={it_c_now.get('specification_item_id')}")

    st, body = _link(api, dlv_c["id"], it_c["id"], chain_b["spec_item_id"])
    check("C4. link-spec той же связью, что у строки заказа → 200 (совпадение не противоречие)",
          st == 200, f"status={st}")

    # Терминальная поставка: трассировка заморожена
    _transition(api, dlv_c["id"], "INSPECTION")
    _transition(api, dlv_c["id"], "ACCEPTED", reason=None)
    term = _mk_spec(api, chain_b["project_id"], chain_b["eq_id"], "Терминал C")
    st, body = _link(api, dlv_c["id"], it_c["id"], term["spec_item_id"])
    code = (body.get("error") or {}).get("code", "")
    check("C5. link-spec у терминальной (ACCEPTED) поставки → 422 (заморозка трассировки)",
          st == 422, f"status={st} code={code}")

    # ==================================================================
    print("\n▶ D. Идемпотентность, аудит и история через существующий API")
    audits_before = db_rows(db_path, "SELECT count(*) FROM audit_logs WHERE action='SPEC_LINK_UPDATE' "
                                     "AND entity_type='delivery_item' AND entity_id=?", (it["id"],))[0][0]
    st, body = _link(api, dlv["id"], it["id"], alt["spec_item_id"])
    check("D1. повторная идентичная операция → 200 changed=false (реальный контракт идемпотентности)",
          st == 200 and body.get("changed") is False, f"status={st} body={str(body)[:120]}")
    audits_after = db_rows(db_path, "SELECT count(*) FROM audit_logs WHERE action='SPEC_LINK_UPDATE' "
                                    "AND entity_type='delivery_item' AND entity_id=?", (it["id"],))[0][0]
    check("D2. идемпотентный повтор НЕ добавляет вторую аудиторную запись",
          audits_before == audits_after, f"before={audits_before} after={audits_after}")

    # Успешная смена: EXPLICIT → другая позиция (история old→new)
    alt2 = _mk_spec(api, chain["project_id"], chain["eq_id"], "Кандидат D")
    st, body = _link(api, dlv["id"], it["id"], alt2["spec_item_id"])
    check("D3. смена связи на другую позицию → 200 changed=true",
          st == 200 and body.get("changed") is True, f"status={st} body={str(body)[:120]}")
    changed_audits = db_rows(db_path, "SELECT user_id, old_value, new_value FROM audit_logs "
                                      "WHERE action='SPEC_LINK_UPDATE' AND entity_type='delivery_item' "
                                      "AND entity_id=? ORDER BY created_at", (it["id"],))
    check("D4. смена связи зафиксирована SPEC_LINK_UPDATE с автором (user_id заполнен)",
          len(changed_audits) >= 2 and all(r[0] for r in changed_audits),
          f"n={len(changed_audits)}")
    old_vals = [r[1] for r in changed_audits]
    check("D5. история old→new отражает прежнюю связь (old содержит первую позицию)",
          any(alt["spec_item_id"] in str(r) for r in old_vals),
          f"old={old_vals}")
    it_final = next((i for i in _ditems(api, dlv["id"]) if i.get("id") == it["id"]), {})
    check("D6. GET показывает финальную связь (последняя выбранная позиция)",
          it_final.get("specification_item_id") == alt2["spec_item_id"],
          f"spec={it_final.get('specification_item_id')}")

    # История через существующий API (как её увидит UI: GET /audit-logs)
    hist = api.data("GET", f"/audit-logs?entity_type=delivery_item&entity_id={it['id']}&page_size=20")
    hist_rows = hist if isinstance(hist, list) else hist.get("items") or []
    spec_updates = [h for h in hist_rows if h.get("action") == "SPEC_LINK_UPDATE"]
    check("D7. история сопоставления доступна существующим API (GET /audit-logs, admin.audit)",
          len(spec_updates) >= 2, f"n={len(spec_updates)}")

    # ==================================================================
    print("\n▶ E. Права, GET-чистота и отсутствие ложного успеха")
    viewer_api, err = _mk_user_with_role(api, "VIEWER", "v")
    if viewer_api:
        st, body = viewer_api.try_req("GET", f"/deliveries/{dlv['id']}/items")
        check("E1. VIEWER: чтение позиций поставки разрешено (supply.read)", st == 200, f"status={st}")
        st, body = viewer_api.try_req("POST", f"/deliveries/{dlv['id']}/items/{it['id']}/link-spec",
                                      {"specification_item_id": alt["spec_item_id"]})
        check("E2. VIEWER: сопоставление → 403 (просмотр без изменения)", st == 403, f"status={st}")
    else:
        check("E1. роль VIEWER доступна", False, err)

    # GET-чистота: чтение не создаёт записей
    before_a = db_rows(db_path, "SELECT count(*) FROM audit_logs")[0][0]
    before_e = db_rows(db_path, "SELECT count(*) FROM outbox_events")[0][0]
    api.data("GET", f"/deliveries/{dlv['id']}/items")
    api.data("GET", f"/deliveries/{dlv['id']}")
    api.data("GET", f"/audit-logs?entity_type=delivery_item&entity_id={it['id']}&page_size=20")
    api.data("GET", f"/specification-items/{alt2['spec_item_id']}/supply-trace")
    after_a = db_rows(db_path, "SELECT count(*) FROM audit_logs")[0][0]
    after_e = db_rows(db_path, "SELECT count(*) FROM outbox_events")[0][0]
    check("E3. GET-запросы (позиции/поставка/история/трассировка) не создают записей",
          before_a == after_a and before_e == after_e,
          f"audit {before_a}→{after_a}, events {before_e}→{after_e}")

    # Ошибка backend не оставляет ложного успеха: после отказа связь прежняя (уже в B7/C3);
    # контроль после VIEWER-403
    it_view = next((i for i in _ditems(api, dlv["id"]) if i.get("id") == it["id"]), {})
    check("E4. после 403 связь не изменилась (UI не должен показывать успех после ошибки)",
          it_view.get("specification_item_id") == alt2["spec_item_id"],
          f"spec={it_view.get('specification_item_id')}")


def main() -> int:
    global ISOLATED_BASE
    if STANDALONE:
        with isolated_backend() as mc:
            ISOLATED_BASE = mc.base
            _guard_isolation(mc.base, mc.db_path)
            api = Api()
            api.http.base_url = mc.base
            register(api, f"{TAG}-owner@msl.example.com", ORG)
            run_suite(api, mc.db_path)
    else:
        # Изолированный контур, переданный harness'ом (run_isolated.py):
        # те же структурные гарды ДО любых запросов.
        ISOLATED_BASE = MC_BASE
        _guard_isolation(MC_BASE, MC_DB)
        api = Api()
        register(api, f"{TAG}-owner@msl.example.com", ORG)
        run_suite(api, MC_DB)
    print(f"\n===== ИТОГ: PASS={CHECKS['n'] - len(failures)} FAIL={len(failures)} =====")
    for f in failures:
        print(f"  FAIL: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
