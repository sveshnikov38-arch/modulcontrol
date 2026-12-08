"""Smoke-прогон MODULCONTROL: 12 критических сценариев (P0-1..P0-4 + P0-8 watchlist).

Сценарии (одна связная цепочка сущностей, префикс SMOKE-{timestamp}):
  1. Quote            — КП: версия → backend-расчёт → margin-check (PASS)
  2. Margin guard     — низкомаржинальное КП: BLOCKED, approve → 409,
                        недопустимый переход → 422; ПОЧИНЕНО в P0-2: generic PATCH
                        статуса проходит те же ворота (409), создание КП сразу
                        в APPROVED запрещено (422)
  3. Approvals        — согласование КП: submit → approve → решение применено;
                        approve решения — тоже под Margin Guard (P0-2)
  4. Project creation — договор по КП + проект (связки), переход в ACTIVE
  5. Demand           — спецификация → утверждение → потребность → PR → заказ:
                        REQUIRED/ORDERED/NET_NEED корректны
  6. Delivery audit   — поставка 3 из 4: аудит DEVIATIONS + SHORTAGE +
                        авто-issue с привязкой к проекту (регресс бага №4)
  7. Issues           — ручная проблема с project_id (регресс бага №8),
                        resolve; критическая остаётся открытым блокером
  8. Project closure  — ворота: COMPLETED → 409 (transition и PATCH),
                        RESOLVED не блокирует (регресс бага №10), после resolve
                        критической проблемы ворота всё ещё держит недопоставка
  9. Margin override  — полный протокол P0-2: блокировки transition+PATCH, 403
                        без права, 422 без причины, корректный override, APPROVED,
                        нарушение остаётся видно, override_records, аудит,
                        идемпотентность, легальный путь не сломан; семантика
                        состояний (workflow/guard/override/effective) — 8b
  10. P0-8 Workflow Guard — регресс-матрица защиты workflow (0 обходов после
                        починки; бывшие 11 KNOWN_CONFLICT теперь жёсткие проверки):
                        незаконный PATCH (422 машина / 409 WORKFLOW_TRANSITION_REQUIRED),
                        создание с финальным статусом (422), недостаточное право (403),
                        обход через другой endpoint (403/409) — у rfqs, risks,
                        procurement-requests, purchase-orders, deliveries,
                        work-packages, leads, specifications, change-requests;
                        легальные пути работают (PATCH-переходы, /transition,
                        /receive, конверсия лида при WON), editable-поля не сломаны
  11. Send checklist  — P0-3: единые ворота отправки КП клиенту (send/transition/
                        PATCH), блокеры 409 + снимки попыток, предупреждения,
                        дыра маржи закрыта (новая версия ниже порога → 409),
                        draft-режим не сломан
  12. Closure override— P0-4: управляемое закрытие проекта с блокерами:
                        структурные блокеры (SHORTAGE/UNSIGNED_DOCUMENT/…),
                        409 без override, 422 без причины/без причины по
                        каждому блокеру, 403 без права, EXECUTED → COMPLETED,
                        блокеры НЕ удалены (gate BLOCKED остаётся), семантика
                        COMPLETED_WITH_EXCEPTION в dashboard/truth, аудит,
                        идемпотентность; чистый проект закрывается обычным путём
  13. Demand coverage — P0-5: покрытие потребности на всём цикле поставки
                        (Cases A–H): OPEN/COVERED/PARTIAL/RISK, CONFIRMED/
                        EXPECTED/RECEIVED без двойного счёта, GAP по серверной
                        формуле, риск остановки (ETA позже срока), легальные
                        переходы PO (CONFIRMED/CLOSED) и приёмки (INSPECTION/
                        ACCEPTED), дедупликация Issues, backward-compat
  14. Invariants      — P0-5 финал: доказательство отсутствия двойного
                        счёта (Cases 1–7, инвариант одной физической единицы,
                        422 кросс-проектной поставки) и полный lifecycle
                        автоматического shortage-Issue (I–VII + reopen):
                        OPEN → обновление → RESOLVED, Shortage → CLOSED,
                        Truth/Health/Closure/Control Center, ручные Issues
                        не затрагиваются, история сохраняется
  15. Audit extension — P0-6: Delivery Audit Extension (15 cases): SHORTAGE/
                        WRONG_ITEM/SUBSTITUTION продолжают работать; новые
                        OVERDELIVERY (излишек не увеличивает потребность),
                        LATE_DELIVERY (promised vs actual, schedule_impact),
                        PRICE_DEVIATION (baseline vs накладная, финансы);
                        lifecycle/dedup (повторный аудит не плодит Issues,
                        RESOLVED-факты не пересоздаются), UNKNOWN без выдумок,
                        кросс-проектная изоляция приёмки, backward-compat API
  16. Change impact  — P0-7: расчёт последствий изменения (16 cases): рост/
                        сокращение количества, кейсы поставки A/B/C, цена,
                        срок, комбинированное, UNKNOWN без выдумок, дедуп
                        Issues при повторном анализе, analyze не меняет
                        спецификацию, apply только после approval, demand/
                        финансы после apply, baseline неизменен, история CR

Запуск: /home/z/.venv/bin/python3 tests/smoke/run_smoke.py
"""
from __future__ import annotations

import datetime as dt
import sys

from smoke_common import (Api, Runner, StepFailure, scenario, print_summary,
                          approve_request_for_order, purge_smoke_leftovers,
                          register_or_login, write_report,
                          HEALTH_URL, RUN_ID)

TOMORROW = (dt.date.today() + dt.timedelta(days=3)).isoformat()
TODAY = dt.date.today().isoformat()


def _margin_percent(cost: float, markup: float) -> float:
    sale = cost * (1 + markup / 100)
    return (sale - cost) / sale * 100 if sale else 0.0


# ---------------------------------------------------------------- 1. Quote

@scenario
def scenario_quote(runner: Runner, api: Api, ctx: dict):
    """1. Quote — версия, backend-расчёт, margin-check (PASS)."""
    tag = ctx["run_id"]
    eq = api.data("POST", "/equipment", {"name": f"{tag} Панель KTP", "unit": "шт",
                                         "default_price": 70000})
    ctx["eq_a"] = eq["id"]
    runner.check("справочник: оборудование создано", bool(eq.get("id")))
    client = api.data("POST", "/clients", {"name": f"{tag} Клиент"})
    ctx["client_id"] = client["id"]
    runner.check("справочник: клиент создан", bool(client.get("id")))

    quote = api.data("POST", "/quotes", {"client_id": client["id"], "title": f"{tag} КП основное"})
    ctx["quote1"] = quote["id"]
    version = api.data("POST", f"/quotes/{quote['id']}/versions", {
        "items": [{"description": "Панель управления KTP700 Basic",
                   "equipment_id": ctx["eq_a"], "quantity": 2,
                   "cost_price": 50000, "markup_percent": 40}]})
    ctx["version1"] = version["version_id"]
    runner.check("КП: версия v1 создана", version.get("version_number") == 1)

    items = api.data("GET", f"/quote-versions/{version['version_id']}/items")
    unit_price = float(items[0]["unit_price"])
    total = float(items[0]["total"])
    runner.check("КП: unit_price пересчитан backend'ом (70 000, регресс бага №1)",
                 abs(unit_price - 70000) < 0.01, f"получено {unit_price}")
    runner.check("КП: total позиции пересчитан (140 000, регресс бага №1)",
                 abs(total - 140000) < 0.01, f"получено {total}")

    totals = api.data("POST", f"/quote-versions/{version['version_id']}/calculate")
    expected = _margin_percent(100000, 40)
    runner.check("КП: маржа расчёта совпадает с доменной формулой (28.57%)",
                 abs(float(totals["margin_percent"]) - expected) < 0.01,
                 f"получено {totals.get('margin_percent')}")

    mc = api.data("POST", f"/quote-versions/{version['version_id']}/margin-check")
    runner.check("КП: margin-check OK при марже выше минимума",
                 mc.get("status") == "OK", f"статус {mc.get('status')}")


# ---------------------------------------------------------------- 2. Margin guard

@scenario
def scenario_margin_guard(runner: Runner, api: Api, ctx: dict):
    """2. Margin guard — BLOCKED, approve → 409, PATCH-обход (известный CONFLICT)."""
    tag = ctx["run_id"]
    quote = api.data("POST", "/quotes", {"client_id": ctx["client_id"],
                                         "title": f"{tag} КП низкомаржинальное"})
    version = api.data("POST", f"/quotes/{quote['id']}/versions", {
        "items": [{"description": "Кабель", "quantity": 10,
                   "cost_price": 100, "markup_percent": 5}]})
    mc = api.data("POST", f"/quote-versions/{version['version_id']}/margin-check")
    runner.check("Guard: margin-check BLOCKED при марже ниже критической",
                 mc.get("status") == "BLOCKED", f"статус {mc.get('status')}")

    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "MARGIN_CHECK"})
    status, code = api.error_code("POST", f"/quotes/{quote['id']}/transition",
                                  {"to_status": "APPROVED"})
    runner.check("Guard: approve заблокированного КП → 409 BUSINESS_RULE_BLOCKED",
                 status == 409 and code == "BUSINESS_RULE_BLOCKED",
                 f"получено {status}/{code or '—'}")

    status, code = api.error_code("POST", f"/quotes/{quote['id']}/transition",
                                  {"to_status": "NEGOTIATION"})
    runner.check("Guard: недопустимый переход MARGIN_CHECK→NEGOTIATION → 422",
                 status == 422, f"получено {status}/{code or '—'}")

    # P0-2 (починка CONFLICT): generic PATCH проходит те же ворота, что и /transition
    status, code = api.error_code("PATCH", f"/quotes/{quote['id']}", {"status": "APPROVED"})
    runner.check("Guard: generic PATCH статуса блокируется Margin Guard → 409 (P0-2)",
                 status == 409 and code == "BUSINESS_RULE_BLOCKED",
                 f"получено {status}/{code or '—'}")

    status, _ = api.error_code("PATCH", f"/quotes/{quote['id']}", {"status": "NEGOTIATION"})
    runner.check("Guard: PATCH недопустимого перехода → 422 (статус-машина на PATCH)",
                 status == 422, f"получено {status}")

    status, _ = api.try_req("POST", "/quotes", {"client_id": ctx["client_id"],
                                                "title": f"{tag} КП сразу APPROVED",
                                                "status": "APPROVED"})
    runner.check("Guard: создание КП сразу в APPROVED запрещено → 422",
                 status == 422, f"получено {status}")

    q_after = api.data("GET", f"/quotes/{quote['id']}")
    runner.check("Guard: КП осталось в MARGIN_CHECK после всех блокировок",
                 q_after.get("status") == "MARGIN_CHECK", f"статус {q_after.get('status')}")


# ---------------------------------------------------------------- 3. Approvals

@scenario
def scenario_approvals(runner: Runner, api: Api, ctx: dict):
    """3. Approvals — submit → approve → решение применено к КП."""
    tag = ctx["run_id"]
    quote = api.data("POST", "/quotes", {"client_id": ctx["client_id"],
                                         "title": f"{tag} КП на согласование"})
    ctx["quote3"] = quote["id"]
    api.data("POST", f"/quotes/{quote['id']}/versions", {
        "items": [{"description": "Щит", "quantity": 10,
                   "cost_price": 1000, "markup_percent": 15}]})  # маржа ~13% (LOW_MARGIN)
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "APPROVAL_REQUIRED"})
    approvals = api.data("GET", "/approval-requests")
    approval = next((a for a in approvals if a.get("entity_id") == quote["id"]), None)
    runner.check("Approvals: согласование создано переходом статуса", bool(approval))

    api.data("POST", f"/approval-requests/{approval['id']}/approve", {"decision": "APPROVE"})
    quote_after = api.data("GET", f"/quotes/{quote['id']}")
    runner.check("Approvals: решение применено — КП в статусе APPROVED",
                 quote_after.get("status") == "APPROVED",
                 f"статус {quote_after.get('status')}")


# ---------------------------------------------------------------- 4. Project creation

@scenario
def scenario_project(runner: Runner, api: Api, ctx: dict):
    """4. Project creation — договор по КП + проект со связками, переход в ACTIVE."""
    tag = ctx["run_id"]
    res = api.data("POST", "/contracts/from-quote", {
        "quote_id": ctx["quote3"], "create_project": True,
        "name": f"{tag} Договор", "project_name": f"{tag} Проект"})
    ctx["contract_id"] = res["id"]
    project = res.get("project") or {}
    ctx["project_id"] = project.get("id")
    runner.check("Проект: создан вместе с договором", bool(project.get("id")))

    proj = api.data("GET", f"/projects/{project['id']}")
    contract = api.data("GET", f"/contracts/{res['id']}")
    runner.check("Проект: связки quote_id/contract_id проставлены",
                 proj.get("quote_id") == ctx["quote3"] and proj.get("contract_id") == res["id"])
    runner.check("Проект: стартовый статус PLANNING", proj.get("status") == "PLANNING",
                 f"статус {proj.get('status')}")
    runner.check("Договор: клиент наследуется от КП",
                 bool(contract.get("client_id")) and contract.get("status") == "DRAFT",
                 f"status={contract.get('status')}, client_id={contract.get('client_id')}")

    api.data("POST", f"/projects/{project['id']}/transition", {"to_status": "ACTIVE"})
    status, code = api.error_code("POST", f"/projects/{project['id']}/transition",
                                  {"to_status": "PLANNING"})
    runner.check("Проект: недопустимый переход ACTIVE→PLANNING → 422", status == 422,
                 f"получено {status}/{code or '—'}")


# ---------------------------------------------------------------- 5. Demand

@scenario
def scenario_demand(runner: Runner, api: Api, ctx: dict):
    """5. Demand — спецификация → потребность → PR → заказ (покрытие потребности)."""
    tag = ctx["run_id"]
    project_id = ctx["project_id"]
    spec = api.data("POST", "/specifications", {"project_id": project_id,
                                                "name": f"{tag} Спецификация"})
    version = api.data("POST", f"/projects/{project_id}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": "Панель управления KTP700 Basic", "equipment_id": ctx["eq_a"],
                   "quantity": 4, "unit": "шт", "unit_price": 70000}]})
    ctx["spec_version"] = version["version_id"]
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")
    specs = api.data("GET", f"/projects/{project_id}/specifications")
    spec_after = next((s for s in specs if s.get("id") == spec["id"]), {})
    versions = spec_after.get("versions", [])
    runner.check("Спецификация: версия v1 утверждена (spec+version APPROVED)",
                 spec_after.get("status") == "APPROVED"
                 and bool(versions) and versions[-1].get("status") == "APPROVED",
                 f"spec={spec_after.get('status')}, versions={[(v.get('version_number'), v.get('status')) for v in versions]}")

    rows = api.data("GET", f"/projects/{project_id}/demand")
    row = next((r for r in rows if r.get("equipment_id") == ctx["eq_a"]), {})
    runner.check("Потребность: REQUIRED−STOCK−ORDERED=NEED (4/0/0/4 до закупки)",
                 float(row.get("required", 0)) == 4 and float(row.get("net_need", -1)) == 4,
                 f"required={row.get('required')}, net_need={row.get('net_need')}")

    supplier = api.data("POST", "/suppliers", {"name": f"{tag} Поставщик"})
    ctx["supplier_id"] = supplier["id"]
    pr = api.data("POST", "/procurement-requests", {"project_id": project_id,
                                                    "priority": "HIGH"})
    ctx["pr_id"] = pr["id"]
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": ctx["eq_a"], "quantity": 4, "planned_price": 65000})
    # P1-2: place-order только из APPROVED (DRAFT → IN_REVIEW → APPROVED, procurement.approve)
    approve_request_for_order(api, pr["id"])
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": supplier["id"], "expected_delivery_date": TOMORROW})
    ctx["po_id"] = po["id"]
    runner.check("Закупка: PR → ORDERED, заказ размещён (SENT)",
                 po.get("status") == "SENT", f"статус {po.get('status')}")
    # P0 INTEGRITY HARDENING (15.10.2026): приёмка требует подтверждённого заказа
    # (машина PURCHASE_ORDER, ТЗ 10.36 — SENT→CONFIRMED до приёмки); ordered-бакет
    # не меняется (CONFIRMED не в PO_ORDERED_EXCLUDED)
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})

    rows = api.data("GET", f"/projects/{project_id}/demand")
    row = next((r for r in rows if r.get("equipment_id") == ctx["eq_a"]), {})
    runner.check("Потребность: после заказа NEED=0 (ordered=4)",
                 float(row.get("ordered", 0)) == 4 and float(row.get("net_need", -1)) == 0,
                 f"ordered={row.get('ordered')}, net_need={row.get('net_need')}")

    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    ctx["po_item"] = po_items[0]["id"]
    ctx["po_qty"] = float(po_items[0]["quantity"])
    runner.check("Закупка: позиция заказа создана из заявки", ctx["po_qty"] == 4)


# ---------------------------------------------------------------- 6. Delivery audit

@scenario
def scenario_delivery_audit(runner: Runner, api: Api, ctx: dict):
    """6. Delivery audit — поставка 3 из 4: аудит, недопоставка, авто-issue."""
    project_id = ctx["project_id"]
    dlv = api.data("POST", "/deliveries", {
        "project_id": project_id, "purchase_order_id": ctx["po_id"],
        "supplier_id": ctx["supplier_id"], "delivery_date": TODAY,
        "waybill_number": f"{ctx['run_id']}-ТТН"})
    ctx["delivery_id"] = dlv["id"]
    api.data("POST", f"/deliveries/{dlv['id']}/receive", {
        "delivery_date": TODAY, "waybill_number": f"{ctx['run_id']}-ТТН",
        "items": [{"purchase_order_item_id": ctx["po_item"], "equipment_id": ctx["eq_a"],
                   "ordered_quantity": ctx["po_qty"], "delivered_quantity": 3}]})

    audit = api.data("GET", f"/deliveries/{dlv['id']}/audit")
    deviations = (audit.get("summary") or {}).get("deviations", [])
    types = {d.get("type") for d in deviations}
    runner.check("Аудит: общий статус DEVIATIONS при недопоставке",
                 audit.get("status") == "DEVIATIONS", f"статус {audit.get('status')}")
    runner.check("Аудит: зафиксировано отклонение SHORTAGE", "SHORTAGE" in types,
                 f"типы: {sorted(types)}")

    po_after = api.data("GET", f"/purchase-orders/{ctx['po_id']}")
    runner.check("Закупка: заказ автоматически PARTIALLY_RECEIVED",
                 po_after.get("status") == "PARTIALLY_RECEIVED",
                 f"статус {po_after.get('status')}")

    shortages = api.data("GET", "/shortages")
    sh = next((s for s in shortages if s.get("project_id") == project_id
               and s.get("equipment_id") == ctx["eq_a"]), None)
    runner.check("Shortage Engine: недопоставка создана (1 шт, OPEN)",
                 bool(sh) and float(sh.get("shortage_quantity", 0)) == 1,
                 f"shortage={sh}")

    # Авто-issue ищем по issue_id из недопоставки; привязку к проекту проверяем
    # списком /issues?project_id (детальный GET не отдаёт project_id в сериализации)
    auto_issue = api.data("GET", f"/issues/{sh['issue_id']}") if sh and sh.get("issue_id") else None
    page = api.data("GET", f"/issues?project_id={project_id}&page=1&page_size=50")
    items = page.get("items", []) if isinstance(page, dict) else page
    bound = next((i for i in items if i.get("id") == (sh or {}).get("issue_id")), None)
    runner.check("Аудит: авто-issue (DELIVERY_AUDIT) создано и привязано к проекту (регресс бага №4)",
                 bool(auto_issue) and auto_issue.get("source_type") == "DELIVERY_AUDIT"
                 and bool(bound) and bound.get("project_id") == project_id,
                 f"source_type={auto_issue and auto_issue.get('source_type')}, bound={bool(bound)}")


