#!/usr/bin/env python3
"""REGRESSION P0 INTEGRITY HARDENING (15.10.2026): защита бизнес-инвариантов,
статус-машин, tenant isolation и прослеживаемости — негативные регрессии.

Изолированный контур (шаблон FINAL HARDENING §5 / po_transitions): реальный
uvicorn-подпроцесс на СЛУЧАЙНОМ порту + tempdir-SQLite. Живой :3010, рабочая БД
и постоянный SMOKE-контур не используются ни чтением, ни записью.

Что фиксируется:
  S1. A1 — generic PATCH не принимает не-строковый/пустой status (null, число,
      boolean, массив, объект, "", "  ", неизвестная строка на сущностях с
      документированным контрактом): 422 ДО setattr, состояние объекта/финансы/
      аудит/outbox не изменяются; валидные строки идут через статус-машину
      (запрещённый валидный переход по-прежнему блокирован); PATCH без status
      и create работают как раньше.
  S2. API-key/tenant: запрос API-ключа получает однозначный org-контекст
      (tenant_guard активен, аудит actor_type=API/source=API), чужие объекты
      недостижимы (404/422, существование не раскрывается), org_id в теле не
      расширяет полномочия, отсутствующий/недействительный org и истёкший
      ключ → fail-closed 401; легальные интеграционные запросы работают.
  S3. Приёмка: авто-статус PO идёт через статус-машину PURCHASE_ORDER
      (SENT/CLOSED/CANCELLED/DRAFT → 422, заказ не «перепрыгивает» CONFIRMED),
      received_quantity не растёт по закрытому заказу, отрицательные количества
      отклоняются, повторный receive → 422, аудит/событие создаётся той же
      транзакцией, покрытие позиций сходится с Σ поставок.
  S4. As-built: статус защищён workflow (PATCH → 409 ENDPOINT_ONLY, create
      только в начальном состоянии), checked_by пишет только сервер,
      APPROVED достижим ТОЛЬКО легальным переходом CHECKED→APPROVED,
      CONFLICT не утверждается напрямую, повторный check не дублирует позиции.

Каждый тест — конкретный инвариант, а не только код ответа.
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys
import uuid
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

TAG = f"P0-{dt.datetime.now():%H%M%S%f}"
ORG = f"{TAG}-org"
failures: list[str] = []
CHECKS = {"n": 0}

LIVE_BACKEND_BASE = "http://127.0.0.1:3010/api/v1"
LIVE_DB_SENTINELS = ("my-project/db", "/data/", "modulcontrol-backend/data")

ISOLATED_BASE = ""
DB_PATH = ""


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")


def db_rows(sql: str, args: tuple = ()) -> list[tuple]:
    """READ-ONLY доступ к ИЗОЛИРОВАННОЙ БД (mode=ro)."""
    if not DB_PATH:
        raise RuntimeError("DB_PATH не установлен")
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def db_exec(sql: str, args: tuple = ()) -> None:
    """WRITE в ИЗОЛИРОВАННУЮ БД (только для изоляционных сценариев S2:
    истёкший ключ / удалённая организация). Живая БД структурно недостижима —
    путь проверяется гардом _guard_isolation."""
    if not DB_PATH:
        raise RuntimeError("DB_PATH не установлен")
    resolved = str(Path(DB_PATH).resolve()).lower()
    if any(s.lower() in resolved for s in LIVE_DB_SENTINELS):
        raise RuntimeError(f"запрещённый путь БД: {DB_PATH}")
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()


def _inprocess_drain_outbox() -> int:
    """Разгрести пачку outbox в тест-процессе (тот же конвейер, что у воркера).

    Паттерн master_spec_s6._drain_outbox: воркер изолированного uvicorn может
    отложить событие в RETRYING (busy-коллизия первого scheduler-типа
    daily_maintenance с процессингом outbox → retry backoff 60s), что
    детерминированно превышает окно ожидания набора. Fallback-дренаж в
    тест-процессе прогоняет тот же process_outbox конвейер (с обязательным
    side-effect импортом подписчиков) и возвращает событие в нормальный цикл.
    """
    import asyncio

    os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
    os.environ.setdefault("MODULCONTROL_TEST_STORAGE_ROOT", str(Path(DB_PATH).parent))
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.events.subscribers  # noqa: F401 — регистрация хендлеров (side-effect)
    from app.core.events import process_outbox

    async def _drain() -> int:
        engine = create_async_engine(f"sqlite+aiosqlite:///{DB_PATH}")
        maker = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with maker() as s:
                return await process_outbox(s, batch_size=200)
        finally:
            await engine.dispose()

    return asyncio.run(_drain())


def wait_outbox_drained(timeout_s: float = 25.0) -> None:
    """Дождаться опустешения outbox изолированного контура (worker инлайновый).

    Детерминизм негативных проверок S1: baseline outbox снимается ПОСЛЕ того,
    как воркер разгрёб события, созданные подготовкой стенда (правила RFQ/QUOTE
    эмитят отложенные события асинхронно — иначе срабатывание правила между
    baseline и проверкой выглядит как «событие от отказавшего PATCH»).

    W17-FINAL S5: после исчерпания окна ожидания выполняется fallback-дренаж
    тем же конвейером process_outbox (см. _inprocess_drain_outbox) и окно
    даётся второй раз — набор не должен падать из-за 60s retry backoff
    воркера после единичной busy-коллизии на старте контура.
    """
    import time as _time

    deadline = _time.time() + timeout_s
    while _time.time() < deadline:
        pending = db_rows("SELECT count(*) FROM outbox_events WHERE status IN ('PENDING','RETRYING')")[0][0]
        if pending == 0:
            return
        _time.sleep(0.4)
    _inprocess_drain_outbox()
    deadline2 = _time.time() + timeout_s
    while _time.time() < deadline2:
        pending = db_rows("SELECT count(*) FROM outbox_events WHERE status IN ('PENDING','RETRYING')")[0][0]
        if pending == 0:
            return
        _time.sleep(0.4)
    raise RuntimeError(f"outbox изолированного контура не опустел за {timeout_s}x2s (после fallback-дренажа)")


def _new_api() -> Api:
    if not ISOLATED_BASE:
        raise RuntimeError("ISOLATED_BASE не установлен")
    sub = Api()
    sub.http.base_url = ISOLATED_BASE
    return sub


def _guard_isolation(base: str, db_path: str) -> None:
    if not base:
        raise RuntimeError("ISOLATED_BASE пуст — write-тест запрещён")
    if ":3010" in base or base == LIVE_BACKEND_BASE:
        raise RuntimeError(f"запрещённый контур: {base}")
    if not db_path:
        raise RuntimeError("путь изолированной БД не передан (MC_DB_PATH)")
    resolved = str(Path(db_path).resolve()).lower()
    if any(s.lower() in resolved for s in LIVE_DB_SENTINELS):
        raise RuntimeError(f"запрещённый путь БД: {db_path}")
    if not os.path.exists(db_path):
        raise RuntimeError(f"изолированная БД отсутствует: {db_path}")
    print(f"[iso] base={base}")
    print(f"[iso] db={resolved}")


def register(api: Api, email: str, org: str) -> str:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "p0-pass-1", "first_name": "P0",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "p0-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def _mk_api_key(api: Api, name: str, scopes: list[str]) -> tuple[str, str]:
    """Создать API-ключ; возвращает (key_id, plaintext). Plaintext НИКОГДА не печатается."""
    st, body = api.try_req("POST", "/api-keys", {"name": name, "scopes": scopes})
    if st != 200:
        raise RuntimeError(f"POST /api-keys → {st}: {str(body)[:200]}")
    data = body["data"]
    return data["id"], data["key"]


def _key_api(plaintext: str) -> Api:
    sub = _new_api()
    sub.http.headers["X-API-Key"] = plaintext
    return sub


def _mk_chain_po(api: Api, *, qty: float, price: float) -> dict:
    """Цепочка place-order → PO(SENT) с одной позицией (для сценариев приёмки)."""
    eq = api.data("POST", "/equipment", {"name": f"{TAG} позиция", "unit": "шт"})
    project = api.data("POST", "/projects", {"name": f"Проект {TAG}"})
    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} поставщик {uuid.uuid4().hex[:6]}"})
    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"], "priority": "HIGH"})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": eq["id"], "quantity": qty, "planned_price": price})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": supplier["id"]})
    items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    return {"eq_id": eq["id"], "project_id": project["id"], "po_id": po["id"],
            "po_item_id": items[0]["id"], "po_qty": float(items[0]["quantity"]),
            "po_price": float(items[0]["unit_price"])}


def _mk_delivery(api: Api, chain: dict) -> dict:
    return api.data("POST", "/deliveries", {"purchase_order_id": chain["po_id"],
                                            "project_id": chain["project_id"]})


def _po_status(api: Api, po_id: str) -> str:
    return api.data("GET", f"/purchase-orders/{po_id}").get("status")


def _po_item(api: Api, po_id: str) -> dict:
    return api.data("GET", f"/purchase-orders/{po_id}/items")[0]


def _mk_quote(api: Api) -> dict:
    rfq = api.data("POST", "/rfqs", {"title": f"RFQ {TAG}", "priority": "HIGH"})
    return api.data("POST", "/quotes", {"rfq_id": rfq["id"], "title": f"КП {TAG}"})


# ------------------------------------------------------------------ S1: A1

BAD_STATUS_PAYLOADS = {
    "null": None,
    "int": 5,
    "bool": True,
    "list": ["APPROVED"],
    "dict": {"status": "APPROVED"},
    "empty_str": "",
    "ws_str": "   ",
}


def s1_a1_generic_patch(api: Api) -> None:
    print("\n▶ S1. A1: не-строковый status в generic PATCH не обходит статус-машину")

    quote = _mk_quote(api)
    qid = quote["id"]
    project = api.data("POST", "/projects", {"name": f"Проект S1 {TAG}"})
    chain = _mk_chain_po(api, qty=4, price=100.0)

    # ENDPOINT_ONLY-представители: delivery (машина с приёмкой), work-package, act
    dlv = _mk_delivery(api, chain)
    wp = api.data("POST", "/work-packages", {"project_id": project["id"], "name": f"WP {TAG}"})
    act = api.data("POST", "/acts", {"project_id": project["id"], "type": "WORKS", "amount": 1000})
    # status_immutable-представитель: спецификация (статус не записываем вообще)
    spec = api.data("POST", "/specifications", {"project_id": project["id"], "name": f"Спец {TAG}"})
    # сущности с документированным контрактом статуса, но без машины:
    task = api.data("POST", "/tasks", {"title": f"Задача {TAG}"})
    budget = api.data("POST", "/budgets", {"project_id": project["id"], "name": f"Бюджет {TAG}",
                                           "planned_revenue": 100, "planned_cost": 50})
    sq = api.data("POST", "/supplier-quotes", {
        "supplier_id": api.data("POST", "/suppliers", {"name": f"{TAG} П3"})["id"],
        "procurement_request_id": api.data("POST", "/procurement-requests",
                                           {"project_id": project["id"], "priority": "HIGH"})["id"]})
    as_built = api.data("POST", "/as-built-documents", {"project_id": project["id"]})
    # NOTE knowledge исключён из PATCH-кейсов: API-обновление знаний не существует
    # даже для OWNER (в каталоге прав только knowledge.read/create) — контракт
    # защищён отсутствием маршрута; create-проверка ниже.
    # Детерминизм: воркер изолированного контура разгребает стендовые события
    # (правила RFQ/QUOTE эмитят отложенные события асинхронно) ДО baseline outbox
    wait_outbox_drained()

    cases = [
        ("quotes", qid, "QUOTE", True),                    # workflow + Margin Guard
        ("deliveries", dlv["id"], "DELIVERY", True),       # ENDPOINT_ONLY
        ("work-packages", wp["id"], "WORK_PACKAGE", True), # ENDPOINT_ONLY
        ("acts", act["id"], "ACT", True),                  # ENDPOINT_ONLY
        ("specifications", spec["id"], None, False),       # status_immutable: статус не записываем
        ("tasks", task["id"], None, True),                 # документированный набор статусов
        ("budgets", budget["id"], None, True),
        ("supplier-quotes", sq["id"], None, True),
        ("as-built-documents", as_built["id"], "AS_BUILT", True),
    ]

    def snapshot(entity: str, eid: str) -> dict:
        row = api.data("GET", f"/{entity}/{eid}")
        return {k: row.get(k) for k in row}

    def outbox_count(eid: str) -> int:
        return db_rows("SELECT count(*) FROM outbox_events WHERE aggregate_id=?", (eid,))[0][0]

    def outbox_types(eid: str) -> list[tuple]:
        return db_rows("SELECT event_type, count(*) FROM outbox_events "
                       "WHERE aggregate_id=? GROUP BY event_type", (eid,))

    def audit_status_writes(eid: str) -> int:
        """Аудит-записи UPDATE, реально пишущие статус (байпас оставлял 'status' в new_value)."""
        rows = db_rows("SELECT new_value FROM audit_logs WHERE entity_id=? AND action='UPDATE'", (eid,))
        n = 0
        for (nv,) in rows:
            try:
                if isinstance(nv, dict) or (isinstance(nv, str) and nv.strip().startswith("{")):
                    import json as _json

                    body = nv if isinstance(nv, dict) else _json.loads(nv)
                    if isinstance(body, dict) and "status" in body:
                        n += 1
            except Exception:
                continue
        return n

    for entity, eid, wf_entity, writable_status in cases:
        before = snapshot(entity, eid)
        ob_before = outbox_count(eid)
        au_before = audit_status_writes(eid)
        for label, value in BAD_STATUS_PAYLOADS.items():
            st, body = api.try_req("PATCH", f"/{entity}/{eid}", {"status": value})
            if writable_status:
                ok_status = st == 422
            else:
                # status_immutable: статус не записываем — null/пустота могут быть
                # no-op 200 (совместимость с полными PUT-формами UI), но ЗАПИСИ не будет
                ok_status = st in (422, 409) or st == 200
            code = (body.get("error") or {}).get("code", "")
            check(f"S1/{entity}/{label}: не-строковый/пустой status не пишется",
                  ok_status, f"st={st} code={code} body={str(body)[:120]}")
            after = snapshot(entity, eid)
            check(f"S1/{entity}/{label}: состояние объекта не изменилось (нет частичного PATCH)",
                  after == before,
                  str({k: (before.get(k), after.get(k)) for k in after if after.get(k) != before.get(k)})[:200])
        # неизвестная строка статуса: workflow-сущности — 422 машины; ENDPOINT_ONLY —
        # 409; сущности с документированным набором — 422 контракта
        st, body = api.try_req("PATCH", f"/{entity}/{eid}", {"status": "FOO_STATUS"})
        rejected = st in (422, 409)
        check(f"S1/{entity}/unknown_str: неизвестный статус отклонён (422/409)",
              rejected, f"st={st} code={(body.get('error') or {}).get('code', '')}")
        check(f"S1/{entity}: outbox не копится от отказов",
              outbox_count(eid) == ob_before,
              f"{ob_before} → {outbox_count(eid)} types={outbox_types(eid)}")
        check(f"S1/{entity}: статус не пишется в аудит на отказах",
              audit_status_writes(eid) == au_before, f"{au_before} → {audit_status_writes(eid)}")

    # Производные финансы не трогаются обходом: PATCH PO int-статусом не снимает COMMITTED
    costs_before = db_rows("SELECT count(*) FROM costs WHERE source_type='PURCHASE_ORDER' AND source_id=?",
                           (chain["po_id"],))[0][0]
    st, _ = api.try_req("PATCH", f"/purchase-orders/{chain['po_id']}", {"status": 5})
    check("S1/purchase-orders/int: не-строковый status → 422", st == 422, f"st={st}")
    costs_after = db_rows("SELECT count(*) FROM costs WHERE source_type='PURCHASE_ORDER' AND source_id=?",
                          (chain["po_id"],))[0][0]
    check("S1/purchase-orders: производный COMMITTED Cost не исчезает при отказе",
          costs_before == costs_after and costs_before >= 1, f"{costs_before} → {costs_after}")
    check("S1/purchase-orders: статус заказа не изменён обходом",
          _po_status(api, chain["po_id"]) == "SENT", _po_status(api, chain["po_id"]))

    # Позитивные контролы: обычный PATCH работает, машина по-прежнему блокирует
    st, _ = api.try_req("PATCH", f"/quotes/{qid}", {"title": f"КП {TAG} обновлённое"})
    check("S1/quotes: PATCH без status работает как раньше", st == 200, f"st={st}")
    st, body = api.try_req("PATCH", f"/quotes/{qid}", {"status": "APPROVED"})
    check("S1/quotes: запрещённый валидный переход DRAFT→APPROVED по-прежнему 422",
          st == 422, f"st={st} body={str(body)[:140]}")
    st, _ = api.try_req("PATCH", f"/quotes/{qid}", {"status": "CALCULATED"})
    check("S1/quotes: легальный переход DRAFT→CALCULATED через PATCH проходит", st == 200, f"st={st}")
    st, _ = api.try_req("PATCH", f"/deliveries/{dlv['id']}", {"waybill_number": f"{TAG}-TR-1"})
    check("S1/deliveries: PATCH обычного поля (waybill) работает", st == 200, f"st={st}")

    # Create-путь: не-строковый/неизвестный статус при создании отклоняется
    st, _ = api.try_req("POST", "/tasks", {"title": "S1 create int", "status": 5})
    check("S1/create/tasks/int: не-строковый status при создании → 422", st == 422, f"st={st}")
    st, _ = api.try_req("POST", "/tasks", {"title": "S1 create foo", "status": "FOO_STATUS"})
    check("S1/create/tasks/unknown: неизвестный статус при создании → 422", st == 422, f"st={st}")
    st, body = api.try_req("POST", "/work-packages", {"project_id": project["id"],
                                                      "name": "S1 create wp", "status": 5})
    check("S1/create/work-packages/int: 422 (не '5' в статусе)", st == 422, f"st={st}")
    st, body = api.try_req("POST", "/as-built-documents", {"project_id": project["id"],
                                                           "status": "APPROVED"})
    check("S1/create/as-built/APPROVED: сущность рождается только в начальном состоянии",
          st == 422, f"st={st} body={str(body)[:120]}")
    st, _ = api.try_req("POST", "/tasks", {"title": "S1 create ok"})
    check("S1/create/tasks: создание без status работает", st == 200, f"st={st}")
    st, _ = api.try_req("POST", "/knowledge", {"type": "NOTE", "title": f"Знание {TAG}",
                                               "content": "x", "status": "FOO_STATUS"})
    check("S1/create/knowledge/unknown: неизвестный статус при создании → 422", st == 422, f"st={st}")
    st, _ = api.try_req("POST", "/knowledge", {"type": "NOTE", "title": f"Знание2 {TAG}", "content": "x"})
    check("S1/create/knowledge: создание без status работает", st == 200, f"st={st}")


# ---------------------------------------------------------- S2: API-key/tenant

def s2_apikey_tenant(api: Api, owner_email: str) -> None:
    print("\n▶ S2. API-key: однозначный org-контекст и fail-closed")

    # Чужая организация с объектами (существование не должно раскрываться)
    other = _new_api()
    register(other, f"{TAG}-other@s2.example.com", f"{TAG}-org2")
    foreign_project = other.data("POST", "/projects", {"name": f"Чужой проект {TAG}"})
    other.data("POST", "/emails/inbound", {"sender": f"{TAG}@ext.example",
                                           "subject": f"RFQ {TAG}", "body_text": "текст"})

    # W1-2/DEF-023: admin.* запрещены для API-ключей — скоуп-лист ключей
    # больше не содержит admin.audit (раньше декларировался впрок)
    key_id, key_plain = _mk_api_key(api, "p0-integrity", ["project.read", "client.create",
                                                          "document.read", "document.upload",
                                                          "integration.read"])
    key_api = _key_api(key_plain)

    # K11 (W1-2/DEF-023/GAP-045): создание ключа с admin.* → 422 + журнал
    st, body = api.try_req("POST", "/api-keys", {"name": f"p0-admin-attempt {TAG}",
                                                 "scopes": ["admin.users"]})
    check("S2/K11: создание ключа с admin.* → 422 (политика DEF-023)", st == 422, f"st={st}")

    # K1/K8: позитивные контролы — свой контур читается, чужой 404
    own_project = api.data("POST", "/projects", {"name": f"Свой проект {TAG}"})
    st, _ = key_api.try_req("GET", f"/projects/{own_project['id']}")
    check("S2/K8: ключ организации читает свой проект", st == 200, f"st={st}")
    st, body = key_api.try_req("GET", f"/projects/{foreign_project['id']}")
    check("S2/K1: ключ не читает чужой проект (404, существование не раскрывается)",
          st == 404, f"st={st}")

    # K9: org_id в теле не расширяет полномочия
    st, body = key_api.try_req("POST", "/clients", {"name": f"Клиент S2 {TAG}",
                                                    "organization_id": "org-B-fake"})
    check("S2/K9: POST /clients с чужим organization_id → 200, но запись в своей org",
          st == 200, f"st={st}")
    client_id = (body.get("data") or {}).get("id")
    row = db_rows("SELECT organization_id FROM clients WHERE id=?", (client_id,))[0][0]
    org_a = db_rows("SELECT organization_id FROM api_keys WHERE name='p0-integrity'")[0][0]
    check("S2/K9: client.organization_id = org ключа, а не значение из тела",
          row == org_a, f"row={row}, org_a={org_a}")

    # K2: PATCH /manufacturers не перепривязывает организацию (org_id не в контракте записи)
    mfr = api.data("POST", "/manufacturers", {"name": f"Производитель {TAG}"})
    org_before = (api.data("GET", f"/manufacturers/{mfr['id']}") or {}).get("organization_id")
    st, _ = key_api.try_req("PATCH", f"/manufacturers/{mfr['id']}",
                            {"organization_id": "org-B-fake", "country": "DE"})
    mfr_after = api.data("GET", f"/manufacturers/{mfr['id']}") or {}
    check("S2/K2: organization_id производителя не переписывается через PATCH",
          mfr_after.get("organization_id") == org_before,
          f"before={org_before} after={mfr_after.get('organization_id')}")

    # K3: аудит-атрибуция API-записей (actor_type=API, source=API, user_id=api:*)
    st, body = api.try_req("GET", f"/audit-logs?entity_type=clients&entity_id={client_id}&page_size=10")
    rows = body.get("data") if isinstance(body.get("data"), list) else []
    create_rows = [r for r in rows if r.get("action") == "CREATE"]
    check("S2/K3: CREATE ключом виден в аудите организации", bool(create_rows),
          f"n={len(rows)}")
    if create_rows:
        r = create_rows[0]
        check("S2/K3: actor_type=API для API-ключа", r.get("actor_type") == "API",
              f"actor_type={r.get('actor_type')}")
        check("S2/K3: source=API для API-ключа", r.get("source") == "API",
              f"source={r.get('source')}")
        check("S2/K3: user_id атрибутирует ключ (api:<name>)",
              str(r.get("user_id") or "").startswith("api:"), f"user_id={r.get('user_id')}")

    # K4: документ не ссылается на чужой объект (entity_id валидируется по org)
    import io

    resp = key_api.http.post(
        "/documents/upload",
        data={"document_type": "OTHER", "entity_type": "project",
              "entity_id": foreign_project["id"]},
        files={"file": ("k4.txt", io.BytesIO(b"p0 integrity k4"), "text/plain")})
    st, body = resp.status_code, (resp.json() if resp.status_code != 500 else {})
    check("S2/K4: upload документа на чужой entity_id → отказ (объект не в организации)",
          st in (422, 404), f"st={st} body={str(body)[:140]}")

    # K5: processing-status не отдаёт job чужой организации
    resp = key_api.http.post(
        "/documents/upload", data={},
        files={"file": ("k5a.txt", io.BytesIO(b"p0 k5 own"), "text/plain")})
    own_doc = (resp.json().get("data") or {}) if resp.status_code in (200, 202) else {}
    st = resp.status_code
    check("S2/K5-prep: ключ загрузил свой документ", st in (200, 202) and own_doc.get("id"),
          f"st={st}")
    own_job = ((key_api.data("GET", f"/documents/{own_doc['id']}/processing-status") or {})
               .get("job") or {}).get("id")
    other.http.post("/documents/upload", data={},
                    files={"file": ("k5b.txt", io.BytesIO(b"p0 k5 foreign"), "text/plain")})
    leak_job = ((key_api.data("GET", f"/documents/{own_doc['id']}/processing-status") or {})
                .get("job") or {}).get("id")
    check("S2/K5: повторный processing-status показывает job СВОЕЙ организации",
          leak_job == own_job, f"own={own_job} after_foreign_upload={leak_job}")

    # K6: истёкший ключ → 401 (fail-closed, ТЗ 8.55 expirable)
    key2_id, key2_plain = _mk_api_key(api, "p0-expired", ["project.read"])
    db_exec("UPDATE api_keys SET expires_at='2020-01-01T00:00:00' WHERE id=?", (key2_id,))
    st, _ = _key_api(key2_plain).try_req("GET", "/projects?page_size=1")
    check("S2/K6: истёкший API-ключ → 401", st == 401, f"st={st}")

    # K7: ключ без действующей организации → 401 (fail-closed, а не неявный доступ)
    key3_id, key3_plain = _mk_api_key(api, "p0-orphank", ["project.read"])
    db_exec("UPDATE api_keys SET organization_id='00000000-dead-beef-0000-000000000000' WHERE id=?",
            (key3_id,))
    st, _ = _key_api(key3_plain).try_req("GET", "/projects?page_size=1")
    check("S2/K7: ключ с несуществующей организацией → 401 (fail-closed)", st == 401, f"st={st}")

    # K10: дедупликация писем не раскрывает письма чужой организации
    payload = {"sender": f"{TAG}@dup.example", "subject": f"RFQ dup {TAG}", "body_text": "x"}
    st_a, body_a = key_api.try_req("POST", "/emails/inbound", payload)
    check("S2/K10-prep: письмо принято в org A", st_a == 200, f"st={st_a} {str(body_a)[:120]}")
    own_email_id = (body_a.get("data") or body_a).get("id") if isinstance(body_a, dict) else None
    st_b, body_b = other.try_req("POST", "/emails/inbound", payload)
    foreign_email_id = (body_b.get("data") or body_b).get("id") if isinstance(body_b, dict) else None
    st_a2, body_a2 = key_api.try_req("POST", "/emails/inbound", payload)
    second_id = (body_a2.get("data") or body_a2).get("id") if isinstance(body_a2, dict) else None
    dup_status = (body_a2.get("data") or body_a2 or {}).get("status")
    disclosed = (second_id is not None and foreign_email_id is not None
                 and second_id == foreign_email_id)
    check("S2/K10: повтор того же письма в своей org — дедуп по СВОЕЙ org "
          "(id чужого письма не раскрывается)",
          not disclosed and (second_id != foreign_email_id or second_id == own_email_id),
          f"own={own_email_id} foreign={foreign_email_id} second={second_id} status={dup_status}")


# ------------------------------------------------- S3: приёмка и машина PO

def s3_po_acceptance(api: Api) -> None:
    print("\n▶ S3. Приёмка поставки: авто-статус PO через статус-машину")

    chain = _mk_chain_po(api, qty=10, price=100.0)
    check("S3/prep: PO после place-order в статусе SENT",
          _po_status(api, chain["po_id"]) == "SENT", _po_status(api, chain["po_id"]))

    # R1: приёмка по неподтверждённому заказу (SENT) невозможна — машина требует CONFIRMED
    dlv0 = _mk_delivery(api, chain)
    st, body = api.try_req("POST", f"/deliveries/{dlv0['id']}/receive", {"items": [{
        "purchase_order_item_id": chain["po_item_id"], "description": "R1",
        "ordered_quantity": chain["po_qty"], "delivered_quantity": chain["po_qty"]}]})
    check("S3/R1: receive по SENT-заказу → 422 (нет тихого прыжка SENT→RECEIVED)",
          st == 422, f"st={st} body={str(body)[:140]}")
    check("S3/R1: статус PO не изменился (SENT)", _po_status(api, chain["po_id"]) == "SENT",
          _po_status(api, chain["po_id"]))
    check("S3/R1: поставка осталась в EXPECTED (откат всей операции)",
          api.data("GET", f"/deliveries/{dlv0['id']}").get("status") == "EXPECTED")
    recv_qty = _po_item(api, chain["po_id"]).get("received_quantity")
    check("S3/R1: received_quantity не увеличился", float(recv_qty or 0) == 0.0, f"={recv_qty}")

    # R2: подтверждение поставщиком → частичная приёмка легальна
    st, _ = api.try_req("POST", f"/purchase-orders/{chain['po_id']}/transition",
                        {"to_status": "CONFIRMED"})
    check("S3/R2-prep: SENT→CONFIRMED → 200", st == 200, f"st={st}")
    dlv1 = _mk_delivery(api, chain)
    st, _ = api.try_req("POST", f"/deliveries/{dlv1['id']}/receive", {"items": [{
        "purchase_order_item_id": chain["po_item_id"], "description": "R2",
        "ordered_quantity": chain["po_qty"], "delivered_quantity": 4}]})
    check("S3/R2: частичная приёмка по CONFIRMED → 200", st == 200, f"st={st}")
    check("S3/R2: авто-переход CONFIRMED→PARTIALLY_RECEIVED",
          _po_status(api, chain["po_id"]) == "PARTIALLY_RECEIVED",
          _po_status(api, chain["po_id"]))

    # R3: вторая частичная + закрывающая поставка
    dlv2 = _mk_delivery(api, chain)
    api.try_req("POST", f"/deliveries/{dlv2['id']}/receive", {"items": [{
        "purchase_order_item_id": chain["po_item_id"], "description": "R3",
        "ordered_quantity": chain["po_qty"], "delivered_quantity": 3}]})
    check("S3/R3: вторая частичная приёмка → заказ всё ещё PARTIALLY_RECEIVED",
          _po_status(api, chain["po_id"]) == "PARTIALLY_RECEIVED",
          _po_status(api, chain["po_id"]))
    dlv3 = _mk_delivery(api, chain)
    st, _ = api.try_req("POST", f"/deliveries/{dlv3['id']}/receive", {"items": [{
        "purchase_order_item_id": chain["po_item_id"], "description": "R3b",
        "ordered_quantity": chain["po_qty"], "delivered_quantity": 3}]})
    check("S3/R3b: закрывающая приёмка → 200", st == 200, f"st={st}")
    check("S3/R3b: PARTIALLY_RECEIVED→RECEIVED по машине",
          _po_status(api, chain["po_id"]) == "RECEIVED", _po_status(api, chain["po_id"]))
    item_after = _po_item(api, chain["po_id"])
    check("S3/R3b: received_quantity = Σ поставленного (4+3+3=10)",
          float(item_after.get("received_quantity") or 0) == 10.0,
          f"={item_after.get('received_quantity')}")
    dv_sum = db_rows("SELECT COALESCE(SUM(delivered_quantity),0) FROM delivery_items "
                     "WHERE purchase_order_item_id=?", (chain["po_item_id"],))[0][0]
    check("S3/R3b: покрытие сходится с журналом поставок",
          float(dv_sum) == float(item_after.get("received_quantity") or 0), f"Σ={dv_sum}")

    # R7: аудит/событие той же операцией (одна транзакция)
    ev = db_rows("SELECT count(*) FROM outbox_events WHERE event_type='DELIVERY_RECEIVED' "
                 "AND aggregate_id=?", (dlv3["id"],))[0][0]
    check("S3/R7: DELIVERY_RECEIVED событие создано при приёмке", ev >= 1, f"={ev}")
    audit_rows = db_rows("SELECT count(*) FROM audit_logs WHERE entity_type='delivery' "
                         "AND entity_id=? AND action='RECEIVE'", (dlv3["id"],))[0][0]
    check("S3/R7: аудит RECEIVE создан той же операцией", audit_rows >= 1, f"={audit_rows}")

    # R8: повторный receive → 422
    st, _ = api.try_req("POST", f"/deliveries/{dlv3['id']}/receive", {"items": [{
        "purchase_order_item_id": chain["po_item_id"], "description": "R8",
        "ordered_quantity": chain["po_qty"], "delivered_quantity": 1}]})
    check("S3/R8: повторный receive той же поставки → 422", st == 422, f"st={st}")

    # R4: приёмка по закрытому заказу невозможна и не двигает количество
    st, _ = api.try_req("POST", f"/purchase-orders/{chain['po_id']}/transition",
                        {"to_status": "CLOSED"})
    check("S3/R4-prep: RECEIVED→CLOSED → 200", st == 200, f"st={st}")
    dlv4 = _mk_delivery(api, chain)
    st, _ = api.try_req("POST", f"/deliveries/{dlv4['id']}/receive", {"items": [{
        "purchase_order_item_id": chain["po_item_id"], "description": "R4",
        "ordered_quantity": chain["po_qty"], "delivered_quantity": 2}]})
    check("S3/R4: receive по CLOSED-заказу → 422", st == 422, f"st={st}")
    item_closed = _po_item(api, chain["po_id"])
    check("S3/R4: received_quantity не увеличился по закрытому заказу",
          float(item_closed.get("received_quantity") or 0) == 10.0,
          f"={item_closed.get('received_quantity')}")

    # R5: отрицательные количества отклоняются контрактом приёмки
    chain2 = _mk_chain_po(api, qty=5, price=50.0)
    api.try_req("POST", f"/purchase-orders/{chain2['po_id']}/transition", {"to_status": "CONFIRMED"})
    dlv5 = _mk_delivery(api, chain2)
    st, _ = api.try_req("POST", f"/deliveries/{dlv5['id']}/receive", {"items": [{
        "purchase_order_item_id": chain2["po_item_id"], "description": "R5",
        "ordered_quantity": 5, "delivered_quantity": -1}]})
    check("S3/R5: отрицательный delivered_quantity → 422", st == 422, f"st={st}")
    check("S3/R5: received_quantity не уменьшился отрицательной поставкой",
          float(_po_item(api, chain2["po_id"]).get("received_quantity") or 0) == 0.0)

    # R6: перепоставка — заказ закрывается, факт превышения виден
    dlv6 = _mk_delivery(api, chain2)
    st, _ = api.try_req("POST", f"/deliveries/{dlv6['id']}/receive", {"items": [{
        "purchase_order_item_id": chain2["po_item_id"], "description": "R6",
        "ordered_quantity": 5, "delivered_quantity": 7}]})
    check("S3/R6: перепоставка (7 > 5) по CONFIRMED → 200", st == 200, f"st={st}")
    check("S3/R6: заказ уходит в RECEIVED (полное покрытие)",
          _po_status(api, chain2["po_id"]) == "RECEIVED", _po_status(api, chain2["po_id"]))
    check("S3/R6: received_quantity отражает фактические 7",
          float(_po_item(api, chain2["po_id"]).get("received_quantity") or 0) == 7.0)


# ------------------------------------------------------- S4: as-built и WP

def s4_asbuilt(api: Api) -> None:
    print("\n▶ S4. As-built: управляемый жизненный цикл исполнительной документации")

    project = api.data("POST", "/projects", {"name": f"Проект S4 {TAG}"})

    def mk_doc() -> dict:
        return api.data("POST", "/as-built-documents", {"project_id": project["id"]})

    # B1: прямой PATCH статуса закрыт (ENDPOINT_ONLY)
    ab1 = mk_doc()
    st, body = api.try_req("PATCH", f"/as-built-documents/{ab1['id']}", {"status": "APPROVED"})
    check("S4/B1: PATCH as-built APPROVED → 409 WORKFLOW_TRANSITION_REQUIRED",
          st == 409 and (body.get("error") or {}).get("code") == "WORKFLOW_TRANSITION_REQUIRED",
          f"st={st} code={(body.get('error') or {}).get('code')}")
    check("S4/B1: статус остался RECEIVED",
          api.data("GET", f"/as-built-documents/{ab1['id']}").get("status") == "RECEIVED")

    # B2: checked_by не подделывается клиентом
    st, _ = api.try_req("PATCH", f"/as-built-documents/{ab1['id']}",
                        {"checked_by": "00000000-fake-0000-0000-000000000000"})
    row = api.data("GET", f"/as-built-documents/{ab1['id']}")
    check("S4/B2: checked_by не принимает произвольное значение через PATCH",
          not row.get("checked_by"), f"checked_by={row.get('checked_by')}")

    # B3: APPROVED напрямую из RECEIVED невозможен
    st, _ = api.try_req("POST", f"/as-built/{ab1['id']}/transition", {"to_status": "APPROVED"})
    check("S4/B3: transition RECEIVED→APPROVED → 422 (приёмка/сверка обязательны)",
          st == 422, f"st={st}")

    # B4: сверка пишет статус и checked_by СЕРВЕР
    st, body = api.try_req("POST", f"/as-built/{ab1['id']}/check", {"items": []})
    check("S4/B4: /check без расхождений → CHECKED", st == 200 and
          (body.get("data") or {}).get("status") == "CHECKED", f"st={st} {str(body)[:120]}")
    row = api.data("GET", f"/as-built-documents/{ab1['id']}")
    check("S4/B4: checked_by записан сервером (не пусто, не клиентская подмена)",
          bool(row.get("checked_by")) and row.get("checked_by") != "00000000-fake-0000-0000-000000000000",
          f"checked_by={row.get('checked_by')}")
    check("S4/B4: checked_at зафиксирован сервером", bool(row.get("checked_at")))

    # B5: легальное утверждение CHECKED→APPROVED + аудит + событие
    st, body = api.try_req("POST", f"/as-built/{ab1['id']}/transition", {"to_status": "APPROVED"})
    check("S4/B5: transition CHECKED→APPROVED → 200", st == 200 and
          (body.get("data") or {}).get("status") == "APPROVED", f"st={st} {str(body)[:120]}")
    au = db_rows("SELECT count(*) FROM audit_logs WHERE entity_type='as_built' AND entity_id=? "
                 "AND action='TRANSITION'", (ab1["id"],))[0][0]
    check("S4/B5: аудит TRANSITION создан", au >= 1, f"={au}")
    ev = db_rows("SELECT count(*) FROM outbox_events WHERE event_type='AS_BUILT_STATUS_CHANGED' "
                 "AND aggregate_id=?", (ab1["id"],))[0][0]
    check("S4/B5: событие AS_BUILT_STATUS_CHANGED создано", ev >= 1, f"={ev}")

    # B6: APPROVED терминален для сверки и переходов
    st, _ = api.try_req("POST", f"/as-built/{ab1['id']}/check", {"items": []})
    check("S4/B6: повторный /check по APPROVED → отказ (терминальный статус)", st == 422, f"st={st}")
    st, _ = api.try_req("POST", f"/as-built/{ab1['id']}/transition", {"to_status": "CHECKED"})
    check("S4/B6: transition APPROVED→CHECKED → 422", st == 422, f"st={st}")
    st, _ = api.try_req("PATCH", f"/as-built-documents/{ab1['id']}", {"status": "CHECKED"})
    check("S4/B6: PATCH из APPROVED → 409", st == 409, f"st={st}")

    # B7: CONFLICT-ветка — конфликт не утверждается напрямую, пересверка дедуплицируется
    ab2 = mk_doc()
    st, body = api.try_req("POST", f"/as-built/{ab2['id']}/check", {"items": [
        {"part_number": "EXTRA-1", "description": "EXTRA-1", "quantity": 1}]})
    check("S4/B7: /check с лишней позицией → CONFLICT",
          st == 200 and (body.get("data") or {}).get("status") == "CONFLICT", f"st={st}")
    st, _ = api.try_req("POST", f"/as-built/{ab2['id']}/transition", {"to_status": "APPROVED"})
    check("S4/B7: transition CONFLICT→APPROVED → 422 (сначала устраните расхождение)",
          st == 422, f"st={st}")
    # пересверка тем же набором: расхождение остаётся фактом (CONFLICT), но позиции
    # НЕ дублируются (повторный check заменяет снимок, а не копит)
    st, body = api.try_req("POST", f"/as-built/{ab2['id']}/check", {"items": [
        {"part_number": "EXTRA-1", "description": "EXTRA-1", "quantity": 1}]})
    check("S4/B7: повторная сверка того же набора → CONFLICT (расхождение остаётся фактом)",
          st == 200 and (body.get("data") or {}).get("status") == "CONFLICT", f"st={st}")
    n_items = db_rows("SELECT count(*) FROM as_built_items WHERE as_built_document_id=?",
                      (ab2["id"],))[0][0]
    check("S4/B7: повторный /check не дублирует позиции (1 позиция, а не 2)", n_items == 1,
          f"n={n_items}")
    # устранение расхождения: пересверка без лишних позиций → CHECKED
    st, body = api.try_req("POST", f"/as-built/{ab2['id']}/check", {"items": []})
    check("S4/B7: пересверка без расхождений CONFLICT→CHECKED → 200",
          st == 200 and (body.get("data") or {}).get("status") == "CHECKED", f"st={st}")

    # B8: WP-защита не тронута (ENDPOINT_ONLY + override сохраняется отдельно)
    wp = api.data("POST", "/work-packages", {"project_id": project["id"], "name": f"WP S4 {TAG}"})
    st, body = api.try_req("PATCH", f"/work-packages/{wp['id']}", {"status": "COMPLETED"})
    check("S4/B8: PATCH WP COMPLETED → 409 (ENDPOINT_ONLY сохранён)",
          st == 409 and (body.get("error") or {}).get("code") == "WORKFLOW_TRANSITION_REQUIRED",
          f"st={st}")


def run_suite(api: Api, owner_email: str) -> None:
    s1_a1_generic_patch(api)
    s2_apikey_tenant(api, owner_email)
    s3_po_acceptance(api)
    s4_asbuilt(api)


def main() -> int:
    global ISOLATED_BASE, DB_PATH
    if STANDALONE:
        with isolated_backend() as mc:
            ISOLATED_BASE = mc.base
            DB_PATH = mc.db_path
            _guard_isolation(mc.base, mc.db_path)
            api = Api()
            api.http.base_url = mc.base
            owner_email = f"{TAG}-owner@p0.example.com"
            register(api, owner_email, ORG)
            run_suite(api, owner_email)
    else:
        ISOLATED_BASE = MC_BASE
        DB_PATH = MC_DB
        _guard_isolation(MC_BASE, MC_DB)
        api = Api()
        owner_email = f"{TAG}-owner@p0.example.com"
        register(api, owner_email, ORG)
        run_suite(api, owner_email)
    print(f"\n===== ИТОГ: PASS={CHECKS['n'] - len(failures)} FAIL={len(failures)} =====")
    for f in failures:
        print(f"  FAIL: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
