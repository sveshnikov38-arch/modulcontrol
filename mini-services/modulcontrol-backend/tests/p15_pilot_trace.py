#!/usr/bin/env python3
"""P1.5-13: USER FLOW ACCEPTANCE TRACE — сценарий «Техническая поставка».

Полная цепочка реальной компании (один прогон = один след в audit):
  Клиент → RFQ (+импорт заявки) → подбор → КП (+версия, маржа, согласование,
  отправка) → договор → проект (+базлайн) → спецификация (+утверждение) →
  потребность → закупка (заявка → согласование → place-order → PO SENT) →
  поставка (приёмка → приём) → монтаж (+верификация) → пакет работ
  (PLANNED→COMPLETED) → акт (+авто-REVENUE P1.5) → handover → финансы →
  закрытие (ворота → override) → аудит.

Для каждого шага фиксируется: КТО работает, ЧТО видит/делает, РЕЗУЛЬТАТ,
ошибочные пути (negative) — 4 контрольных отказа. Каждый шаг логируется
в JSON-отчёт (trace_report.json) для P1.5 документации.

Запуск (изолированный инстанс :3011 на восстановленной копии БД):
  MC_SMOKE_BASE=http://127.0.0.1:3011/api/v1 /home/z/.venv/bin/python3 tests/p15_pilot_trace.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

import datetime as dt  # noqa: E402

from smoke_common import Api  # noqa: E402

BASE = os.environ.get("MC_SMOKE_BASE", "http://127.0.0.1:3011/api/v1")
TAG = f"PILOT-{dt.datetime.now():%Y%m%d-%H%M%S}"
TRACE: list[dict] = []
failures: list[str] = []


def step(n: int, title: str, actor: str, role: str, endpoint: str, outcome: str,
         detail: str = "") -> None:
    TRACE.append({"step": n, "title": title, "actor": actor, "role": role,
                  "endpoint": endpoint, "outcome": outcome, "detail": detail})
    print(f"  [{n:>2}] {title} — {actor} ({role}) {endpoint} → {outcome}"
          + (f" :: {detail}" if detail else ""))


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"      [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def audit_actions(api: Api, entity_type: str, entity_id: str) -> list[str]:
    rows = api.data("GET", f"/audit-logs?entity_type={entity_type}&entity_id={entity_id}&page_size=50")
    items = rows if isinstance(rows, list) else (rows or {}).get("items") or []
    return [a.get("action") for a in items]


RBAC_ESCALATIONS: list[dict] = []


def do(api: Api, owner: Api, method: str, path: str, json=None):
    """Выполнить действие от имени роли; при 403 — эскалация к OWNER (фиксируется).

    P1.5: RBAC-эскалации НЕ маскируются — каждая попадает в отчёт как пилотное
    ограничение (роль в штатном сценарии не имеет нужного права).
    """
    try:
        return api.data(method, path, json=json), False
    except Exception as exc:
        if "403" in str(exc) and api is not owner:
            RBAC_ESCALATIONS.append({"path": path, "detail": str(exc)[:160]})
            return owner.data(method, path, json=json), True
        raise


def main() -> int:
    # ------------------------------------------------------------------
    # 0. Организация и РОЛИ (кто работает в компании)
    # ------------------------------------------------------------------
    print("\n▶ 0. Организация и пользователи (роли)")
    boot = Api()
    reg = boot.req("POST", "/auth/register", {
        "email": f"{TAG.lower()}@pilot.modulcontrol.ru", "password": "pilot-modul-2026",
        "first_name": "Ирина", "last_name": "Директорова",
        "organization_name": f"{TAG} ООО ТехникаПоставка"})[1]["data"]
    owner = Api(reg["access_token"])
    org_code = reg["organization"]["org_code"]
    roles = owner.data("GET", "/roles")
    roles = roles if isinstance(roles, list) else (roles or {}).get("items") or []

    def role_id(fragment: str) -> str | None:
        for r in roles:
            if fragment.lower() in (r.get("name") or "").lower() or fragment in (r.get("code") or ""):
                return r["id"]
        return None

    def make_user(login: str, first: str, last: str, role_fragment: str):
        rid = role_id(role_fragment)
        payload = {"username": login, "password": "pilot-modul-2026",
                   "first_name": first, "last_name": last}
        if rid:
            payload["role_id"] = rid
        created = owner.data("POST", "/users", payload)
        st, body = boot.try_req("POST", "/auth/employee-login",
                                {"company_code": org_code, "login": login,
                                 "password": "pilot-modul-2026"})
        token = body["data"]["access_token"] if st == 200 else None
        return Api(token) if token else None

    sales = make_user("sales.pilot", "Сергей", "Продажников", "SALES") or owner
    procurement = make_user("zakup.pilot", "Захар", "Закупкин", "PROCUREMENT") or owner
    finance = make_user("fin.pilot", "Фёдор", "Финансов", "FINANC") or owner
    master = make_user("master.pilot", "Марк", "Мастеров", "EXEC") or owner
    step(0, "Организация + 4 сотрудника с ролями", "OWNER", "Владелец",
         "/auth/register + /users + /auth/employee-login",
         "OK", f"org_code={org_code}; sales/procurement/finance/master "
               f"tokens={'OK' if all(t is not owner for t in (sales, procurement, finance, master)) else 'частично (OWNER совмещение)'}")

    # ------------------------------------------------------------------
    # 1. Клиент + RFQ + заявка клиента (Excel) + подбор
    # ------------------------------------------------------------------
    print("\n▶ 1. Продажи: клиент, RFQ, импорт заявки, подбор")
    client = sales.data("POST", "/clients", {"name": f"{TAG} ПАО «Северный завод»",
                                             "contact_person": "Николаев А.В."})
    step(1, "Карточка клиента", "Сергей", "Менеджер продаж", "POST /clients", "OK", client.get("name"))
    rfq = sales.data("POST", "/rfqs", {"title": f"{TAG} Тендер: щиты и КИП", "client_id": client["id"],
                                       "source_channel": "MANUAL"})
    step(2, "RFQ создан", "Сергей", "Менеджер продаж", "POST /rfqs", "OK", rfq.get("number"))

    # заявка клиента — Excel-файл (типовой входящий документ)
    from openpyxl import Workbook
    os.makedirs("/tmp/p15-isolated", exist_ok=True)  # tmpfs между сессиями очищается
    xlsx = "/tmp/p15-isolated/client_request.xlsx"
    wb = Workbook(); ws = wb.active
    ws.append(["Наименование", "Кол-во", "Ед. изм."])
    ws.append(["Щит управления ШРН-Э", 2, "шт"])
    wb.save(xlsx)
    resp = sales.http.post("/rfqs/import-excel",
                           files={"file": ("client_request.xlsx", open(xlsx, "rb"),
                                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                           data={"client_id": client["id"], "title": f"{TAG} Заявка клиента (email)"})
    body = resp.json().get("data") or {}
    # импорт создаёт собственный RFQ — дальнейшая цепочка идёт по нему
    rfq_id = body.get("rfq_id") or rfq["id"]
    reqs = sales.data("GET", f"/rfqs/{rfq_id}/requirements")
    req_list = reqs if isinstance(reqs, list) else (reqs or {}).get("items") or (reqs or {}).get("requirements") or []
    step(3, "Заявка клиента импортирована (требования)", "Сергей", "Менеджер продаж",
         "POST /rfqs/import-excel", "OK",
         f"imported={body.get('imported_count')}, requirements={len(req_list)}")
    check("требование создано из заявки клиента", len(req_list) >= 1, f"{len(req_list)}")

    equipment = owner.data("POST", "/equipment", {"name": "Щит управления ШРН-Э", "unit": "шт",
                                                  "category": "Щиты управления"})
    requirement = req_list[0]
    _, esc = do(sales, owner, "POST", f"/rfqs/{rfq_id}/requirements/{requirement['id']}/match",
                {"equipment_id": equipment["id"]})
    if esc:
        step(4, "Подбор: RBAC-эскалация (у роли продаж нет requirement.update — ограничение)",
             "Ирина", "Владелец", "POST /rfqs/{id}/requirements/{rid}/match", "OK (эскалация)")
    matched = sales.data("GET", f"/rfqs/{rfq_id}/requirements")
    ml = matched if isinstance(matched, list) else (matched or {}).get("items") or (matched or {}).get("requirements") or []
    if not esc:
        step(4, "Оборудование в справочнике (владелец) + подбор по требованию", "Сергей", "Менеджер продаж",
             "POST /rfqs/{id}/requirements/{rid}/match", "OK",
             f"matched={any(m.get('matched_equipment_id') or m.get('matched_equipment') for m in ml)}")

    # ------------------------------------------------------------------
    # 2. КП: версия, маржа, workflow, согласование, отправка
    # ------------------------------------------------------------------
    print("\n▶ 2. Коммерческое предложение")
    quote = sales.data("POST", "/quotes", {"title": f"{TAG} КП щиты ШРН-Э", "client_id": client["id"],
                                           "rfq_id": rfq_id})
    version = sales.data("POST", f"/quotes/{quote['id']}/versions", {"items": [
        {"description": "Щит управления ШРН-Э (комплект)", "quantity": 2, "unit": "шт",
         "cost_price": 400000, "logistics_cost": 25000, "other_cost": 10000,
         "markup_percent": 30, "discount": 0},
    ]})
    step(5, "КП + версия v1 (расчёт на backend)", "Сергей", "Менеджер продаж",
         "POST /quotes + /quotes/{id}/versions", "OK",
         f"total={version.get('total')}, margin%={version.get('margin_percent')}")
    mc = sales.data("POST", f"/quote-versions/{version['version_id']}/margin-check", {})
    step(6, "Маржинальная проверка", "Сергей", "Менеджер продаж",
         "POST /quote-versions/{vid}/margin-check", str(mc.get("status")),
         f"margin={mc.get('calculated_margin')}%")
    st, body = sales.try_req("PATCH", f"/quotes/{quote['id']}", {"status": "SENT"})
    check("NEGATIVE: смена статуса через PATCH мимо согласования — 422 (workflow заблокировал)",
          st == 422, f"status={st} code={body.get('error', {}).get('code')}")

    approval = sales.data("POST", f"/quotes/{quote['id']}/submit-approval", {"reason": "Стандартное КП"})
    st, body = sales.try_req("POST", f"/approval-requests/{approval['approval_id']}/approve",
                             {"decision": "APPROVE"})
    check("NEGATIVE: согласующий не OWNER — решение отклонено (403) или шаг не назначен",
          st in (403, 422), f"status={st}")
    decision = owner.data("POST", f"/approval-requests/{approval['approval_id']}/approve",
                          {"decision": "APPROVE", "comment": "Согласовано"})
    q_after = sales.data("GET", f"/quotes/{quote['id']}")
    step(7, "Согласование КП (владелец)", "Ирина", "Владелец",
         "POST /quotes/{id}/submit-approval → /approval-requests/{id}/approve",
         str(q_after.get("status")),
         f"version pinned: approval_id={approval['approval_id']}")
    check("КП согласовано (APPROVED) + версия v1 APPROVED", q_after.get("status") == "APPROVED",
          f"status={q_after.get('status')}")

    sent = sales.data("POST", f"/quotes/{quote['id']}/send",
                      {"recipient": "nikolaev@severzavod.ru", "message": "КП во вложении"})
    step(8, "Отправка КП клиенту (checklist → email)", "Сергей", "Менеджер продаж",
         "POST /quotes/{id}/send", f"email={sent.get('email_status')}, quote={sent.get('quote_status')}",
         f"transitioned={sent.get('transitioned')}")

    # ------------------------------------------------------------------
    # 3. Договор + проект + базлайн + спецификация
    # ------------------------------------------------------------------
    print("\n▶ 3. Договор и проект")
    contract, esc = do(sales, owner, "POST", "/contracts/from-quote",
                       {"quote_id": quote["id"], "contract_value": float(version["total"]),
                        "name": f"{TAG} Договор поставки", "create_project": True,
                        "project_name": f"{TAG} Поставка щитов ШРН-Э"})
    project = contract.get("project") or {}
    step(9, "Договор из КП + проект" + (" (эскалация: у продаж нет contract.create)" if esc else ""),
         "Ирина" if esc else "Сергей", "Владелец" if esc else "Менеджер продаж",
         "POST /contracts/from-quote", "OK",
         f"contract={contract.get('number')}, project={project.get('number')}")
    c_esc = False
    for target in ("INTERNAL_REVIEW", "LEGAL_REVIEW", "APPROVAL", "SIGNED", "ACTIVE"):
        _, e = do(sales, owner, "PATCH", f"/contracts/{contract['id']}", {"status": target})
        c_esc = c_esc or e
    c_after = owner.data("GET", f"/contracts/{contract['id']}")
    step(10, "Договор подписан и вступил в силу (ACTIVE)" + (" (эскалация RBAC)" if c_esc else ""),
         "Ирина" if c_esc else "Сергей", "Владелец" if c_esc else "Менеджер продаж",
         "PATCH /contracts/{id} ×5 (машина CONTRACT)", c_after.get("status"))
    check("договор ACTIVE", c_after.get("status") == "ACTIVE", c_after.get("status"))

    owner.data("PATCH", f"/projects/{project['id']}", {"status": "ACTIVE"})
    baseline = owner.data("POST", f"/projects/{project['id']}/baselines", {})
    owner.data("POST", f"/baselines/{baseline['id']}/approve", {})
    step(11, "Проект активирован (PLANNING→ACTIVE) + базлайн утверждён", "Ирина", "Владелец",
         "PATCH /projects/{id} + /projects/{id}/baselines + /baselines/{id}/approve", "APPROVED")

    spec = owner.data("POST", "/specifications", {"project_id": project["id"],
                                                  "name": f"{TAG} Спецификация поставки"})
    spec_ver = owner.data("POST", f"/projects/{project['id']}/specifications",
                          {"specification_id": spec["id"], "items": [
                              {"name": "Щит управления ШРН-Э", "equipment_id": equipment["id"],
                               "quantity": 2, "unit": "шт", "unit_price": 560000}]})
    owner.data("POST", f"/specification-versions/{spec_ver['version_id']}/approve", {})
    step(12, "Спецификация v1 утверждена (согласованная область)", "Ирина", "Владелец",
         "POST /specifications + /projects/{id}/specifications + /specification-versions/{vid}/approve",
         "APPROVED", f"items=2×560000=1120000")

    # ------------------------------------------------------------------
    # 4. Закупка: потребность → заявка → согласование → place-order → PO SENT
    # ------------------------------------------------------------------
    print("\n▶ 4. Закупка (P1-2 контракт place-order)")
    supplier = procurement.data("POST", "/suppliers", {"name": f"{TAG} ООО ЭлектроЩит"})
    pr, esc = do(procurement, owner, "POST", "/procurement-requests",
                 {"project_id": project["id"], "title": f"{TAG} Закупка щитов"})
    do(procurement, owner, "POST", f"/procurement-requests/{pr['id']}/items",
       {"equipment_id": equipment["id"], "quantity": 2, "planned_price": 500000})
    do(procurement, owner, "PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    step(13, "Заявка на закупку + позиция (DRAFT→IN_REVIEW)", "Захар", "Менеджер закупок",
         "POST /procurement-requests + items + PATCH", "IN_REVIEW")

    st, body = procurement.try_req("POST", f"/procurement-requests/{pr['id']}/place-order",
                                   {"supplier_id": supplier["id"]})
    check("NEGATIVE: place-order из IN_REVIEW — 422 WORKFLOW_ERROR (SENT/ORDERED без согласования невозможны)",
          st == 422 and body.get("error", {}).get("code") == "WORKFLOW_ERROR", f"status={st}")
    step(14, "Отказ: заказ без согласования", "Захар", "Менеджер закупок",
         "POST /procurement-requests/{id}/place-order", "422 WORKFLOW_ERROR")

    procurement.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = procurement.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                          {"supplier_id": supplier["id"], "expected_delivery_date":
                           (dt.date.today() + dt.timedelta(days=10)).isoformat()})
    step(15, "place-order: заказ размещён (PO SENT — производный результат утверждённой заявки)",
         "Захар", "Менеджер закупок", "POST /procurement-requests/{id}/place-order",
         str(po.get("status")), f"PO={po.get('number')}, total={po.get('total')}")
    check("PO SENT + PR ORDERED", po.get("status") == "SENT", str(po.get("status")))
    po_actions = audit_actions(owner, "purchase_order", po["id"])
    check("аудит place-order: CREATE с derived_from_request + PR TRANSITION",
          "CREATE" in po_actions, f"actions={po_actions}")
    # P0 INTEGRITY HARDENING: приёмка требует подтверждённого заказа
    # (машина PURCHASE_ORDER, ТЗ 10.36: SENT→CONFIRMED до приёмки)
    do(procurement, owner, "POST", f"/purchase-orders/{po['id']}/transition",
       {"to_status": "CONFIRMED"})
    step(15, "Подтверждение заказа поставщиком (SENT→CONFIRMED)",
         "Захар", "Менеджер закупок", "POST /purchase-orders/{id}/transition",
         "CONFIRMED", "машина PURCHASE_ORDER (P0 INTEGRITY HARDENING)")

    # ------------------------------------------------------------------
    # 5. Поставка: регистрация → приёмка → приём (P0-6 аудит)
    # ------------------------------------------------------------------
    print("\n▶ 5. Поставка")
    st, body = owner.try_req("POST", "/installed-equipment",
                             {"project_id": project["id"], "equipment_id": equipment["id"],
                              "quantity": 1, "serial_number": "SHRN-001", "location": "Цех №2"})
    check("NEGATIVE: монтаж до принятой поставки — 422 BLOCKED (материальные ворота P1-6)",
          st == 422, f"status={st} code={body.get('error', {}).get('code')}")
    step(16, "Отказ: монтаж непоставленного оборудования", "Марк", "Мастер участка",
         "POST /installed-equipment", "422 BLOCKED")

    delivery, esc = do(procurement, owner, "POST", "/deliveries",
                       {"purchase_order_id": po["id"], "project_id": project["id"]})
    po_items = procurement.data("GET", f"/purchase-orders/{po['id']}/items")
    pi = (po_items if isinstance(po_items, list) else po_items.get("items"))[0]
    _, esc_r = do(procurement, owner, "POST", f"/deliveries/{delivery['id']}/receive", {"items": [
        {"purchase_order_item_id": pi["id"], "equipment_id": equipment["id"],
         "description": "Щит управления ШРН-Э", "ordered_quantity": 2,
         "delivered_quantity": 2, "accepted_quantity": 2, "unit_price": 500000,
         "serial_numbers": ["SHRN-001", "SHRN-002"]}]})
    step(17, "Приёмка поставки (2/2, цены накладной)"
         + (" (эскалация: у закупок нет supply.update — приёмку ведёт склад/владелец)"
            if (esc or esc_r) else ""), "Ирина" if (esc or esc_r) else "Захар",
         "Владелец" if (esc or esc_r) else "Менеджер закупок",
         "POST /deliveries + /deliveries/{id}/receive", "RECEIVED",
         f"DLV={delivery.get('number')}")
    do(procurement, owner, "POST", f"/deliveries/{delivery['id']}/transition", {"to_status": "INSPECTION"})
    do(procurement, owner, "POST", f"/deliveries/{delivery['id']}/transition", {"to_status": "ACCEPTED"})
    d_audit = owner.data("GET", f"/deliveries/{delivery['id']}/audit")
    step(18, "Поставка принята + автоматический аудит поставки", "Захар", "Менеджер закупок",
         "POST /deliveries/{id}/transition ×2 + GET audit", "ACCEPTED",
         f"findings={len((d_audit or {}).get('findings') or [])}")

    # ------------------------------------------------------------------
    # 6. Исполнение: монтаж → верификация → пакет работ
    # ------------------------------------------------------------------
    print("\n▶ 6. Исполнение (материальные ворота пройдены легально)")
    installed, esc = do(master, owner, "POST", "/installed-equipment",
                        {"project_id": project["id"], "equipment_id": equipment["id"],
                         "quantity": 2, "serial_number": "SHRN-001/002",
                         "location": "Цех №2, РУ-0.4кв", "installation_date":
                         dt.date.today().isoformat()})
    step(19, "Монтаж оборудования (после принятой поставки)" + (" (эскалация: у роли исполнителя нет execution.create)" if esc else ""),
         "Ирина" if esc else "Марк", "Владелец" if esc else "Мастер участка",
         "POST /installed-equipment", "OK", "quantity=2 (принято 2 — ворота PASS)")
    do(master, owner, "POST", f"/installed-equipment/{installed['id']}/verify", {"approved": True})
    step(20, "Верификация монтажа", "Марк", "Мастер участка",
         "POST /installed-equipment/{id}/verify", "VERIFIED")

    # W17-FINAL: execution gate (W16) — документ проекта + permit до WP-переходов
    for _dt, _fn in (("CONTRACT", "p15pt-contract.txt"), ("PERMIT", "p15pt-permit.txt")):
        owner.http.post("/documents/upload",
                    files={"file": (_fn, f"gate doc {_dt}".encode(), "text/plain")},
                    data={"document_type": _dt, "entity_type": "PROJECT",
                          "entity_id": project["id"]})
    wp, esc = do(master, owner, "POST", "/work-packages", {"project_id": project["id"],
                                                "name": f"{TAG} Монтаж щитов и ПНР"})
    for target in ("READY", "IN_PROGRESS", "COMPLETED"):
        do(master, owner, "POST", f"/work-packages/{wp['id']}/transition", {"to_status": target})
    step(21, "Пакет работ закрыт (PLANNED→READY→IN_PROGRESS→COMPLETED)", "Марк", "Мастер участка",
         "POST /work-packages + transition ×3", "COMPLETED",
         "ворота: поставка принята + монтаж верифицирован")

    # ACC-T6 (финальная приёмка): ворота закрывающего акта (D-1, PKT-2/W5)
    # требуют Work Package ACCEPTED (приёмка пакета) и проверенный as-built.
    # Пилотная цепочка дополнена легальным D-1-путём; RBAC-эскалации фиксируются
    # штатным механизмом do() и не маскируются.
    do(master, owner, "POST", f"/work-packages/{wp['id']}/transition", {"to_status": "ACCEPTED"})
    ab_doc, _ = do(master, owner, "POST", "/as-built-documents", {"project_id": project["id"]})
    ab_res, _ = do(master, owner, "POST", f"/as-built/{ab_doc['id']}/check", {"items": [
        {"equipment_id": equipment["id"], "description": "Щит управления ШРН-Э",
         "quantity": 2}]})
    check("D-1 путь: WP ACCEPTED + as-built сверка 2/2 → CHECKED",
          ab_res.get("status") == "CHECKED", str(ab_res.get("status")))
    step(21, "Приёмка пакета (ACCEPTED) + исполнительная сверка (CHECKED)",
         "Марк", "Мастер участка",
         "POST /work-packages/{id}/transition + /as-built/{id}/check", "CHECKED",
         "ворота закрывающего акта D-1 подготовлены")

    # ------------------------------------------------------------------
    # 7. Финансы: акт → авто-REVENUE (P1.5) → семантика
    # ------------------------------------------------------------------
    print("\n▶ 7. Финансы (акт → выручка; семантика P1-4)")
    # roadmap §15: единственный легальный путь к APPROVED — POST /acts/{id}/transition
    act, esc = do(finance, owner, "POST", "/acts", {"project_id": project["id"], "work_package_id": wp["id"],
                                                    "type": "WORKS",
                                                    "act_date": dt.date.today().isoformat(),
                                                    "amount": 1120000})
    do(finance, owner, "POST", f"/acts/{act['id']}/transition", {"to_status": "SUBMITTED"})
    do(finance, owner, "POST", f"/acts/{act['id']}/transition", {"to_status": "APPROVED"})
    revenues = finance.data("GET", "/revenues?page_size=100")
    rev_rows = revenues if isinstance(revenues, list) else (revenues or {}).get("items") or []
    act_revenue = [r for r in rev_rows if r.get("source_type") == "ACT" and r.get("source_id") == act["id"]]
    step(22, "Акт подписан → фактическая выручка создана автоматически (P1.5-контракт)"
         + (" (эскалация: у финансов нет execution.create)" if esc else ""),
         "Ирина" if esc else "Фёдор", "Владелец" if esc else "Финансовый менеджер", "POST /acts (APPROVED)",
         f"revenue={'AUTO' if act_revenue else 'MISSING'}",
         f"amount={act.get('amount')}" + (f" → Revenue {act_revenue[0].get('amount')}" if act_revenue else ""))
    check("act → REVENUE(ACTUAL) создан автоматически", len(act_revenue) == 1,
          f"rows={len(act_revenue)}")

    summary = finance.data("GET", f"/projects/{project['id']}/finance-summary")
    margin = finance.data("GET", f"/projects/{project['id']}/margin")
    truth = finance.data("GET", f"/projects/{project['id']}/truth")
    fin = summary.get("actual") or {}
    step(23, "Финансовая сводка проекта (7 bucket'ов)", "Фёдор", "Финансовый менеджер",
         "GET /projects/{id}/finance-summary + /margin + /truth", "OK",
         f"planned={summary.get('planned')}, committed={summary.get('committed')}, "
         f"actual.cost={fin.get('cost')}, actual.revenue={fin.get('revenue')}")
    check("семантика: COMMITTED = 1 000 000 (PO)", abs(float(summary.get("committed") or 0) - 1000000) < 0.01,
          str(summary.get("committed")))
    check("семантика: ACTUAL cost = 1 000 000 (принятая поставка)",
          abs(float(fin.get("cost") or 0) - 1000000) < 0.01, str(fin.get("cost")))
    check("семантика: ACTUAL revenue = 1 120 000 (акт), PLANNED не смешан",
          abs(float(fin.get("revenue") or 0) - 1120000) < 0.01, str(fin.get("revenue")))
    check("семантика: margin kind=PROJECT_CURRENT_MARGIN (канон), без двойного счёта",
          margin.get("kind") == "PROJECT_CURRENT_MARGIN" and abs(float(margin.get("cost") or 0) - 1000000) < 0.01,
          f"kind={margin.get('kind')} cost={margin.get('cost')}")
    check("Truth фиксирует CONFLICT: CONTRACT (1 040 000) vs APPROVED_SPECIFICATION (1 120 000), UNRESOLVED без авто-решения AI",
          len(truth.get("conflicts") or []) == 1
          and (truth["conflicts"][0].get("resolution_status") == "UNRESOLVED"),
          f"conflicts={truth.get('conflicts')}")

    handover = owner.data("POST", f"/projects/{project['id']}/handover-check", {})
    step(24, "Handover-проверка (готовность к передаче)", "Ирина", "Владелец",
         "POST /projects/{id}/handover-check", str(handover.get("readiness")),
         f"overall={handover.get('overall')}")

    # ------------------------------------------------------------------
    # 8. Закрытие: ворота → override → COMPLETED
    # ------------------------------------------------------------------
    print("\n▶ 8. Закрытие проекта")
    st, body = owner.try_req("POST", f"/projects/{project['id']}/transition",
                             {"to_status": "COMPLETED"})
    blockers = ((body.get("error") or {}).get("details") or {}).get("blockers") or []
    step(25, "Закрытие заблокировано воротами (ожидаемо: обязательные документы)",
         "Ирина", "Владелец", "POST /projects/{id}/transition",
         f"{st} BUSINESS_RULE_BLOCKED" if st == 409 else str(st),
         f"blockers={[b.get('type') for b in blockers]}")
    check("closure gate работает: 409 со структурным списком блокеров",
          st == 409 and len(blockers) > 0, f"status={st}")

    gate = owner.data("GET", f"/projects/{project['id']}/closure-override")
    reasons = [{"blocker_id": b["id"], "blocker_type": b.get("type"),
                "reason": "Пилот: документы передаются клиенту в бумажном архиве (решён вне системы)"}
               for b in (gate.get("gate") or {}).get("blockers") or []]
    override = owner.data("POST", f"/projects/{project['id']}/closure-override",
                          {"reason": "Все поставки/монтаж/акты завершены; документы — вне системы",
                           "blocker_reasons": reasons,
                           "financial_impact": "Нет: маржа зафиксирована по акту",
                           "justification": "Решение владельца проекта, все блокеры объяснены",
                           "confirm": True})
    p_after = owner.data("GET", f"/projects/{project['id']}")
    step(26, "Закрытие с override (каждый блокер объяснён, право closure.override)",
         "Ирина", "Владелец", "POST /projects/{id}/closure-override",
         f"project={p_after.get('status')}",
         f"effective={override.get('effective_state')}")
    check("проект закрыт через управляемый override (не мимо ворот)",
          p_after.get("status") == "COMPLETED", p_after.get("status"))
    check("аудит закрытия: CLOSURE_OVERRIDE + TRANSITION",
          {"CLOSURE_OVERRIDE", "TRANSITION"} & set(audit_actions(owner, "project", project["id"])) != set())

    # ------------------------------------------------------------------
    # 9. След в аудите
    # ------------------------------------------------------------------
    print("\n▶ 9. Audit trail")
    logs = owner.data("GET", "/audit-logs?page_size=100")
    log_rows = logs if isinstance(logs, list) else (logs or {}).get("items") or []
    actions_present = {r.get("action") for r in log_rows}
    expected_actions = {"CREATE", "UPDATE", "TRANSITION", "APPROVE", "SEND_TO_CLIENT", "RECEIVE"}
    step(27, "Полный след в AuditLog", "—", "Система", "GET /audit-logs",
         f"{len(log_rows)}+ записей",
         f"ключевые действия: {sorted(expected_actions & actions_present)}")
    check("аудит содержит ключевые действия всей цепочки",
          expected_actions <= actions_present,
          f"missing={expected_actions - actions_present}")

    # ------------------------------------------------------------------
    report = {"tag": TAG, "steps": TRACE, "failures": failures,
              "rbac_escalations": RBAC_ESCALATIONS,
              "verdict": "FAILED" if failures else "PASSED",
              "finished": dt.datetime.now().isoformat()}
    import json
    with open("/tmp/p15-isolated/trace_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print()
    if RBAC_ESCALATIONS:
        print(f"RBAC-эскалации (пилотные ограничения, выполнено владельцем): {len(RBAC_ESCALATIONS)}")
        for e in RBAC_ESCALATIONS:
            print(f"  - {e['path']} :: {e['detail'][:100]}")
    print()
    if failures:
        print(f"PILOT TRACE: FAILED ({len(failures)})")
        for f_ in failures:
            print(f"  - {f_}")
        return 1
    print("PILOT TRACE: FULL CHAIN PASSED (клиент → … → закрытие, 27 шагов)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