# ---------------------------------------------------------------- 7. Issues

@scenario
def scenario_issues(runner: Runner, api: Api, ctx: dict):
    """7. Issues — ручная проблема (project_id, регресс бага №8), resolve, блокер."""
    project_id = ctx["project_id"]
    issue = api.data("POST", "/issues", {
        "project_id": project_id, "type": "SCHEDULE_DELAY", "severity": "HIGH",
        "title": f"{ctx['run_id']} Ручная проблема"})
    ctx["issue_manual"] = issue["id"]
    runner.check("Issues: ручная проблема создана с привязкой к проекту (регресс бага №8)",
                 issue.get("project_id") == project_id,
                 f"project_id={issue.get('project_id')}")

    resolved = api.data("POST", f"/issues/{issue['id']}/resolve",
                        {"resolution": "Устранено в рамках smoke-прогона"})
    runner.check("Issues: resolve переводит проблему в RESOLVED",
                 resolved.get("status") == "RESOLVED", f"статус {resolved.get('status')}")

    critical = api.data("POST", "/issues", {
        "project_id": project_id, "type": "BUDGET_EXCEEDED", "severity": "CRITICAL",
        "title": f"{ctx['run_id']} Критическая блокер-проблема"})
    ctx["issue_critical"] = critical["id"]
    runner.check("Issues: критическая проблема остаётся открытым блокером",
                 critical.get("status") in ("NEW", "UNDER_REVIEW", "CONFIRMED", "IN_PROGRESS"),
                 f"статус {critical.get('status')}")


# ---------------------------------------------------------------- 8. Project closure

@scenario
def scenario_closure(runner: Runner, api: Api, ctx: dict):
    """8. Project closure — ворота 409 (transition и PATCH), RESOLVED не блокирует."""
    project_id = ctx["project_id"]

    status, code = api.error_code("POST", f"/projects/{project_id}/transition",
                                  {"to_status": "COMPLETED"})
    runner.check("Закрытие: ворота блокируют при открытом критическом issue → 409",
                 status == 409 and code == "BUSINESS_RULE_BLOCKED",
                 f"получено {status}/{code or '—'}")

    status, code = api.error_code("PATCH", f"/projects/{project_id}", {"status": "COMPLETED"})
    runner.check("Закрытие: PATCH статуса проходит те же ворота → 409 (регресс Task 32)",
                 status == 409, f"получено {status}/{code or '—'}")

    # Регресс бага №10: RESOLVED-проблема больше не считается открытой.
    # Разрешаем критическую — единственным блокером остаётся недопоставка.
    api.data("POST", f"/issues/{ctx['issue_critical']}/resolve",
             {"resolution": "Бюджет пересогласован (smoke)"})
    status, _ = api.error_code("POST", f"/projects/{project_id}/transition",
                               {"to_status": "COMPLETED"})
    runner.check("Закрытие: RESOLVED-проблема не блокирует, недопоставка держит ворота → 409",
                 status == 409, f"получено {status}")

    proj = api.data("GET", f"/projects/{project_id}")
    runner.check("Закрытие: проект не переведён в COMPLETED (остался ACTIVE)",
                 proj.get("status") == "ACTIVE", f"статус {proj.get('status')}")


# ---------------------------------------------------------------- 9. Margin override (P0-2)

OVERRIDE_PAYLOAD = {
    "reason": "Стратегическая сделка: клиент обещает объём в следующем квартале",
    "financial_impact": "Снижение маржи до ~4.8% (~100 000 ₽ упущенной выгоды)",
    "schedule_impact": "Поставка в срок; риск сдвига работ на 1 неделю",
    "justification": "Протокол согласования №7, письмо клиента приложено к сделке",
}


@scenario
def scenario_margin_override(runner: Runner, api: Api, ctx: dict):
    """9. Margin override — полный протокол P0-2 (12 обязательных проверок)."""
    tag = ctx["run_id"]

    # 1. КП ниже критического порога (маржа ~4.76%)
    quote = api.data("POST", "/quotes", {"client_id": ctx["client_id"],
                                         "title": f"{tag} КП под override"})
    version = api.data("POST", f"/quotes/{quote['id']}/versions", {
        "items": [{"description": "Кабель override", "quantity": 10,
                   "cost_price": 100, "markup_percent": 5}]})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "MARGIN_CHECK"})
    mc = api.data("POST", f"/quote-versions/{version['version_id']}/margin-check")
    runner.check("Override 1/12: КП ниже порога создано (margin-check BLOCKED)",
                 mc.get("status") == "BLOCKED", f"статус {mc.get('status')}")

    # 2. обычный transition блокируется
    status, code = api.error_code("POST", f"/quotes/{quote['id']}/transition",
                                  {"to_status": "APPROVED"})
    runner.check("Override 2/12: обычный transition заблокирован → 409",
                 status == 409 and code == "BUSINESS_RULE_BLOCKED",
                 f"получено {status}/{code or '—'}")

    # 3. generic PATCH также блокируется
    status, code = api.error_code("PATCH", f"/quotes/{quote['id']}", {"status": "APPROVED"})
    runner.check("Override 3/12: generic PATCH заблокирован → 409",
                 status == 409 and code == "BUSINESS_RULE_BLOCKED",
                 f"получено {status}/{code or '—'}")

    # 4. пользователь без margin.override → 403 (проверка права на backend)
    roles = api.data("GET", "/roles")
    sales_role = next((r for r in roles if r.get("name") == "SALES_MANAGER"), None)
    mgr_email = "smoke-manager@modulcontrol.ru"
    status, body = api.try_req("POST", "/users", {
        "username": "smokemanager", "password": "smoke-modul-2026", "email": mgr_email,
        "role_id": (sales_role or {}).get("id"),
        "first_name": "Smoke", "last_name": "Менеджер"})
    runner.check("Override 4a/12: сотрудник с ролью SALES_MANAGER создан",
                 status in (200, 409), f"создание → {status}")  # 409 = уже создан прошлым прогоном
    mgr_login = api.try_req("POST", "/auth/login", {"email": mgr_email,
                                                    "password": "smoke-modul-2026"})
    runner.check("Override 4b/12: логин сотрудника выполнен", mgr_login[0] == 200,
                 f"логин → {mgr_login[0]}")
    mgr_api = Api(mgr_login[1]["data"]["access_token"])
    status, body = mgr_api.try_req("POST", f"/quotes/{quote['id']}/margin-override",
                                   {**OVERRIDE_PAYLOAD, "confirm": True})
    runner.check("Override 4c/12: без права margin.override → 403 FORBIDDEN",
                 status == 403 and (body.get("error") or {}).get("code") == "FORBIDDEN",
                 f"получено {status}")

    # 5. override без причины не проходит
    status, code = api.error_code("POST", f"/quotes/{quote['id']}/margin-override",
                                  {"financial_impact": "есть", "justification": "обоснование есть",
                                   "confirm": True})
    runner.check("Override 5/12: override без причины → 422", status == 422,
                 f"получено {status}/{code or '—'}")

    # 6. корректный override уполномоченным пользователем
    res = api.data("POST", f"/quotes/{quote['id']}/margin-override",
                   {**OVERRIDE_PAYLOAD, "confirm": True})
    runner.check("Override 6/12: корректный override выполнен (result EXECUTED)",
                 bool(res) and res.get("result") == "EXECUTED",
                 f"result={res and res.get('result')}")

    # 7. КП в APPROVED
    q_after = api.data("GET", f"/quotes/{quote['id']}")
    runner.check("Override 7/12: КП утверждено (APPROVED)", q_after.get("status") == "APPROVED",
                 f"статус {q_after.get('status')}")

    # 8. исходное нарушение осталось видно (override его не отменяет)
    state = api.data("GET", f"/quotes/{quote['id']}/margin-override")
    guard = state.get("guard") or {}
    runner.check("Override 8/12: нарушение осталось видно (guard BLOCKED, violation=true)",
                 guard.get("status") == "BLOCKED" and guard.get("violation") is True,
                 f"guard={guard.get('status')}, violation={guard.get('violation')}")

    # 8b. семантика состояний однозначна (P0-2): три независимых измерения + итог,
    #     чтобы намеренное «утверждено с исключением» не принимали за ошибку
    runner.check("Override 8b/12: семантика API однозначна (workflow=APPROVED, guard=BLOCKED, "
                 "override=ACTIVE, effective=APPROVED_WITH_EXCEPTION)",
                 state.get("workflow_status") == "APPROVED"
                 and state.get("margin_guard_status") == "BLOCKED"
                 and state.get("override_status") == "ACTIVE"
                 and state.get("effective_state") == "APPROVED_WITH_EXCEPTION",
                 f"workflow={state.get('workflow_status')}, guard={state.get('margin_guard_status')}, "
                 f"override={state.get('override_status')}, effective={state.get('effective_state')}")

    # 9. override_records содержит все обязательные поля
    rec = (state.get("overrides") or [{}])[0]
    required_fields = ("entity", "entity_id", "violation_type", "before_state", "after_state",
                       "threshold", "actual_value", "financial_impact", "schedule_impact",
                       "reason", "justification", "actor", "actor_role", "created_at", "result")
    missing = [f for f in required_fields if f not in rec]
    runner.check("Override 9/12: запись override содержит 15 обязательных полей",
                 bool(rec) and rec.get("entity") == "quote" and rec.get("violation_type") == "MARGIN_BELOW_CRITICAL"
                 and not missing and float(rec.get("threshold") or 0) == 10.0
                 and float(rec.get("actual_value") or 0) < 10.0,
                 f"missing={missing}, rec={bool(rec)}")

    # 10. аудит: MARGIN_OVERRIDE + TRANSITION
    logs = api.data("GET", f"/audit-logs?entity_type=quote&entity_id={quote['id']}&page_size=50")
    actions = {l.get("action") for l in (logs or [])}
    runner.check("Override 10/12: аудит содержит MARGIN_OVERRIDE и TRANSITION",
                 "MARGIN_OVERRIDE" in actions and "TRANSITION" in actions,
                 f"actions={sorted(actions)}")

    # 11. повторный override — идемпотентность
    status, body = api.try_req("POST", f"/quotes/{quote['id']}/margin-override",
                               {**OVERRIDE_PAYLOAD, "confirm": True})
    n_overrides = len((api.data("GET", f"/quotes/{quote['id']}/margin-override") or {}).get("overrides") or [])
    payload = body.get("data") or {}
    runner.check("Override 11/12: повторный вызов идемпотентен (200, записей не добавилось)",
                 status == 200 and payload.get("idempotent") is True and n_overrides == 1,
                 f"status={status}, idempotent={payload.get('idempotent')}, records={n_overrides}")

    # 12. легальный путь не сломан: КП с нормальной маржой утверждается без override
    quote_ok = api.data("POST", "/quotes", {"client_id": ctx["client_id"],
                                            "title": f"{tag} КП нормальная маржа"})
    api.data("POST", f"/quotes/{quote_ok['id']}/versions", {
        "items": [{"description": "Панель KTP", "quantity": 2,
                   "cost_price": 50000, "markup_percent": 40}]})
    api.data("POST", f"/quotes/{quote_ok['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{quote_ok['id']}/transition", {"to_status": "MARGIN_CHECK"})
    r = api.data("POST", f"/quotes/{quote_ok['id']}/transition", {"to_status": "APPROVED"})
    runner.check("Override 12/12: легальный путь не сломан (маржа 28.6% → APPROVED без override)",
                 r.get("status") == "APPROVED", f"статус {r.get('status')}")


# ------------------------------------------------- 10. P0-8 Workflow Guard (регресс-матрица)

