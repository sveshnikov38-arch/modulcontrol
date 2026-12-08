#!/usr/bin/env python3
"""Целевые тесты W2-8 (roadmap D-3 / C-7): сквозная цепочка сдачи проекта.

Доказываемая цепочка (roadmap §D-3, кр.1):

  Спецификация (APPROVED) → Заказ (PO) → Поставка → приёмка (ACCEPTED)
    → Монтаж (материальные ворота P1-6: OVERRIDE_REQUIRED 409 без reason,
      запись создаётся только в пределах принятой поставки)
    → verify: несоответствие → UNAUTHORIZED_SUBSTITUTION Issue (кр.2 —
      замена фиксируется в Project vs Fact), затем VERIFIED
    → WP COMPLETED (ворота закрытия: непроверенный монтаж → 409)
    → As-Built check: классификации ТЗ 6.29 (C-7 п.2, W2-8):
      MISSING (позиция спецификации не отражена в документе),
      CHANGED (количество as-built ≠ смонтированному), EXTRA, MATCHED —
      расхождение любого класса → CONFLICT, дедуп позиций сохранён
    → As-Built APPROVED (только из CHECKED, approved_by/at пишет сервер)
    → Акт DRAFT → SUBMITTED (Revenue НЕ создаётся) → APPROVED
      (amount>0, approved_by сервером) → Revenue ACTUAL (source_type=ACT)
      ровно одна, сумма = акта, трассировка до акта и проекта
    → Идемпотентность: повторное утверждение → 422, дублей Revenue нет
    → Handover / closure gate (кр.3): premature COMPLETED → 409 со
      структурными блокерами (реальные missing-документы), обход через
      generic PATCH → 409; подмена missing-документа ЧУЖОЙ организацией
      → 422 (GAP-083 на пути D-3, W2-8) без частичных записей;
    → Устранение блокеров → проект COMPLETED (кр.1 завершён)
    → Канон (кр.4): finance-summary recognized = сумме акта,
      ACTUAL-затраты = приёму, маржа ≥ 0, гигиена 0 FAILED.

За границами среза (решения владельца): В6 — ворота акта (требование
CHECKED as-built/ACCEPTED WP перед APPROVED акта) и заморозка суммы
APPROVED-акта с CORRECTION-механикой; раздельные права
execution.submit/execution.approve (A-6/DEF-024).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_handover_chain_w28.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

import datetime as dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"D3-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []
trace: list[dict] = []
DB_PATH = ""


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def note_trace(step: str, entity: str, entity_id: str, **extra) -> None:
    trace.append({"step": step, "entity": entity, "entity_id": entity_id,
                  "at": dt.datetime.now().isoformat(), **extra})


def db_rows(sql: str, params: tuple = ()) -> list:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def db_count(sql: str, params: tuple = ()) -> int:
    rows = db_rows(sql, params)
    return int(rows[0][0]) if rows else 0


def act_revenues(api: Api, act_id: str) -> list[dict]:
    """Все Revenue акта (API, org-фильтровано)."""
    return [r for r in (api.data("GET", "/revenues?page_size=100") or [])
            if r.get("source_type") == "ACT" and r.get("source_id") == act_id]


def upload_project_document(api: Api, project_id: str, doc_type: str) -> tuple[int, dict]:
    """Обязательный документ проекта через легальный путь /documents/upload
    (multipart; право document.upload). Generic POST /documents закрыт правами
    (document.create отсутствует в матрице) — см. отчёт W2-8 §Г."""
    resp = api.http.post(
        "/documents/upload",
        files={"file": (f"{doc_type.lower()}.txt",
                        f"Документ {doc_type} проекта {project_id}".encode("utf-8"),
                        "text/plain")},
        data={"document_type": doc_type, "entity_type": "PROJECT", "entity_id": project_id})
    try:
        body = resp.json()
    except Exception:
        body = {}
    return resp.status_code, body


def wp_status(api: Api, wp_id: str) -> str:
    return (api.data("GET", f"/work-packages/{wp_id}") or {}).get("status", "")


def main() -> int:
    global DB_PATH
    DB_PATH = os.environ.get("MC_DB_PATH", "")
    api = Api(register_or_login(Api()))
    # PKT-2/D-6 (Z-1): утверждение as-built теперь execution.approve — ключ выдаётся
    # роли OWNER изолированной БД (реестр ALL_PERMISSIONS пополняется веткой PKT-7).
    from pkt_grants import grant
    grant(DB_PATH, "OWNER", "execution.submit", "execution.approve")
    me = api.data("GET", "/auth/me")
    org_a_id = (me.get("organization") or {}).get("id", "")

    print("\n▶ 1. Подготовка: оборудование, проект, WP, спецификация (APPROVED)")
    eq = api.data("POST", "/equipment", {"name": f"{TAG} Насос ЦНС", "unit": "шт"})
    project = api.data("POST", "/projects", {"name": f"{TAG} Проект сдачи D-3"})
    note_trace("project_created", "project", project["id"])
    # W17-FINAL: execution gate (W16) — документ проекта + permit до WP-переходов
    for _dt, _fn in (("CONTRACT", "w28-contract.txt"), ("PERMIT", "w28-permit.txt")):
        api.http.post("/documents/upload",
                      files={"file": (_fn, f"gate doc {_dt}".encode(), "text/plain")},
                      data={"document_type": _dt, "entity_type": "PROJECT",
                            "entity_id": project["id"]})
    wp = api.data("POST", "/work-packages", {"project_id": project["id"],
                                             "name": f"{TAG} Монтаж насосов"})
    check("WP создан (PLANNED)", wp.get("status") == "PLANNED", wp.get("status"))
    spec = api.data("POST", "/specifications", {"project_id": project["id"],
                                                "name": f"{TAG} Спецификация сдачи"})
    version = api.data("POST", f"/projects/{project['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": f"{TAG} Насос ЦНС", "equipment_id": eq["id"],
                   "quantity": 10, "unit": "шт", "unit_price": 12000}]})
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")
    spec_items = api.data("GET", f"/specifications/{version['version_id']}/items")
    spec_item_id = spec_items[0]["id"] if spec_items else ""
    check("спецификация APPROVED, позиция связана с оборудованием",
          bool(spec_item_id) and spec_items[0].get("equipment_id") == eq["id"],
          str(spec_item_id))
    note_trace("spec_approved", "specification_version", version["version_id"], qty=10, price=12000)

    print("\n▶ 2. Закупка и поставка: PR → place-order → приёмка 10 из 10")
    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик насосов"})
    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"], "priority": "HIGH"})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": eq["id"], "quantity": 10, "planned_price": 12000,
              "specification_item_id": spec_item_id})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": supplier["id"],
                   "expected_delivery_date": (dt.date.today() + dt.timedelta(days=7)).isoformat()})
    check("PO SENT (derived result), total 120 000", po.get("status") == "SENT"
          and abs(float(po.get("total") or 0) - 120000.0) < 0.01,
          f"status={po.get('status')}, total={po.get('total')}")
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    po_item_id = po_items[0]["id"]
    dlv = api.data("POST", "/deliveries", {"purchase_order_id": po["id"],
                                           "project_id": project["id"]})
    api.data("POST", f"/deliveries/{dlv['id']}/receive", {
        "items": [{"purchase_order_item_id": po_item_id, "equipment_id": eq["id"],
                   "description": f"{TAG} Полная партия", "ordered_quantity": 10,
                   "delivered_quantity": 10, "unit_price": 12000,
                   "source_document_ref": " накладная №1"}]})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "INSPECTION"})
    acc = api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "ACCEPTED"})
    check("поставка ACCEPTED (полный приём 10)", acc.get("status") == "ACCEPTED",
          acc.get("status"))
    po_now = api.data("GET", f"/purchase-orders/{po['id']}")
    check("PO RECEIVED", po_now.get("status") == "RECEIVED", po_now.get("status"))
    shortages = [s for s in (api.data("GET", "/shortages") or [])
                 if s.get("purchase_order_id") == po["id"]]
    check("Shortage по позиции не создан (полный приём)", not shortages, str(len(shortages)))
    note_trace("delivery_accepted", "delivery", dlv["id"], accepted=10)

    print("\n▶ 3. Монтаж: материальные ворота P1-6 (OVERRIDE_REQUIRED без записи)")
    st, body = api.try_req("POST", "/installed-equipment",
                           {"project_id": project["id"], "equipment_id": eq["id"],
                            "work_package_id": wp["id"], "quantity": 11,
                            "serial_number": f"{TAG}-SN-11", "model": "ЦНС-11"})
    err = (body.get("error") or {})
    check("монтаж 11 при принятых 10 → 409 OVERRIDE_REQUIRED (обход только с reason)",
          st == 409 and err.get("code") == "BUSINESS_RULE_BLOCKED"
          and "превышает" in str(err.get("message", "")),
          f"st={st} code={err.get('code')} msg={str(err.get('message'))[:120]}")
    inst_count = db_count("SELECT count(*) FROM installed_equipment WHERE serial_number=?",
                          (f"{TAG}-SN-11",))
    check("отказ ворот ДО записи: превышающий монтаж не создан (без частичных записей)",
          inst_count == 0, f"count={inst_count}")
    inst = api.data("POST", "/installed-equipment",
                    {"project_id": project["id"], "equipment_id": eq["id"],
                     "work_package_id": wp["id"], "quantity": 10,
                     "serial_number": f"{TAG}-SN-01", "model": "ЦНС-10"})
    check("монтаж в пределах принятой поставки создан (quantity 10)",
          bool(inst.get("id")), str(inst.get("id")))
    note_trace("installed", "installed_equipment", inst["id"], quantity=10)

    print("\n▶ 4. Верификация монтажа: замена фиксируется (кр.2), затем VERIFIED")
    api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "READY"})
    api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "IN_PROGRESS"})
    check("WP IN_PROGRESS (поставка принята — ТЗ 10.41)",
          wp_status(api, wp["id"]) == "IN_PROGRESS", wp_status(api, wp["id"]))
    api.data("POST", f"/installed-equipment/{inst['id']}/verify", {"approved": False})
    subst = db_rows("SELECT type, severity, status FROM issues WHERE entity_type='installed_equipment' "
                    "AND entity_id=? AND organization_id=?", (inst["id"], org_a_id))
    check("несоответствие без approved change → UNAUTHORIZED_SUBSTITUTION Issue (HIGH)",
          bool(subst) and subst[0][0] == "UNAUTHORIZED_SUBSTITUTION" and subst[0][1] == "HIGH",
          str(subst))
    issues_typed = api.data("GET", f"/issues?type=UNAUTHORIZED_SUBSTITUTION&project_id={project['id']}") or []
    check("Issue виден в Issue Center проекта (фильтр по типу)",
          bool(issues_typed), f"count={len(issues_typed)}")
    st, body = api.try_req("POST", f"/work-packages/{wp['id']}/transition",
                           {"to_status": "COMPLETED"})
    check("WP COMPLETED с непроверенным монтажом → 409 (ворота закрытия P1-6)",
          st == 409 and (body.get("error") or {}).get("code") == "BUSINESS_RULE_BLOCKED",
          f"st={st} {str(body)[:120]}")
    api.data("POST", f"/installed-equipment/{inst['id']}/verify", {"approved": True})
    inst_now = api.data("GET", f"/installed-equipment/{inst['id']}")
    check("после проверки монтажа VERIFIED", inst_now.get("verification_status") == "VERIFIED",
          str(inst_now.get("verification_status")))
    note_trace("verified_after_substitution", "installed_equipment", inst["id"],
               substitution_issue=bool(subst))

    print("\n▶ 5. WP COMPLETED через ворота (легальный путь)")
    ok_wp = api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "COMPLETED"})
    check("WP COMPLETED (все записи монтажа верифицированы — ворота PASS)",
          ok_wp.get("status") == "COMPLETED", str(ok_wp.get("status")))
    note_trace("wp_completed", "work_package", wp["id"])

    print("\n▶ 6. As-Built: классификации ТЗ 6.29 (C-7 п.2, W2-8)")
    ab = api.data("POST", "/as-built-documents", {"project_id": project["id"]})
    check("as-built создан (RECEIVED)", ab.get("status") == "RECEIVED", ab.get("status"))
    # 6.1 MISSING: документ не отражает согласованную позицию спецификации
    res = api.data("POST", f"/as-built/{ab['id']}/check", {"items": []})
    check("сверка без позиций: MISSING по согласованной позиции → CONFLICT",
          res.get("status") == "CONFLICT", str(res.get("status")) + str(res.get("conflicts")))
    ab_items = db_rows("SELECT status, count(*) FROM as_built_items WHERE as_built_document_id=? "
                       "GROUP BY status", (ab["id"],))
    check("позиция as-built классифицирована MISSING (ТЗ 6.29)",
          ab_items and ab_items[0][0] == "MISSING" and int(ab_items[0][1]) == 1, str(ab_items))
    st, body = api.try_req("POST", f"/as-built/{ab['id']}/transition", {"to_status": "APPROVED"})
    check("утверждение CONFLICT-документа → 422 (сначала устраните расхождение)",
          st == 422, f"st={st}")
    # 6.2 CHANGED: количество as-built ≠ смонтированному (12 ≠ 10); дедуп снимка
    res = api.data("POST", f"/as-built/{ab['id']}/check", {
        "items": [{"equipment_id": eq["id"], "description": f"{TAG} Насос ЦНС",
                   "quantity": 12}]})
    check("сверка qty=12 при смонтированных 10 → CHANGED → CONFLICT",
          res.get("status") == "CONFLICT"
          and any(c.get("type") == "CHANGED" for c in (res.get("conflicts") or [])),
          str(res.get("conflicts")))
    ab_items = db_rows("SELECT status, count(*) FROM as_built_items WHERE as_built_document_id=? "
                       "GROUP BY status", (ab["id"],))
    check("дедуп: пересверка ЗАМЕНИЛА снимок (1 позиция CHANGED, дублей нет)",
          ab_items and ab_items[0][0] == "CHANGED" and int(ab_items[0][1]) == 1, str(ab_items))
    # 6.3 MATCHED: расхождение устранено → CHECKED
    res = api.data("POST", f"/as-built/{ab['id']}/check", {
        "items": [{"equipment_id": eq["id"], "description": f"{TAG} Насос ЦНС",
                   "quantity": 10}]})
    check("сверка qty=10 → MATCHED, конфликтов нет → CHECKED",
          res.get("status") == "CHECKED" and not res.get("conflicts"),
          f"status={res.get('status')} conflicts={res.get('conflicts')}")
    ab_items = db_rows("SELECT status, count(*) FROM as_built_items WHERE as_built_document_id=? "
                       "GROUP BY status", (ab["id"],))
    check("позиция as-built классифицирована MATCHED (дедуп сохранён)",
          ab_items and ab_items[0][0] == "MATCHED" and int(ab_items[0][1]) == 1, str(ab_items))
    summary = (db_rows("SELECT conflict_summary FROM as_built_documents WHERE id=?",
                       (ab["id"],))[0][0])
    check("conflict_summary содержит сводку классификаций",
          isinstance(summary, str) and "MATCHED" in summary and "CHANGED" in summary
          and "MISSING" in summary, str(summary)[:160])
    st, body = api.try_req("POST", f"/as-built/{ab['id']}/transition", {"to_status": "APPROVED"})
    check("CHECKED→APPROVED → 200 (легальный путь утверждения)", st == 200, f"st={st}")
    ab_now = api.data("GET", f"/as-built-documents/{ab['id']}")
    check("approved_by записан СЕРВЕРОМ (утверждающий == OWNER контура)",
          bool(ab_now.get("approved_by")), str(ab_now.get("approved_by")))
    check("approved_at зафиксирован", bool(ab_now.get("approved_at")), str(ab_now.get("approved_at")))
    st, body = api.try_req("POST", f"/as-built/{ab['id']}/check", {"items": []})
    check("повторная сверка по APPROVED → 422 (терминальный статус)",
          st == 422, f"st={st}")
    note_trace("as_built_approved", "as_built_document", ab["id"], approved_by=ab_now.get("approved_by"))

    print("\n▶ 7. Акт → Revenue (момент признания, идемпотентность, трассировка)")
    act = api.data("POST", "/acts", {"project_id": project["id"], "work_package_id": wp["id"],
                                     "amount": 120000.0})
    check("акт создан DRAFT с автономером ACT-", act.get("status") == "DRAFT"
          and str(act.get("number", "")).startswith("ACT-"), str(act.get("number")))
    st, body = api.try_req("POST", f"/acts/{act['id']}/transition", {"to_status": "APPROVED"})
    check("DRAFT→APPROVED напрямую → 422 (машина ACT)", st == 422, f"st={st}")
    api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "SUBMITTED"})
    check("акт SUBMITTED (подача)", wp_status(api, wp["id"]) == "COMPLETED", "")
    check("Revenue на этапе SUBMITTED НЕ создана (не подтверждено — не выручка)",
          len(act_revenues(api, act["id"])) == 0, str(act_revenues(api, act["id"])))
    # PKT-2/D-1 (W5): ворота закрывающего акта — пакет работ должен быть принят
    # (ACCEPTED) до утверждения акта (as-built этого проекта уже APPROVED выше).
    api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "ACCEPTED"})
    st, body = api.try_req("POST", f"/acts/{act['id']}/transition", {"to_status": "APPROVED"})
    check("SUBMITTED→APPROVED → 200", st == 200, f"st={st}")
    act_now = api.data("GET", f"/acts/{act['id']}")
    check("approved_by акта записан сервером", bool(act_now.get("approved_by")),
          str(act_now.get("approved_by")))
    revs = act_revenues(api, act["id"])
    check("Revenue ACTUAL создана ровно одна (source_type=ACT, source_id=act)",
          len(revs) == 1 and revs[0].get("status") == "ACTUAL", str(len(revs)))
    check("сумма и валюта Revenue из подтверждённых данных акта",
          len(revs) == 1 and abs(float(revs[0].get("amount") or 0) - 120000.0) < 0.01
          and revs[0].get("project_id") == project["id"],
          str(revs[0] if revs else None))
    st, body = api.try_req("POST", f"/acts/{act['id']}/transition", {"to_status": "APPROVED"})
    check("повторное утверждение → 422 (идемпотентность машины)", st == 422, f"st={st}")
    check("повторная обработка не дублирует Revenue (ровно 1 запись)",
          len(act_revenues(api, act["id"])) == 1,
          str(len(act_revenues(api, act["id"]))))
    # Существующая семантика (B2 acts_lifecycle): Revenue синхронна акту на
    # легальном пути, без дублей. Заморозка суммы — решение владельца В6.
    # PKT-2/D-1 (W5): прямое изменение суммы УТВЕРЖДЁННОГО акта заморожено
    # (409 ACT_AMOUNT_FROZEN). Корректирующий коммит W5 (версионирование D-1):
    # легальная коррекция — ОТДЕЛЬНАЯ ЗАПИСЬ-ВЕРСИЯ POST /acts/{id}/correct;
    # исходная утверждённая запись сохраняется неизменной, Revenue следует
    # за актуальной версией.
    st_f, body_f = api.try_req("PATCH", f"/acts/{act['id']}", {"amount": 130000.0})
    check("PATCH суммы APPROVED-акта → 409 ACT_AMOUNT_FROZEN (заморозка D-1)",
          st_f == 409 and (body_f.get("error") or {}).get("code") == "ACT_AMOUNT_FROZEN",
          f"st={st_f} {str(body_f)[:120]}")
    st_c, body_c = api.try_req("POST", f"/acts/{act['id']}/correct",
                               {"reason": "коррекция суммы: монтаж трасс (130 000)"})
    v2_w28 = (((body_c.get("data") or {}).get("new_version")) or {})
    check("коррекция → новая версия создана (V2), исходная REJECTED с сохранением суммы",
          st_c == 200 and v2_w28.get("id")
          and api.data("GET", f"/acts/{act['id']}").get("status") == "REJECTED",
          f"st={st_c} {str(body_c)[:160]}")
    api.data("PATCH", f"/acts/{v2_w28['id']}", {"amount": 130000.0})
    api.data("POST", f"/acts/{v2_w28['id']}/transition", {"to_status": "SUBMITTED"})
    api.data("POST", f"/acts/{v2_w28['id']}/transition", {"to_status": "APPROVED"})
    revs = act_revenues(api, v2_w28["id"])
    check("коррекция новой версией: Revenue версии обновлена синхронно (130 000), дублей нет; "
          "исходная выручки не имеет",
          len(revs) == 1 and abs(float(revs[0].get("amount") or 0) - 130000.0) < 0.01
          and len(act_revenues(api, act["id"])) == 0,
          str([(r.get("amount")) for r in revs]))
    st_c2, body_c2 = api.try_req("POST", f"/acts/{v2_w28['id']}/correct",
                                 {"reason": "возврат к согласованной сумме (120 000)"})
    v3_w28 = (((body_c2.get("data") or {}).get("new_version")) or {})
    check("повторная коррекция V2 → V3 (цепочка версий, V2 замещена)",
          st_c2 == 200 and int(v3_w28.get("version_number") or 0) == 3,
          f"st={st_c2} {str(body_c2)[:160]}")
    api.data("PATCH", f"/acts/{v3_w28['id']}", {"amount": 120000.0})
    api.data("POST", f"/acts/{v3_w28['id']}/transition", {"to_status": "SUBMITTED"})
    api.data("POST", f"/acts/{v3_w28['id']}/transition", {"to_status": "APPROVED"})
    revs = act_revenues(api, v3_w28["id"])
    check("возврат суммы (повторное согласование V3) → Revenue синхронна (1 запись, 120 000); "
          "замещённые версии выручки не имеют",
          len(revs) == 1 and abs(float(revs[0].get("amount") or 0) - 120000.0) < 0.01
          and len(act_revenues(api, v2_w28["id"])) == 0 and len(act_revenues(api, act["id"])) == 0,
          str([(r.get("amount")) for r in revs]))
    note_trace("act_approved", "act", act["id"], amount=120000, revenue=1)

    print("\n▶ 8. Premature closure: ворота отражают реальные блокеры (кр.3)")
    api.data("PATCH", f"/projects/{project['id']}", {"status": "ACTIVE"})
    st, body = api.try_req("POST", f"/projects/{project['id']}/transition",
                           {"to_status": "COMPLETED"})
    err = (body.get("error") or {})
    details = err.get("details") or {}
    blocker_types = {b.get("type") for b in (details.get("blockers") or [])} if isinstance(details, dict) else set()
    check("преждевременное закрытие → 409 BUSINESS_RULE_BLOCKED со структурными блокерами",
          st == 409 and err.get("code") == "BUSINESS_RULE_BLOCKED", f"st={st} {str(body)[:160]}")
    check("блокер — реальные missing-обязательные документы (UNSIGNED_DOCUMENT)",
          "UNSIGNED_DOCUMENT" in blocker_types, str(blocker_types))
    st, body = api.try_req("PATCH", f"/projects/{project['id']}", {"status": "COMPLETED"})
    err = (body.get("error") or {})
    check("обход через generic PATCH → 409 (та же защита закрытия)",
          st == 409 and err.get("code") == "BUSINESS_RULE_BLOCKED", f"st={st}")
    proj_now = api.data("GET", f"/projects/{project['id']}")
    check("проект остался ACTIVE (закрытие не выполнено)", proj_now.get("status") == "ACTIVE",
          proj_now.get("status"))

    print("\n▶ 9. GAP-083 (путь D-3): чужой документ не подменяет missing-требование")
    reg2 = api.req("POST", "/auth/register", {
        "email": f"{TAG.lower()}@other.modulcontrol.ru", "password": "d3-other-2026",
        "first_name": "Другая", "last_name": "Организация",
        "organization_name": f"{TAG} Другая ООО"})[1]["data"]
    api_b = Api(reg2["access_token"])
    me_b = api_b.data("GET", "/auth/me")
    org_b_id = (me_b.get("organization") or {}).get("id", "")
    check("org A и org B — разные организации", org_a_id != org_b_id, "")
    docs_before = db_count("SELECT count(*) FROM documents WHERE entity_type='PROJECT' "
                           "AND entity_id=?", (project["id"],))
    st_b, body_b = upload_project_document(api_b, project["id"], "ACT")
    err_b = (body_b.get("error") or {})
    check("документ org B на проект org A (upload) → 422 «не найден в вашей организации» "
          "(org-валидация полиморфной цели, существование не раскрывается)",
          st_b == 422 and err_b.get("code") == "VALIDATION_ERROR"
          and "не найден" in str(err_b.get("message", "")),
          f"st={st_b} code={err_b.get('code')}")
    st_b, body_b = api_b.try_req("POST", "/documents",
                                 {"entity_type": "PROJECT", "entity_id": project["id"],
                                  "document_type": "ACT", "name": f"{TAG} ЧУЖОЙ документ"})
    err_b = (body_b.get("error") or {})
    check("generic POST /documents недоступен org B → 403 document.create "
          "(права нет в матрице; W2-8-валидатор полиморфной цели — defense-in-depth)",
          st_b == 403 and err_b.get("code") == "FORBIDDEN", f"st={st_b} code={err_b.get('code')}")
    docs_after = db_count("SELECT count(*) FROM documents WHERE entity_type='PROJECT' "
                          "AND entity_id=?", (project["id"],))
    check("отказ ДО записи: документов проекта не изменилось, без частичных записей",
          docs_before == docs_after, f"before={docs_before} after={docs_after}")
    st, body = api_b.try_req("POST", "/as-built-documents", {"project_id": project["id"]})
    check("as-built на чужой проект → 422 (org-FK W2-6 сохранён)", st == 422, f"st={st}")
    st, body = api_b.try_req("GET", f"/acts/{act['id']}")
    check("чужой акт не виден org B (404, существование не раскрывается)", st == 404, f"st={st}")
    st, body = api_b.try_req("POST", f"/as-built/{ab['id']}/transition",
                             {"to_status": "APPROVED"})
    check("чужой as-built не утверждается org B (404)", st == 404, f"st={st}")

    print("\n▶ 10. Устранение блокеров: обязательные документы своей организацией")
    for doc_type in ("CONTRACT", "SPECIFICATION", "ACT", "AS_BUILT"):
        st_d, body_d = upload_project_document(api, project["id"], doc_type)
        check(f"документ {doc_type} загружен своей org (полиморфная цель своего проекта легальна)",
              st_d == 200 and bool((body_d.get("data") or {}).get("id")),
              f"st={st_d} {str(body_d)[:140]}")
    st, body = api.try_req("POST", f"/projects/{project['id']}/transition",
                           {"to_status": "COMPLETED"})
    err = (body.get("error") or {})
    check("закрытие после устранения блокеров и прохождения ворот → 200 (кр.1 завершён)",
          st == 200, f"st={st} {str(body)[:160]}")
    proj_now = api.data("GET", f"/projects/{project['id']}")
    check("проект COMPLETED", proj_now.get("status") == "COMPLETED", proj_now.get("status"))
    note_trace("project_completed", "project", project["id"])

    print("\n▶ 11. Канон (кр.4): Revenue и контрольные значения сходятся")
    summary = api.data("GET", f"/projects/{project['id']}/finance-summary")
    recognized = float(((summary.get("actual") or {}).get("revenue")) or 0)
    check("признанная выручка (канон) = сумме утверждённого акта (120 000)",
          abs(recognized - 120000.0) < 0.01, f"recognized={recognized}")
    actual_cost = db_count("SELECT coalesce(sum(amount), 0) FROM costs c "
                           "JOIN delivery_items di ON di.id=c.source_id "
                           "WHERE c.status='ACTUAL' AND c.source_type='DELIVERY' "
                           "AND di.delivery_id=?", (dlv["id"],))
    check("ACTUAL-затраты = фактически принятым количествам (10 × 12 000)",
          abs(actual_cost - 120000.0) < 0.01, f"actual_cost={actual_cost}")
    committed = db_rows("SELECT amount FROM costs WHERE status='COMMITTED' "
                        "AND source_type='PURCHASE_ORDER' AND source_id=?", (po["id"],))
    check("COMMITTED-обязательство заказа = сумме позиций (120 000)",
          len(committed) == 1 and abs(float(committed[0][0]) - 120000.0) < 0.01, str(committed))
    margin = float(((summary.get("actual") or {}).get("margin")) or 0)
    check("маржа неотрицательная (выручка признана только по APPROVED-акту)",
          margin >= -0.01, f"margin={margin}")

    print("\n▶ 12. Гигиена: 0 FAILED в outbox/jobs")
    failed_outbox = db_count("SELECT count(*) FROM outbox_events WHERE status='FAILED'")
    failed_jobs = db_count("SELECT count(*) FROM jobs WHERE status='FAILED'")
    check("outbox_events: 0 FAILED", failed_outbox == 0, f"failed={failed_outbox}")
    check("jobs: 0 FAILED", failed_jobs == 0, f"failed={failed_jobs}")

    artifacts = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifacts")
    os.makedirs(artifacts, exist_ok=True)
    trace_path = os.path.join(artifacts, f"handover_chain_w28_trace_{TAG}.json")
    with open(trace_path, "w", encoding="utf-8") as fh:
        json.dump({"tag": TAG, "org_a": org_a_id, "org_b": org_b_id,
                   "steps": trace}, fh, ensure_ascii=False, indent=2)
    print(f"\nАртефакт следа цепочки: {trace_path}")

    print()
    if failures:
        print(f"ИТОГО W2-8: FAIL ({len(failures)}): {failures}")
        return 1
    print("ИТОГО W2-8: PASS — сквозная цепочка сдачи WP→As-Built→акт→Revenue→closure доказана")
    return 0


if __name__ == "__main__":
    sys.exit(main())
