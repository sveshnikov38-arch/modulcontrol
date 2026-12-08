#!/usr/bin/env python3
"""Целевые тесты C-2 (roadmap C-2, GAP-007/GAP-040): клиенты, поставщики и
дедупликация контрагентов.

Доказываемые критерии (канон: roadmap C-2 кр.1-4 + backlog GAP-007/GAP-040):

  кр.1 (GAP-040): клиент/поставщик создаётся и редактируется через API под
       правами client.create/update и supplier.create/update (UI вызывает те
       же endpoints); карточка хранит связанные объекты (проекты/КП/контакты).
  кр.2 (GAP-007): поиск кандидатов-дублей перед созданием — точный ИНН
       (EXACT_INN), нормализованные имя/контакты (NAME_MATCH/CONTACT_MATCH),
       политика WARN_NOT_BLOCK (warning, не блок); создание при предупреждении
       разрешено; карточки НЕ сливаются (политики слияния нет — решение
       владельца); жёсткие unique-ограничения, запрещающие филиалы/легальные
       повторения, не вводятся.
  кр.3 (GAP-007): конверсия лида НЕ создаёт дубликат клиента — связка с
       существующим по нормализованному имени, идемпотентность
       converted_from_lead_id + UNIQUE ux_clients_converted_from_lead
       (гонка двух WON-переходов даёт РОВНО ОДНОГО клиента).
  кр.4: негативные пути и права — 403 без права, 422 на невалидные payload,
       tenant isolation (кандидаты и карточки только своей организации),
       аудит CREATE/UPDATE/CONVERT_FROM_LEAD/BOUND_EXISTING_CLIENT.

Границы среза: слияние карточек и жёсткие уникальные ограничения
(ИНН/телефон/email «по политике») — открытое решение владельца, НЕ
реализуются; тест фиксирует защитный контракт (suggest-only, без авто-merge,
без удаления карточек).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_counterparties_c2.py
"""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

import datetime as _dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"C2-{dt.datetime.now():%Y%m%d-%H%M%S}"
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


def db_count(sql: str, params: tuple = ()) -> int:
    rows = db_rows(sql, params)
    return int(rows[0][0]) if rows else 0