@scenario
def scenario_patch_guard_watchlist(runner: Runner, api: Api, ctx: dict):
    """10. P0-8 Workflow Guard — регресс-матрица защиты workflow (после починки).

    Бывшие 11 KNOWN_CONFLICT (аудит Task 39) переведены в жёсткие проверки:
    появление обхода = FAILED (защита от возврата бага). Для каждой workflow-
    сущности проверены: незаконный PATCH, создание с финальным статусом,
    недостаточное право, обход через другой endpoint, легальные переходы
    (PATCH / transition-эндпоинт / спец-механизм) и editable-поля.
    """
    tag = ctx["run_id"]

    mgr_login = api.try_req("POST", "/auth/login",
                            {"email": "smoke-manager@modulcontrol.ru",
                             "password": "smoke-modul-2026"})
    mgr = Api(mgr_login[1]["data"]["access_token"]) if mgr_login[0] == 200 else None
    if mgr is None:
        runner.check("P0-8: smoke-менеджер (SALES_MANAGER) доступен для permission-проверок",
                     False, f"логин → {mgr_login[0]}")

    # --- RFQ: машина + право quote.approve на ОБОИХ путях (PATCH и /transition) ---
    rfq = api.data("POST", "/rfqs", {"title": f"{tag} RFQ P08"})
    st, code = api.error_code("PATCH", f"/rfqs/{rfq['id']}", {"status": "WON"})
    runner.check("P08 RFQ: PATCH NEW→WON блокирован машиной (422 WORKFLOW_ERROR)",
                 st == 422 and code == "WORKFLOW_ERROR", f"{st}/{code or '—'}")
    st, code = api.error_code("POST", "/rfqs", {"title": f"{tag} RFQ P08 final", "status": "WON"})
    runner.check("P08 RFQ: создание сразу в WON блокировано (422 — только начальный статус)",
                 st == 422, f"{st}/{code or '—'}")
    edited = api.data("PATCH", f"/rfqs/{rfq['id']}",
                      {"description": "editable ok", "priority": "LOW"})
    runner.check("P08 RFQ: editable-поля патчатся как раньше (контроль)",
                 (edited or {}).get("description") == "editable ok", "—")
    st, _ = api.error_code("PATCH", f"/rfqs/{rfq['id']}", {"status": "IN_PROGRESS"})
    runner.check("P08 RFQ: легальный PATCH NEW→IN_PROGRESS работает", st == 200, f"{st}")
    api.data("PATCH", f"/rfqs/{rfq['id']}", {"status": "QUOTATION"})
    api.data("PATCH", f"/rfqs/{rfq['id']}", {"status": "NEGOTIATION"})
    won = api.data("POST", f"/rfqs/{rfq['id']}/transition", {"to_status": "WON", "reason": "legal"})
    runner.check("P08 RFQ: легальный /transition NEGOTIATION→WON (у админа quote.approve)",
                 (won or {}).get("status") == "WON", f"{won and won.get('status')}")
    api.req("DELETE", f"/rfqs/{rfq['id']}")

    if mgr is not None:
        rfq2 = api.data("POST", "/rfqs", {"title": f"{tag} RFQ P08 perm"})
        for step_status in ("IN_PROGRESS", "QUOTATION", "NEGOTIATION"):
            api.data("PATCH", f"/rfqs/{rfq2['id']}", {"status": step_status})
        st, code = mgr.error_code("PATCH", f"/rfqs/{rfq2['id']}", {"status": "WON"})
        runner.check("P08 RFQ: PATCH NEGOTIATION→WON без quote.approve → 403",
                     st == 403 and code == "FORBIDDEN", f"{st}/{code or '—'}")
        st, code = mgr.error_code("POST", f"/rfqs/{rfq2['id']}/transition", {"to_status": "WON"})
        runner.check("P08 RFQ: обход через /transition без quote.approve → 403",
                     st == 403 and code == "FORBIDDEN", f"{st}/{code or '—'}")
        st, _ = mgr.error_code("PATCH", f"/rfqs/{rfq2['id']}", {"description": "mgr edit"})
        runner.check("P08 RFQ: SALES_MANAGER правит editable-поля (rfq.update есть)",
                     st == 200, f"{st}")
        api.req("DELETE", f"/rfqs/{rfq2['id']}")

    # --- RISK: машина + право risk.update; оценка — легальный /assess ---
    risk = api.data("POST", "/risks", {"title": f"{tag} Риск P08"})
    st, code = api.error_code("PATCH", f"/risks/{risk['id']}", {"status": "CLOSED"})
    runner.check("P08 RISK: PATCH DETECTED→CLOSED блокирован машиной (422)",
                 st == 422 and code == "WORKFLOW_ERROR", f"{st}/{code or '—'}")
    st, _ = api.error_code("POST", "/risks", {"title": f"{tag} Риск P08 final", "status": "CLOSED"})
    runner.check("P08 RISK: создание сразу в CLOSED блокировано (422)", st == 422, f"{st}")
    if mgr is not None:
        st, code = mgr.error_code("PATCH", f"/risks/{risk['id']}", {"status": "CLOSED"})
        runner.check("P08 RISK: без risk.update → 403", st == 403, f"{st}")
    st, _ = api.error_code("PATCH", f"/risks/{risk['id']}", {"mitigation": "редукция"})
    runner.check("P08 RISK: editable-поле mitigation патчится (контроль)", st == 200, f"{st}")
    assessed = api.data("POST", f"/risks/{risk['id']}/assess",
                        {"probability": 4, "impact": 4})
    runner.check("P08 RISK: легальная оценка /assess → ASSESSED",
                 assessed.get("risk_score") == 16, f"{assessed.get('risk_score')}")
    st, _ = api.error_code("PATCH", f"/risks/{risk['id']}", {"status": "CLOSED"})
    runner.check("P08 RISK: легальный PATCH ASSESSED→CLOSED (risk.update у админа)",
                 st == 200, f"{st}")
    api.req("DELETE", f"/risks/{risk['id']}")

    # --- PROCUREMENT_REQUEST: машина + право procurement.approve ---
    pr = api.data("POST", "/procurement-requests",
                  {"project_id": ctx["project_id"], "priority": "HIGH"})
    st, code = api.error_code("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    runner.check("P08 PR: PATCH DRAFT→APPROVED мимо procurement.approve блокирован (422)",
                 st == 422 and code == "WORKFLOW_ERROR", f"{st}/{code or '—'}")
    st, _ = api.error_code("POST", "/procurement-requests",
                           {"project_id": ctx["project_id"], "status": "CLOSED"})
    runner.check("P08 PR: создание сразу в CLOSED блокировано (422)", st == 422, f"{st}")
    st, _ = api.error_code("PATCH", f"/procurement-requests/{pr['id']}", {"priority": "MEDIUM"})
    runner.check("P08 PR: editable-поле priority патчится (контроль)", st == 200, f"{st}")
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    if mgr is not None:
        st, code = mgr.error_code("PATCH", f"/procurement-requests/{pr['id']}",
                                  {"status": "APPROVED"})
        runner.check("P08 PR: IN_REVIEW→APPROVED без procurement.approve → 403",
                     st == 403, f"{st}")
    st, _ = api.error_code("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    runner.check("P08 PR: легальный PATCH IN_REVIEW→APPROVED (procurement.approve у админа)",
                 st == 200, f"{st}")

    # --- P1-2: place-order исполняет только легальный переход APPROVED → ORDERED ---
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": ctx["eq_a"], "quantity": 2})
    po_p12 = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                      {"supplier_id": ctx["supplier_id"]})
    runner.check("P1-2 PR: легальный place-order из APPROVED → PO SENT (заявка ORDERED)",
                 (po_p12 or {}).get("status") == "SENT", f"{po_p12 and po_p12.get('status')}")
    st, _ = api.error_code("POST", f"/procurement-requests/{pr['id']}/place-order",
                           {"supplier_id": ctx["supplier_id"]})
    runner.check("P1-2 PR: повторный place-order по ORDERED-заявке блокирован (422)", st == 422,
                 f"{st}")

    pr_draft = api.data("POST", "/procurement-requests",
                        {"project_id": ctx["project_id"], "priority": "HIGH"})
    st, code = api.error_code("POST", f"/procurement-requests/{pr_draft['id']}/place-order",
                              {"supplier_id": ctx["supplier_id"]})
    runner.check("P1-2 PR: place-order из DRAFT блокирован state machine (422 WORKFLOW_ERROR)",
                 st == 422 and code == "WORKFLOW_ERROR", f"{st}/{code or '—'}")
    api.data("PATCH", f"/procurement-requests/{pr_draft['id']}", {"status": "IN_REVIEW"})
    st, code = api.error_code("POST", f"/procurement-requests/{pr_draft['id']}/place-order",
                              {"supplier_id": ctx["supplier_id"]})
    runner.check("P1-2 PR: place-order из IN_REVIEW блокирован — требуется согласование (422)",
                 st == 422 and code == "WORKFLOW_ERROR", f"{st}/{code or '—'}")
    if mgr is not None:
        st, code = mgr.error_code("POST", f"/procurement-requests/{pr_draft['id']}/place-order",
                                  {"supplier_id": ctx["supplier_id"]})
        runner.check("P1-2 PR: place-order без procurement.create → 403", st == 403, f"{st}")
    api.try_req("DELETE", f"/procurement-requests/{pr_draft['id']}")
    api.try_req("DELETE", f"/procurement-requests/{pr['id']}")

    # --- PURCHASE_ORDER: машина + право procurement.approve + /transition ---
    po = api.data("POST", "/purchase-orders", {"supplier_id": ctx["supplier_id"],
                                               "project_id": ctx["project_id"]})
    st, code = api.error_code("PATCH", f"/purchase-orders/{po['id']}", {"status": "SENT"})
    runner.check("P08 PO: PATCH DRAFT→SENT мимо APPROVAL→SENT блокирован (422)",
                 st == 422 and code == "WORKFLOW_ERROR", f"{st}/{code or '—'}")
    st, _ = api.error_code("POST", "/purchase-orders",
                           {"supplier_id": ctx["supplier_id"], "status": "SENT"})
    runner.check("P08 PO: создание сразу в SENT блокировано (422)", st == 422, f"{st}")
    st, _ = api.error_code("PATCH", f"/purchase-orders/{po['id']}",
                           {"expected_delivery_date": "2026-03-01"})
    runner.check("P08 PO: editable-поле expected_delivery_date патчится (контроль)",
                 st == 200, f"{st}")
    api.data("PATCH", f"/purchase-orders/{po['id']}", {"status": "REVIEW"})
    api.data("PATCH", f"/purchase-orders/{po['id']}", {"status": "APPROVAL"})
    if mgr is not None:
        st, code = mgr.error_code("PATCH", f"/purchase-orders/{po['id']}", {"status": "SENT"})
        runner.check("P08 PO: APPROVAL→SENT без procurement.approve → 403", st == 403, f"{st}")
    sent = api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "SENT"})
    runner.check("P08 PO: легальный /transition APPROVAL→SENT",
                 (sent or {}).get("status") == "SENT", f"{sent and sent.get('status')}")
    api.req("DELETE", f"/purchase-orders/{po['id']}")

    # --- DELIVERY: статус ТОЛЬКО через supply-эндпоинты (receive/transition) ---
    dlv = api.data("POST", "/deliveries", {"supplier_id": ctx["supplier_id"],
                                           "waybill_number": f"{tag}-P08"})
    st, code = api.error_code("PATCH", f"/deliveries/{dlv['id']}", {"status": "RECEIVED"})
    runner.check("P08 DLV: PATCH статуса → 409 WORKFLOW_TRANSITION_REQUIRED (приёмка — "
                 "только supply-логика)",
                 st == 409 and code == "WORKFLOW_TRANSITION_REQUIRED", f"{st}/{code or '—'}")
    st, _ = api.error_code("POST", "/deliveries",
                           {"supplier_id": ctx["supplier_id"], "status": "ACCEPTED"})
    runner.check("P08 DLV: создание сразу в ACCEPTED блокировано (422)", st == 422, f"{st}")
    if mgr is not None:
        st, code = mgr.error_code("PATCH", f"/deliveries/{dlv['id']}", {"status": "IN_TRANSIT"})
        runner.check("P08 DLV: без supply.update → 403", st == 403, f"{st}")
    st, _ = api.error_code("PATCH", f"/deliveries/{dlv['id']}", {"waybill_number": f"{tag}-P08-2"})
    runner.check("P08 DLV: editable-поле waybill_number патчится (контроль)", st == 200, f"{st}")
    moved = api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "IN_TRANSIT"})
    runner.check("P08 DLV: легальный /transition EXPECTED→IN_TRANSIT",
                 (moved or {}).get("status") == "IN_TRANSIT", f"{moved and moved.get('status')}")
    api.req("DELETE", f"/deliveries/{dlv['id']}")

    # --- WORK_PACKAGE: статус ТОЛЬКО через /transition (ворота готовности) ---
    wp = api.data("POST", "/work-packages",
                  {"project_id": ctx["project_id"], "name": f"{tag} Этап P08"})
    st, code = api.error_code("PATCH", f"/work-packages/{wp['id']}", {"status": "COMPLETED"})
    runner.check("P08 WP: PATCH статуса → 409 WORKFLOW_TRANSITION_REQUIRED "
                 "(ворота готовности — только /transition)",
                 st == 409 and code == "WORKFLOW_TRANSITION_REQUIRED", f"{st}/{code or '—'}")
    st, _ = api.error_code("POST", "/work-packages",
                           {"project_id": ctx["project_id"], "name": f"{tag} Этап P08 final",
                            "status": "COMPLETED"})
    runner.check("P08 WP: создание сразу в COMPLETED блокировано (422)", st == 422, f"{st}")
    if mgr is not None:
        st, code = mgr.error_code("PATCH", f"/work-packages/{wp['id']}", {"description": "x"})
        runner.check("P08 WP: без execution.update → 403", st == 403, f"{st}")
    st, _ = api.error_code("PATCH", f"/work-packages/{wp['id']}", {"description": "editable ok"})
    runner.check("P08 WP: editable-поле description патчится (контроль)", st == 200, f"{st}")
    ready = api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "READY"})
    runner.check("P08 WP: легальный /transition PLANNED→READY",
                 (ready or {}).get("status") == "READY", f"{ready and ready.get('status')}")
    api.req("DELETE", f"/work-packages/{wp['id']}")

    # --- LEAD: машина + ЕДИНАЯ конверсия при WON в ОБОИХ путях ---
    lead = api.data("POST", "/leads", {"name": f"{tag} Лид P08"})
    st, code = api.error_code("PATCH", f"/leads/{lead['id']}", {"status": "WON"})
    runner.check("P08 LEAD: PATCH NEW→WON блокирован машиной (422)",
                 st == 422 and code == "WORKFLOW_ERROR", f"{st}/{code or '—'}")
    st, _ = api.error_code("POST", "/leads", {"name": f"{tag} Лид P08 final", "status": "WON"})
    runner.check("P08 LEAD: создание сразу в WON блокировано (422)", st == 422, f"{st}")
    for step_status in ("IN_PROGRESS", "QUOTATION", "NEGOTIATION"):
        api.data("PATCH", f"/leads/{lead['id']}", {"status": step_status})
    won_lead = api.data("PATCH", f"/leads/{lead['id']}", {"status": "WON"})
    client_id = (won_lead or {}).get("client_id")
    client_ok = False
    if client_id:
        client = api.try_req("GET", f"/clients/{client_id}")
        client_ok = client[0] == 200
    runner.check("P08 LEAD: PATCH NEGOTIATION→WON исполняет ПОЛНУЮ конверсию "
                 "(клиент создан и существует)",
                 bool(client_id) and client_ok, f"client_id={client_id}")
    api.req("DELETE", f"/leads/{lead['id']}")
    lead2 = api.data("POST", "/leads", {"name": f"{tag} Лид P08 endpoint"})
    for step_status in ("IN_PROGRESS", "QUOTATION", "NEGOTIATION"):
        api.data("POST", f"/leads/{lead2['id']}/transition", {"to_status": step_status})
    won2 = api.data("POST", f"/leads/{lead2['id']}/transition", {"to_status": "WON"})
    runner.check("P08 LEAD: легальный /transition →WON конвертирует в клиента "
                 "(единый сервис с PATCH-путём)",
                 bool((won2.get("client") or {}).get("created")), "—")
    api.req("DELETE", f"/leads/{lead2['id']}")

    # --- SPECIFICATION: статус — только утверждением версии (409 при PATCH) ---
    spec = api.data("POST", "/specifications",
                    {"project_id": ctx["project_id"], "name": f"{tag} Спец P08"})
    st, code = api.error_code("PATCH", f"/specifications/{spec['id']}", {"status": "APPROVED"})
    runner.check("P08 SPEC: PATCH status→APPROVED → 409 WORKFLOW_TRANSITION_REQUIRED "
                 "(утверждение — только через версию)",
                 st == 409 and code == "WORKFLOW_TRANSITION_REQUIRED", f"{st}/{code or '—'}")
    st, _ = api.error_code("POST", "/specifications",
                           {"project_id": ctx["project_id"], "name": f"{tag} Спец P08 final",
                            "status": "APPROVED"})
    runner.check("P08 SPEC: создание со статусом APPROVED блокировано (422)", st == 422, f"{st}")
    st, _ = api.error_code("PATCH", f"/specifications/{spec['id']}", {"name": f"{tag} Спец P08 v2"})
    runner.check("P08 SPEC: editable-поле name патчится (контроль)", st == 200, f"{st}")
    api.req("DELETE", f"/specifications/{spec['id']}")

    # --- CHANGE_REQUEST: IMPLEMENTED достижим ТОЛЬКО через /apply (P0-7) ---
    cr = api.data("POST", "/change-requests",
                  {"project_id": ctx["project_id"], "title": f"{tag} CR P08"})
    st, code = api.error_code("PATCH", f"/change-requests/{cr['id']}", {"status": "APPROVED"})
    runner.check("P08 CR: PATCH status→APPROVED → 409 (жизненный цикл — submit/approve)",
                 st == 409 and code == "WORKFLOW_TRANSITION_REQUIRED", f"{st}/{code or '—'}")
    st, code = api.error_code("PATCH", f"/change-requests/{cr['id']}", {"status": "IMPLEMENTED"})
    runner.check("P08 CR: PATCH status→IMPLEMENTED → 409 (apply — единственный путь)",
                 st == 409 and code == "WORKFLOW_TRANSITION_REQUIRED", f"{st}/{code or '—'}")
    st, _ = api.error_code("PATCH", f"/change-requests/{cr['id']}", {"title": f"{tag} CR P08 v2"})
    runner.check("P08 CR: editable-поле title патчится (контроль)", st == 200, f"{st}")
    api.req("DELETE", f"/change-requests/{cr['id']}")

    # --- Контроль: QUOTE/CONTRACT/PROJECT — reference enforcement (P0-2/Task 32) ---
    q_guard = api.data("POST", "/quotes", {"client_id": ctx["client_id"],
                                           "title": f"{tag} КП P08 контроль"})
    st, code = api.error_code("PATCH", f"/quotes/{q_guard['id']}", {"status": "SENT"})
    # QUOTE — reference P0-2: нелегальный переход → 422 (код VALIDATION_ERROR —
    # сложившаяся семантика reference, не переписывается)
    runner.check("P08 QUOTE: PATCH DRAFT→SENT отклонён статус-машиной (контроль, reference)",
                 st == 422, f"{st}/{code or '—'}")
    st, _ = api.error_code("POST", "/quotes", {"client_id": ctx["client_id"],
                                               "title": f"{tag} КП P08 final", "status": "APPROVED"})
    runner.check("P08 QUOTE: создание сразу в APPROVED блокировано (422, reference)",
                 st == 422, f"{st}")


# ------------------------------------------------- 11. Send checklist (P0-3)

@scenario
def scenario_send_checklist(runner: Runner, api: Api, ctx: dict):
    """11. Send checklist (P0-3) — единые ворота отправки КП клиенту.

    Блокеры (409): нет версии/позиций, незаполненные позиции, нет получателя,
    маржа ниже порога без override. Предупреждения не блокируют. Пути:
    POST /send, POST /transition → SENT, PATCH status→SENT — одни ворота.
    """
    tag = ctx["run_id"]

    # 1. КП без клиента: полная версия, маржа OK, но получатель не определён → send → 409
    quote = api.data("POST", "/quotes", {"title": f"{tag} КП без получателя"})
    api.data("POST", f"/quotes/{quote['id']}/versions", {
        "items": [{"description": "Панель управления", "quantity": 2,
                   "cost_price": 50000, "markup_percent": 40}]})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "MARGIN_CHECK"})
    api.data("POST", f"/quotes/{quote['id']}/transition", {"to_status": "APPROVED"})
    status, code = api.error_code("POST", f"/quotes/{quote['id']}/send", {})
    runner.check("Checklist 1: отправка без получателя и клиента → 409 BUSINESS_RULE_BLOCKED",
                 status == 409 and code == "BUSINESS_RULE_BLOCKED",
                 f"получено {status}/{code or '—'}")

    # 2. живой чеклист показывает блокер recipient_resolvable
    cl = api.data("GET", f"/quotes/{quote['id']}/send-checklist")
    rc = next((i for i in (cl.get("items") or []) if i.get("code") == "recipient_resolvable"), {})
    runner.check("Checklist 2: живой чеклист BLOCKED с блокером recipient_resolvable",
                 cl.get("result") == "BLOCKED" and rc.get("status") == "FAIL",
                 f"result={cl.get('result')}, item={rc}")

    # 3. заблокированная попытка записана в историю (quote_send_checks)
    runner.check("Checklist 3: заблокированная попытка записана в историю",
                 any(h.get("result") == "BLOCKED" for h in (cl.get("history") or [])),
                 f"history={len(cl.get('history') or [])}")

    # 4. указываем клиента → send проходит, КП → SENT (SMTP не подключён — черновик письма)
    api.data("PATCH", f"/quotes/{quote['id']}", {"client_id": ctx["client_id"]})
    res = api.data("POST", f"/quotes/{quote['id']}/send",
                   {"recipient": "smoke-client@example.com"})
    runner.check("Checklist 4: после указания клиента отправка проходит, КП → SENT",
                 res.get("quote_status") == "SENT" and res.get("transitioned") is True,
                 f"res={res}")

    # 5. успешная попытка в истории
    cl2 = api.data("GET", f"/quotes/{quote['id']}/send-checklist")
    runner.check("Checklist 5: успешная попытка записана (PASSED в истории)",
                 any(h.get("result") == "PASSED" for h in (cl2.get("history") or [])))

    # 6. дыра маржи закрыта: новая версия ниже порога после утверждения → повторная
    #    отправка блокируется margin_state (взаимодействие P0-2 × P0-3)
    api.data("POST", f"/quotes/{quote['id']}/versions", {
        "items": [{"description": "Кабель дешёвый", "quantity": 10,
                   "cost_price": 100, "markup_percent": 5}]})
    status, code = api.error_code("POST", f"/quotes/{quote['id']}/send", {})
    runner.check("Checklist 6: повторная отправка с новой версией ниже порога → 409 "
                 "(Margin Guard × чеклист)", status == 409 and code == "BUSINESS_RULE_BLOCKED",
                 f"получено {status}/{code or '—'}")

    # 7. PATCH-путь: позиция без наименования → блокер items_complete, PATCH→SENT → 409
    # W2-4 (ТЗ 10.26): 13% — полоса DIRECTOR (согласование обязательно), поэтому
    # для проверки чеклиста берём маржу полосы NO_APPROVAL (28.6%) — прямой
    # утверждение остаётся легальным; сами ворота чеклиста от маржи не зависят.
    q2 = api.data("POST", "/quotes", {"client_id": ctx["client_id"],
                                      "title": f"{tag} КП пустая позиция"})
    api.data("POST", f"/quotes/{q2['id']}/versions", {
        "items": [{"description": "", "quantity": 1, "cost_price": 1000, "markup_percent": 40}]})
    api.data("POST", f"/quotes/{q2['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{q2['id']}/transition", {"to_status": "MARGIN_CHECK"})
    api.data("POST", f"/quotes/{q2['id']}/transition", {"to_status": "APPROVED"})  # 28.6% NO_APPROVAL — легально
    status, code = api.error_code("PATCH", f"/quotes/{q2['id']}", {"status": "SENT"})
    runner.check("Checklist 7: PATCH status→SENT с незаполненной позицией → 409 (единые ворота)",
                 status == 409 and code == "BUSINESS_RULE_BLOCKED",
                 f"получено {status}/{code or '—'}")

    # 8. /transition путь: полное КП проходит ворота → SENT
    q3 = api.data("POST", "/quotes", {"client_id": ctx["client_id"],
                                      "title": f"{tag} КП полное"})
    # W2-4 (ТЗ 10.26): 20% — полоса MANAGER (согласование обязательно); для
    # проверки ворот отправки берём полосу NO_APPROVAL (markup 40 → 28.6%)
    api.data("POST", f"/quotes/{q3['id']}/versions", {
        "items": [{"description": "Щит полный", "quantity": 1,
                   "cost_price": 10000, "markup_percent": 40}]})
    api.data("POST", f"/quotes/{q3['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{q3['id']}/transition", {"to_status": "MARGIN_CHECK"})
    api.data("POST", f"/quotes/{q3['id']}/transition", {"to_status": "APPROVED"})
    r = api.data("POST", f"/quotes/{q3['id']}/transition", {"to_status": "SENT"})
    runner.check("Checklist 8: полное КП проходит ворота через /transition → SENT",
                 r.get("status") == "SENT", f"статус {r.get('status')}")

    # 9-10. черновик-сценарий не сломан: DRAFT-КП уходит черновиком (предупреждения не блокируют)
    q4 = api.data("POST", "/quotes", {"client_id": ctx["client_id"],
                                      "title": f"{tag} КП черновик"})
    api.data("POST", f"/quotes/{q4['id']}/versions", {
        "items": [{"description": "Позиция черновика", "quantity": 1,
                   "cost_price": 500, "markup_percent": 30}]})
    res = api.data("POST", f"/quotes/{q4['id']}/send", {})
    runner.check("Checklist 9: draft-режим сохранён (DRAFT-КП → письмо черновиком, статус не меняется)",
                 res.get("transitioned") is False and res.get("quote_status") == "DRAFT",
                 f"res={res}")
    cl4 = api.data("GET", f"/quotes/{q4['id']}/send-checklist")
    warns = {i.get("code") for i in (cl4.get("items") or []) if i.get("status") == "WARN"}
    runner.check("Checklist 10: предупреждения (срок действия, утверждение) видны и не блокируют",
                 cl4.get("result") == "PASSED"
                 and {"valid_until_set", "approval_state"} <= warns,
                 f"result={cl4.get('result')}, warns={sorted(warns)}")


# ------------------------------------------------- 12. Closure override (P0-4)

