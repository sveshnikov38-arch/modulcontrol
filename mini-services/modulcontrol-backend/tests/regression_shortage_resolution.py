#!/usr/bin/env python3
"""REGRESSION: разрешение дефицитов (Shortage) — контракт POST /shortages/{id}/resolve,
GET /shortages/{id} и взаимодействие ручных решений с автоматическим пересчётом
Demand (roadmap §19, shortage-resolution).

Изолированный контур (шаблон: regression_po_transitions, уроки dac-acc-1):
реальный uvicorn-подпроцесс на СЛУЧАЙНОМ порту + tempdir-SQLite. Живой :3010,
рабочая БД и постоянный SMOKE-контур не используются ни чтением, ни записью.

Двойная защита от молчаливого fallback на живой :3010:
  1) ISOLATED_BASE обязателен: Api() без явной привязки к изолированному контуру
     запрещён; пустой ISOLATED_BASE → RuntimeError ДО отправки любого запроса;
  2) структурные гарды: порт ≠ 3010, изолированная БД в tempdir и ≠ рабочей БД.

Сценарии задачи shortage-resolution (PHASE 5, п.1-15):
  1.  Дефицит создаётся аудитом поставки по прежним правилам (OPEN, количества).
  2.  Полное физическое покрытие закрывает дефицит штатно (recalc → CLOSED, Issue resolved).
  3.  Частичное покрытие (EXPECTED активного заказа) → PARTIALLY_CLOSED, остаток корректен.
  4.  CANCEL_NEED сохраняет основание/автора/историю (аудит RESOLVE + событие + Issue).
  5.  Отмена НЕ создаёт фиктивного покрытия: приёмки/покрытие Demand/финансы не меняются.
  6.  Недопустимые решения отклоняются (CLOSED/CANCELLED → 422, неизвестное решение,
      короткое/пустое основание → 422).
  7.  Повтор не дублирует эффект: Idempotency-Key → replay, без ключа → 422, одна запись.
  8.  Пересчёт Demand не возрождает ручное решение; новая недопоставке → НОВАЯ запись.
  9.  Недостаточные права → 403 (VIEWER, роль без supply.update); WAREHOUSE_MANAGER → 200.
  10. Чужая организация → 404 (GET и resolve; существование не раскрывается).
  11. GET-запросы не создают записей (audit/outbox до/после).
  12. Audit trail: RESOLVE содержит old→new, decision, reason, автора.
  13. Closure Gate: OPEN-дефицит блокирует → после отмены не блокирует → новая
      недопоставке снова блокирует (_gate следует за фактическим состоянием).
  14. Существующие регрессии закупок/приёмки/канона — отдельной батареей run_isolated.
  15. Живой PO-2025-0192 тестом не затрагивается (структурные гарды + ro-проверка вне).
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

TAG = f"SHR-{dt.datetime.now():%H%M%S%f}"
ORG = f"{TAG}-org"
failures: list[str] = []
CHECKS = {"n": 0}

LIVE_BACKEND_BASE = "http://127.0.0.1:3010/api/v1"
LIVE_DB_SENTINELS = ("my-project/db", "/data/", "modulcontrol-backend/data")

ISOLATED_BASE = ""
IDEMPOTENCY_GUARD_MSG = "ISOLATED_BASE не установлен — запуск возможен только в изолированном контуре"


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
        raise RuntimeError(IDEMPOTENCY_GUARD_MSG)
    sub = Api()
    sub.http.base_url = ISOLATED_BASE
    return sub


def _guard_isolation(base: str, db_path: str) -> None:
    """Доказательство отсутствия молчаливого fallback ДО отправки любых запросов."""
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
        "email": email, "password": "shr-pass-1", "first_name": "SHR",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "shr-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def _mk_user_with_role(api: Api, role_name: str, tag: str, *,
                       role_id: str | None = None) -> tuple[Api | None, str]:
    """Сотрудник текущей org с заданной ролью (системной или собственной)."""
    if role_id is None:
        roles = api.data("GET", "/roles?page_size=100")
        role_rows = roles if isinstance(roles, list) else roles.get("items") or roles.get("data") or []
        role = next((r for r in role_rows if r.get("name") == role_name), None)
        if not role:
            return None, f"роль {role_name} не найдена"
        role_id = role["id"]
    username = f"shr{dt.datetime.now():%H%M%S%f}{tag}"[:28]
    email = f"{username}@shr-test.example"
    st_u, body_u = api.try_req("POST", "/users", {
        "username": username, "password": "shr-user-1", "email": email,
        "first_name": "SHR", "last_name": tag, "role_id": role_id})
    if st_u != 200:
        return None, f"POST /users → {st_u}: {str(body_u)[:150]}"
    created = body_u.get("data") or {}
    sub_api = _new_api()
    st, body = sub_api.try_req("POST", "/auth/login", {"email": created.get("email") or email,
                                                       "password": "shr-user-1"})
    if st != 200:
        return None, f"login → {st}"
    sub_api.http.headers["Authorization"] = f"Bearer {body['data']['access_token']}"
    return sub_api, ""


def _mk_chain(api: Api, project_id: str, eq_id: str, spec_item_id: str | None,
              supplier_id: str, *, qty: float) -> dict:
    """Заказ из заявки (place-order) → CONFIRMED — активный PO с одной позицией."""
    pr = api.data("POST", "/procurement-requests", {"project_id": project_id, "priority": "HIGH"})
    item_body: dict = {"equipment_id": eq_id, "quantity": qty, "planned_price": 5000}
    if spec_item_id:
        item_body["specification_item_id"] = spec_item_id
    api.data("POST", f"/procurement-requests/{pr['id']}/items", item_body)
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": supplier_id})
    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    st, _ = api.try_req("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    if st != 200:
        raise RuntimeError(f"PO {po['id']} не подтверждён: {st}")
    return {"pr_id": pr["id"], "po_id": po["id"], "po_item_id": po_items[0]["id"],
            "po_qty": float(po_items[0]["quantity"])}


def _mk_project_with_spec(api: Api, eq_id: str, name: str, *, qty: float) -> dict:
    project = api.data("POST", "/projects", {"name": name})
    spec = api.data("POST", "/specifications", {"project_id": project["id"], "name": f"{name} спека"})
    version = api.data("POST", f"/projects/{project['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": f"{name} позиция", "equipment_id": eq_id,
                   "quantity": qty, "unit": "шт", "unit_price": 5000}]})
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")
    spec_items = api.data("GET", f"/specifications/{version['version_id']}/items")
    return {"project_id": project["id"], "spec_item_id": spec_items[0]["id"] if spec_items else None}


def _mk_project_plain(api: Api, name: str) -> dict:
    return {"project_id": api.data("POST", "/projects", {"name": name})["id"]}


def _register_and_receive(api: Api, chain: dict, project_id: str, eq_id: str, *,
                          delivered: float) -> dict:
    # equipment_id обязателен в позиции приёмки (контракт receive, см. smoke #6):
    # Shortage создаётся с equipment_id позиции поставки — без него дефицит не
    # попадает в выборку sync_shortage_lifecycle по строкам Demand.
    dlv = api.data("POST", "/deliveries", {"purchase_order_id": chain["po_id"],
                                           "project_id": project_id})
    st, body = api.try_req("POST", f"/deliveries/{dlv['id']}/receive", {"items": [{
        "purchase_order_item_id": chain["po_item_id"], "equipment_id": eq_id,
        "description": "Позиция",
        "ordered_quantity": chain["po_qty"], "delivered_quantity": delivered}]})
    if st != 200:
        raise RuntimeError(f"receive не удался: {st} {str(body)[:200]}")
    return dlv


def _shortages_for_eq(api: Api, eq_id: str) -> list[dict]:
    rows = api.data("GET", "/shortages?page_size=100")
    rows = rows if isinstance(rows, list) else rows.get("items") or []
    return [r for r in rows if r.get("equipment_id") == eq_id]


def _resolve(api: Api, shortage_id: str, decision: str, reason: str) -> tuple[int, dict]:
    st, resp = api.try_req("POST", f"/shortages/{shortage_id}/resolve",
                           {"decision": decision, "reason": reason})
    return st, (resp.get("data") or {} if st == 200 else resp)


def _shortage_audit(api: Api, shortage_id: str, action: str | None = None) -> list[dict]:
    rows = api.data("GET", f"/audit-logs?entity_type=shortage&entity_id={shortage_id}&page_size=100")
    rows = rows if isinstance(rows, list) else rows.get("items") or rows.get("data") or []
    if action:
        rows = [r for r in rows if r.get("action") == action]
    return rows


def run_suite(api: Api, db_path: str, owner_email: str) -> None:
    # ---------- Стенд: три проекта ----------
    print("\n▶ 0. Стенд: заказы → частичные поставки → дефициты (прежние правила)")
    eq1 = api.data("POST", "/equipment", {"name": f"{TAG} Кабель", "unit": "шт"})
    eq2 = api.data("POST", "/equipment", {"name": f"{TAG} Кронштейн", "unit": "шт"})
    eq3 = api.data("POST", "/equipment", {"name": f"{TAG} Датчик", "unit": "шт"})
    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик"})
    p1 = _mk_project_with_spec(api, eq1["id"], f"{TAG} Проект-1", qty=4)
    p2 = _mk_project_with_spec(api, eq2["id"], f"{TAG} Проект-2", qty=2)
    p3 = _mk_project_with_spec(api, eq3["id"], f"{TAG} Проект-3", qty=5)
    c1a = _mk_chain(api, p1["project_id"], eq1["id"], p1["spec_item_id"], supplier["id"], qty=4)
    c1b = _mk_chain(api, p1["project_id"], eq1["id"], p1["spec_item_id"], supplier["id"], qty=1)  # EXPECTED
    c2 = _mk_chain(api, p2["project_id"], eq2["id"], p2["spec_item_id"], supplier["id"], qty=2)
    c3 = _mk_chain(api, p3["project_id"], eq3["id"], p3["spec_item_id"], supplier["id"], qty=5)
    _register_and_receive(api, c1a, p1["project_id"], eq1["id"], delivered=3)   # SH-A: не хватает 1
    _register_and_receive(api, c2, p2["project_id"], eq2["id"], delivered=1)    # SH-B: не хватает 1
    _register_and_receive(api, c2, p2["project_id"], eq2["id"], delivered=1)    # довоз: покрытие полное
    _register_and_receive(api, c3, p3["project_id"], eq3["id"], delivered=2)    # SH-C: не хватает 3

    sh_a_rows = _shortages_for_eq(api, eq1["id"])
    sh_b_rows = _shortages_for_eq(api, eq2["id"])
    sh_c_rows = _shortages_for_eq(api, eq3["id"])
    sh_a = sh_a_rows[0]
    sh_b = sh_b_rows[0]
    sh_c = sh_c_rows[0]

    # ---------- 1. Автосоздание по прежним правилам ----------
    print("\n▶ 1. Автоматическое создание дефицита аудитом поставки")
    check("1.1. дефицит создан аудитом: OPEN, не хватает 3 (5-2)",
          sh_c.get("status") == "OPEN" and abs(float(sh_c.get("shortage_quantity") or 0) - 3) < 1e-6
          and abs(float(sh_c.get("ordered_quantity") or 0) - 5) < 1e-6
          and abs(float(sh_c.get("delivered_quantity") or 0) - 2) < 1e-6,
          f"row={sh_c}")
    check("1.2. связь с заказом подтверждена (purchase_order_id из FK позиции)",
          sh_c.get("purchase_order_id") == c3["po_id"], f"po={sh_c.get('purchase_order_id')}")
    check("1.3. свзязанный Issue аудита создан (sys-shortage)",
          bool(sh_c.get("issue_id")), f"issue={sh_c.get('issue_id')}")

    # ---------- 2. Полное физическое покрытие → CLOSED ----------
    print("\n▶ 2. Штатное закрытие физическим покрытием (Demand recalculate)")
    rec2 = api.data("POST", f"/projects/{p2['project_id']}/demand/recalculate", {})
    sh_b_after = api.data("GET", f"/shortages/{sh_b['id']}")
    check("2.1. принято+на приёмке ≥ требуется → CLOSED (авто, не ручное)",
          sh_b_after.get("status") == "CLOSED", f"status={sh_b_after.get('status')}")
    check("2.2. recalc отчитался о закрытии",
          any(c.get("shortage_id") == sh_b["id"] for c in rec2.get("shortages", {}).get("closed", [])),
          f"closed={rec2.get('shortages', {}).get('closed')}")
    check("2.3. связанный Issue закрыт системой (RESOLVED)",
          (sh_b_after.get("issue") or {}).get("status") == "RESOLVED",
          f"issue={(sh_b_after.get('issue') or {})}")
    check("2.4. аудит AUTO_CLOSE присутствует",
          len(_shortage_audit(api, sh_b["id"], "AUTO_CLOSE")) == 1, "одна запись")

    # ---------- 3. Частичное покрытие → PARTIALLY_CLOSED ----------
    print("\n▶ 3. Частичное покрытие: остаток компенсирован EXPECTED активного заказа")
    api.data("POST", f"/projects/{p1['project_id']}/demand/recalculate", {})
    sh_a_after = api.data("GET", f"/shortages/{sh_a['id']}")
    check("3.1. EXPECTED (заказ 1 шт) компенсирует остаток → PARTIALLY_CLOSED",
          sh_a_after.get("status") == "PARTIALLY_CLOSED", f"status={sh_a_after.get('status')}")
    demand1 = api.data("GET", f"/projects/{p1['project_id']}/demand")
    rows1 = demand1 if isinstance(demand1, list) else demand1.get("rows") or []
    row1 = next((r for r in rows1 if r.get("equipment_id") == eq1["id"]), {})
    # Семантика Demand: received = ПРИНЯТОЕ (ACCEPTED), received_pending = на приёмке;
    # поставка после receive ещё в RECEIVED → число в received_pending, честно.
    check("3.2. строка Demand честная: на приёмке 3, ожидается 2, разрыв 0",
          abs(float(row1.get("received_pending") or 0) - 3) < 1e-6
          and abs(float(row1.get("expected") or 0) - 2) < 1e-6
          and abs(float(row1.get("gap") or 0)) < 1e-6,
          f"row={ {k: row1.get(k) for k in ('received','received_pending','expected','gap')} }")

    # ---------- 4/12. Отмена потребности: основание, автор, история ----------
    print("\n▶ 4. CANCEL_NEED: сохранение основания, автора, истории")
    st, body = _resolve(api, sh_c["id"], "CANCEL_NEED",
                        "Потребность снята заказчиком, дозаказ не требуется")
    check("4.1. resolve CANCEL_NEED → 200 {id,status,decision}",
          st == 200 and body.get("status") == "CANCELLED" and body.get("decision") == "CANCEL_NEED",
          f"st={st} body={str(body)[:120]}")
    sh_c_card = api.data("GET", f"/shortages/{sh_c['id']}")
    check("4.2. карточка показывает CANCELLED и историю решений",
          sh_c_card.get("status") == "CANCELLED"
          and any(d.get("action") == "RESOLVE" for d in sh_c_card.get("decisions", [])),
          f"status={sh_c_card.get('status')} decisions={len(sh_c_card.get('decisions') or [])}")
    decision = next((d for d in sh_c_card.get("decisions", []) if d.get("action") == "RESOLVE"), {})
    check("4.3. решение содержит переход OPEN→CANCELLED и decision",
          decision.get("from") == "OPEN" and decision.get("to") == "CANCELLED"
          and decision.get("decision") == "CANCEL_NEED",
          f"decision={decision}")
    check("4.4. основание сохранено в неизменяемом аудите",
          "снята заказчиком" in str(decision.get("reason") or ""), f"reason={decision.get('reason')}")
    check("4.5. автор решения зафиксирован (user_id + имя пользователя)",
          bool(decision.get("user_id")) and bool((decision.get("user") or {}).get("name")),
          f"user={decision.get('user')}")
    ev = db_rows(db_path, "SELECT count(*) FROM outbox_events WHERE event_type='SHORTAGE_STATUS_CHANGED' AND aggregate_id=?",
                 (sh_c["id"],))[0][0]
    check("4.6. событие SHORTAGE_STATUS_CHANGED опубликовано", ev == 1, f"events={ev}")
    check("4.7. связанный Issue закрыт вслед за решением (с основанием)",
          (sh_c_card.get("issue") or {}).get("status") == "RESOLVED"
          and "решением ответственного" in str((sh_c_card.get("issue") or {}).get("resolution") or ""),
          f"issue={sh_c_card.get('issue')}")

    # ---------- 5. Отмена НЕ создаёт фиктивного покрытия ----------
    print("\n▶ 5. Фиктивное покрытие отсутствует")
    po3_items = api.data("GET", f"/purchase-orders/{c3['po_id']}/items")
    check("5.1. приёмка не изменилась: received_quantity позиции заказа = 2",
          abs(float(po3_items[0].get("received_quantity") or 0) - 2) < 1e-6,
          f"recv={po3_items[0].get('received_quantity')}")
    demand3 = api.data("GET", f"/projects/{p3['project_id']}/demand")
    rows3 = demand3 if isinstance(demand3, list) else demand3.get("rows") or []
    row3 = next((r for r in rows3 if r.get("equipment_id") == eq3["id"]), {})
    # Отмена не создаёт приёмку: принятое (received) остаётся 0, на приёмке — 2;
    # ожидаемый остаток активного заказа (EXPECTED) не изменён решением.
    check("5.2. покрытие Demand не переписано: принято 0, на приёмке 2 (решение не создаёт приёмку)",
          abs(float(row3.get("received") or 0)) < 1e-6
          and abs(float(row3.get("received_pending") or 0) - 2) < 1e-6,
          f"row={ {k: row3.get(k) for k in ('received','received_pending','expected','gap')} }")
    check("5.3. новых записей дефицита не появилось (по-прежнему одна на позицию)",
          len(_shortages_for_eq(api, eq3["id"])) == 1, "count=1")
    rev = db_rows(db_path, "SELECT count(*) FROM costs WHERE source_type='SHORTAGE'")[0][0] \
        if db_rows(db_path, "SELECT name FROM sqlite_master WHERE name='costs'") else 0
    check("5.4. финансовые производные от решения не создаются (нет SHORTAGE-costs)",
          rev == 0, f"costs={rev}")

    # ---------- 6. Недопустимые решения ----------
    print("\n▶ 6. Машина SHORTAGE: недопустимые решения отклоняются")
    st, body = _resolve(api, sh_b["id"], "CANCEL_NEED", "Попытка отменить физически закрытый дефицит")
    check("6.1. CLOSED → resolve → 422 WORKFLOW_ERROR",
          st == 422 and body.get("error", {}).get("code") == "WORKFLOW_ERROR",
          f"st={st} code={body.get('error', {}).get('code')}")
    st, body = _resolve(api, sh_c["id"], "ADMIN_RESOLVE", "Повторное решение по отменённому дефициту")
    check("6.2. CANCELLED → resolve → 422 (терминал, повтор не применяется)",
          st == 422 and body.get("error", {}).get("code") == "WORKFLOW_ERROR",
          f"st={st} code={body.get('error', {}).get('code')}")
    st, body = _resolve(api, sh_a["id"], "MAGIC_FIX", "Попытка несуществующего решения дефицита")
    check("6.3. неизвестное решение → 422 VALIDATION_ERROR",
          st == 422 and body.get("error", {}).get("code") == "VALIDATION_ERROR",
          f"st={st} code={body.get('error', {}).get('code')}")
    st, body = _resolve(api, sh_a["id"], "CANCEL_NEED", "коротко")
    check("6.4. короткое основание → 422 (обязательное ≥10 символов)",
          st == 422 and body.get("error", {}).get("code") == "VALIDATION_ERROR", f"st={st}")
    st, body = api.try_req("POST", f"/shortages/{sh_a['id']}/resolve",
                           {"decision": "CANCEL_NEED", "reason": "   "})
    check("6.5. пустое основание → 422", st == 422, f"st={st}")
    check("6.6. отклонённые попытки не изменили статус и не писали аудит",
          api.data("GET", f"/shortages/{sh_a['id']}").get("status") == "PARTIALLY_CLOSED"
          and len(_shortage_audit(api, sh_a["id"], "RESOLVE")) == 0,
          "нет частичной записи")

    # ---------- 7. Идемпотентность/повторы ----------
    print("\n▶ 7. Повтор решения: без дублирования эффекта")
    sh_a_id = sh_a["id"]
    api.http.headers["Idempotency-Key"] = f"{TAG}-resolve-a"
    st1, body1 = api.try_req("POST", f"/shortages/{sh_a_id}/resolve",
                             {"decision": "ADMIN_RESOLVE",
                              "reason": "Остаток в пути не требуется, решение согласовано владельцем"})
    api.http.headers.pop("Idempotency-Key", None)
    check("7.1. ADMIN_RESOLVE → 200 RESOLVED_ADMIN (факт сохраняется)",
          st1 == 200 and body1.get("data", body1).get("status") == "RESOLVED_ADMIN",
          f"st={st1} body={str(body1)[:120]}")
    api.http.headers["Idempotency-Key"] = f"{TAG}-resolve-a"
    st2, body2 = api.try_req("POST", f"/shortages/{sh_a_id}/resolve",
                             {"decision": "ADMIN_RESOLVE",
                              "reason": "Остаток в пути не требуется, решение согласовано владельцем"})
    api.http.headers.pop("Idempotency-Key", None)
    check("7.2. повтор с тем же Idempotency-Key → replay без нового эффекта",
          st2 == 200 and len(_shortage_audit(api, sh_a_id, "RESOLVE")) == 1,
          f"st={st2} resolve-аудит={len(_shortage_audit(api, sh_a_id, 'RESOLVE'))}")
    st3, _ = _resolve(api, sh_a_id, "CANCEL_NEED", "Попытка сменить решение поверх RESOLVED_ADMIN")
    check("7.3. повтор БЕЗ ключа → 422 (машина), дублирующего эффекта нет",
          st3 == 422 and len(_shortage_audit(api, sh_a_id, "RESOLVE")) == 1, f"st={st3}")
    check("7.4. решение не изменилось после повторов",
          api.data("GET", f"/shortages/{sh_a_id}").get("status") == "RESOLVED_ADMIN", "GET")

    # ---------- 8. Пересчёт не возрождает ручное решение ----------
    print("\n▶ 8. Demand recalculate против ручных решений")
    rec8 = api.data("POST", f"/projects/{p3['project_id']}/demand/recalculate", {})
    synced_ids = {s.get("shortage_id") for s in rec8.get("shortages", {}).get("closed", [])
                  + rec8.get("shortages", {}).get("partially_closed", [])}
    check("8.1. recalc не трогает ручные решения (CANCELLED вне селекции)",
          sh_c["id"] not in synced_ids
          and api.data("GET", f"/shortages/{sh_c['id']}").get("status") == "CANCELLED",
          f"synced={synced_ids}")
    # новая недопоставке по той же позиции после отмены → НОВАЯ OPEN-запись
    c3b = _mk_chain(api, p3["project_id"], eq3["id"], p3["spec_item_id"], supplier["id"], qty=3)
    _register_and_receive(api, c3b, p3["project_id"], eq3["id"], delivered=1)
    sh_rows_after = _shortages_for_eq(api, eq3["id"])
    manual = [r for r in sh_rows_after if r["id"] == sh_c["id"]]
    fresh = [r for r in sh_rows_after if r["id"] != sh_c["id"] and r.get("status") == "OPEN"]
    check("8.2. ручная запись не перезаписана (количества прежние)",
          len(manual) == 1 and abs(float(manual[0].get("shortage_quantity") or 0) - 3) < 1e-6,
          f"manual={manual}")
    check("8.3. новая недопоставке → НОВАЯ OPEN-запись (дефицит не спрятан)",
          len(fresh) == 1 and abs(float(fresh[0].get("shortage_quantity") or 0) - 2) < 1e-6,
          f"fresh={fresh}")

    # ---------- 13. Closure Gate следует за фактическим состоянием ----------
    print("\n▶ 13. Closure Gate: блокер появляется и снимается корректно")
    gate_before = api.data("GET", f"/projects/{p3['project_id']}/closure-override")
    blockers_before = (gate_before.get("gate") or {}).get("blockers") or []
    # ВНИМАНИЕ: к этому моменту новая OPEN-запись из п.8 уже существует
    check("13.1. OPEN-дефицит — блокер Closure Gate (тип SHORTAGE)",
          any(b.get("type") == "SHORTAGE" for b in blockers_before),
          f"blockers={[b.get('type') for b in blockers_before]}")
    # отмена новой записи → блокер снимается
    fresh_id = fresh[0]["id"]
    st, _ = _resolve(api, fresh_id, "CANCEL_NEED", "Дефицит устранён изменением объёма работ")
    gate_after = api.data("GET", f"/projects/{p3['project_id']}/closure-override")
    blockers_after = (gate_after.get("gate") or {}).get("blockers") or []
    check("13.2. после отмены дефицита блокер SHORTAGE снят",
          st == 200 and not any(b.get("type") == "SHORTAGE" for b in blockers_after),
          f"st={st} blockers={[b.get('type') for b in blockers_after]}")
    check("13.3. open_shortages в воротах уменьшился до 0",
          abs(float((gate_after.get("gate") or {}).get("open_shortages") or 0)) < 1e-6,
          f"open_shortages={(gate_after.get('gate') or {}).get('open_shortages')}")

    # ---------- 9. RBAC ----------
    print("\n▶ 9. RBAC решений по дефицитам")
    viewer, err = _mk_user_with_role(api, "VIEWER", "vw")
    sh_for_rbac = _mk_chain(api, p3["project_id"], eq3["id"], p3["spec_item_id"], supplier["id"], qty=2)
    _register_and_receive(api, sh_for_rbac, p3["project_id"], eq3["id"], delivered=1)
    rbac_rows = [r for r in _shortages_for_eq(api, eq3["id"])
                 if r["id"] not in {sh_c["id"], fresh_id}]
    rbac_shortage = sorted(rbac_rows, key=lambda r: r["created_at"])[-1]
    if viewer:
        st, body = _resolve(viewer, rbac_shortage["id"], "CANCEL_NEED", "Попытка решения без права на изменение")
        check("9.1. VIEWER → 403 FORBIDDEN",
              st == 403 and body.get("error", {}).get("code") == "FORBIDDEN",
              f"st={st} code={body.get('error', {}).get('code')}")
    else:
        check("9.1. роль VIEWER доступна", False, err)
    st_role, body_role = api.try_req("POST", "/roles", {
        "name": f"{TAG}-read-only", "description": "read без update",
        "permissions": ["supply.read"]})
    if st_role == 200:
        limited, err = _mk_user_with_role(api, "", "lim", role_id=body_role["data"]["id"])
        if limited:
            st, body = _resolve(limited, rbac_shortage["id"], "CANCEL_NEED", "Попытка решения с правом только на чтение")
            check("9.2. роль «только чтение» → 403", st == 403,
                  f"st={st} code={body.get('error', {}).get('code')}")
        else:
            check("9.2. пользователь ограниченной роли создан", False, err)
    else:
        check("9.2. собственная роль создана", False, f"st={st_role} {str(body_role)[:150]}")
    wh, err = _mk_user_with_role(api, "WAREHOUSE_MANAGER", "wh")
    if wh:
        st, body = _resolve(wh, rbac_shortage["id"], "ADMIN_RESOLVE",
                            "Складская сверка: позиция списана внутренним потреблением")
        check("9.3. WAREHOUSE_MANAGER (supply.update) → 200",
              st == 200 and body.get("status") == "RESOLVED_ADMIN", f"st={st} body={str(body)[:120]}")
        check("9.4. автор решения в аудите — WAREHOUSE_MANAGER, не OWNER",
              _shortage_audit(api, rbac_shortage["id"], "RESOLVE")[0].get("user_id")
              not in (None, db_rows(db_path, "SELECT id FROM users WHERE email=?", (owner_email,))[0][0]),
              "автор отличен от владельца org")
    else:
        check("9.3. роль WAREHOUSE_MANAGER доступна", False, err)

    # ---------- 10. Чужая организация ----------
    print("\n▶ 10. Организационная изоляция")
    other = Api()
    other.http.base_url = ISOLATED_BASE
    register(other, f"{TAG}-other@shr.example.com", f"{TAG}-org2")
    st, body = other.try_req("GET", f"/shortages/{sh_c['id']}")
    check("10.1. чужой GET карточки → 404 (существование не раскрывается)", st == 404, f"st={st}")
    st, body = other.try_req("POST", f"/shortages/{sh_c['id']}/resolve",
                             {"decision": "CANCEL_NEED", "reason": "Чужая организация не может решать"})
    check("10.2. чужой resolve → 404", st == 404, f"st={st}")
    other_rows = other.data("GET", "/shortages?page_size=100")
    other_rows = other_rows if isinstance(other_rows, list) else other_rows.get("items") or []
    check("10.3. чужой список дефицитов пуст", len(other_rows) == 0, f"n={len(other_rows)}")

    # ---------- 11. GET без записей ----------
    print("\n▶ 11. GET-запросы не создают записей")
    before_a = db_rows(db_path, "SELECT count(*) FROM audit_logs")[0][0]
    before_e = db_rows(db_path, "SELECT count(*) FROM outbox_events")[0][0]
    before_sh = db_rows(db_path, "SELECT count(*) FROM shortages")[0][0]
    api.data("GET", "/shortages?page_size=100")
    api.data("GET", f"/shortages/{sh_c['id']}")
    api.data("GET", f"/projects/{p3['project_id']}/demand")
    api.data("GET", f"/projects/{p3['project_id']}/closure-override")
    after_a = db_rows(db_path, "SELECT count(*) FROM audit_logs")[0][0]
    after_e = db_rows(db_path, "SELECT count(*) FROM outbox_events")[0][0]
    after_sh = db_rows(db_path, "SELECT count(*) FROM shortages")[0][0]
    check("11.1. GET не создаёт записей (audit/outbox/shortages)",
          before_a == after_a and before_e == after_e and before_sh == after_sh,
          f"audit {before_a}→{after_a}, events {before_e}→{after_e}, shortages {before_sh}→{after_sh}")

    # ---------- 12. Audit trail решений ----------
    print("\n▶ 12. Аудит: полная история значимых решений")
    resolves = _shortage_audit(api, sh_c["id"], "RESOLVE")
    check("12.1. ровно одна запись RESOLVE на решение", len(resolves) == 1, f"n={len(resolves)}")
    r0 = resolves[0]
    check("12.2. RESOLVE: old/new статусы + decision + reason + author",
          (r0.get("old_value") or {}).get("status") == "OPEN"
          and (r0.get("new_value") or {}).get("status") == "CANCELLED"
          and (r0.get("new_value") or {}).get("decision") == "CANCEL_NEED"
          and bool((r0.get("new_value") or {}).get("reason"))
          and bool(r0.get("user_id")),
          f"row={ {k: r0.get(k) for k in ('old_value','new_value','user_id')} }")
    auto_rows = _shortage_audit(api, sh_b["id"], "AUTO_CLOSE")
    check("12.3. автоматические закрытия отличаются от ручных (AUTO_CLOSE ≠ RESOLVE)",
          len(auto_rows) == 1 and len(_shortage_audit(api, sh_b["id"], "RESOLVE")) == 0,
          "маркеры раздельны")


def main() -> int:
    global ISOLATED_BASE
    if STANDALONE:
        with isolated_backend() as mc:
            ISOLATED_BASE = mc.base
            _guard_isolation(mc.base, mc.db_path)
            api = Api()
            api.http.base_url = mc.base
            owner_email = f"{TAG}-owner@shr.example.com"
            register(api, owner_email, ORG)
            run_suite(api, mc.db_path, owner_email)
    else:
        # Изолированный контур, переданный harness'ом (run_isolated.py):
        # те же структурные гарды ДО любых запросов.
        ISOLATED_BASE = MC_BASE
        _guard_isolation(MC_BASE, MC_DB)
        api = Api()
        owner_email = f"{TAG}-owner@shr.example.com"
        register(api, owner_email, ORG)
        run_suite(api, MC_DB, owner_email)
    print(f"\n===== ИТОГ: PASS={CHECKS['n'] - len(failures)} FAIL={len(failures)} =====")
    for f in failures:
        print(f"  FAIL: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
