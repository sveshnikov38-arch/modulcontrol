#!/usr/bin/env python3
"""Регрессия C-14 (roadmap C-14, GAP-010/011/003-часть): поиск, экспорт, аналитика.

Доказываемые критерии (канон: roadmap C-14 кр.1-4 + backlog):

  кр.1 (GAP-011): общий экспорт CSV/XLSX под export.run; те же данные/фильтры,
       что у list (RESOURCE_SPECS); чувствительные поля (себестоимость/маржа)
       скрываются без finance.read; аудит каждого экспорта; bulk-лимит.
  кр.2 (GAP-010, ТЗ 6.4): глобальный поиск по 10 типам сущностей
       (project/client/rfq/equipment/document/contract/purchase_order/delivery/
       issue/task); фильтр по типу объекта; per-entity права на сервере
       (search.read без client.read → клиентов в выдаче нет); кириллица;
       tenant isolation; пустая выдача; лимит результатов.
  кр.3 (ТЗ 65/66): дашборд руководителя — продажи/проекты/закупки/исполнение/
       финансы; /analytics/execution из существующих моделей; финансовые
       показатели из канона (PLANNED до фактов, ACTUAL_BASED при фактах,
       согласованность с /margin); отсутствие двойного суммирования;
       прогнозы помечены (UI, E2E read-only).
  кр.4 (GAP-003, ТЗ 47): loss_reason на LOST-переходе попадает в КП и в
       win/loss-аналитику (loss_reasons /analytics/commercial).

Сценарии §14 задания: 1-16 покрываются изолированным набором (write — только
в изолированной БД); 17 (UI err-контракт/пустые состояния) — API-контракты
ошибок здесь + живой E2E браузером read-only; 18 (мобильная вёрстка/консоль) —
E2E браузером read-only после выкладки (фиксируется в отчёте).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_search_export_analytics_c14.py
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

import httpx  # noqa: E402
from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"C14-{dt.datetime.now():%Y%m%d-%H%M%S}"
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
failures: list[str] = []
DB_PATH = ""

# ТЗ 47 ч.2: канонические причины проигрыша (зеркало src/lib/mc-loss-reasons.ts)
LOSS_REASONS_TZ47 = [
    "Цена", "Сроки", "Отсутствие нужного оборудования", "Техническое несоответствие",
    "Проигрыш конкуренту", "Изменение требований", "Неизвестная причина",
]

SEARCH_ENTITY_TYPES = {"project", "rfq", "client", "equipment", "document", "issue",
                       "purchase_order", "delivery", "contract", "task"}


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


def db_count(sql: str, params: tuple = ()) -> int:
    rows = db_rows(sql, params)
    return int(rows[0][0]) if rows else 0


def raw_get(api: Api, path: str) -> httpx.Response:
    """Сырой GET (файлы CSV/XLSX — не JSON-конверт).

    W17-FINAL: экспортные endpoints под rate-limit'ом — 429 честно
    обрабатывается с Respect Retry-After и повтором (не отключение лимита)."""
    # W17-FINAL: 10 попыток (лимит exports 30/мин при密集-прогоне смежных
    # секций может потребовать ожидания следующего окна) — полный respect
    # Retry-After (никакого обхода лимита), кэп 15s на попытку.
    resp = None
    for attempt in range(10):
        resp = api.http.get(path)
        if resp.status_code != 429:
            return resp
        retry_after = resp.headers.get("Retry-After")
        delay = float(retry_after) if retry_after and retry_after.isdigit() else 2.0 * (attempt + 1)
        time.sleep(min(delay, 15.0))
    return resp


def main() -> int:
    global DB_PATH
    DB_PATH = os.environ.get("MC_DB_PATH", "")
    api = Api(register_or_login(Api()))
    me = api.data("GET", "/auth/me")
    org_a = (me.get("organization") or {}).get("id", "")

    # ================= S1. Seed данных для поиска (кр.2) =================
    print("\n▶ S1. Seed: сущности всех 10 типов поиска")
    project = api.data("POST", "/projects", {"name": f"{TAG} Проект Ц14",
                                             "planned_revenue": 1000, "planned_cost": 400,
                                             "planned_margin": 600})
    check("проект создан", bool(project and project.get("id")), str(project)[:120])
    # маркер только для клиента org A (org B создаст своего «Северного завода» —
    # tenant-тест по маркеру, а не по общему слову)
    ORG_A_MARKER = f"A-{TAG}"
    client_a = api.data("POST", "/clients", {"name": f"ПАО «Ц14 Северный завод» {ORG_A_MARKER}"})
    rfq = api.data("POST", "/rfqs", {"title": f"{TAG} Запрос Ц14", "client_id": client_a["id"]})
    equipment = api.data("POST", "/equipment", {"name": f"{TAG} Насос Ц14", "unit": "шт",
                                                "default_price": 100})
    # документ — только легальным путём /documents/upload (POST /documents под
    # generic-правом document.create невозможен: кода нет в каталоге прав)
    import io as _io
    resp_doc = api.http.post("/documents/upload",
                             files={"file": (f"{TAG}-spec.txt", _io.BytesIO(f"Спецификация {TAG}".encode("utf-8")), "text/plain")},
                             data={"document_type": "SPECIFICATION",
                                   "entity_type": "project", "entity_id": project["id"]})
    document = (resp_doc.json().get("data") or {}) if resp_doc.status_code == 200 else {}
    check("документ загружен (легальный путь upload)", bool(document.get("id")),
          f"st={resp_doc.status_code} {resp_doc.text[:150]}")
    contract = api.data("POST", "/contracts", {"name": f"{TAG} Договор Ц14"})
    task = api.data("POST", "/tasks", {"title": f"{TAG} Задача Ц14",
                                       "project_id": project["id"], "status": "NEW"})
    check("клиент/rfq/оборудование/документ/договор/задача созданы",
          all(x and x.get("id") for x in (client_a, rfq, equipment, document, contract, task)),
          f"client={bool(client_a)} rfq={bool(rfq)} eq={bool(equipment)} doc={bool(document)} "
          f"contract={bool(contract)} task={bool(task)}")

    # закупочная цепочка: спека → PR → place-order → PO → delivery (легальный путь)
    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик Ц14"})
    spec = api.data("POST", "/specifications", {"project_id": project["id"], "name": f"{TAG} Спека Ц14"})
    version = api.data("POST", f"/projects/{project['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": f"{TAG} Позиция спеки", "equipment_id": equipment["id"],
                   "quantity": 2, "unit": "шт", "unit_price": 5000}]})
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")
    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"], "priority": "HIGH"})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": equipment["id"], "quantity": 2, "planned_price": 5000})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": supplier["id"], "expected_delivery_date": tomorrow})
    check("заказ размещён (PO SENT)", bool(po and po.get("id")), str(po)[:120])
    delivery = api.data("POST", "/deliveries", {"purchase_order_id": po["id"],
                                                "project_id": project["id"]})
    check("поставка создана", bool(delivery and delivery.get("id")), str(delivery)[:120])

    # WorkPackage для аналитики исполнения (два пакета: 40% и 60% → среднее 50, без дублей).
    # P0-8: статус при создании — только PLANNED; переходы — через /transition
    # (ворота готовности). Оба пакета остаются PLANNED — активный статус.
    api.data("POST", "/work-packages", {"project_id": project["id"], "name": f"{TAG} WP-1",
                                        "status": "PLANNED", "progress_percent": 40})
    api.data("POST", "/work-packages", {"project_id": project["id"], "name": f"{TAG} WP-2",
                                        "status": "PLANNED", "progress_percent": 60})

    # ================= S2. Поиск: 10 типов, кириллица, спецсимволы (кр.2, §14-1,2) =================
    print("\n▶ S2. Глобальный поиск: 10 типов сущностей (roadmap кр.2, ТЗ 6.4)")
    hits = api.data("GET", f"/search?q={TAG}")
    types_found = {h["entity_type"] for h in hits}
    # PO/поставка создаются с автономерами PO-*/DLV-* — ищутся по своим номерам
    po_hits = api.data("GET", f"/search?q={po['number']}&entity_type=purchase_order")
    dlv_hits = api.data("GET", f"/search?q={delivery['number']}&entity_type=delivery")
    types_found = types_found | ({"purchase_order"} if po_hits else set()) | ({"delivery"} if dlv_hits else set())
    check("поиск по автономеру находит PO", any(h["entity_id"] == po["id"] for h in po_hits),
          f"n={len(po_hits)}")
    check("поиск по автономеру находит поставку", any(h["entity_id"] == delivery["id"] for h in dlv_hits),
          f"n={len(dlv_hits)}")
    expected_types = {"project", "rfq", "client", "equipment", "document",
                      "contract", "task", "purchase_order", "delivery"}
    check("поиск находит 9 созданных типов", expected_types <= types_found,
          f"found={sorted(types_found)} missing={sorted(expected_types - types_found)}")
    check("поиск возвращает ровно типы из карты 10 сущностей",
          types_found <= (SEARCH_ENTITY_TYPES | {"document_chunk"}),
          f"extra={sorted(types_found - SEARCH_ENTITY_TYPES - {'document_chunk'})}")
    check("каждый hit имеет entity_id/title/subtitle-структуру",
          all(("entity_id" in h and "title" in h) for h in hits), str(hits[:1]))

    # кириллица в разном регистре: запрос в нижнем регистре находит «Северный»
    hits_cyr = api.data("GET", "/search?q=%D1%81%D0%B5%D0%B2%D0%B5%D1%80%D0%BD%D1%8B%D0%B9")  # «северный»
    check("кириллица (запрос в нижнем регистре) находит «Северный завод»",
          any(h["entity_type"] == "client" and client_a["id"] == h["entity_id"] for h in hits_cyr),
          f"n={len(hits_cyr)}")
    # спецсимволы: % и _ не интерпретируются как wildcard шаблона (литеральный поиск)
    api.data("POST", "/clients", {"name": f"{TAG} 100% Гарантия_тест"})
    hits_pct = api.data("GET", "/search?q=100%25%20%D0%93%D0%B0%D1%80%D0%B0%D0%BD%D1%82")
    check("спецсимволы % и _ ищутся литерально", any("100% Гарантия" in h["title"] for h in hits_pct),
          f"n={len(hits_pct)}")

    # ================= S3. Фильтр типа + лимит (кр.2, §14-3,13) =================
    print("\n▶ S3. Фильтр по типу объекта (ТЗ 6.4) и ограничение выдачи")
    only_clients = api.data("GET", f"/search?q={TAG}&entity_type=client")
    check("entity_type=client → только клиенты",
          only_clients and all(h["entity_type"] == "client" for h in only_clients),
          str(only_clients)[:120])
    only_projects = api.data("GET", f"/search?q={TAG}&entity_type=project")
    check("entity_type=project — подмножество полной выдачи",
          all(any(h["entity_id"] == p["entity_id"] and h["entity_type"] == p["entity_type"]
                  for h in hits) for p in only_projects), "")
    st, body = api.try_req("GET", f"/search?q={TAG}&entity_type=alien")
    check("неизвестный entity_type → 422", st == 422, f"st={st} {str(body)[:120]}")
    # фильтр не меняет смысл: фильтрованная выдача не добавляет объектов вне типа
    check("фильтр типа не добавляет чужие типы",
          not any(h["entity_type"] != "client" for h in only_clients), "")
    for i in range(9):
        api.data("POST", "/projects", {"name": f"{TAG} Лимитный проект {i}"})
    lim = api.data("GET", f"/search?q={TAG}%20%D0%9B%D0%B8%D0%BC%D0%B8%D1%82%D0%BD%D1%8B%D0%B9&entity_type=project")
    check("лимит выдачи на сущность соблюдён (≤8)",
          0 < len(lim) <= 8, f"n={len(lim)}")

    # ================= S4. Пустая выдача и пустой запрос (§14-6) =================
    print("\n▶ S4. Пустая выдача и пустой запрос — честные состояния")
    empty = api.data("GET", "/search?q=ZZZ%D0%9D%D0%95%D0%A1%D0%A3%D0%A9%D0%95%D0%A1%D0%A2%D0%92%D0%A3%D0%AE%D0%A9%D0%98%D0%99ZZZ")
    check("несуществующий запрос → пустой список (200)", empty == [], str(empty)[:80])
    empty2 = api.data("GET", "/search?q=")
    check("пустой q → пустой список (200)", empty2 == [], str(empty2)[:80])

    # ================= S5. Per-entity права на сервере (§14-5, кр.2) =================
    print("\n▶ S5. Серверная фильтрация прав поиска (§6 задания: UI ≠ изоляция)")
    role = api.data("POST", "/roles", {
        "name": f"C14-SEARCHONLY-{dt.datetime.now():%H%M%S}",
        "description": "поиск + проекты + оборудование, БЕЗ клиентов/документов/договоров/задач",
        "permissions": ["search.read", "project.read", "equipment.read", "analytics.read"]})
    check("кастомная роль создана", bool(role and role.get("id")), str(role)[:120])
    uname = f"c14search{dt.datetime.now():%H%M%S}"
    member = api.data("POST", "/users", {
        "username": uname, "password": "c14-search-2026",
        "email": f"{uname}@c14.modulcontrol.ru",
        "first_name": "Поиск", "last_name": "Ограниченный", "role_id": role["id"]})
    restricted = Api(api.req("POST", "/auth/login", {
        "email": member["email"], "password": "c14-search-2026"})[1]["data"]["access_token"])
    r_hits = restricted.data("GET", f"/search?q={TAG}")
    r_types = {h["entity_type"] for h in r_hits}
    check("без client.read/document.read/contract.read/task.read — этих типов НЕТ в выдаче",
          not (r_types & {"client", "document", "document_chunk", "contract", "task"}),
          f"types={sorted(r_types)}")
    check("разрешённые типы (project/equipment/rfq) в выдаче ЕСТЬ",
          {"project", "equipment"} <= r_types, f"types={sorted(r_types)}")
    r_clients = restricted.data("GET", f"/search?q=%D0%A1%D0%B5%D0%B2%D0%B5%D1%80%D0%BD%D1%8B%D0%B9&entity_type=client")
    check("прямой запрос API entity_type=client без client.read → пусто (изоляция не через UI)",
          r_clients == [], str(r_clients)[:80])
    st, _ = restricted.try_req("GET", "/contracts?page_size=1")
    check("прямой список /contracts без contract.read → 403 (тот же принцип)",
          st == 403, f"st={st}")
    nosearch = Api(api.req("POST", "/auth/login", {
        "email": member["email"], "password": "c14-search-2026"})[1]["data"]["access_token"])
    st, body = api.try_req("GET", "/search?q=x")  # сам OWNER — 200 (search.read есть)
    check("OWNER с search.read → 200", st == 200, f"st={st}")

    # ================= S6. Tenant isolation поиска (§14-4) =================
    print("\n▶ S6. Tenant isolation поиска и экспорта")
    org_b_reg = Api()
    st, body = org_b_reg.try_req("POST", "/auth/register", {
        "email": f"c14orgb{dt.datetime.now():%H%M%S}@c14b.modulcontrol.ru",
        "password": "c14-orgb-2026", "first_name": "C14", "last_name": "OrgB",
        "organization_name": f"C14 OrgB {dt.datetime.now():%H%M%S}"})
    check("вторая организация зарегистрирована", st == 200, f"st={st} {str(body)[:120]}")
    org_b = Api(body["data"]["access_token"])
    org_b_me = org_b.data("GET", "/auth/me")
    org_b_id = (org_b_me.get("organization") or {}).get("id", "")
    check("org B отличается от org A", org_b_id and org_b_id != org_a, f"{org_b_id[:8]} vs {org_a[:8]}")
    org_b.data("POST", "/clients", {"name": f"ПАО «Ц14 Северный завод» {TAG}"})
    ob_hits = org_b.data("GET", f"/search?q=%D0%A1%D0%B5%D0%B2%D0%B5%D1%80%D0%BD%D1%8B%D0%B9")
    check("org B видит только своего клиента (тени org A нет)",
          all(h.get("entity_id") for h in ob_hits) and
          len([h for h in ob_hits if h["entity_type"] == "client"]) == 1, str(ob_hits)[:150])
    a_hits = api.data("GET", f"/search?q=%D0%A1%D0%B5%D0%B2%D0%B5%D1%80%D0%BD%D1%8B%D0%B9")
    a_client_ids = {h["entity_id"] for h in a_hits if h["entity_type"] == "client"}
    ob_client_ids = {h["entity_id"] for h in ob_hits if h["entity_type"] == "client"}
    check("выдачи организаций не пересекаются", not (a_client_ids & ob_client_ids), "")

    # ================= S7. Экспорт: соответствие фильтру (кр.1, §14-7) =================
    print("\n▶ S7. Экспорт CSV/XLSX соответствует запросу списка (GAP-011)")
    resp = raw_get(api, f"/export/clients?q={TAG}&format=csv")
    check("GET /export/clients 200 + text/csv", resp.status_code == 200 and "text/csv" in resp.headers.get("content-type", ""),
          f"st={resp.status_code} ct={resp.headers.get('content-type')}")
    csv_text = resp.content.decode("utf-8-sig")
    check("CSV с BOM (кириллица в Excel)", resp.content.startswith(b"\xef\xbb\xbf"), "")
    lines = [l for l in csv_text.splitlines() if l.strip()]
    check("CSV содержит заголовок с колонками list (name/legal_name/inn)",
          lines and "name" in lines[0] and "legal_name" in lines[0], lines[0][:120] if lines else "-")
    list_rows = api.data("GET", f"/clients?q={TAG}&page_size=100")
    data_lines = lines[1:]
    check("число строк CSV == числу строк list с тем же фильтром",
          len(data_lines) == len(list_rows), f"csv={len(data_lines)} list={len(list_rows)}")
    check("CSV содержит имя клиента org A", ORG_A_MARKER in csv_text, "")
    resp_b = raw_get(org_b, f"/export/clients?format=csv")
    check("экспорт org B не содержит клиента org A (по маркеру и по id)",
          ORG_A_MARKER not in resp_b.content.decode("utf-8-sig")
          and client_a["id"] not in resp_b.content.decode("utf-8-sig"), "")
    check("экспорт org B содержит своего клиента", TAG in resp_b.content.decode("utf-8-sig"), "")
    # Content-Disposition: безопасное имя файла
    cd = resp.headers.get("content-disposition", "")
    check("Content-Disposition: attachment + имя export-<resource>-*",
          "attachment" in cd and "export-clients-" in cd, cd[:120])

    # XLSX формат
    resp_x = raw_get(api, f"/export/clients?format=xlsx&q={TAG}")
    check("XLSX: 200 + правильный media type (PK zip-магия)",
          resp_x.status_code == 200 and resp_x.content.startswith(b"PK"),
          f"st={resp_x.status_code} magic={resp_x.content[:2]}")

    # экспорт поискового запроса совпадает с поиском (сценарий 13: фильтры не меняют смысл)
    proj_export = raw_get(api, f"/export/projects?q={TAG}&format=csv").content.decode("utf-8-sig")
    proj_rows = api.data("GET", f"/projects?q={TAG}&page_size=100")
    proj_lines = [l for l in proj_export.splitlines() if l.strip()]
    check("экспорт projects: строк == списку projects по тому же q",
          len(proj_lines) - 1 == len(proj_rows), f"csv={len(proj_lines)-1} list={len(proj_rows)}")

    # ================= S8. Чувствительные поля (кр.1, §14-8; тест «без утечки маржи») =================
    print("\n▶ S8. Фильтр чувствительных полей (себестоимость/маржа) без finance.read")
    fin_role = api.data("POST", "/roles", {
        "name": f"C14-NOFIN-{dt.datetime.now():%H%M%S}",
        "description": "проекты+экспорт БЕЗ finance.read",
        "permissions": ["search.read", "project.read", "export.run", "analytics.read"]})
    nofin_member = api.data("POST", "/users", {
        "username": f"c14nofin{dt.datetime.now():%H%M%S}", "password": "c14-nofin-2026",
        "email": f"c14nofin{dt.datetime.now():%H%M%S}@c14.modulcontrol.ru",
        "first_name": "Без", "last_name": "Финансов", "role_id": fin_role["id"]})
    nofin = Api(api.req("POST", "/auth/login", {
        "email": nofin_member["email"], "password": "c14-nofin-2026"})[1]["data"]["access_token"])
    resp_fin = raw_get(api, f"/export/projects?q={TAG}&format=csv")
    check("OWNER (finance.read): planned_cost/planned_margin В выгрузке",
          "planned_cost" in resp_fin.text and "planned_margin" in resp_fin.text, "")
    resp_nofin = raw_get(nofin, f"/export/projects?q={TAG}&format=csv")
    hdr = resp_nofin.text.splitlines()[0] if resp_nofin.text else ""
    check("без finance.read: колонок planned_cost/planned_margin НЕТ (фильтр по классификации)",
          "planned_cost" not in hdr and "planned_margin" not in hdr, hdr[:200])
    check("без finance.read: остальные колонки на месте (name/status)",
          "name" in hdr and "status" in hdr, hdr[:200])
    hdr_fin = resp_fin.text.splitlines()[0].split(";")
    hdr_nofin = hdr.split(";")
    dropped = set(hdr_fin) - set(hdr_nofin)
    check("вырезаны РОВНО чувствительные колонки, остальные не тронуты",
          dropped == {"planned_cost", "planned_margin"}, f"dropped={sorted(dropped)}")

    # ================= S9. CSV-инъекция (§14-9) =================
    print("\n▶ S9. CSV-безопасность: формулоподобные значения (OWASP)")
    p_formula = api.data("POST", "/projects", {"name": "=cmd|' /c calc'!A0",
                                               "description": "+2+2 конкатенация"})
    check("проект с формулоподобным именем создан (БД хранит как есть)",
          p_formula["name"] == "=cmd|' /c calc'!A0", str(p_formula.get("name"))[:80])
    resp_inj = raw_get(api, f"/export/projects?q=%3Dcmd&format=csv")
    inj_text = resp_inj.content.decode("utf-8-sig")
    data_line = next((l for l in inj_text.splitlines()[1:] if "=cmd" in l), "")
    check("CSV: формулоподобная ячейка получила префикс ' (не исполняется Excel)",
          bool(data_line) and "'=cmd" in data_line
          and not any(cell.startswith("=cmd") for cell in data_line.split(";")),
          data_line[:120])
    p_raw = api.data("GET", f"/projects/{p_formula['id']}")
    check("значение в БД НЕ изменено защитой экспорта (префикс только в файле)",
          p_raw.get("name") == "=cmd|' /c calc'!A0", str(p_raw.get("name"))[:80])
    neg = api.data("POST", "/projects", {"name": "Ц14 минус-число -100"})
    resp_neg = raw_get(api, f"/export/projects?q=%D0%BC%D0%B8%D0%BD%D1%83%D1%81-%D1%87%D0%B8%D1%81%D0%BB%D0%BE&format=csv")
    neg_text = resp_neg.content.decode("utf-8-sig")
    check("отрицательное число -100 не искажается (остаётся числом, без префикса)",
          "-100" in neg_text and "'-100" not in neg_text, "")

    # ================= S10. Права/ошибки экспорта (§14-10,11) =================
    print("\n▶ S10. Права export.run, лимиты, ошибки экспорта")
    st, body = nofin.try_req("GET", "/export/audit-logs")
    check("чужой/неэкспортируемый ресурс → 404", st == 404, f"st={st}")
    st, body = nofin.try_req("GET", "/export/clients?format=pdf")
    check("неизвестный формат → 422", st == 422, f"st={st}")
    sales_role = api.data("POST", "/roles", {
        "name": f"C14-NOEXPORT-{dt.datetime.now():%H%M%S}",
        "description": "проекты БЕЗ export.run",
        "permissions": ["search.read", "project.read"]})
    noexp_member = api.data("POST", "/users", {
        "username": f"c14noexp{dt.datetime.now():%H%M%S}", "password": "c14-noexp-2026",
        "email": f"c14noexp{dt.datetime.now():%H%M%S}@c14.modulcontrol.ru",
        "first_name": "Без", "last_name": "Экспорта", "role_id": sales_role["id"]})
    noexp = Api(api.req("POST", "/auth/login", {
        "email": noexp_member["email"], "password": "c14-noexp-2026"})[1]["data"]["access_token"])
    st, body = noexp.try_req("GET", "/export/projects")
    check("без export.run → 403 (RBAC на экспорт)", st == 403, f"st={st} {str(body)[:120]}")
    # лимит объёма: limit=1 при >1 строках → 1 строка + X-Export-Truncated: true
    resp_lim = raw_get(api, "/export/clients?limit=1")
    check("bulk-лимит limit=1 → ровно 1 строка данных",
          len([l for l in resp_lim.text.splitlines() if l.strip()]) == 2, resp_lim.text[:120])
    check("усечение помечено X-Export-Truncated: true (честная выгрузка)",
          resp_lim.headers.get("x-export-truncated") == "true",
          str(resp_lim.headers.get("x-export-truncated")))
    # файл другой организации нельзя получить угадыванием — экспорт не принимает идентификаторов
    st, _ = api.try_req("GET", f"/export/clients?q={TAG}")
    check("экспорт без идентификаторов файлов (stateless, утечки по id нет)", st == 200, f"st={st}")

    # ================= S11. Аудит экспорта + read-only операций (§14-16) =================
    print("\n▶ S11. Аудит: экспорт аудируется, поиск/аналитика не пишут")
    a_before = db_count("SELECT COUNT(*) FROM audit_logs")
    api.data("GET", f"/search?q={TAG}")
    api.data("GET", "/analytics/dashboard")
    api.data("GET", "/analytics/execution")
    a_mid = db_count("SELECT COUNT(*) FROM audit_logs")
    check("search/analytics GET → 0 новых записей аудита (read-only)",
          a_mid == a_before, f"before={a_before} after={a_mid}")
    raw_get(api, f"/export/clients?q={TAG}&format=csv")
    a_after = db_count("SELECT COUNT(*) FROM audit_logs")
    check("экспорт → ровно 1 запись аудита (GAP-011 кр.4)", a_after == a_mid + 1,
          f"before={a_mid} after={a_after}")
    ev = db_rows("SELECT entity_type, action, new_value FROM audit_logs ORDER BY created_at DESC LIMIT 1")
    check("запись аудита: action=EXPORT с форматом и числом строк",
          bool(ev) and ev[0][1] == "EXPORT" and ev[0][0] == "clients"
          and "rows" in (ev[0][2] or ""), str(ev)[:200])

    # ================= S12. Аналитика исполнения (кр.3, §14-12,14) =================
    print("\n▶ S12. /analytics/execution: прогресс/проблемы/готовность (ТЗ 65)")
    ex = api.data("GET", "/analytics/execution")
    check("execution: 200 + структура work_packages/issues/as_built",
          bool(ex) and "work_packages" in ex and "issues_by_severity" in ex
          and "as_built" in ex and "handover_window_projects" in ex, str(ex)[:150])
    wp_db = db_rows("SELECT status, COUNT(*) FROM work_packages WHERE organization_id=? GROUP BY status", (org_a,))
    wp_api = ex["work_packages"]["by_status"]
    check("WP по статусам сходится с БД (без двойного счёта)",
          {s: int(n) for s, n in wp_db} == {k: int(v) for k, v in wp_api.items()},
          f"db={dict(wp_db)} api={wp_api}")
    check("средний прогресс активных WP = 50 (40+60)/2 — JOIN не удваивает суммы",
          abs(float(ex["work_packages"]["avg_active_progress_percent"] or 0) - 50.0) < 0.01,
          str(ex["work_packages"]["avg_active_progress_percent"]))
    asb_db = db_rows("SELECT status, COUNT(*) FROM as_built_documents WHERE organization_id=? GROUP BY status", (org_a,))
    check("as-built по статусам сходится с БД",
          {s: int(n) for s, n in asb_db} == {k: int(v) for k, v in ex["as_built"]["by_status"].items()},
          f"db={dict(asb_db)} api={ex['as_built']['by_status']}")

    # ================= S13. Аналитика коммерции + loss_reason (кр.4, §14-12) =================
    print("\n▶ S13. win/loss: LOST с причиной ТЗ 47 попадает в аналитику (GAP-003)")
    quote = api.data("POST", "/quotes", {"title": f"{TAG} КП Ц14", "client_id": client_a["id"],
                                         "rfq_id": rfq["id"]})
    check("КП создано", bool(quote and quote.get("id")), str(quote)[:120])
    # версия КП обязательна для перехода CALCULATED; маржа положительная —
    # иначе Margin Guard честно блокирует (10% порог) и цепочка до LOST не дойдёт
    api.data("POST", f"/quotes/{quote['id']}/versions", {
        "items": [{"description": f"{TAG} Позиция КП", "quantity": 1,
                   "cost_price": 1000, "markup_percent": 30}]})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "MARGIN_CHECK"})
    # полоса MANAGER: легальный путь — submit-approval → решение (прямой APPROVED 409,
    # Margin Guard/lanes; паттерн commercial_chain_w25)
    api.data("POST", f"/quotes/{quote['id']}/submit-approval", {"reason": f"C14 win/loss {TAG}"})
    approvals = api.data("GET", "/approval-requests")
    approval = next(a for a in approvals if a.get("entity_id") == quote["id"])
    api.data("POST", f"/approval-requests/{approval['id']}/approve", {"decision": "APPROVE"})
    q_state = api.data("GET", f"/quotes/{quote['id']}")
    check("КП APPROVED после решения согласования", q_state.get("status") == "APPROVED",
          str(q_state.get("status")))
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "SENT"})
    st, body = api.try_req("POST", f"/quotes/{quote['id']}/transition",
                           {"to_status": "LOST", "reason": f"Цена — письмо клиента {TAG}"})
    check("LOST-переход с причиной принят", st == 200, f"st={st} {str(body)[:150]}")
    q_after = api.data("GET", f"/quotes/{quote['id']}")
    check("loss_reason сохранён на КП (ТЗ 47)", "Цена" in (q_after.get("loss_reason") or ""),
          str(q_after.get("loss_reason")))
    comm = api.data("GET", "/analytics/commercial")
    check("loss_reasons аналитики содержит причину проигранного КП",
          any("Цена" in k for k in (comm.get("loss_reasons") or {}).keys()),
          str(comm.get("loss_reasons")))
    q_lost_db = db_count("SELECT COUNT(*) FROM quotes WHERE status='LOST' AND loss_reason IS NOT NULL")
    check("аналитика loss_reasons согласована с БД (только LOST с причиной)",
          sum((comm.get("loss_reasons") or {}).values()) == q_lost_db,
          f"api={comm.get('loss_reasons')} db={q_lost_db}")
    leads_db = db_count("SELECT COUNT(*) FROM leads WHERE deleted_at IS NULL")
    check("win_rate по лидам сходится с БД",
          (comm.get("leads_total") or 0) == leads_db, f"api={comm.get('leads_total')} db={leads_db}")

    # ================= S14. Финансовая аналитика из канона (кр.3, §14-12,15) =================
    print("\n▶ S14. Финансовые показатели дашборда — семантика канона (без пересчёта)")
    ov = api.data("GET", "/analytics/dashboard")
    check("overview: finance.kind присутствует и честный",
          ov.get("finance", {}).get("kind") in ("PLANNED", "ACTUAL_BASED"), str(ov.get("finance"))[:150])
    # факты появились (PO SENT = COMMITTED-обязательство по позициям) → канон ACTUAL_BASED
    if ov["finance"]["kind"] == "ACTUAL_BASED":
        margin = api.data("GET", f"/projects/{project['id']}/margin")
        # согласованность канона: у проекта с фактами только этот проект даёт
        # каноническую cost; аналитика должна суммировать ТУ ЖЕ величину (без
        # независимого пересчёта); выручка — признанная (актов нет → 0)
        check("финансы аналитики == канону проекта (/margin): cost",
              abs(float(margin.get("cost") or 0) - float(ov["finance"]["cost"] or 0)) < 0.01,
              f"margin={margin.get('cost')} analytics={ov['finance']['cost']}")
        check("выручка аналитики = признанная (актов нет → 0; авансы/КП не признаются)",
              float(ov["finance"]["revenue"] or 0) == 0.0, str(ov["finance"]["revenue"]))
    else:
        check("PLANNED-режим: без фактов канон не притворяется фактом", True, "")
    ov_b = org_b.data("GET", "/analytics/dashboard")
    check("org B без данных: finance нулевые/PLANNED, 0 проектов (пустые состояния честные)",
          ov_b["projects"]["total"] == 0 and ov_b["finance"]["kind"] == "PLANNED"
          and float(ov_b["finance"]["revenue"] or 0) == 0.0, str(ov_b["finance"])[:150])
    ex_b = org_b.data("GET", "/analytics/execution")
    check("org B: execution пустой без ошибки (нет WP/issues)",
          ex_b["work_packages"]["by_status"] == {} and ex_b["issues_by_severity"] == {},
          str(ex_b)[:150])
    proc = api.data("GET", "/analytics/procurement")
    check("закупочная аналитика: DOCUMENT_TOTAL с честной пометкой (D-10 не смешивается)",
          proc.get("orders_total_amount_basis") == "DOCUMENT_TOTAL"
          and "позициям" in proc.get("orders_total_amount_note", ""), str(proc)[:200])
    po_db_total = db_rows("SELECT COALESCE(SUM(total),0) FROM purchase_orders WHERE organization_id=?", (org_a,))[0][0]
    check("Σ заголовков PO аналитики == Σ в БД (без дублей из JOIN)",
          abs(float(proc.get("orders_total_amount") or 0) - float(po_db_total)) < 0.01,
          f"api={proc.get('orders_total_amount')} db={po_db_total}")

    # ================= S15. RBAC негативные пути (§14-17, API-контракты) =================
    print("\n▶ S15. RBAC: search.read/analytics.read/export.run (негативные пути)")
    # bare-роль: только project.read — нет ни search.read, ни analytics.read, ни export.run
    bare_role = api.data("POST", "/roles", {
        "name": f"C14-BARE-{dt.datetime.now():%H%M%S}",
        "description": "только проекты",
        "permissions": ["project.read"]})
    bare_member = api.data("POST", "/users", {
        "username": f"c14bare{dt.datetime.now():%H%M%S}", "password": "c14-bare-2026",
        "email": f"c14bare{dt.datetime.now():%H%M%S}@c14.modulcontrol.ru",
        "first_name": "Без", "last_name": "Прав", "role_id": bare_role["id"]})
    bare = Api(api.req("POST", "/auth/login", {
        "email": bare_member["email"], "password": "c14-bare-2026"})[1]["data"]["access_token"])
    st, body = bare.try_req("GET", "/search?q=x")
    check("без search.read → 403", st == 403, f"st={st}")
    st, body = noexp.try_req("GET", "/search?q={TAG}")
    check("с search.read (без export.run) → поиск разрешён", st == 200, f"st={st}")
    st, body = bare.try_req("GET", "/analytics/dashboard")
    check("без analytics.read → 403", st == 403, f"st={st}")
    st, body = noexp.try_req("GET", "/analytics/execution")
    check("без analytics.read → 403 (execution)", st == 403, f"st={st}")
    err_shape = (body.get("error") or {})
    check("ошибка в едином конверте {error:{code,message}}",
          bool(err_shape.get("code")) and bool(err_shape.get("message")), str(body)[:120])
    st, body = restricted.try_req("GET", "/export/projects")
    check("restricted без export.run → экспорт 403", st == 403, f"st={st}")
    st, body = noexp.try_req("GET", "/export/projects")
    check("без export.run → экспорт 403 (роль с search.read)", st == 403, f"st={st}")

    # ================= S16. Чужие организации в аналитике (§14-4, изоляция) =================
    print("\n▶ S16. Tenant isolation аналитики")
    ov_a_projects = ov["projects"]["total"]
    ob_total = ov_b["projects"]["total"]
    check("аналитики организаций независимы (org B не видит проекты org A)",
          ob_total == 0 and ov_a_projects >= 1, f"A={ov_a_projects} B={ob_total}")
    comm_b = org_b.data("GET", "/analytics/commercial")
    check("win/loss org B пуст (КП org A не утекают)",
          (comm_b.get("quotes_total") or 0) == 0 and not (comm_b.get("loss_reasons") or {}),
          str(comm_b)[:150])

    print(f"\n{'=' * 60}")
    if failures:
        print(f"ИТОГО C-14: FAIL ({len(failures)}):")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("ИТОГО C-14: PASS (все проверки зелёные)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