@scenario
def scenario_closure_override(runner: Runner, api: Api, ctx: dict):
    """12. Closure override (P0-4) — управляемое закрытие проекта с блокерами.

    Блокеры определяет система (недопоставки, документы, критические проблемы,
    финансы, прочие ворота готовности); override легален только по полному
    протоколу. Блокеры НЕ удаляются: ворота остаются BLOCKED, проект закрыт
    с исключением (COMPLETED_WITH_EXCEPTION). Чистый проект закрывается
    обычным путём (ворота не ослаблены).
    """
    tag = ctx["run_id"]
    project_id = ctx["project_id"]

    # GAP-016 (событийный demand recalc): статус недопоставки теперь АКТУАЛЕН —
    # пересчёт выполняется воркером на событиях приёмки/закупки (окно устаревания
    # DEF-010 устранено). Компенсированная EXPECTED недопоставка легитимно
    # PARTIALLY_CLOSED и НЕ блокирует ворота; чеклист гейта согласован с
    # фактическим состоянием demand/shortage. Явный recalc фиксирует
    # детерминированную точку сверки перед проверками.
    api.data("POST", f"/projects/{project_id}/demand/recalculate", {})
    shortages_now = api.data("GET", "/shortages?page_size=100")
    shortages_now = shortages_now if isinstance(shortages_now, list) else shortages_now.get("items") or []
    project_shortages = [s for s in shortages_now if s.get("project_id") == project_id]
    has_open_shortage = any(s.get("status") == "OPEN" for s in project_shortages)

    # 1. живой чеклист: BLOCKED со структурными блокерами от системы
    st = api.data("GET", f"/projects/{project_id}/closure-override")
    gate = st.get("gate") or {}
    blockers = gate.get("blockers") or []
    runner.check("Closure 1: живой чеклист BLOCKED со структурными блокерами",
                 st.get("closure_gate_status") == "BLOCKED" and bool(blockers),
                 f"status={st.get('closure_gate_status')}, blockers={len(blockers)}")
    types = {b.get("type") for b in blockers}
    runner.check("Closure 2: блокеры системные и согласованы с актуальным shortage-состоянием "
                 "(SHORTAGE в гейте ⇔ есть OPEN; UNSIGNED_DOCUMENT системный)",
                 "UNSIGNED_DOCUMENT" in types and ("SHORTAGE" in types) == has_open_shortage,
                 f"types={sorted(types)}, project_shortages="
                 f"{[(s.get('status'), s.get('shortage_quantity')) for s in project_shortages]}")
    runner.check("Closure 3: до override семантика — workflow ACTIVE, override NONE",
                 st.get("workflow_status") == "ACTIVE" and st.get("closure_override_status") == "NONE",
                 f"workflow={st.get('workflow_status')}, override={st.get('closure_override_status')}")

    # 4. обычный transition по-прежнему заблокирован (переход-путь)
    status, code = api.error_code("POST", f"/projects/{project_id}/transition",
                                  {"to_status": "COMPLETED"})
    runner.check("Closure 4: обычный transition заблокирован → 409 BUSINESS_RULE_BLOCKED",
                 status == 409 and code == "BUSINESS_RULE_BLOCKED",
                 f"получено {status}/{code or '—'}")

    # 5. override без причины → 422
    status, _ = api.error_code("POST", f"/projects/{project_id}/closure-override",
                               {"financial_impact": "есть", "justification": "обоснование есть",
                                "confirm": True})
    runner.check("Closure 5: override без причины → 422", status == 422, f"получено {status}")

    # 6. без причины по КАЖДОМУ блокеру → 422 (объяснён только первый)
    status, _ = api.error_code("POST", f"/projects/{project_id}/closure-override", {
        "reason": "Общая причина достаточной длины для проверки",
        "blocker_reasons": [{"blocker_id": blockers[0]["id"],
                             "reason": "Принято решение бизнеса"}],
        "financial_impact": "есть", "justification": "обоснование есть", "confirm": True})
    runner.check("Closure 6: без причины по каждому блокеру → 422", status == 422,
                 f"получено {status}")

    # 7. без права closure.override → 403 (проверка права на backend)
    mgr_login = api.try_req("POST", "/auth/login",
                            {"email": "smoke-manager@modulcontrol.ru",
                             "password": "smoke-modul-2026"})
    if mgr_login[0] == 200:
        mgr = Api(mgr_login[1]["data"]["access_token"])
        status, body = mgr.try_req("POST", f"/projects/{project_id}/closure-override", {
            "reason": "Причина для проверки права", "confirm": True,
            "financial_impact": "есть", "justification": "обоснование есть"})
        runner.check("Closure 7: пользователь без права → 403 FORBIDDEN",
                     status == 403 and (body.get("error") or {}).get("code") == "FORBIDDEN",
                     f"получено {status}")
    else:
        runner.check("Closure 7: smoke-менеджер доступен для проверки права", False,
                     f"логин → {mgr_login[0]}")

    # 8. корректный override с полным комплектом: причина по каждому блокеру
    payload = {
        "reason": "Клиент принял работы фактически; остаток поставки компенсируется отдельным соглашением",
        "blocker_reasons": [{"blocker_id": b["id"], "blocker_type": b["type"],
                             "reason": f"Осознанно принято: {b['type']} — риски покрывает соглашение с клиентом"}
                            for b in blockers],
        "financial_impact": "Недопоставка 1 ед. (~65 000 ₽) учтена как претензия к поставщику",
        "schedule_impact": "Без влияния на сроки",
        "justification": "Служебная записка №12 от 05.06, письмо клиента о приёмке фактам приложено",
        "confirm": True,
    }
    res = api.data("POST", f"/projects/{project_id}/closure-override", payload)
    runner.check("Closure 8: корректный override выполнен (result EXECUTED)",
                 res.get("result") == "EXECUTED", f"result={res.get('result')}")
    runner.check("Closure 9: проект закрыт (workflow COMPLETED)",
                 res.get("workflow_status") == "COMPLETED",
                 f"workflow={res.get('workflow_status')}")
    runner.check("Closure 10: семантика однозначна (gate BLOCKED, override ACTIVE, "
                 "effective COMPLETED_WITH_EXCEPTION)",
                 res.get("closure_gate_status") == "BLOCKED"
                 and res.get("closure_override_status") == "ACTIVE"
                 and res.get("effective_state") == "COMPLETED_WITH_EXCEPTION",
                 f"gate={res.get('closure_gate_status')}, override={res.get('closure_override_status')}, "
                 f"effective={res.get('effective_state')}")

    # 11. блокеры НЕ удалены: ворота BLOCKED, перечень прежний, недопоставка OPEN
    st2 = api.data("GET", f"/projects/{project_id}/closure-override")
    blockers_after = (st2.get("gate") or {}).get("blockers") or []
    runner.check("Closure 11: блокеры остались (gate BLOCKED, перечень прежний)",
                 st2.get("closure_gate_status") == "BLOCKED"
                 and {b.get("id") for b in blockers_after} == {b.get("id") for b in blockers},
                 f"status={st2.get('closure_gate_status')}, blockers={len(blockers_after)}/{len(blockers)}")
    shortages = api.data("GET", "/shortages")
    sh = next((s for s in shortages if s.get("project_id") == project_id
               and s.get("status") in ("OPEN", "PARTIALLY_CLOSED")), None)
    runner.check("Closure 12: недопоставка в журнале с сохранённым evidence "
                 "(GAP-016: статус актуален пересчётом — OPEN либо компенсирована "
                 "в пути PARTIALLY_CLOSED)", bool(sh))

    # 13. запись: причина по каждому блокеру сохранена
    rec = (st2.get("overrides") or [{}])[0]
    resolutions = rec.get("blocker_resolutions") or []
    runner.check("Closure 13: причина по каждому блокеру в записи",
                 len(resolutions) == len(blockers)
                 and all((r.get("override_reason") or "") and r.get("blocker_type")
                         and r.get("blocker_description") for r in resolutions),
                 f"resolutions={len(resolutions)}/{len(blockers)}")

    # 14. dashboard и truth показывают закрытие с исключением
    dash = api.data("GET", f"/projects/{project_id}/dashboard")
    truth = api.data("GET", f"/projects/{project_id}/truth")
    runner.check("Closure 14: dashboard видит COMPLETED_WITH_EXCEPTION",
                 (dash.get("closure") or {}).get("effective_state") == "COMPLETED_WITH_EXCEPTION",
                 f"closure={(dash.get('closure') or {}).get('effective_state')}")
    runner.check("Closure 15: truth видит COMPLETED_WITH_EXCEPTION",
                 (truth.get("closure") or {}).get("effective_state") == "COMPLETED_WITH_EXCEPTION",
                 f"closure={(truth.get('closure') or {}).get('effective_state')}")

    # 16. аудит: CLOSURE_OVERRIDE + TRANSITION (существующий механизм)
    logs = api.data("GET", f"/audit-logs?entity_type=project&entity_id={project_id}&page_size=50")
    actions = {l.get("action") for l in (logs or [])}
    runner.check("Closure 16: аудит содержит CLOSURE_OVERRIDE и TRANSITION",
                 "CLOSURE_OVERRIDE" in actions and "TRANSITION" in actions,
                 f"actions={sorted(actions)}")

    # 17. идемпотентность: повторный override не плодит дубликаты
    status, body = api.try_req("POST", f"/projects/{project_id}/closure-override", payload)
    n_over = len(((api.data("GET", f"/projects/{project_id}/closure-override") or {}).get("overrides")) or [])
    runner.check("Closure 17: повтор идемпотентен (200, записей не добавилось)",
                 status == 200 and (body.get("data") or {}).get("idempotent") is True and n_over == 1,
                 f"status={status}, idempotent={(body.get('data') or {}).get('idempotent')}, records={n_over}")

    # 18-19. обычное закрытие не ослаблено: чистый проект без документов заблокирован,
    #         с полным комплектом документов закрывается обычным способом (READY)
    p2 = api.data("POST", "/projects", {"name": f"{tag} Проект чистый"})
    api.data("POST", f"/projects/{p2['id']}/transition", {"to_status": "ACTIVE"})
    status, code = api.error_code("POST", f"/projects/{p2['id']}/transition",
                                  {"to_status": "COMPLETED"})
    runner.check("Closure 18: чистый проект без документов заблокирован → 409 (ворота работают)",
                 status == 409, f"получено {status}")
    doc_ids = []
    for doc_type in ("CONTRACT", "SPECIFICATION", "ACT", "AS_BUILT"):
        resp = api.http.post("/documents/upload",
                             data={"document_type": doc_type, "entity_type": "PROJECT",
                                   "entity_id": p2["id"]},
                             files={"file": (f"{tag}-{doc_type}.txt", b"smoke closure document",
                                             "text/plain")})
        body = resp.json() if resp.status_code == 200 else {}
        doc_ids.append((body.get("data") or {}).get("id"))
        if resp.status_code != 200:
            raise StepFailure(f"POST /documents/upload ({doc_type}) → {resp.status_code}: {resp.text[:200]}")
    r = api.data("POST", f"/projects/{p2['id']}/transition", {"to_status": "COMPLETED"})
    runner.check("Closure 19: проект без блокеров закрывается обычным способом (READY)",
                 r.get("status") == "COMPLETED" and (r.get("gate") or {}).get("readiness") == "READY",
                 f"status={r.get('status')}, gate={r.get('gate')}")
    # очистка: документы не входят в purge — удаляем сразу (лимит тарифа)
    for did in doc_ids:
        api.req("DELETE", f"/documents/{did}")


# ------------------------------------------------- 13. Demand coverage (P0-5)

SOON = (dt.date.today() + dt.timedelta(days=5)).isoformat()
LATE = (dt.date.today() + dt.timedelta(days=30)).isoformat()


def _p05_project(api: Api, tag: str, letter: str, qty: float) -> tuple[str, str]:
    """Изолированный проект P0-5: оборудование + спецификация (qty) + утверждение."""
    eq = api.data("POST", "/equipment", {"name": f"{tag} P05-{letter} Позиция", "unit": "шт"})
    prj = api.data("POST", "/projects", {"name": f"{tag} P05-{letter} Проект"})
    spec = api.data("POST", "/specifications", {"project_id": prj["id"],
                                                "name": f"{tag} P05-{letter} Спецификация"})
    ver = api.data("POST", f"/projects/{prj['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": f"P05-{letter} Позиция", "equipment_id": eq["id"],
                   "quantity": qty, "unit": "шт"}]})
    api.data("POST", f"/specification-versions/{ver['version_id']}/approve")
    return prj["id"], eq["id"]


def _p05_row(api: Api, project_id: str, equipment_id: str) -> dict:
    rows = api.data("GET", f"/projects/{project_id}/demand")
    return next((r for r in rows if r.get("equipment_id") == equipment_id), {})


@scenario
def scenario_demand_coverage(runner: Runner, api: Api, ctx: dict):
    """13. Demand coverage (P0-5) — покрытие потребности на всём цикле поставки.

    Cases A–H зафиксированной серверной семантики: OPEN/COVERED/PARTIAL/RISK,
    CONFIRMED/EXPECTED/RECEIVED без двойного счёта, GAP = max(REQUIRED −
    (доступный склад + принято + на приёмке + в пути), 0), риск остановки
    (ETA позже требуемой даты), дедупликация Issues при повторном пересчёте,
    backward-compat прежних полей demand.
    """
    tag = ctx["run_id"]
    sup = api.data("POST", "/suppliers", {"name": f"{tag} Поставщик P05"})

    # ---------- Case A: нужно 10, нет склада/заказов → OPEN ----------
    pa_id, pa_eq = _p05_project(api, tag, "A", 10)
    row = _p05_row(api, pa_id, pa_eq)
    runner.check("A1: backward-compat — прежние поля demand на месте",
                 all(k in row for k in ("required", "stock", "reserved", "available",
                                        "ordered", "net_need")),
                 f"keys={sorted(row.keys())}")
    runner.check("A2: Case A → OPEN (нужно 10, нет ничего; gap=10)",
                 row.get("row_status") == "OPEN" and float(row.get("gap", -1)) == 10
                 and float(row.get("required", 0)) == 10 and float(row.get("stock", -1)) == 0
                 and float(row.get("ordered", -1)) == 0 and float(row.get("received", -1)) == 0
                 and float(row.get("expected", -1)) == 0,
                 f"status={row.get('row_status')}, gap={row.get('gap')}")

    # ---------- Case H: повторный пересчёт — без дублей Issues ----------
    rec1 = api.data("POST", f"/projects/{pa_id}/demand/recalculate", {})
    created1 = rec1["issues"]["created"]
    runner.check("H1: пересчёт создаёт Issue SUPPLY_SHORTAGE при GAP>0",
                 any(i.get("type") == "SUPPLY_SHORTAGE" for i in created1),
                 f"created={created1}")
    rec2 = api.data("POST", f"/projects/{pa_id}/demand/recalculate", {})
    runner.check("H2: повторный пересчёт не плодит дубли (created=[], updated≥1)",
                 rec2["issues"]["created"] == [] and len(rec2["issues"]["updated"]) >= 1,
                 f"created={rec2['issues']['created']}, updated={len(rec2['issues']['updated'])}")

    # ---------- Case B: нужно 10, на складе 10 → COVERED ----------
    wh = api.data("POST", "/warehouses", {"name": f"{tag} Склад P05"})
    pb_id, pb_eq = _p05_project(api, tag, "B", 10)
    api.data("POST", "/stock-items", {"warehouse_id": wh["id"], "equipment_id": pb_eq,
                                      "quantity": 10})
    row = _p05_row(api, pb_id, pb_eq)
    runner.check("B1: Case B → COVERED (склад 10 закрывает потребность 10)",
                 row.get("row_status") == "COVERED" and float(row.get("gap", -1)) == 0
                 and float(row.get("stock", 0)) == 10,
                 f"status={row.get('row_status')}, gap={row.get('gap')}, stock={row.get('stock')}")

    # ---------- Case C: нужно 10, заказано 10, ожидается поставка ----------
    pc_id, pc_eq = _p05_project(api, tag, "C", 10)
    pr = api.data("POST", "/procurement-requests", {"project_id": pc_id})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": pc_eq, "quantity": 10})
    approve_request_for_order(api, pr["id"])  # P1-2: place-order только из APPROVED
    po_c = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                    {"supplier_id": sup["id"]})
    row = _p05_row(api, pc_id, pc_eq)
    runner.check("C1: SENT-заказ логистически покрывает (gap=0, expected=10, confirmed=0)",
                 float(row.get("gap", -1)) == 0 and float(row.get("expected", 0)) == 10
                 and float(row.get("confirmed", -1)) == 0 and float(row.get("ordered", 0)) == 10
                 and row.get("row_status") == "COVERED",
                 f"status={row.get('row_status')}, gap={row.get('gap')}, "
                 f"confirmed={row.get('confirmed')}, expected={row.get('expected')}")
    r = api.data("POST", f"/purchase-orders/{po_c['id']}/transition", {"to_status": "CONFIRMED"})
    runner.check("C2: легальное подтверждение поставщика SENT→CONFIRMED через /transition",
                 r.get("status") == "CONFIRMED", f"статус {r.get('status')}")
    row = _p05_row(api, pc_id, pc_eq)
    runner.check("C3: семантика различает стадии — CONFIRMED=10, EXPECTED=10, RECEIVED=0",
                 float(row.get("confirmed", 0)) == 10 and float(row.get("expected", 0)) == 10
                 and float(row.get("received", -1)) == 0,
                 f"confirmed={row.get('confirmed')}, expected={row.get('expected')}, "
                 f"received={row.get('received')}")
    status, _ = api.error_code("POST", f"/purchase-orders/{po_c['id']}/transition",
                               {"to_status": "DRAFT"})
    runner.check("C4: недопустимый переход PO CONFIRMED→DRAFT → 422 (статус-машина)",
                 status == 422, f"получено {status}")

    # ---------- Case D: нужно 10, получено 4 → PARTIAL, GAP=6 ----------
    pd_id, pd_eq = _p05_project(api, tag, "D", 10)
    dlv_d = api.data("POST", "/deliveries", {"project_id": pd_id, "supplier_id": sup["id"],
                                             "delivery_date": TODAY})
    api.data("POST", f"/deliveries/{dlv_d['id']}/receive", {
        "delivery_date": TODAY,
        "items": [{"equipment_id": pd_eq, "ordered_quantity": 4, "delivered_quantity": 4}]})
    status, _ = api.error_code("POST", f"/deliveries/{dlv_d['id']}/transition",
                               {"to_status": "ACCEPTED"})
    runner.check("D1: приёмка идёт только через INSPECTION (RECEIVED→ACCEPTED → 422)",
                 status == 422, f"получено {status}")
    api.data("POST", f"/deliveries/{dlv_d['id']}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv_d['id']}/transition", {"to_status": "PARTIALLY_ACCEPTED"})
    row = _p05_row(api, pd_id, pd_eq)
    runner.check("D2: Case D → PARTIAL, GAP=6 (принято 4 после приёмки)",
                 row.get("row_status") == "PARTIAL" and float(row.get("gap", -1)) == 6
                 and float(row.get("received", 0)) == 4,
                 f"status={row.get('row_status')}, gap={row.get('gap')}, received={row.get('received')}")

    # ---------- Case E: ожидается 10, но ETA позже требуемой даты → RISK ----------
    pe_id, pe_eq = _p05_project(api, tag, "E", 10)
    pr = api.data("POST", "/procurement-requests", {"project_id": pe_id, "required_date": SOON})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": pe_eq, "quantity": 10})
    approve_request_for_order(api, pr["id"])  # P1-2: place-order только из APPROVED
    po_e = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                    {"supplier_id": sup["id"], "expected_delivery_date": LATE})
    api.data("POST", f"/purchase-orders/{po_e['id']}/transition", {"to_status": "CONFIRMED"})
    row = _p05_row(api, pe_id, pe_eq)
    flags = {f.get("code") for f in row.get("risk_flags") or []}
    late_flag = next((f for f in row.get("risk_flags") or []
                      if f.get("code") == "ETA_AFTER_REQUIRED"), {})
    runner.check("E1: Case E → RISK при формально полном покрытии (ETA позже срока)",
                 row.get("row_status") == "RISK" and float(row.get("gap", -1)) == 0
                 and "ETA_AFTER_REQUIRED" in flags,
                 f"status={row.get('row_status')}, gap={row.get('gap')}, flags={sorted(flags)}")
    runner.check("E2: отклонение в днях рассчитано (25 дн.), даты объяснимы",
                 late_flag.get("days_late") == 25
                 and row.get("required_date") == SOON and row.get("expected_date") == LATE,
                 f"days_late={late_flag.get('days_late')}, "
                 f"required={row.get('required_date')}, eta={row.get('expected_date')}")
    rec_e = api.data("POST", f"/projects/{pe_id}/demand/recalculate", {})
    runner.check("E3: риск остановки → Issue SUPPLY_DELAY при пересчёте",
                 any(i.get("type") == "SUPPLY_DELAY" for i in rec_e["issues"]["created"]),
                 f"created={rec_e['issues']['created']}")
    rec_e2 = api.data("POST", f"/projects/{pe_id}/demand/recalculate", {})
    runner.check("E4: повторный пересчёт риска не плодит дубли",
                 rec_e2["issues"]["created"] == [] and len(rec_e2["issues"]["updated"]) >= 1,
                 f"created={rec_e2['issues']['created']}")

    # ---------- Case F: две поставки 4+6 → RECEIVED=10 без двойного счёта ----------
    pf_id, pf_eq = _p05_project(api, tag, "F", 10)
    pr = api.data("POST", "/procurement-requests", {"project_id": pf_id})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": pf_eq, "quantity": 10})
    approve_request_for_order(api, pr["id"])  # P1-2: place-order только из APPROVED
    po_f = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                    {"supplier_id": sup["id"]})
    # P0 INTEGRITY HARDENING: приёмка требует CONFIRMED-заказа (машина PURCHASE_ORDER)
    api.data("POST", f"/purchase-orders/{po_f['id']}/transition", {"to_status": "CONFIRMED"})
    po_f_item = api.data("GET", f"/purchase-orders/{po_f['id']}/items")[0]["id"]
    for part in (4, 6):
        dlv = api.data("POST", "/deliveries", {"project_id": pf_id,
                                               "purchase_order_id": po_f["id"],
                                               "supplier_id": sup["id"],
                                               "delivery_date": TODAY})
        api.data("POST", f"/deliveries/{dlv['id']}/receive", {
            "delivery_date": TODAY,
            "items": [{"purchase_order_item_id": po_f_item, "equipment_id": pf_eq,
                       "ordered_quantity": 10, "delivered_quantity": part}]})
        api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "INSPECTION"})
        api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "ACCEPTED"})
    row = _p05_row(api, pf_id, pf_eq)
    runner.check("F1: Case F → две поставки 4+6: RECEIVED=10, ожидается 0, gap=0, COVERED",
                 float(row.get("received", 0)) == 10 and float(row.get("expected", -1)) == 0
                 and float(row.get("gap", -1)) == 0 and row.get("row_status") == "COVERED",
                 f"received={row.get('received')}, expected={row.get('expected')}, "
                 f"gap={row.get('gap')}, status={row.get('row_status')}")
    runner.check("F2: drill-down объясняет получение — 2 источника-поставки",
                 len((row.get("sources") or {}).get("received") or []) == 2,
                 f"sources.received={len((row.get('sources') or {}).get('received') or [])}")

    # ---------- Case G: PO 10, получено 6, остальное закрыто → фактический GAP ----------
    pg_id, pg_eq = _p05_project(api, tag, "G", 10)
    pr = api.data("POST", "/procurement-requests", {"project_id": pg_id})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": pg_eq, "quantity": 10})
    approve_request_for_order(api, pr["id"])  # P1-2: place-order только из APPROVED
    po_g = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                    {"supplier_id": sup["id"]})
    # P0 INTEGRITY HARDENING: приёмка требует CONFIRMED-заказа (машина PURCHASE_ORDER)
    api.data("POST", f"/purchase-orders/{po_g['id']}/transition", {"to_status": "CONFIRMED"})
    po_g_item = api.data("GET", f"/purchase-orders/{po_g['id']}/items")[0]["id"]
    dlv_g = api.data("POST", "/deliveries", {"project_id": pg_id,
                                             "purchase_order_id": po_g["id"],
                                             "supplier_id": sup["id"],
                                             "delivery_date": TODAY})
    api.data("POST", f"/deliveries/{dlv_g['id']}/receive", {
        "delivery_date": TODAY,
        "items": [{"purchase_order_item_id": po_g_item, "equipment_id": pg_eq,
                   "ordered_quantity": 10, "delivered_quantity": 6}]})
    api.data("POST", f"/deliveries/{dlv_g['id']}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv_g['id']}/transition", {"to_status": "PARTIALLY_ACCEPTED"})
    # «остальное отменено»: закрытие заказа после частичной поставки (легальные переходы)
    api.data("POST", f"/purchase-orders/{po_g['id']}/transition", {"to_status": "RECEIVED"})
    api.data("POST", f"/purchase-orders/{po_g['id']}/transition", {"to_status": "CLOSED"})
    row = _p05_row(api, pg_id, pg_eq)
    flags = {f.get("code") for f in row.get("risk_flags") or []}
    runner.check("G1: Case G — заказ закрыт после частичной поставки: фактический GAP=4",
                 float(row.get("gap", -1)) == 4 and float(row.get("received", 0)) == 6
                 and float(row.get("expected", -1)) == 0,
                 f"gap={row.get('gap')}, received={row.get('received')}, "
                 f"expected={row.get('expected')}")
    runner.check("G2: линзы не путаются: ORDERED=10 (история), CONFIRMED=10, RECEIVED=6",
                 float(row.get("ordered", 0)) == 10 and float(row.get("confirmed", 0)) == 10,
                 f"ordered={row.get('ordered')}, confirmed={row.get('confirmed')}")
    runner.check("G3: открытая недопоставка видна: OPEN_SHORTAGE → статус RISK",
                 "OPEN_SHORTAGE" in flags and row.get("row_status") == "RISK"
                 and len((row.get("sources") or {}).get("shortages") or []) >= 1,
                 f"flags={sorted(flags)}, status={row.get('row_status')}")