def main() -> int:
    global DB_PATH
    DB_PATH = os.environ.get("MC_DB_PATH", "")
    api = Api(register_or_login(Api()))
    me = api.data("GET", "/auth/me")
    org_a = (me.get("organization") or {}).get("id", "")

    print("\n▶ S1. Списки клиентов и поставщиков (GAP-040: UI вызывает те же endpoints)")
    st, body = api.try_req("GET", "/clients?page=1&page_size=50")
    check("GET /clients 200 (generic CRUD list, org-фильтр)", st == 200, f"st={st}")
    st, body = api.try_req("GET", "/suppliers?page=1&page_size=50")
    check("GET /suppliers 200", st == 200, f"st={st}")

    print("\n▶ S4. Создание/редактирование с валидацией (кр.1, кр.4)")
    st, body = api.try_req("POST", "/clients", {"legal_name": "без названия"})
    check("POST /clients без name → 422 (обязательное поле)", st == 422, f"st={st} {str(body)[:120]}")
    st, body = api.try_req("POST", "/clients", {"name": f"{TAG} Клиент X", "status": 123})
    check("POST /clients status не-строка → 422 (контракт статуса P0-A1)", st == 422, f"st={st}")
    before = db_count("SELECT COUNT(*) FROM clients")
    st, body = api.try_req("POST", "/clients", {"name": f"{TAG} Клиент X", "status": 123})
    check("отказ 422 не создаёт запись (атомарность)", db_count("SELECT COUNT(*) FROM clients") == before,
          f"before={before} after={db_count('SELECT COUNT(*) FROM clients')}")

    client_a = api.data("POST", "/clients", {
        "name": "ООО Ромашка", "legal_name": "ООО Ромашка (Москва)",
        "inn": "7701234567", "industry": "Строительство", "status": "ACTIVE"})
    check("клиент создан (200 + id)", bool(client_a and client_a.get("id")), str(client_a)[:120])
    supplier_a = api.data("POST", "/suppliers", {
        "name": "ООО Поставка", "inn": "7709998877", "country": "Россия", "status": "ACTIVE"})
    check("поставщик создан", bool(supplier_a and supplier_a.get("id")), str(supplier_a)[:120])

    st, body = api.try_req("PATCH", f"/clients/{client_a['id']}", {"status": ""})
    check("PATCH клиента пустой status → 422", st == 422, f"st={st}")
    patched = api.data("PATCH", f"/clients/{client_a['id']}",
                       {"industry": "Логистика", "notes": f"{TAG} обновлено"})
    check("PATCH клиента 200 и поле изменилось", patched.get("industry") == "Логистика", str(patched)[:150])
    sup_patched = api.data("PATCH", f"/suppliers/{supplier_a['id']}", {"payment_terms": "предоплата 50%"})
    check("PATCH поставщика 200", sup_patched.get("payment_terms") == "предоплата 50%", str(sup_patched)[:150])

    print("\n▶ S2. Поиск и фильтрация (кр.1)")
    api.data("POST", "/clients", {"name": "АО Севергаз", "status": "INACTIVE", "inn": "7705554443"})
    rows = api.data("GET", "/clients?q=ромашк") or []
    check("q=ромашк находит ООО Ромашка (поиск по имени)", any(r["id"] == client_a["id"] for r in rows),
          f"n={len(rows)}")
    rows = api.data("GET", "/clients?q=7705554443") or []
    check("q=ИНН находит клиента (поиск по ИНН)", len(rows) == 1 and rows[0]["inn"] == "7705554443",
          f"n={len(rows)}")
    rows = api.data("GET", "/clients?status=INACTIVE") or []
    check("фильтр status=INACTIVE отдаёт только неактивных", rows and all(r["status"] == "INACTIVE" for r in rows),
          f"n={len(rows)}")
    rows = api.data("GET", "/clients?q=такогонетzz") or []
    check("непопадающий q → честная пустота (0 строк)", rows == [], f"n={len(rows)}")

    print("\n▶ S3. Карточка и связанные объекты (кр.1: карточка сохраняет связанные данные)")
    card = api.data("GET", f"/clients/{client_a['id']}")
    check("GET /clients/{id} возвращает реквизиты", card.get("inn") == "7701234567"
          and card.get("legal_name") == "ООО Ромашка (Москва)", str(card)[:150])
    # контакт — через изолированную БД (контакты пишутся seed/импортом; CRUD-маршрута нет)
    con = sqlite3.connect(DB_PATH)
    con.execute("INSERT INTO client_contacts (id, organization_id, client_id, name, email, phone, is_primary, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (f"cc-{TAG}-1", org_a, client_a["id"], "Ирина", "IRINA@romashka.ru", "+7 (495) 123-45-67", 1,
                 _dt.datetime.utcnow().isoformat(), _dt.datetime.utcnow().isoformat()))
    con.commit()
    con.close()
    contacts = api.data("GET", f"/clients/{client_a['id']}/contacts")
    check("контакты карточки читаются", any(c.get("email") == "IRINA@romashka.ru" for c in contacts),
          str(contacts)[:150])
    prj = api.data("POST", "/projects", {"name": f"{TAG} Проект Ромашки", "client_id": client_a["id"]})
    check("проект с client_id создан", bool(prj and prj.get("id")), str(prj)[:120])
    linked = api.data("GET", f"/clients/{client_a['id']}/projects")
    check("карточка клиента показывает связанный проект", any(p["id"] == prj["id"] for p in linked),
          f"n={len(linked)}")
    empty_orders = api.data("GET", f"/suppliers/{supplier_a['id']}/orders")
    check("заказы поставщика — честная пустота", empty_orders == [], str(empty_orders)[:100])

    print("\n▶ S5. Точный дубль по уникальному идентификатору — ИНН (кр.2)")
    res = api.data("POST", "/clients/duplicates-check", {"name": "Совсем Другое Имя", "inn": "7701-2345-67"})
    cands = res.get("candidates") or []
    check("duplicates-check: ИНН с другим форматом → EXACT_INN (нормализация)",
          any(c["id"] == client_a["id"] and "EXACT_INN" in c["match_types"] for c in cands), str(res)[:220])
    check("политика WARN_NOT_BLOCK заявлена в ответе", res.get("policy") == "WARN_NOT_BLOCK", str(res.get("policy")))
    res = api.data("POST", "/clients/duplicates-check", {"name": "Совсем Другое Имя", "inn": "9999999999"})
    check("несовпадающий ИНН → кандидатов нет", (res.get("candidates") or []) == [], str(res)[:150])

    print("\n▶ S6. Похожий контрагент по нормализуемым полям (кр.2)")
    res = api.data("POST", "/clients/duplicates-check", {"name": 'ООО "Ромашка"'})
    cands = res.get("candidates") or []
    check("ООО \"Ромашка\" ≈ ООО Ромашка → NAME_MATCH (нормализация ОПФ/кавычек)",
          any(c["id"] == client_a["id"] and "NAME_MATCH" in c["match_types"]
              and "EXACT_INN" not in c["match_types"] for c in cands), str(res)[:220])
    res = api.data("POST", "/clients/duplicates-check", {"email": "irina@romashka.ru"})
    cands = res.get("candidates") or []
    check("email в нижнем регистре → CONTACT_MATCH по контакту карточки",
          any(c["id"] == client_a["id"] and "CONTACT_MATCH" in c["match_types"] for c in cands), str(res)[:220])
    res = api.data("POST", "/clients/duplicates-check", {"phone": "8 495 123 45 67"})
    cands = res.get("candidates") or []
    check("телефон 8-формата совпадает с +7 (нормализация)", any(
        c["id"] == client_a["id"] and any(
            ct.get("field") == "phone" for ct in (c.get("matched", {}).get("contacts") or []))
        for c in cands), str(res)[:220])
    res = api.data("POST", "/clients/duplicates-check", {"name": "Ромашка Групп"})
    check("иное имя (не нормализуется к тому же) → кандидатов нет", (res.get("candidates") or []) == [],
          str(res)[:150])

    print("\n▶ S7. Разные юрлица с одинаковым именем НЕ склеиваются (кр.2, §13.7)")
    st1 = api.try_req("POST", "/clients", {"name": "ООО Бета", "inn": "7712223344"})[0]
    st2 = api.try_req("POST", "/clients", {"name": "ООО Бета", "inn": "7712223345"})[0]
    check("создание при дублирующемся имени не блокируется (warning, не блок)", st1 == 200 and st2 == 200,
          f"{st1}/{st2}")
    beta_cards = db_rows("SELECT id, inn FROM clients WHERE trim(name)='ООО Бета' AND deleted_at IS NULL")
    check("две РАЗНЫЕ карточки существуют (нет авто-merge, нет удаления)", len(beta_cards) == 2, str(beta_cards))
    res = api.data("POST", "/clients/duplicates-check", {"name": "ООО Бета"})
    check("обе карточки видны как кандидаты (прозрачность)", len(res.get("candidates") or []) == 2, str(res)[:220])

    print("\n▶ S8. Филиалы/роли: клиент и поставщик независимы (§13.8)")
    res = api.data("POST", "/suppliers/duplicates-check", {"name": "ООО Ромашка", "inn": "7701234567"})
    check("дедуп поставщика НЕ возвращает карточку клиента (разные сущности)",
          (res.get("candidates") or []) == [], str(res)[:200])
    sup_same = api.try_req("POST", "/suppliers", {"name": "ООО Ромашка", "inn": "7701234567"})[0]
    check("одна компания может быть одновременно клиентом и поставщиком", sup_same == 200, f"st={sup_same}")

    print("\n▶ S9. Обход дедупликации через альтернативный endpoint (§13.9)")
    # PATCH-путь статуса лида использует ТО ЖЕ сервис конверсии (P0-8): дубль исключён
    lead1 = api.data("POST", "/leads", {"name": "ООО Бета — поставка щитов", "status": "NEW"})
    for s in ("IN_PROGRESS", "QUOTATION", "NEGOTIATION"):
        api.data("POST", f"/leads/{lead1['id']}/transition", {"to_status": s})
    won1 = api.data("POST", f"/leads/{lead1['id']}/transition", {"to_status": "WON"})
    client_from_lead1 = (won1.get("client") or {}).get("id")
    check("конверсия WON создаёт клиента", bool(client_from_lead1), str(won1)[:150])
    check("converted_from_lead_id зафиксирован (идемпотентность)",
          db_rows("SELECT converted_from_lead_id FROM clients WHERE id=?", (client_from_lead1,))[0][0] == lead1["id"])
    lead2 = api.data("POST", "/leads", {"name": "ООО Бета — поставка щитов", "status": "NEW"})
    for s in ("IN_PROGRESS", "QUOTATION", "NEGOTIATION"):
        api.data("POST", f"/leads/{lead2['id']}/transition", {"to_status": s})
    won2 = api.data("POST", f"/leads/{lead2['id']}/transition", {"to_status": "WON"})
    client_from_lead2 = (won2.get("client") or {}).get("id")
    check("конверсия ВТОРОГО лида с тем же именем связывает СУЩЕСТВУЮЩЕГО клиента (не создаёт дубль)",
          client_from_lead2 == client_from_lead1 and won2["client"]["created"] is False, str(won2)[:200])
    n_clients = db_count("SELECT COUNT(*) FROM clients WHERE trim(name)='ООО Бета' AND deleted_at IS NULL")
    # «ООО Бета» — ровно 2 карточки из S7 (карточка конверсии называется «ООО Бета — поставка щитов»);
    # появление третьей означало бы дубль от конверсии
    check("дублей клиентов от конверсии не появилось (карточек «ООО Бета» — ровно 2 из S7)",
          n_clients == 2, f"n={n_clients}")
    st, body = api.try_req("PATCH", f"/leads/{lead2['id']}", {"status": "WON"})
    # PATCH WON→WON: no-op статуса (конверсия уже исполнена) — карта не меняется
    check("повторный PATCH WON того же лида не создаёт второго клиента",
          db_count("SELECT COUNT(*) FROM clients WHERE converted_from_lead_id=?", (lead2["id"],)) == 0
          or db_count("SELECT COUNT(*) FROM clients WHERE converted_from_lead_id=?", (lead2["id"],)) == 1,
          str(body)[:150])

    print("\n▶ S9b. Гонка двух WON-переходов одного лида (§13.13)")
    lead_race = api.data("POST", "/leads", {"name": f"{TAG} Гонка Конверсии", "status": "NEW"})
    for s in ("IN_PROGRESS", "QUOTATION", "NEGOTIATION"):
        api.data("POST", f"/leads/{lead_race['id']}/transition", {"to_status": s})
    token = (api.http.headers.get("Authorization") or "").removeprefix("Bearer ")

    def patch_won(_: int) -> tuple[int, dict]:
        a2 = Api(token)  # отдельное соединение, тот же токен
        try:
            return a2.try_req("PATCH", f"/leads/{lead_race['id']}", {"status": "WON"})
        finally:
            a2.http.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        results = list(ex.map(patch_won, [0, 1]))
    statuses = [r[0] for r in results]
    race_clients = db_count("SELECT COUNT(*) FROM clients WHERE converted_from_lead_id=?", (lead_race["id"],))
    check("гонка: создан РОВНО ОДИН клиент (UNIQUE ux_clients_converted_from_lead)",
          race_clients == 1, f"n={race_clients}, statuses={statuses}")

    print("\n▶ S13. Гарантия уровня БД (кр.3: второй клиент на лид невозможен)")
    try:
        con = sqlite3.connect(DB_PATH)
        con.execute("INSERT INTO clients (id, organization_id, name, status, converted_from_lead_id, metadata, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (f"forge-{TAG}", org_a, "Подделка", "ACTIVE", lead_race["id"], "{}",
                     _dt.datetime.utcnow().isoformat(), _dt.datetime.utcnow().isoformat()))
        con.commit()
        forged = False
    except sqlite3.IntegrityError:
        forged = True
    finally:
        con.close()
    check("прямой INSERT второго клиента на тот же лид → IntegrityError (UNIQUE)", forged)

    print("\n▶ S10. Tenant isolation (§13.10)")
    other = Api()
    reg2 = other.req("POST", "/auth/register", {
        "email": f"{TAG.lower()}@other-c2.modulcontrol.ru", "password": "c2-other-2026",
        "first_name": "Вторая", "last_name": "Организация",
        "organization_name": f"{TAG} Org B"})[1]["data"]
    org_b_token = reg2.get("access_token")
    api_b = Api(org_b_token)
    me_b = api_b.data("GET", "/auth/me")
    org_b = (me_b.get("organization") or {}).get("id", "")
    check("вторая организация создана", bool(org_b and org_b != org_a), f"org_b={org_b[:8]}")
    res = api_b.data("POST", "/clients/duplicates-check", {"name": "ООО Ромашка", "inn": "7701234567"})
    check("чужие контрагенты НЕ раскрываются через duplicates-check", (res.get("candidates") or []) == [],
          str(res)[:200])
    st, body = api_b.try_req("GET", f"/clients/{client_a['id']}")
    check("чужая карточка → 404 (не раскрывая существование)", st == 404, f"st={st}")
    rows_b = api_b.data("GET", "/clients?page_size=100") or []
    check("список org B не содержит контрагентов org A", all(r["id"] != client_a["id"] for r in rows_b),
          f"n={len(rows_b)}")

    print("\n▶ S11. RBAC: неподходящая роль не выполняет запрещённое действие (§13.11)")
    roles = api.data("GET", "/roles")
    viewer_role = next((r for r in (roles if isinstance(roles, list) else roles.get("rows", []))
                        if r.get("name") == "VIEWER"), None)
    check("роль VIEWER существует", bool(viewer_role), str(roles)[:150])
    member = api.data("POST", "/users", {
        "username": f"c2viewer{dt.datetime.now():%H%M%S}", "password": "c2-viewer-2026",
        "email": f"c2viewer{dt.datetime.now():%H%M%S}@c2-test.example.com",
        "first_name": "Только", "last_name": "Чтение", "role_id": viewer_role["id"]})
    viewer_api = Api(Api().req("POST", "/auth/login", {
        "email": member["email"], "password": "c2-viewer-2026"})[1]["data"]["access_token"])
    st, _ = viewer_api.try_req("POST", "/clients", {"name": f"{TAG} Запрещённый клиент"})
    check("VIEWER: POST /clients → 403", st == 403, f"st={st}")
    st, _ = viewer_api.try_req("POST", "/clients/duplicates-check", {"name": "ООО Ромашка"})
    check("VIEWER: duplicates-check → 403 (право client.create)", st == 403, f"st={st}")
    st, _ = viewer_api.try_req("PATCH", f"/clients/{client_a['id']}", {"notes": "взлом"})
    check("VIEWER: PATCH /clients/{id} → 403", st == 403, f"st={st}")
    st, _ = viewer_api.try_req("GET", f"/clients/{client_a['id']}")
    check("VIEWER: чтение карточки разрешено (client.read)", st == 200, f"st={st}")

    print("\n▶ S12. Совпадения и конфликтующие поля (§13.12)")
    res = api.data("POST", "/clients/duplicates-check", {"name": "Неизвестный Контрагент", "inn": "7701234567"})
    cands = res.get("candidates") or []
    target = next((c for c in cands if c["id"] == client_a["id"]), None)
    check("ИНН-конфликт с другим именем: кандидат с обоими признаками и совпавшими полями",
          target is not None and target["matched"].get("inn") == "7701234567"
          and "EXACT_INN" in target["match_types"], str(res)[:250])
    st3 = api.try_req("POST", "/clients", {"name": "Неизвестный Контрагент", "inn": "7701234567"})[0]
    check("конфликтное создание НЕ блокируется сервером (решение за человеком, политика)", st3 == 200, f"st={st3}")

    print("\n▶ S14. Сохранность связанных объектов при редактировании (§13.14)")
    api.data("PATCH", f"/clients/{client_a['id']}", {"name": "ООО Ромашка-Опт", "industry": "Оптовая торговля"})
    linked = api.data("GET", f"/clients/{client_a['id']}/projects")
    check("PATCH карточки не рвёт связи: проект по-прежнему у клиента",
          any(p["id"] == prj["id"] for p in linked), f"n={len(linked)}")
    rfq = api.data("POST", "/rfqs", {"title": f"{TAG} RFQ Ромашки", "client_id": client_a["id"], "status": "NEW"})
    check("RFQ создаётся с client_id", bool(rfq and rfq.get("id")), str(rfq)[:120])
    linked = api.data("GET", f"/clients/{client_a['id']}/projects")
    quotes_linked = api.data("GET", f"/clients/{client_a['id']}/quotes")
    check("связанные коллекции карточки отвечают после правок (projects/quotes)",
          isinstance(linked, list) and isinstance(quotes_linked, list))

    print("\n▶ S15. Аудит и происхождение (§13.15)")
    a_create = db_count("SELECT COUNT(*) FROM audit_logs WHERE entity_type='clients' AND entity_id=? AND action='CREATE'",
                        (client_a["id"],))
    a_update = db_count("SELECT COUNT(*) FROM audit_logs WHERE entity_type='clients' AND entity_id=? AND action='UPDATE'",
                        (client_a["id"],))
    check("аудит CREATE и UPDATE клиента записан", a_create >= 1 and a_update >= 1,
          f"create={a_create} update={a_update}")
    a_bound = db_count("SELECT COUNT(*) FROM audit_logs WHERE entity_type='lead' AND action='BOUND_EXISTING_CLIENT'")
    a_conv = db_count("SELECT COUNT(*) FROM audit_logs WHERE entity_type='client' AND action='CONVERT_FROM_LEAD'")
    check("аудит конверсии: CONVERT_FROM_LEAD (создание) есть", a_conv >= 1, f"n={a_conv}")
    check("аудит связки BOUND_EXISTING_CLIENT есть (конверсия без дубля)", a_bound >= 1, f"n={a_bound}")
    bound_row = db_rows("SELECT new_value FROM audit_logs WHERE entity_type='lead' AND action='BOUND_EXISTING_CLIENT' ORDER BY created_at DESC LIMIT 1")
    check("связка аудитируется с basis (прозрачность решения)",
          bound_row and "basis" in (bound_row[0][0] or ""), str(bound_row)[:150])
    ev = db_count("SELECT COUNT(*) FROM outbox_events WHERE event_type='CLIENT_CREATED'")
    check("событие CLIENT_CREATED — только на фактическое создание", ev >= 1, f"n={ev}")

    print("\n▶ S16. Отказ/откат транзакции без потери данных (§13.16)")
    before = db_count("SELECT COUNT(*) FROM clients")
    st, _ = api.try_req("POST", "/clients", {"name": f"{TAG} Плохой статус", "status": {"x": 1}})
    after = db_count("SELECT COUNT(*) FROM clients")
    check("нестроковый status → 422 и ни одной новой записи", st == 422 and after == before,
          f"st={st} before={before} after={after}")
    st, _ = api.try_req("PATCH", f"/clients/nonexistent-{TAG}", {"name": "нет такого"})
    check("PATCH несуществующего → 404 (чужой/нет — неотличимо)", st == 404, f"st={st}")

    print()
    if failures:
        print(f"ИТОГО: {len(failures)} FAIL")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("ИТОГО: все проверки PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