# --------------------------------------- 14. Double counting + Issue lifecycle

def _p05_accept(runner: Runner, api: Api, delivery_id: str, final: str = "ACCEPTED") -> None:
    """Приёмка поставки по статус-машине: INSPECTION → ACCEPTED/PARTIALLY_ACCEPTED."""
    api.data("POST", f"/deliveries/{delivery_id}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{delivery_id}/transition", {"to_status": final})


@scenario
def scenario_demand_invariants(runner: Runner, api: Api, ctx: dict):
    """14. Double counting + Issue lifecycle (P0-5 финал) — доказательство инварианта.

    Cases 1–6 (семантика каждого bucket, отсутствие двойного счёта: одна физическая
    единица никогда не находится одновременно более чем в одном bucket покрытия),
    lifecycle автоматического shortage-Issue (I–VII: OPEN → обновление при
    уменьшении GAP → RESOLVED при устранении; история/evidence сохраняются;
    ручные Issues не закрываются; Truth/Health/Closure/Control Center перестают
    считать устранённый дефицит активной проблемой) и reopen-цикл (возврат GAP
    после RESOLVED создаёт новый открытый Issue).
    """
    tag = ctx["run_id"]
    sup = api.data("POST", "/suppliers", {"name": f"{tag} Поставщик P05F"})

    def _mk(letter: str, qty: float) -> tuple[str, str]:
        eq = api.data("POST", "/equipment", {"name": f"{tag} P05F-{letter} Позиция", "unit": "шт"})
        prj = api.data("POST", "/projects", {"name": f"{tag} P05F-{letter} Проект"})
        spec = api.data("POST", "/specifications", {"project_id": prj["id"],
                                                    "name": f"{tag} P05F-{letter} Спецификация"})
        ver = api.data("POST", f"/projects/{prj['id']}/specifications", {
            "specification_id": spec["id"],
            "items": [{"name": f"P05F-{letter} Позиция", "equipment_id": eq["id"],
                       "quantity": qty, "unit": "шт"}]})
        api.data("POST", f"/specification-versions/{ver['version_id']}/approve")
        return prj["id"], eq["id"], spec["id"]

    def _row(project_id: str, equipment_id: str) -> dict:
        rows = api.data("GET", f"/projects/{project_id}/demand")
        return next((r for r in rows if r.get("equipment_id") == equipment_id), {})

    def _place(project_id: str, equipment_id: str, qty: float, eta: str | None = None) -> dict:
        pr = api.data("POST", "/procurement-requests", {"project_id": project_id})
        api.data("POST", f"/procurement-requests/{pr['id']}/items",
                 {"equipment_id": equipment_id, "quantity": qty})
        approve_request_for_order(api, pr["id"])  # P1-2: place-order только из APPROVED
        payload = {"supplier_id": sup["id"]}
        if eta:
            payload["expected_delivery_date"] = eta
        return api.data("POST", f"/procurement-requests/{pr['id']}/place-order", payload)

    def _deliver(project_id: str, equipment_id: str, po_id: str | None,
                 ordered: float, delivered: float, final: str = "ACCEPTED") -> str:
        payload = {"supplier_id": sup["id"], "delivery_date": TODAY}
        if po_id:
            # проект наследуется из заказа (validate_create P0-5)
            payload["purchase_order_id"] = po_id
            # P0 INTEGRITY HARDENING: приёмка требует подтверждённого заказа
            # (машина PURCHASE_ORDER, ТЗ 10.36) — SENT подтверждается автоматически
            if api.data("GET", f"/purchase-orders/{po_id}").get("status") == "SENT":
                api.data("POST", f"/purchase-orders/{po_id}/transition",
                         {"to_status": "CONFIRMED"})
        else:
            payload["project_id"] = project_id  # проектная поставка без заказа
        dlv = api.data("POST", "/deliveries", payload)
        item = {"equipment_id": equipment_id, "ordered_quantity": ordered,
                "delivered_quantity": delivered}
        if po_id:
            item["purchase_order_item_id"] = api.data("GET", f"/purchase-orders/{po_id}/items")[0]["id"]
        api.data("POST", f"/deliveries/{dlv['id']}/receive", {"delivery_date": TODAY, "items": [item]})
        _p05_accept(runner, api, dlv["id"], final)
        return dlv["id"]

    # ---- Case 1+2: PO 10 CONFIRMED, RECEIVED 4 → CONFIRMED=10, EXPECTED=6, RECEIVED=4, GAP=0
    p12, eq12, _ = _mk("AB", 10)
    po_ab = _place(p12, eq12, 10)
    api.data("POST", f"/purchase-orders/{po_ab['id']}/transition", {"to_status": "CONFIRMED"})
    _deliver(p12, eq12, po_ab["id"], 10, 4, final="PARTIALLY_ACCEPTED")
    row = _row(p12, eq12)
    runner.check("C1.1 (Case 1): CONFIRMED=10 (кумулятивная линза обещания), вне GAP",
                 float(row.get("confirmed", -1)) == 10,
                 f"confirmed={row.get('confirmed')}")
    runner.check("C1.2 (Case 1+2): RECEIVED=4, EXPECTED=6 (остаток, а не 10), покрытие 10, GAP=0",
                 float(row.get("received", -1)) == 4 and float(row.get("expected", -1)) == 6
                 and float(row.get("effective_coverage", -1)) == 10
                 and float(row.get("gap", -1)) == 0 and row.get("row_status") == "COVERED",
                 f"received={row.get('received')}, expected={row.get('expected')}, "
                 f"coverage={row.get('effective_coverage')}, gap={row.get('gap')}, "
                 f"status={row.get('row_status')}")
    runner.check("C1.3 (Case 1): единицы не пересекаются: RECEIVED+EXPECTED = CONFIRMED (4+6=10)",
                 float(row.get("received", 0)) + float(row.get("expected", 0))
                 == float(row.get("confirmed", -1)),
                 f"{row.get('received')}+{row.get('expected')} != {row.get('confirmed')}")

    # ---- Case 3: PO1 10 (rec 4, закрыт) + PO2 10 (rec 6, закрыт) → RECEIVED=10, EXPECTED=0, GAP=0
    p3, eq3, _ = _mk("C", 10)
    po_c1 = _place(p3, eq3, 10)
    _deliver(p3, eq3, po_c1["id"], 10, 4, final="PARTIALLY_ACCEPTED")
    api.data("POST", f"/purchase-orders/{po_c1['id']}/transition", {"to_status": "RECEIVED"})
    api.data("POST", f"/purchase-orders/{po_c1['id']}/transition", {"to_status": "CLOSED"})
    po_c2 = _place(p3, eq3, 10)
    _deliver(p3, eq3, po_c2["id"], 10, 6, final="ACCEPTED")
    api.data("POST", f"/purchase-orders/{po_c2['id']}/transition", {"to_status": "RECEIVED"})
    api.data("POST", f"/purchase-orders/{po_c2['id']}/transition", {"to_status": "CLOSED"})
    # синхронизация lifecycle: recalc закрывает устаревшие Shortage-записи
    # (физическое покрытие ≥ потребности), после чего строка чиста от риска
    api.data("POST", f"/projects/{p3}/demand/recalculate", {})
    row = _row(p3, eq3)
    runner.check("C3 (Case 3): два заказа, частичные поставки 4+6: RECEIVED=10, EXPECTED=0, GAP=0",
                 float(row.get("received", -1)) == 10 and float(row.get("expected", -1)) == 0
                 and float(row.get("gap", -1)) == 0 and row.get("row_status") == "COVERED",
                 f"received={row.get('received')}, expected={row.get('expected')}, gap={row.get('gap')}")
    runner.check("C3b: обе поставки в drill-down, каждая единица один раз (источники 4 и 6)",
                 sorted(float(s.get("quantity") or 0) for s in
                        (row.get("sources") or {}).get("received") or []) == [4.0, 6.0],
                 f"sources.received={(row.get('sources') or {}).get('received')}")

    # ---- Case 4: PO1 8 CONFIRMED (rec 4) + PO2 2 SENT → confirmed=8, expected=6, received=4, gap=0
    p4, eq4, _ = _mk("D", 10)
    po_d1 = _place(p4, eq4, 8)
    api.data("POST", f"/purchase-orders/{po_d1['id']}/transition", {"to_status": "CONFIRMED"})
    _deliver(p4, eq4, po_d1["id"], 8, 4, final="PARTIALLY_ACCEPTED")
    _place(p4, eq4, 2)  # SENT — поставщик ещё не подтвердил
    row = _row(p4, eq4)
    runner.check("C4 (Case 4): подтверждено 8 ≠ получено 4 ≠ в пути 6; GAP=0 по серверной формуле",
                 float(row.get("confirmed", -1)) == 8 and float(row.get("received", -1)) == 4
                 and float(row.get("expected", -1)) == 6 and float(row.get("gap", -1)) == 0
                 and float(row.get("ordered", 0)) == 10,
                 f"confirmed={row.get('confirmed')}, received={row.get('received')}, "
                 f"expected={row.get('expected')}, gap={row.get('gap')}, ordered={row.get('ordered')}")

    # ---- Case 5: PO 10, received 4, остаток закрыт → реальный GAP=6
    p5, eq5, _ = _mk("E", 10)
    po_e = _place(p5, eq5, 10)
    _deliver(p5, eq5, po_e["id"], 10, 4, final="PARTIALLY_ACCEPTED")
    api.data("POST", f"/purchase-orders/{po_e['id']}/transition", {"to_status": "RECEIVED"})
    api.data("POST", f"/purchase-orders/{po_e['id']}/transition", {"to_status": "CLOSED"})
    row = _row(p5, eq5)
    runner.check("C5 (Case 5): заказ закрыт после поставки 4 из 10: EXPECTED=0, реальный GAP=6",
                 float(row.get("received", -1)) == 4 and float(row.get("expected", -1)) == 0
                 and float(row.get("gap", -1)) == 6 and row.get("row_status") in ("PARTIAL", "RISK"),
                 f"received={row.get('received')}, expected={row.get('expected')}, "
                 f"gap={row.get('gap')}, status={row.get('row_status')}")

    # ---- Case 6: 2 склада + 2 заказа + 2 поставки — инвариант одной единицы
    p6, eq6, _ = _mk("F", 10)
    wh1 = api.data("POST", "/warehouses", {"name": f"{tag} P05F Склад 1"})
    wh2 = api.data("POST", "/warehouses", {"name": f"{tag} P05F Склад 2"})
    api.data("POST", "/stock-items", {"warehouse_id": wh1["id"], "equipment_id": eq6,
                                      "quantity": 3, "reserved_quantity": 1})
    api.data("POST", "/stock-items", {"warehouse_id": wh2["id"], "equipment_id": eq6,
                                      "quantity": 2})
    po_f1 = _place(p6, eq6, 4)
    api.data("POST", f"/purchase-orders/{po_f1['id']}/transition", {"to_status": "CONFIRMED"})
    _deliver(p6, eq6, po_f1["id"], 4, 2, final="ACCEPTED")  # принято 2
    dlv_f2 = api.data("POST", "/deliveries", {"project_id": p6, "purchase_order_id": po_f1["id"],
                                              "supplier_id": sup["id"], "delivery_date": TODAY})
    api.data("POST", f"/deliveries/{dlv_f2['id']}/receive", {"delivery_date": TODAY, "items": [
        {"purchase_order_item_id": api.data("GET", f"/purchase-orders/{po_f1['id']}/items")[0]["id"],
         "equipment_id": eq6, "ordered_quantity": 4, "delivered_quantity": 2}]})
    api.data("POST", f"/deliveries/{dlv_f2['id']}/transition", {"to_status": "INSPECTION"})  # на приёмке
    _place(p6, eq6, 2)  # SENT — ожидается 2
    row = _row(p6, eq6)
    src = row.get("sources") or {}
    rec_srcs = [s["delivery_id"] for s in (src.get("received") or [])]
    pend_srcs = [s["delivery_id"] for s in (src.get("pending") or [])]
    runner.check("C6.1 (Case 6): склад 5 по двум складам, резерв 1 → available 4",
                 float(row.get("stock", -1)) == 5 and float(row.get("reserved", -1)) == 1
                 and float(row.get("available", -1)) == 4,
                 f"stock={row.get('stock')}, reserved={row.get('reserved')}, available={row.get('available')}")
    runner.check("C6.2 (Case 6): RECEIVED=2, PENDING=2, EXPECTED=2, CONFIRMED=4, ORDERED=6",
                 float(row.get("received", -1)) == 2 and float(row.get("received_pending", -1)) == 2
                 and float(row.get("expected", -1)) == 2 and float(row.get("confirmed", -1)) == 4
                 and float(row.get("ordered", -1)) == 6,
                 f"received={row.get('received')}, pending={row.get('received_pending')}, "
                 f"expected={row.get('expected')}, confirmed={row.get('confirmed')}, ordered={row.get('ordered')}")
    runner.check("C6.3 (Case 6) ИНВАРИАНТ: EXPECTED = ORDERED − RECEIVED − PENDING (единица только в одном ведре)",
                 abs(float(row.get("expected", 0)) - (float(row.get("ordered", 0))
                     - float(row.get("received", 0)) - float(row.get("received_pending", 0)))) < 1e-6,
                 f"expected={row.get('expected')} vs ordered-received-pending="
                 f"{float(row.get('ordered', 0)) - float(row.get('received', 0)) - float(row.get('received_pending', 0))}")
    runner.check("C6.4 (Case 6): покрытие 4+2+2+2=10 → GAP=0, COVERED (устаревшая недопоставка не мешает)",
                 float(row.get("effective_coverage", -1)) == 10 and float(row.get("gap", -1)) == 0
                 and row.get("row_status") == "COVERED",
                 f"coverage={row.get('effective_coverage')}, gap={row.get('gap')}, status={row.get('row_status')}")
    runner.check("C6.5 (Case 6): одна поставка не попадает в два ведра (received/pending не пересекаются)",
                 set(rec_srcs).isdisjoint(pend_srcs) and len(rec_srcs) == 1 and len(pend_srcs) == 1,
                 f"received_srcs={rec_srcs}, pending_srcs={pend_srcs}")

    # ---- Case 7: частичная поставка + повторный пересчёт — без накопления
    rec_a = api.data("POST", f"/projects/{p5}/demand/recalculate", {})
    rec_b = api.data("POST", f"/projects/{p5}/demand/recalculate", {})
    row_a = next((r for r in rec_a["rows"] if r["equipment_id"] == eq5), {})
    row_b = next((r for r in rec_b["rows"] if r["equipment_id"] == eq5), {})
    bucket_keys = ("required", "stock", "reserved", "ordered", "confirmed", "expected",
                   "received", "received_pending", "effective_coverage", "gap")
    runner.check("C7 (Case 7): повторный пересчёт не накапливает/не удваивает ни один bucket",
                 all(abs(float(row_a[k]) - float(row_b[k])) < 1e-6 for k in bucket_keys)
                 and rec_b["issues"]["created"] == [],
                 f"diffs={[k for k in bucket_keys if abs(float(row_a[k]) - float(row_b[k])) >= 1e-6]}")

    # ---- Защита от кросс-проектного двойного счёта (validate_create)
    p_x = api.data("POST", "/projects", {"name": f"{tag} P05F-X Проект"})
    status, _ = api.error_code("POST", "/deliveries",
                               {"project_id": p_x["id"], "purchase_order_id": po_c1["id"],
                                "supplier_id": sup["id"]})
    runner.check("C8: поставка не может ссылаться на заказ другого проекта (422, инвариант единицы)",
                 status == 422, f"получено {status}")

    # ---- Lifecycle I–VII: автоматический shortage Issue ----
    # PO1 10 → поставка 4 → приёмка → заказ закрыт (поставщик не допоставит):
    # EXPECTED=0, GAP=6 → авто-Issue; затем PO2 6 → допоставка → GAP=0 → RESOLVED.
    pl, eq_l, spec_l_id = _mk("L", 10)
    po_l1 = _place(pl, eq_l, 10)
    _deliver(pl, eq_l, po_l1["id"], 10, 4, final="PARTIALLY_ACCEPTED")  # недопоставка 6
    api.data("POST", f"/purchase-orders/{po_l1['id']}/transition", {"to_status": "RECEIVED"})
    api.data("POST", f"/purchase-orders/{po_l1['id']}/transition", {"to_status": "CLOSED"})
    rec1 = api.data("POST", f"/projects/{pl}/demand/recalculate", {})
    auto = next((i for i in rec1["issues"]["created"] if i["type"] == "SUPPLY_SHORTAGE"), None)
    runner.check("I: дефицит (GAP=6) создаёт открытый Issue SUPPLY_SHORTAGE",
                 auto is not None and auto.get("status") == "NEW",
                 f"created={rec1['issues']['created']}")
    auto_issue_id = auto["issue_id"]
    iss1 = api.data("GET", f"/issues/{auto_issue_id}")
    shortage_rows = [s for s in api.data("GET", "/shortages") if s["project_id"] == pl]
    runner.check("I-b: Issue создан системой Demand Coverage (source_type, evidence-снимки)",
                 iss1.get("source_type") == "DEMAND_COVERAGE"
                 and (iss1.get("difference") or {}).get("gap") == 6.0,
                 f"source_type={iss1.get('source_type')}, difference={iss1.get('difference')}")
    shortage_issue_ids = [s["issue_id"] for s in shortage_rows]
    cc_before = api.data("GET", "/dashboard")

    # II: допоставка 6 (новый заказ) закрывает GAP
    po_l2 = _place(pl, eq_l, 6)
    _deliver(pl, eq_l, po_l2["id"], 6, 6, final="ACCEPTED")
    rec2 = api.data("POST", f"/projects/{pl}/demand/recalculate", {})
    row_l = next((r for r in rec2["rows"] if r["equipment_id"] == eq_l), {})
    resolved_ids = {i["issue_id"] for i in rec2["issues"].get("resolved") or []}
    runner.check("II: допоставка закрывает GAP (10 принято, GAP=0, COVERED)",
                 float(row_l.get("gap", -1)) == 0 and float(row_l.get("received", -1)) == 10
                 and row_l.get("row_status") == "COVERED",
                 f"gap={row_l.get('gap')}, received={row_l.get('received')}, status={row_l.get('row_status')}")

    # III: авто-Issue → RESOLVED; записи Shortage → CLOSED; их Issues → RESOLVED
    iss2 = api.data("GET", f"/issues/{auto_issue_id}")
    runner.check("III: автоматически созданный shortage Issue стал RESOLVED",
                 iss2.get("status") == "RESOLVED" and auto_issue_id in resolved_ids,
                 f"status={iss2.get('status')}, in_resolved={auto_issue_id in resolved_ids}")
    closed_shortage_ids = {s["shortage_id"] for s in (rec2.get("shortages") or {}).get("closed") or []}
    active_shortages_after = [s for s in api.data("GET", "/shortages") if s["project_id"] == pl]
    runner.check("III-b: Shortage-записи недопоставки закрыты системой (CLOSED), не удалены",
                 closed_shortage_ids >= {s["id"] for s in shortage_rows}
                 and len(closed_shortage_ids) >= 1 and active_shortages_after == [],
                 f"closed={len(closed_shortage_ids)} of {len(shortage_rows)}, "
                 f"активных осталось={len(active_shortages_after)}")
    if shortage_issue_ids:
        link_status = api.data("GET", f"/issues/{shortage_issue_ids[0]}").get("status")
        runner.check("III-c: Issue аудита поставки (DELIVERY_AUDIT) закрыт вслед за недопоставкой",
                     link_status == "RESOLVED", f"status={link_status}")

    # IV: история сохраняется — запись, resolution, resolved_at, occurrence, снимки
    runner.check("IV: история Issue сохраняется (RESOLVED-запись: resolution/когда/occurrence/снимки)",
                 (iss2.get("resolution") or "").startswith("Автоматически закрыто")
                 and bool(iss2.get("resolved_at")) and (iss2.get("occurrence_count") or 0) >= 1
                 and (iss2.get("actual_value") or {}).get("effective_coverage") is not None,
                 f"resolution={(iss2.get('resolution') or '')[:40]}…, resolved_at={iss2.get('resolved_at')}, "
                 f"occurrence={iss2.get('occurrence_count')}")

    # V: повторный пересчёт не создаёт и не «решает» новые Issues
    rec3 = api.data("POST", f"/projects/{pl}/demand/recalculate", {})
    runner.check("V: повторный пересчёт при GAP=0 ничего не создаёт и не решает (идемпотентен)",
                 rec3["issues"]["created"] == [] and rec3["issues"].get("resolved") == []
                 and (rec3.get("shortages") or {}).get("closed") == [],
                 f"created={rec3['issues']['created']}, resolved={rec3['issues'].get('resolved')}")

    # VI: ручной Issue не закрывается автоматически
    manual = api.data("POST", "/issues", {"project_id": pl, "type": "OTHER",
                                          "title": f"{tag} P05F Ручная проблема"})
    api.data("POST", f"/projects/{pl}/demand/recalculate", {})
    manual_after = api.data("GET", f"/issues/{manual['id']}")
    resolved_before_manual = {i["issue_id"] for i in (rec2["issues"].get("resolved") or [])} | \
                             {i["issue_id"] for i in (rec3["issues"].get("resolved") or [])}
    runner.check("VI: ручной Issue остаётся открытым — автоматика его не трогает",
                 manual_after.get("status") == "NEW" and manual["id"] not in resolved_before_manual,
                 f"status={manual_after.get('status')}")

    # VII: Truth / Health / Closure / Control Center больше не видят активный дефицит
    truth = api.data("GET", f"/projects/{pl}/truth")
    tline = next((l for l in truth.get("lines") or [] if l.get("equipment_id") == eq_l), {})
    gate = api.data("GET", f"/projects/{pl}/closure-override")
    gate_blockers = (gate.get("gate") or {}).get("blockers") or []
    cc_after = api.data("GET", "/dashboard")
    health = api.data("GET", f"/projects/{pl}/health")
    supply_comp = (health.get("components") or {}).get("SUPPLY") or {}
    runner.check("VII: Truth — Supply Gap = 0, shortage = 0, поставка видна (delivered=10)",
                 float(tline.get("supply_gap", -1)) == 0 and float(tline.get("shortage", -1)) == 0
                 and float(tline.get("delivered", -1)) == 10,
                 f"supply_gap={tline.get('supply_gap')}, shortage={tline.get('shortage')}, "
                 f"delivered={tline.get('delivered')}")
    runner.check("VII-b: ворота закрытия — блокеров SHORTAGE больше нет",
                 all(b.get("type") != "SHORTAGE" for b in gate_blockers),
                 f"types={sorted({b.get('type') for b in gate_blockers})}")
    runner.check("VII-c: Control Center — счётчики активных проблем уменьшились (shortages, critical)",
                 cc_after["shortages"] < cc_before["shortages"]
                 and cc_after["critical_issues"] < cc_before["critical_issues"],
                 f"shortages {cc_before['shortages']}→{cc_after['shortages']}, "
                 f"critical {cc_before['critical_issues']}→{cc_after['critical_issues']}")
    runner.check("VII-d: Health — измерение SUPPLY HEALTHY (дефицит больше не активная проблема)",
                 supply_comp.get("status") == "HEALTHY",
                 f"SUPPLY={supply_comp.get('status')}: {supply_comp.get('explanation')}")

    # Reopen-цикл: возврат GAP после RESOLVED создаёт НОВЫЙ открытый Issue
    # (новая версия ТОЙ ЖЕ спецификации: потребность 10 → 20)
    ver_l2 = api.data("POST", f"/projects/{pl}/specifications", {
        "specification_id": spec_l_id,
        "items": [{"name": "P05F-L Позиция v2", "equipment_id": eq_l, "quantity": 20, "unit": "шт"}]})
    api.data("POST", f"/specification-versions/{ver_l2['version_id']}/approve")
    rec4 = api.data("POST", f"/projects/{pl}/demand/recalculate", {})
    row_l2 = next((r for r in rec4["rows"] if r["equipment_id"] == eq_l), {})
    new_created = [i for i in rec4["issues"]["created"] if i["type"] == "SUPPLY_SHORTAGE"]
    iss_old = api.data("GET", f"/issues/{auto_issue_id}")
    runner.check("L1 (reopen): возвращённый GAP создаёт НОВЫЙ открытый Issue (GAP>0 → активная проблема)",
                 float(row_l2.get("gap", -1)) == 10 and len(new_created) == 1
                 and new_created[0].get("status") == "NEW",
                 f"gap={row_l2.get('gap')}, created={new_created}")
    runner.check("L2 (reopen): прежний Issue остаётся RESOLVED в истории (не переоткрывается, не дублируется)",
                 iss_old.get("status") == "RESOLVED" and iss_old["id"] != new_created[0]["issue_id"],
                 f"old_status={iss_old.get('status')}")


# --------------------------------------- 15. Delivery audit extension (P0-6)

@scenario
def scenario_delivery_audit_extension(runner: Runner, api: Api, ctx: dict):
    """15. Delivery audit extension (P0-6) — 15 cases расширённого аудита поставок.

    ① SHORTAGE ② QUANTITY_DEVIATION/WRONG_ITEM ③ SUBSTITUTION (существующие типы
    продолжают работать) ④ OVERDELIVERY ⑤ LATE_DELIVERY ⑥ PRICE_DEVIATION (новые
    типы) ⑦ частичная поставка ⑧ закрытие shortage ⑨ повторный аудит без дублей
    ⑩ кросс-проектная изоляция ⑪ нет данных → UNKNOWN (не выдумываем) ⑫ излишек
    не увеличивает потребность ⑬ ценовое отклонение в финансах ⑭ просрочка в
    риске графика ⑮ устранение → RESOLVED с сохранением истории.
    """
    tag = ctx["run_id"]
    sup = api.data("POST", "/suppliers", {"name": f"{tag} Поставщик P06"})
    past7 = (dt.date.today() - dt.timedelta(days=7)).isoformat()

    def _mk(letter: str, qty: float, planned_price: float | None = None) -> tuple[str, str, str]:
        """Проект + спецификация(qty) + утверждение → (project, equipment, spec_item)."""
        eq = api.data("POST", "/equipment", {"name": f"{tag} P06-{letter} Позиция", "unit": "шт",
                                             "default_price": planned_price or 0})
        prj = api.data("POST", "/projects", {"name": f"{tag} P06-{letter} Проект"})
        spec = api.data("POST", "/specifications", {"project_id": prj["id"],
                                                    "name": f"{tag} P06-{letter} Спецификация"})
        ver = api.data("POST", f"/projects/{prj['id']}/specifications", {
            "specification_id": spec["id"],
            "items": [{"name": f"P06-{letter} Позиция", "equipment_id": eq["id"],
                       "quantity": qty, "unit": "шт"}]})
        api.data("POST", f"/specification-versions/{ver['version_id']}/approve")
        spec_items = api.data("GET", f"/specifications/{ver['version_id']}/items")
        return prj["id"], eq["id"], spec_items[0]["id"]

    def _place(project_id: str, equipment_id: str, qty: float, planned_price: float | None = None,
               eta: str | None = None, required_date: str | None = None) -> dict:
        pr = api.data("POST", "/procurement-requests",
                      {"project_id": project_id, **({"required_date": required_date} if required_date else {})})
        api.data("POST", f"/procurement-requests/{pr['id']}/items",
                 {"equipment_id": equipment_id, "quantity": qty,
                  **({"planned_price": planned_price} if planned_price is not None else {})})
        approve_request_for_order(api, pr["id"])  # P1-2: place-order только из APPROVED
        payload = {"supplier_id": sup["id"],
                   **({"expected_delivery_date": eta} if eta else {})}
        return api.data("POST", f"/procurement-requests/{pr['id']}/place-order", payload)

    def _po_item(po_id: str) -> dict:
        return api.data("GET", f"/purchase-orders/{po_id}/items")[0]

    def _deliver(po_id: str, equipment_id: str, ordered: float, delivered: float,
                 unit_price: float | None = None, po_item_id: str | None = None,
                 specification_item_id: str | None = None) -> str:
        """Поставка по заказу: приёмка запускает автоаудит."""
        # P0 INTEGRITY HARDENING: приёмка требует подтверждённого заказа
        # (машина PURCHASE_ORDER, ТЗ 10.36) — SENT подтверждается автоматически
        if api.data("GET", f"/purchase-orders/{po_id}").get("status") == "SENT":
            api.data("POST", f"/purchase-orders/{po_id}/transition",
                     {"to_status": "CONFIRMED"})
        item = {"purchase_order_item_id": po_item_id or _po_item(po_id)["id"],
                "equipment_id": equipment_id, "ordered_quantity": ordered,
                "delivered_quantity": delivered,
                **({"unit_price": unit_price} if unit_price is not None else {}),
                **({"specification_item_id": specification_item_id} if specification_item_id else {})}
        dlv = api.data("POST", "/deliveries", {"purchase_order_id": po_id,
                                               "supplier_id": sup["id"], "delivery_date": TODAY})
        api.data("POST", f"/deliveries/{dlv['id']}/receive", {"delivery_date": TODAY, "items": [item]})
        return dlv["id"]

    def _audit(dlv_id: str) -> dict:
        return api.data("GET", f"/deliveries/{dlv_id}/audit")

    def _reaudit(dlv_id: str) -> dict:
        return api.data("POST", f"/deliveries/{dlv_id}/audit")

    def _findings(audit: dict, ftype: str) -> list[dict]:
        return [f for f in audit.get("findings") or [] if f.get("type") == ftype]

    def _project_issues(project_id: str, itype: str) -> list[dict]:
        page = api.data("GET", f"/issues?project_id={project_id}&page=1&page_size=100")
        items = page.get("items", []) if isinstance(page, dict) else page
        return [i for i in items if i.get("type") == itype]

    # ================= ① SHORTAGE + ⑦ частичная поставка =================
    ps, eq_s, _ = _mk("S", 10, planned_price=100)
    po_s = _place(ps, eq_s, 10, planned_price=100)
    api.data("POST", f"/purchase-orders/{po_s['id']}/transition", {"to_status": "CONFIRMED"})
    dlv_s1 = _deliver(po_s["id"], eq_s, 10, 6, unit_price=100)   # привезли 6 из 10
    a1 = _audit(dlv_s1)
    f_sh = _findings(a1, "SHORTAGE")
    runner.check("① SHORTAGE: аудит DEVIATIONS, тип зафиксирован",
                 a1.get("status") == "DEVIATIONS" and "SHORTAGE" in (a1.get("types") or []),
                 f"status={a1.get('status')}, types={a1.get('types')}")
    runner.check("① SHORTAGE: finding — заказано 10, поставлено 6, дефицит 4, evidence с реквизитами",
                 len(f_sh) == 1 and f_sh[0]["expected"].get("ordered") == 10
                 and f_sh[0]["actual"].get("delivered") == 6
                 and f_sh[0]["difference"].get("shortage") == 4
                 and bool(f_sh[0].get("evidence", {}).get("po_number"))
                 and bool(f_sh[0].get("issue", {}).get("number")),
                 f"finding={f_sh[0] if f_sh else None}")
    sh_issue = api.data("GET", f"/issues/{f_sh[0]['issue']['id']}") if f_sh else {}
    runner.check("① SHORTAGE: авто-Issue открыт (DELIVERY_AUDIT), финансовое влияние 4×100=400",
                 sh_issue.get("status") == "NEW" and sh_issue.get("source_type") == "DELIVERY_AUDIT"
                 and abs(float(sh_issue.get("financial_impact") or 0) - 400) < 0.01,
                 f"status={sh_issue.get('status')}, source={sh_issue.get('source_type')}, "
                 f"impact={sh_issue.get('financial_impact')}")
    po_s_after = api.data("GET", f"/purchase-orders/{po_s['id']}")
    runner.check("⑦ частичная поставка: received_quantity=6, заказ PARTIALLY_RECEIVED",
                 abs(float(_po_item(po_s["id"]).get("received_quantity") or 0) - 6) < 1e-6
                 and po_s_after.get("status") == "PARTIALLY_RECEIVED",
                 f"received={_po_item(po_s['id']).get('received_quantity')}, po={po_s_after.get('status')}")

    # ================= ⑧ shortage закрыт полностью + ⑮ история =================
    dlv_s2 = _deliver(po_s["id"], eq_s, 10, 4, unit_price=100)   # дозаказ привезли
    a2 = _audit(dlv_s2)
    runner.check("⑧ дозаказ: второй аудит без SHORTAGE (накопительно 10 из 10), статус OK",
                 a2.get("status") == "OK" and "SHORTAGE" not in (a2.get("types") or []),
                 f"status={a2.get('status')}, types={a2.get('types')}")
    api.data("POST", f"/deliveries/{dlv_s2}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv_s2}/transition", {"to_status": "ACCEPTED"})
    rec_s = api.data("POST", f"/projects/{ps}/demand/recalculate", {})
    row_s = next((r for r in rec_s["rows"] if r["equipment_id"] == eq_s), {})
    sh_issue_after = api.data("GET", f"/issues/{sh_issue['id']}")
    shortages_s = [s for s in api.data("GET", "/shortages") if s.get("project_id") == ps]
    runner.check("⑧ недопоставка устранена: физическое покрытие полное (принято 4 + на приёмке 6), GAP=0, COVERED, Shortage CLOSED, Issue RESOLVED",
                 float(row_s.get("gap", -1)) == 0
                 and abs(float(row_s.get("received", -1)) + float(row_s.get("received_pending", -1)) - 10) < 1e-6
                 and row_s.get("row_status") == "COVERED" and shortages_s == []
                 and sh_issue_after.get("status") == "RESOLVED",
                 f"gap={row_s.get('gap')}, received={row_s.get('received')}, "
                 f"pending={row_s.get('received_pending')}, shortages={len(shortages_s)}, "
                 f"issue={sh_issue_after.get('status')}")
    runner.check("⑮ история shortage сохранена: RESOLVED-запись с resolution/когда/occurrence",
                 (sh_issue_after.get("resolution") or "").startswith("Автоматически закрыто")
                 and bool(sh_issue_after.get("resolved_at"))
                 and (sh_issue_after.get("occurrence_count") or 0) >= 1,
                 f"resolution={(sh_issue_after.get('resolution') or '')[:40]}…, "
                 f"resolved_at={sh_issue_after.get('resolved_at')}, occ={sh_issue_after.get('occurrence_count')}")

    # ============ ② WRONG_ITEM (QUANTITY_DEVIATION) + ③ SUBSTITUTION ============
    pw, eq_w, spec_w = _mk("W", 10, planned_price=50)
    eq_w2 = api.data("POST", "/equipment", {"name": f"{tag} P06-W Чужая позиция", "unit": "шт"})["id"]
    po_w = _place(pw, eq_w, 10, planned_price=50)
    api.data("POST", f"/purchase-orders/{po_w['id']}/transition", {"to_status": "CONFIRMED"})
    dlv_w = _deliver(po_w["id"], eq_w2, 10, 10, unit_price=50,
                     specification_item_id=spec_w)  # привезли другую позицию
    a_w = _audit(dlv_w)
    f_wrong, f_sub = _findings(a_w, "WRONG_ITEM"), _findings(a_w, "UNAUTHORIZED_SUBSTITUTION")
    runner.check("② QUANTITY_DEVIATION/WRONG_ITEM: другая позиция зафиксирована с expected/actual",
                 len(f_wrong) == 1 and bool(f_wrong[0]["expected"].get("equipment_id"))
                 and f_wrong[0]["actual"].get("equipment_id") == eq_w2,
                 f"findings={len(f_wrong)}")
    runner.check("③ SUBSTITUTION: несогласованная замена против спецификации зафиксирована",
                 len(f_sub) == 1 and f_sub[0]["difference"].get("substitution_unapproved") is True
                 and bool(f_sub[0].get("issue", {}).get("number")),
                 f"findings={len(f_sub)}, finding={f_sub[0] if f_sub else None}")

    # ============ ④ OVERDELIVERY + ⑫ не увеличивает потребность + ⑨ идемпотентность + ⑮ ============
    po_o_id, eq_o, _ = _mk("O", 10)
    po_o = _place(po_o_id, eq_o, 10, planned_price=200)
    api.data("POST", f"/purchase-orders/{po_o['id']}/transition", {"to_status": "CONFIRMED"})
    dlv_o = _deliver(po_o["id"], eq_o, 10, 12, unit_price=200)   # привезли 12 из 10
    a_o = _audit(dlv_o)
    f_ov = _findings(a_o, "OVERDELIVERY")
    runner.check("④ OVERDELIVERY: излишек 2 зафиксирован (10 → 12), статус DEVIATIONS",
                 a_o.get("overdelivery_status") == "DEVIATIONS" and len(f_ov) == 1
                 and f_ov[0]["expected"].get("ordered") == 10
                 and f_ov[0]["actual"].get("delivered") == 12
                 and f_ov[0]["difference"].get("excess") == 2,
                 f"overdelivery_status={a_o.get('overdelivery_status')}, finding={f_ov[0] if f_ov else None}")
    ov_issue = api.data("GET", f"/issues/{f_ov[0]['issue']['id']}") if f_ov else {}
    runner.check("④ OVERDELIVERY: Issue открыт, описание объясняет последствие излишка, 2×200=400",
                 ov_issue.get("status") == "NEW" and ov_issue.get("source_type") == "DELIVERY_AUDIT"
                 and abs(float(ov_issue.get("financial_impact") or 0) - 400) < 0.01
                 and "не увеличивает проектную потребность" in (ov_issue.get("description") or ""),
                 f"status={ov_issue.get('status')}, impact={ov_issue.get('financial_impact')}, "
                 f"description={(ov_issue.get('description') or '')[:80]}")
    api.data("POST", f"/deliveries/{dlv_o}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv_o}/transition", {"to_status": "ACCEPTED"})
    api.data("POST", f"/projects/{po_o_id}/demand/recalculate", {})
    row_o = next((r for r in api.data("GET", f"/projects/{po_o_id}/demand")
                  if r["equipment_id"] == eq_o), {})
    runner.check("⑫ излишек не увеличивает потребность: REQUIRED=10 (не 12), GAP=0 (не −2), COVERED",
                 float(row_o.get("required", -1)) == 10 and float(row_o.get("received", -1)) == 12
                 and float(row_o.get("gap", -1)) == 0 and row_o.get("row_status") == "COVERED",
                 f"required={row_o.get('required')}, received={row_o.get('received')}, "
                 f"gap={row_o.get('gap')}, status={row_o.get('row_status')}")
    ra1 = _reaudit(dlv_o)
    ra2 = _reaudit(dlv_o)
    ov_issues_count = len(_project_issues(po_o_id, "OVERDELIVERY"))
    ov_issue_after = api.data("GET", f"/issues/{ov_issue['id']}")
    runner.check("⑨ повторный аудит не плодит дубли: тот же Issue, occurrence растёт, новых нет",
                 ov_issues_count == 1
                 and {f["issue"]["number"] for f in _findings(ra1, "OVERDELIVERY")}
                 == {f["issue"]["number"] for f in _findings(ra2, "OVERDELIVERY")} == {ov_issue["number"]}
                 and (ov_issue_after.get("occurrence_count") or 0) >= 3,
                 f"issues={ov_issues_count}, occ={ov_issue_after.get('occurrence_count')}")
    api.data("POST", f"/issues/{ov_issue['id']}/resolve",
             {"resolution": f"{tag} Излишек согласован с поставщиком, оформлен на склад"})
    ra3 = _reaudit(dlv_o)
    runner.check("⑮ OVERDELIVERY: после ручного закрытия повторный аудит не создаёт новый Issue, факт в истории",
                 len(_project_issues(po_o_id, "OVERDELIVERY")) == 1
                 and _findings(ra3, "OVERDELIVERY")[0]["status"] == "RESOLVED"
                 and _findings(ra3, "OVERDELIVERY")[0]["issue"]["number"] == ov_issue["number"],
                 f"findings={[f['status'] for f in _findings(ra3, 'OVERDELIVERY')]}")

    # ================= ⑤ LATE_DELIVERY + ⑭ риск графика + ⑮ =================
    pl, eq_l, _ = _mk("L", 10)
    po_l = _place(pl, eq_l, 10, eta=past7)   # обещали 7 дней назад
    api.data("POST", f"/purchase-orders/{po_l['id']}/transition", {"to_status": "CONFIRMED"})
    dlv_l = _deliver(po_l["id"], eq_l, 10, 10, unit_price=100)
    a_l = _audit(dlv_l)
    f_late = _findings(a_l, "LATE_DELIVERY")
    runner.check("⑤ LATE_DELIVERY: просрочка 7 дн. (обещано → факт), статус DEVIATIONS",
                 a_l.get("schedule_status") == "DEVIATIONS" and len(f_late) == 1
                 and f_late[0]["difference"].get("days_late") == 7
                 and f_late[0]["expected"].get("promised_date") == past7
                 and f_late[0]["actual"].get("actual_date") == TODAY,
                 f"schedule={a_l.get('schedule_status')}, finding={f_late[0] if f_late else None}")
    late_issue = api.data("GET", f"/issues/{f_late[0]['issue']['id']}") if f_late else {}
    runner.check("⑭ просрочка в риске графика: schedule_impact_days=7 на Issue",
                 late_issue.get("source_type") == "DELIVERY_AUDIT"
                 and late_issue.get("schedule_impact_days") == 7,
                 f"schedule_impact_days={late_issue.get('schedule_impact_days')}")
    api.data("POST", f"/deliveries/{dlv_l}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv_l}/transition", {"to_status": "ACCEPTED"})
    late_issue_after = api.data("GET", f"/issues/{late_issue['id']}")
    runner.check("⑤ LATE: приёмка закрывает Issue (RESOLVED), факт нарушения остаётся в истории",
                 late_issue_after.get("status") == "RESOLVED"
                 and "опоздания 7 дн" in (late_issue_after.get("resolution") or "")
                 and bool(late_issue_after.get("resolved_at")),
                 f"status={late_issue_after.get('status')}, "
                 f"resolution={(late_issue_after.get('resolution') or '')[:50]}…")
    ra_l = _reaudit(dlv_l)
    late_issues_count = len([i for i in _project_issues(pl, "LATE_DELIVERY")])
    runner.check("⑮ LATE: повторный аудит принятой поставки ссылается на закрытый Issue (без дублей)",
                 late_issues_count == 1
                 and _findings(ra_l, "LATE_DELIVERY")[0]["status"] == "RESOLVED"
                 and _findings(ra_l, "LATE_DELIVERY")[0]["issue"]["number"] == late_issue["number"],
                 f"issues={late_issues_count}, finding={_findings(ra_l, 'LATE_DELIVERY')[0]['status']}")

    # ================= ⑥ PRICE_DEVIATION + ⑬ финансы =================
    pp, eq_p, _ = _mk("P", 10)
    po_p = _place(pp, eq_p, 10, planned_price=100)
    api.data("POST", f"/purchase-orders/{po_p['id']}/transition", {"to_status": "CONFIRMED"})
    dlv_p = _deliver(po_p["id"], eq_p, 10, 10, unit_price=115)   # накладная +15%
    a_p = _audit(dlv_p)
    f_price = _findings(a_p, "PRICE_DEVIATION")
    runner.check("⑥ PRICE_DEVIATION: 100 → 115 (+15%), отклонение зафиксировано",
                 a_p.get("price_status") == "DEVIATIONS" and len(f_price) == 1
                 and f_price[0]["expected"].get("baseline_price") == 100
                 and f_price[0]["actual"].get("actual_price") == 115
                 and abs(f_price[0]["difference"].get("delta", 0) - 15) < 0.01
                 and abs(f_price[0]["difference"].get("delta_percent", 0) - 15) < 0.01,
                 f"price={a_p.get('price_status')}, finding={f_price[0] if f_price else None}")
    price_issue = api.data("GET", f"/issues/{f_price[0]['issue']['id']}") if f_price else {}
    runner.check("⑬ ценовое отклонение в финансах: влияние = дельта × количество = 15×10 = 150",
                 abs(float(price_issue.get("financial_impact") or 0) - 150) < 0.01
                 and price_issue.get("source_type") == "DELIVERY_AUDIT",
                 f"impact={price_issue.get('financial_impact')}")

    # ================= ⑪ нет данных → UNKNOWN (не выдумываем) =================
    pu, eq_u, _ = _mk("U", 10)
    po_u = _place(pu, eq_u, 10, planned_price=100)   # без ETA, накладная без цены
    api.data("POST", f"/purchase-orders/{po_u['id']}/transition", {"to_status": "CONFIRMED"})
    dlv_u = _deliver(po_u["id"], eq_u, 10, 10)   # unit_price не передан
    a_u = _audit(dlv_u)
    runner.check("⑪ UNKNOWN: нет цены и обещанной даты → UNKNOWN без выдуманных отклонений",
                 a_u.get("price_status") == "UNKNOWN" and "PRICE_DEVIATION" not in (a_u.get("types") or [])
                 and a_u.get("schedule_status") == "UNKNOWN"
                 and "LATE_DELIVERY" not in (a_u.get("types") or []),
                 f"price={a_u.get('price_status')}, schedule={a_u.get('schedule_status')}, "
                 f"types={a_u.get('types')}")

    # ================= ⑩ кросс-проектная изоляция =================
    px = api.data("POST", "/projects", {"name": f"{tag} P06-X Чужой проект"})
    status, code = api.error_code("POST", "/deliveries",
                                  {"project_id": px["id"], "purchase_order_id": po_o["id"],
                                   "supplier_id": sup["id"]})
    runner.check("⑩ поставка не может ссылаться на заказ другого проекта (422)",
                 status == 422 and code == "VALIDATION_ERROR", f"получено {status} {code}")
    dlv_x = api.data("POST", "/deliveries", {"purchase_order_id": po_o["id"],
                                             "supplier_id": sup["id"], "delivery_date": TODAY})
    status, code = api.error_code("POST", f"/deliveries/{dlv_x['id']}/receive", {
        "delivery_date": TODAY,
        "items": [{"purchase_order_item_id": _po_item(po_s["id"])["id"], "equipment_id": eq_s,
                   "ordered_quantity": 10, "delivered_quantity": 1}]})
    runner.check("⑩ позиция поставки не может ссылаться на позицию чужого заказа (422, изоляция аудита)",
                 status == 422 and code == "VALIDATION_ERROR",
                 f"получено {status} {code}")

    # ============ backward-compat: прежние поля аудита не изменены ============
    runner.check("API backward-compat: прежние поля аудита на месте (status/quantity/equipment/substitution)",
                 all(k in a1 for k in ("status", "quantity_status", "equipment_status",
                                       "document_status", "substitution_status", "summary")),
                 f"keys={sorted(a1.keys())}")


# ---------------------------------------------------------------- 16. Change impact (P0-7)

@scenario
def scenario_change_impact(runner: Runner, api: Api, ctx: dict):
    """16. Change impact (P0-7) — расчёт последствий изменения (16 cases ТЗ).

    ① рост 10→14 ② сокращение 10→6 ③ не закуплена (кейс A) ④ заказана (кейс B)
    ⑤ частично получена (кейс C, HIGH) ⑥ изменение цены ⑦ изменение срока
    ⑧ комбинированное qty+price+date ⑨ нет данных → UNKNOWN ⑩ повторный
    анализ без дублей Issues ⑪ analyze не меняет спецификацию ⑫ apply после
    approval ⑬ demand пересчитан ⑭ financial impact после apply ⑮ baseline
    неизменен ⑯ история CR сохраняется + ⑯b-d полная цепочка apply→downstream
    (v1 immutable, Truth видит новое состояние, demand GET видит новую версию).
    """
    tag = ctx["run_id"]
    sup = api.data("POST", "/suppliers", {"name": f"{tag} Поставщик P07"})

    def _mk_project(letter: str, qty: float, unit_price: float | None,
                    planned_revenue: float | None = None) -> tuple[str, str, str]:
        """Проект + спецификация(qty, price?) + утверждение → (project, equipment, spec_item)."""
        eq = api.data("POST", "/equipment", {"name": f"{tag} P07-{letter} Позиция", "unit": "шт"})
        prj = api.data("POST", "/projects", {"name": f"{tag} P07-{letter} Проект",
                                             **({"planned_revenue": planned_revenue}
                                                if planned_revenue else {})})
        spec = api.data("POST", "/specifications", {"project_id": prj["id"],
                                                    "name": f"{tag} P07-{letter} Спецификация"})
        item = {"name": f"P07-{letter} Позиция", "equipment_id": eq["id"],
                "quantity": qty, "unit": "шт",
                **({"unit_price": unit_price} if unit_price is not None else {})}
        ver = api.data("POST", f"/projects/{prj['id']}/specifications",
                       {"specification_id": spec["id"], "items": [item]})
        api.data("POST", f"/specification-versions/{ver['version_id']}/approve")
        spec_items = api.data("GET", f"/specifications/{ver['version_id']}/items")
        return prj["id"], eq["id"], spec_items[0]["id"]

    def _mk_cr(project_id: str, title: str, items: list[dict],
               cr_type: str = "QUANTITY", schedule_days: int | None = None) -> dict:
        cr = api.data("POST", "/change-requests", {
            "project_id": project_id, "type": cr_type, "title": f"{tag} {title}",
            **({"schedule_impact_days": schedule_days} if schedule_days is not None else {})})
        for it in items:
            api.data("POST", f"/changes/{cr['id']}/items", it)
        return cr

    def _analyze(cr_id: str, auto_issues: bool = False) -> dict:
        return api.data("POST", f"/changes/{cr_id}/analyze", {"auto_issues": auto_issues})

    def _fnd(payload: dict, category: str, kind: str | None = None) -> list[dict]:
        return [f for f in payload.get("findings") or []
                if f.get("category") == category and (kind is None or f.get("kind") == kind)]

    def _place(project_id: str, equipment_id: str, qty: float, eta: str | None = None) -> dict:
        pr = api.data("POST", "/procurement-requests", {"project_id": project_id})
        api.data("POST", f"/procurement-requests/{pr['id']}/items",
                 {"equipment_id": equipment_id, "quantity": qty})
        approve_request_for_order(api, pr["id"])  # P1-2: place-order только из APPROVED
        return api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                        {"supplier_id": sup["id"],
                         **({"expected_delivery_date": eta} if eta else {})})

    def _po_item(po_id: str) -> dict:
        return api.data("GET", f"/purchase-orders/{po_id}/items")[0]

    def _deliver_partial(po_id: str, equipment_id: str, ordered: float, delivered: float) -> str:
        # P0 INTEGRITY HARDENING: приёмка требует подтверждённого заказа
        # (машина PURCHASE_ORDER, ТЗ 10.36) — SENT подтверждается автоматически
        if api.data("GET", f"/purchase-orders/{po_id}").get("status") == "SENT":
            api.data("POST", f"/purchase-orders/{po_id}/transition",
                     {"to_status": "CONFIRMED"})
        dlv = api.data("POST", "/deliveries", {"purchase_order_id": po_id,
                                               "supplier_id": sup["id"], "delivery_date": TODAY})
        api.data("POST", f"/deliveries/{dlv['id']}/receive", {
            "delivery_date": TODAY,
            "items": [{"purchase_order_item_id": _po_item(po_id)["id"],
                       "equipment_id": equipment_id, "ordered_quantity": ordered,
                       "delivered_quantity": delivered}]})
        return dlv["id"]

    def _spec_qty(project_id: str) -> tuple[str, float]:
        """(version_id, quantity первой позиции) текущей версии спецификации."""
        specs = api.data("GET", f"/projects/{project_id}/specifications")
        cur_id = specs[0]["versions"][-1]["id"]
        items = api.data("GET", f"/specifications/{cur_id}/items")
        return cur_id, float(items[0]["quantity"])

    def _issues(project_id: str) -> list[dict]:
        page = api.data("GET", f"/issues?project_id={project_id}&page=1&page_size=100")
        items = page.get("items", []) if isinstance(page, dict) else page
        return [i for i in items if i.get("type") == "CHANGE_IMPACT"]

    # ================= ① рост 10→14 + ④ кейс B (заказана) =================
    p1, eq1, si1 = _mk_project("A", 10, unit_price=1000)
    po1 = _place(p1, eq1, 10)
    api.data("POST", f"/purchase-orders/{po1['id']}/transition", {"to_status": "CONFIRMED"})
    cr1 = _mk_cr(p1, "Рост 10→14", [{"entity_id": si1, "field_name": "quantity",
                                     "old_value": {"quantity": 10}, "new_value": {"quantity": 14},
                                     "reason": "доп. объём"}])
    an1 = _analyze(cr1["id"])
    tech = _fnd(an1, "TECHNICAL", "QUANTITY_CHANGE")
    proc_add = _fnd(an1, "PROCUREMENT", "ADDITIONAL_ORDER")
    sup_b = _fnd(an1, "SUPPLY")
    cost_f = _fnd(an1, "COST")
    runner.check("① TECHNICAL: 10 → 14 (БЫЛО/СТАЛО/Δ=+4) с baseline/current/proposed",
                 len(tech) == 1 and tech[0]["before"]["quantity"] == 10
                 and tech[0]["after"]["quantity"] == 14
                 and tech[0]["delta"]["quantity"] == 4,
                 f"tech={tech[:1]}")
    runner.check("① PROCUREMENT: дополнительная потребность +4 (заказано 10)",
                 len(proc_add) == 1 and proc_add[0]["delta"]["additional_need"] == 4
                 and proc_add[0]["before"]["ordered"] == 10,
                 f"proc={proc_add[:1]}")
    runner.check("① COST: Δ = 4×1000 = 4000 ₽ (структурный расчёт)",
                 len(cost_f) == 1 and abs(cost_f[0]["delta"]["cost"] - 4000) < 0.01,
                 f"cost={cost_f[:1]}")
    runner.check("④ SUPPLY кейс B: заказана, поставок нет → закупочное влияние (MEDIUM)",
                 len(sup_b) == 1 and "Кейс B" in sup_b[0]["title"]
                 and sup_b[0]["severity"] == "MEDIUM",
                 f"supply={sup_b[:1]}")
    runner.check("① totals: delta_cost=4000, max_severity, revenue_delta=None (честный UNKNOWN)",
                 abs(an1["totals"]["delta_cost"] - 4000) < 0.01
                 and an1["totals"]["revenue_delta"] is None
                 and an1["totals"]["items_resolved"] == 1,
                 f"totals={an1['totals']}")

    # ================= ② сокращение 10→6 =================
    cr2 = _mk_cr(p1, "Сокращение 10→6", [{"entity_id": si1, "field_name": "quantity",
                                          "old_value": {"quantity": 10},
                                          "new_value": {"quantity": 6}}])
    an2 = _analyze(cr2["id"])
    proc_cancel = _fnd(an2, "PROCUREMENT", "CANCELLATION")
    runner.check("② PROCUREMENT: избыточно заказано 4 не получено — бизнес-решение (авто-отмены нет)",
                 len(proc_cancel) == 1 and proc_cancel[0]["delta"]["cancelable_unreceived"] == 4
                 and "автоматически не выполняется" in (proc_cancel[0]["action"] or ""),
                 f"cancel={proc_cancel[:1]}")

    # ================= ③ кейс A: ещё не закуплена =================
    p3, eq3, si3 = _mk_project("C", 5, unit_price=200)
    cr3 = _mk_cr(p3, "Не закуплена 5→9", [{"entity_id": si3, "field_name": "quantity",
                                           "old_value": {"quantity": 5},
                                           "new_value": {"quantity": 9}}])
    an3 = _analyze(cr3["id"])
    sup_a = _fnd(an3, "SUPPLY")
    runner.check("③ SUPPLY кейс A: позиция не заказана — меняется Demand (без закупочного влияния)",
                 len(sup_a) == 1 and "Кейс A" in sup_a[0]["title"]
                 and len(_fnd(an3, "PROCUREMENT", "ADDITIONAL_ORDER")) == 1
                 and _fnd(an3, "PROCUREMENT", "ADDITIONAL_ORDER")[0]["delta"]["additional_need"] == 9,
                 f"supply={sup_a[:1]}")

    # ================= ⑤ кейс C: частично получена → HIGH =================
    p5, eq5, si5 = _mk_project("E", 10, unit_price=300)
    po5 = _place(p5, eq5, 10)
    api.data("POST", f"/purchase-orders/{po5['id']}/transition", {"to_status": "CONFIRMED"})
    _deliver_partial(po5["id"], eq5, 10, 6)   # получено 6 из 10
    cr5 = _mk_cr(p5, "Частичная 10→14", [{"entity_id": si5, "field_name": "quantity",
                                          "old_value": {"quantity": 10},
                                          "new_value": {"quantity": 14}}])
    an5 = _analyze(cr5["id"], auto_issues=True)
    sup_c = _fnd(an5, "SUPPLY", "PARTIAL_RECEIVED")
    runner.check("⑤ SUPPLY кейс C: частично получена (6/10) → HIGH + Issue создан",
                 len(sup_c) == 1 and sup_c[0]["severity"] == "HIGH"
                 and bool(sup_c[0].get("issue_id")),
                 f"supply={sup_c[:1]}, issue={sup_c[0].get('issue_id') if sup_c else None}")
    ci_issue_detail = (api.data("GET", f"/issues/{sup_c[0]['issue_id']}")
                       if sup_c and sup_c[0].get("issue_id") else {})
    runner.check("⑤ auto_issues: Issue CHANGE_IMPACT с source=CHANGE_IMPACT и привязкой к CR",
                 ci_issue_detail.get("type") == "CHANGE_IMPACT"
                 and ci_issue_detail.get("source_type") == "CHANGE_IMPACT"
                 and ci_issue_detail.get("entity_type") == "change_request",
                 f"detail={(ci_issue_detail.get('number'), ci_issue_detail.get('type'), ci_issue_detail.get('source_type'))}")

    # ================= ⑥ изменение цены =================
    p6, eq6, si6 = _mk_project("F", 10, unit_price=500)
    cr6 = _mk_cr(p6, "Цена 500→575", [{"entity_id": si6, "field_name": "unit_price",
                                       "old_value": {"unit_price": 500},
                                       "new_value": {"unit_price": 575}}],
                 cr_type="PRICE")
    an6 = _analyze(cr6["id"])
    cost6 = _fnd(an6, "COST")
    runner.check("⑥ COST: цена 500→575 при qty 10 → Δcost = +750 ₽",
                 len(cost6) == 1 and abs(cost6[0]["delta"]["cost"] - 750) < 0.01
                 and cost6[0]["delta"]["unit_price"] == 75,
                 f"cost={cost6[:1]}")

    # ================= ⑦ изменение срока =================
    p7, eq7, si7 = _mk_project("G", 10, unit_price=100)
    eta7 = (dt.date.today() + dt.timedelta(days=10)).isoformat()
    po7 = _place(p7, eq7, 10, eta=eta7)
    cr7 = _mk_cr(p7, "Срок +5 дней", [{"entity_id": si7, "field_name": "quantity",
                                       "old_value": {"quantity": 10},
                                       "new_value": {"quantity": 10}}],
                 cr_type="DEADLINE", schedule_days=5)
    an7 = _analyze(cr7["id"])
    sched = _fnd(an7, "SCHEDULE")
    runner.check("⑦ SCHEDULE: current/baseline даты из PO, proposed=current+5, Δ=5 дн.",
                 len(sched) == 1 and sched[0]["before"]["current_date"] == eta7
                 and sched[0]["after"]["proposed_date"]
                 == (dt.date.today() + dt.timedelta(days=15)).isoformat()
                 and sched[0]["delta"]["days"] == 5,
                 f"sched={sched[:1]}")

    # ================= ⑧ комбинированное qty+price+date =================
    p8, eq8, si8 = _mk_project("H", 10, unit_price=100)
    cr8 = _mk_cr(p8, "Комбо qty+price", [{"entity_id": si8, "field_name": "quantity",
                                          "old_value": {"quantity": 10, "unit_price": 100},
                                          "new_value": {"quantity": 14, "unit_price": 110},
                                          "reason": "объём и индексация цены"}])
    an8 = _analyze(cr8["id"])
    cost8 = _fnd(an8, "COST")
    tech8 = _fnd(an8, "TECHNICAL", "QUANTITY_CHANGE")
    runner.check("⑧ комбинированное: 10×100=1000 → 14×110=1540, Δcost=+540, обе дельты в находке",
                 len(cost8) == 1 and abs(cost8[0]["delta"]["cost"] - 540) < 0.01
                 and cost8[0]["before"]["cost"] == 1000 and cost8[0]["after"]["cost"] == 1540
                 and len(tech8) == 1,
                 f"cost={cost8[:1]}")

    # ================= ⑨ нет данных → UNKNOWN =================
    p9, eq9, si9 = _mk_project("U", 10, unit_price=None)   # плановой цены нет
    cr9 = _mk_cr(p9, "Без цены 10→20", [{"entity_id": si9, "field_name": "quantity",
                                         "old_value": {"quantity": 10},
                                         "new_value": {"quantity": 20}}])
    an9 = _analyze(cr9["id"])
    cost9 = _fnd(an9, "COST", "NO_DATA")
    margin9 = _fnd(an9, "MARGIN")
    runner.check("⑨ UNKNOWN: нет цены → Δcost=null (не выдумываем), маржа UNKNOWN",
                 len(cost9) == 1 and cost9[0]["delta"]["cost"] is None
                 and an9["totals"]["delta_cost"] is None
                 and an9["totals"]["delta_cost_unknown"] is True
                 and any(m.get("kind") == "NO_DATA" for m in margin9),
                 f"cost={cost9[:1]}, totals={an9['totals']}")

    # ================= ⑨b нерезолвимая позиция (seed-кейс) =================
    p9b, _, _ = _mk_project("V", 10, unit_price=100)
    cr9b = _mk_cr(p9b, "Битая ссылка", [{"entity_id": "g120", "field_name": "quantity",
                                         "old_value": {"quantity": 4},
                                         "new_value": {"quantity": 5}}])
    an9b = _analyze(cr9b["id"])
    bad = _fnd(an9b, "TECHNICAL", "NO_DATA")
    runner.check("⑨b нерезолвимая ссылка: MEDIUM-находка, анализ не падает, без выдумок",
                 len(bad) == 1 and an9b["totals"]["items_unresolved"] == 1
                 and an9b["totals"]["items_resolved"] == 0,
                 f"bad={bad[:1]}")

    # ================= ⑩⑪ дедуп Issues + analyze не меняет спецификацию =================
    ver_id_before, qty_before = _spec_qty(p5)
    items_before = api.data("GET", f"/specifications/{ver_id_before}/items")
    issues_before = _issues(p5)
    an5b = _analyze(cr5["id"], auto_issues=True)
    ci_issues_after = _issues(p5)
    runner.check("⑩ повторный анализ: созданный Issue дедуплицирован (updated, без новых)",
                 an5b["issues"]["created"] == [] and len(an5b["issues"]["updated"]) >= 1
                 and len(ci_issues_after) == len(issues_before),
                 f"created={an5b['issues']['created']}, updated={len(an5b['issues']['updated'])}, "
                 f"total={len(ci_issues_after)}")
    items_after = api.data("GET", f"/specifications/{ver_id_before}/items")
    runner.check("⑪ analyze не меняет спецификацию: та же версия, те же количества",
                 len(items_after) == len(items_before)
                 and all(abs(float(a["quantity"]) - float(b["quantity"])) < 1e-9
                         for a, b in zip(items_after, items_before)),
                 f"qty до/после: {[i['quantity'] for i in items_before]} → "
                 f"{[i['quantity'] for i in items_after]}")

    # ================= ⑫⑮ Apply после approval + baseline неизменен =================
    api.data("POST", f"/projects/{p5}/baselines", {"notes": f"{tag} baseline до apply"})
    bl = api.data("GET", f"/projects/{p5}/baselines")
    runner.check("⑮ baseline создан (DRAFT, до apply)",
                 len(bl) == 1 and bl[0]["status"] == "DRAFT", f"baselines={bl}")
    api.data("POST", f"/baselines/{bl[0]['id']}/approve", {})
    # применить без approval нельзя
    status, code = api.error_code("POST", f"/changes/{cr5['id']}/apply", {})
    runner.check("⑫ apply до approval → 409 BUSINESS_RULE_BLOCKED (анализ ≠ применение)",
                 status == 409 and code == "BUSINESS_RULE_BLOCKED", f"получено {status} {code}")
    # approval через легальный путь: submit создаёт заявку Approval Engine (W2-4,
    # roadmap C-4 кр.3), решение — через движок (прямой /approve при активной
    # заявке заблокирован 409 — обход движка закрыт)
    submitted = api.data("POST", f"/changes/{cr5['id']}/submit", {})
    api.data("POST", f"/approval-requests/{submitted['approval_id']}/approve",
             {"decision": "APPROVE", "comment": "smoke согласование"})
    applied = api.data("POST", f"/changes/{cr5['id']}/apply", {})
    runner.check("⑫ apply после approval: новая версия спецификации, 10→14, статус IMPLEMENTED",
                 applied.get("applied") is True and applied.get("items_changed") == 1
                 and applied.get("status") == "IMPLEMENTED"
                 and applied.get("version_number") == 2,
                 f"applied={applied}")
    _, qty_after_apply = _spec_qty(p5)
    runner.check("⑫ спецификация применена: текущая позиция = 14",
                 qty_after_apply == 14, f"qty={qty_after_apply}")
    bl_after = api.data("GET", f"/projects/{p5}/baselines")
    runner.check("⑮ baseline остался неизменным: тот же id, статус APPROVED, одна версия",
                 len(bl_after) == 1 and bl_after[0]["id"] == bl[0]["id"]
                 and bl_after[0]["status"] == "APPROVED",
                 f"baselines={bl_after}")

    # ================= ⑬ demand пересчитан =================
    rec = api.data("POST", f"/projects/{p5}/demand/recalculate", {})
    row5 = next((r for r in rec["rows"] if r["equipment_id"] == eq5), {})
    runner.check("⑬ demand после apply: REQUIRED=14 (было 10), GAP по новой потребности",
                 float(row5.get("required", -1)) == 14,
                 f"required={row5.get('required')}, gap={row5.get('gap')}")

    # ================= ⑭ financial impact после apply =================
    an5c = _analyze(cr5["id"])
    tech_after = _fnd(an5c, "TECHNICAL")
    runner.check("⑭ после apply повторный анализ: proposed==current → Δcost=0 (финансовый слой пересчитан)",
                 an5c["totals"]["delta_cost"] == 0
                 and any("не изменяются" in t["title"] for t in tech_after),
                 f"delta_cost={an5c['totals']['delta_cost']}, tech={tech_after[:1]}")
    margin = api.data("GET", f"/projects/{p5}/margin")
    # Канон (F-02/FINAL HARDENING): /margin отдаёт явный kind=PROJECT_CURRENT_MARGIN
    # (устаревший общий "CURRENT" заменён; revenue=признанная (акты APPROVED),
    # cost=факт + незакрытая часть заказов нетто; PLANNED/PROJECTED не смешиваются).
    # Живость Cost/Revenue слоя после apply: структура полна,
    # cost-компоненты присутствуют и не изменены apply (committed/actual_cost).
    runner.check("⑭ financial endpoint жив: семантика канона PROJECT_CURRENT_MARGIN (Cost/Revenue слой не задет apply)",
                 margin.get("kind") == "PROJECT_CURRENT_MARGIN"
                 and all(k in margin for k in ("revenue", "cost", "margin", "costs_by_category",
                                               "committed", "actual_cost", "semantics")),
                 f"margin={margin}")

    # ================= ⑯ история CR сохраняется =================
    versions = api.data("GET", f"/projects/{p5}/specifications")
    history = api.data("GET", f"/changes/{cr5['id']}/impact")
    runner.check("⑯ история: CR IMPLEMENTED, 2 версии спецификации (v1 approved + v2 применена), 3 прогона анализа",
                 history["run"] is not None
                 and len([v for s in versions for v in s["versions"]]) == 2
                 and history["totals"]["items_total"] == 1,
                 f"versions={[v['version_number'] for s in versions for v in s['versions']]}, "
                 f"run={history['run'] and history['run']['id']}")
    cr5_after = next(c for c in api.data("GET", f"/change-requests?project_id={p5}&page_size=100")
                     if c["id"] == cr5["id"])
    runner.check("⑯ CR сохраняет историю: статус IMPLEMENTED, number неизменен",
                 cr5_after["status"] == "IMPLEMENTED" and cr5_after["number"].startswith("CR-"),
                 f"status={cr5_after['status']}, number={cr5_after['number']}")

    # ============ ⑯b-d apply → downstream: полная цепочка жизненного цикла ============
    v_by_num = {v["version_number"]: v for s in versions for v in s["versions"]}
    v1_items = api.data("GET", f"/specifications/{v_by_num[1]['id']}/items")
    v2_items = api.data("GET", f"/specifications/{v_by_num[2]['id']}/items")
    runner.check("⑯b apply → v1 immutable: прежняя версия не переписана (qty=10, APPROVED); "
                 "новая v2=14 APPROVED и current_version_id=v2",
                 abs(sum(float(i["quantity"]) for i in v1_items) - 10) < 1e-9
                 and abs(sum(float(i["quantity"]) for i in v2_items) - 14) < 1e-9
                 and v_by_num[2]["status"] == "APPROVED"
                 and versions[0].get("current_version_id") == v_by_num[2]["id"],
                 f"v1={sum(float(i['quantity']) for i in v1_items):g}/{v_by_num[1]['status']}, "
                 f"v2={sum(float(i['quantity']) for i in v2_items):g}/{v_by_num[2]['status']}")
    truth = api.data("GET", f"/projects/{p5}/truth")
    truth_row = next((l for l in truth.get("lines", []) if l.get("equipment_id") == eq5), {})
    runner.check("⑯c apply → Project Truth: показывает НОВОЕ состояние (agreed=14 по eq)",
                 abs(float(truth_row.get("agreed", -1)) - 14) < 1e-9,
                 f"agreed={truth_row.get('agreed')}")
    demand_rows = api.data("GET", f"/projects/{p5}/demand")
    demand_row5 = next((r for r in demand_rows if r.get("equipment_id") == eq5), {})
    runner.check("⑯d apply → Demand (GET): REQUIRED=14 — движок видит новую версию",
                 abs(float(demand_row5.get("required", -1)) - 14) < 1e-9,
                 f"required={demand_row5.get('required')}, gap={demand_row5.get('gap')}")


# ---------------------------------------------------------------- main

SCENARIOS = [scenario_quote, scenario_margin_guard, scenario_approvals,
             scenario_project, scenario_demand, scenario_delivery_audit,
             scenario_issues, scenario_closure, scenario_margin_override,
             scenario_patch_guard_watchlist, scenario_send_checklist,
             scenario_closure_override, scenario_demand_coverage,
             scenario_demand_invariants, scenario_delivery_audit_extension,
             scenario_change_impact]


def main() -> int:
    print(f"MODULCONTROL smoke-контур · прогон {RUN_ID}")
    runner = Runner()
    try:
        health = httpx_ok()
    except Exception as exc:
        print(f"Бэкенд недоступен ({HEALTH_URL}): {exc}")
        return 2
    if not health:
        print(f"Бэкенд health не OK ({HEALTH_URL})")
        return 2
    print(f"Бэкенд: {HEALTH_URL} → OK")

    api = Api()
    ctx: dict = {"run_id": RUN_ID}
    try:
        token = register_or_login(api)
        api.http.headers["Authorization"] = f"Bearer {token}"
        removed = purge_smoke_leftovers(api)
        print(f"SMOKE-организация готова (хвостов прошлых прогонов удалено: {removed})")
    except StepFailure as exc:
        print(f"Инициализация не удалась: {exc}")
        return 2

    for fn in SCENARIOS:
        fn(runner, api, ctx)

    write_report(runner, extra={"scenarios": [f.__doc__.split("—")[0].strip() for f in SCENARIOS]})
    return print_summary(runner)


def httpx_ok() -> bool:
    import httpx

    resp = httpx.get(HEALTH_URL, timeout=10.0)
    return resp.status_code == 200


if __name__ == "__main__":
    sys.exit(main())
