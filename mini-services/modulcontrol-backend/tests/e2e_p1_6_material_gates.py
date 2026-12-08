#!/usr/bin/env python3
"""E2E (P1-6): EXECUTION MATERIAL GATES — монтаж и закрытие работ под материальными воротами.

Доказываемая цепочка:

  1. Оборудование НЕ поставлено → POST /installed-equipment (generic CRUD) → 422
     (BLOCKED: монтаж без поставки невозможен — обхода нет);
  2. Поставка принята (receive → ACCEPTED) → монтаж той же позиции → PASS (200);
  3. Монтаж БОЛЬШЕ принятого → 409 OVERRIDE_REQUIRED без причины;
     с gate_override_reason → 200, причина зафиксирована в notes + audit;
  4. WORK_PACKAGE → COMPLETED при непроверенном монтаже → 409 (материальные ворота);
     с override_reason → COMPLETED (override в readiness + audit);
     верификация монтажа (verify) → закрытие без override возможно.

Запуск: /home/z/.venv/bin/python3 tests/e2e_p1_6_material_gates.py
Изоляция: SMOKE-организация (register_or_login из smoke_common).
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

import datetime as dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"P16-{dt.datetime.now():%Y%m%d-%H%M%S}"
TODAY = dt.date.today().isoformat()
failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def main() -> int:
    api = Api(register_or_login(Api()))
    code_suffix = dt.datetime.now().strftime("%H%M%S%f")

    print("\n▶ 0. Подготовка: клиент → оборудование → проект")
    client = api.data("POST", "/clients", {"name": f"{TAG} Клиент"})
    equipment = api.data("POST", "/equipment", {
        "name": f"{TAG} Шкаф", "part_number": f"P16-{code_suffix}",
        "category": "ELECTRICAL"})
    prj = api.data("POST", "/projects", {"name": f"{TAG} Проект", "number": f"P16-{code_suffix}",
                                         "client_id": client["id"]})
    api.data("PATCH", f"/projects/{prj['id']}", {"status": "ACTIVE"})

    print("\n▶ 1. Монтаж непоставленного оборудования → BLOCKED")
    st, body = api.try_req("POST", "/installed-equipment", {
        "project_id": prj["id"], "equipment_id": equipment["id"], "quantity": 2,
        "model": f"{TAG} Шкаф", "location": "Цех 1"})
    err = (body.get("error") or {}).get("message", "")
    check("installed-equipment без поставки заблокировано (422 BLOCKED)", st == 422 and "ворота" in err,
          f"status={st}, msg={err[:120]}")

    print("\n▶ 2. Поставка принята → монтаж разрешён (PASS)")
    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик"})
    pr_req = api.data("POST", "/procurement-requests", {"project_id": prj["id"]})
    api.data("POST", f"/procurement-requests/{pr_req['id']}/items",
             {"equipment_id": equipment["id"], "quantity": 5, "planned_price": 10000})
    api.data("PATCH", f"/procurement-requests/{pr_req['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr_req['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr_req['id']}/place-order", {"supplier_id": supplier["id"]})
    # P0 INTEGRITY HARDENING: приёмка требует CONFIRMED-заказа (машина PURCHASE_ORDER)
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    dlv = api.data("POST", "/deliveries", {"purchase_order_id": po["id"],
                                           "supplier_id": supplier["id"], "delivery_date": TODAY})
    api.data("POST", f"/deliveries/{dlv['id']}/receive", {
        "delivery_date": TODAY,
        "items": [{"equipment_id": equipment["id"], "ordered_quantity": 5, "delivered_quantity": 5}]})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "ACCEPTED"})
    inst = api.data("POST", "/installed-equipment", {
        "project_id": prj["id"], "equipment_id": equipment["id"], "quantity": 3,
        "model": f"{TAG} Шкаф", "location": "Цех 1"})
    check("монтаж 3 из принятых 5 разрешён (PASS)", bool(inst.get("id")), str(inst)[:120])

    print("\n▶ 3. Монтаж сверх поставки: OVERRIDE_REQUIRED → с причиной разрешён")
    st, body = api.try_req("POST", "/installed-equipment", {
        "project_id": prj["id"], "equipment_id": equipment["id"], "quantity": 5,
        "model": f"{TAG} Шкаф-2", "location": "Цех 2"})
    err = (body.get("error") or {}).get("message", "")
    code = (body.get("error") or {}).get("code", "")
    check("монтаж 5 при остатке 2 → 409 OVERRIDE_REQUIRED", st == 409 and code == "BUSINESS_RULE_BLOCKED",
          f"status={st}, code={code}, msg={err[:100]}")
    inst_over = api.data("POST", "/installed-equipment", {
        "project_id": prj["id"], "equipment_id": equipment["id"], "quantity": 5,
        "model": f"{TAG} Шкаф-2", "location": "Цех 2",
        "gate_override_reason": "Компенсация брака позиции №3, распоряжение ГИПа №14"})
    notes = inst_over.get("notes") or ""
    check("override с причиной разрешён, причина зафиксирована в notes",
          bool(inst_over.get("id")) and "MATERIAL_GATE_OVERRIDE" in notes
          and "распоряжение ГИПа" in notes, f"notes={notes[:150]}")

    print("\n▶ 4. Закрытие пакета работ с непроверенным монтажом: ворота закрытия")
    wp = api.data("POST", "/work-packages", {"project_id": prj["id"], "name": f"{TAG} Монтаж шкафов"})
    # W17 fix (тест отстал от эволюции ворот): READY-ворота требуют документы
    # проекта (entity_type=PROJECT) и разрешительный документ (PERMIT) —
    # правило реализовано в execution_gate (W16); тест теперь загружает их.
    import io as _io

    for _name, _dtype in ((f"{TAG}-permit.pdf", "PERMIT"),
                          (f"{TAG}-project.pdf", "OTHER")):
        _r = api.http.post("/documents/upload",
                           files={"file": (_name,
                                           b"%PDF-1.4\n% W17 p1_6 fixture\n",
                                           "application/pdf")},
                           data={"document_type": _dtype, "entity_type": "PROJECT",
                                 "entity_id": prj["id"]})
        if _r.status_code != 200:
            raise StepFailure(f"upload {_name} → {_r.status_code}: {_r.text[:150]}")
    api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "READY"})
    api.data("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "IN_PROGRESS"})
    link = api.data("POST", "/installed-equipment", {
        "project_id": prj["id"], "equipment_id": equipment["id"], "quantity": 1,
        "model": f"{TAG} Шкаф-3", "location": "Цех 3", "work_package_id": wp["id"],
        "gate_override_reason": "Продолжение монтажа по тому же распоряжению ГИПа №14"})
    check("монтаж связан с пакетом работ", bool(link.get("id")))
    st, body = api.try_req("POST", f"/work-packages/{wp['id']}/transition", {"to_status": "COMPLETED"})
    err = (body.get("error") or {}).get("message", "")
    code = (body.get("error") or {}).get("code", "")
    check("COMPLETED с непроверенным монтажом → 409 (материальные ворота)",
          st == 409 and code == "BUSINESS_RULE_BLOCKED" and "вериф" in err,
          f"status={st}, code={code}, msg={err[:120]}")
    st, body = api.try_req("POST", f"/work-packages/{wp['id']}/transition",
                           {"to_status": "COMPLETED", "override_reason": "Монтаж принят мастером, документы доносятся"})
    check("COMPLETED с override_reason разрешён", st == 200, f"status={st}, body={str(body)[:150]}")
    wp_row = api.data("GET", f"/work-packages?page_size=100")
    wp_now = next(w for w in wp_row if w["id"] == wp["id"])
    check("пакет COMPLETED", wp_now.get("status") == "COMPLETED", str(wp_now.get("status")))

    print("\n▶ 5. Верификация монтажа → закрытие без override возможно")
    wp2 = api.data("POST", "/work-packages", {"project_id": prj["id"], "name": f"{TAG} Монтаж шкафов 2"})
    api.data("POST", f"/work-packages/{wp2['id']}/transition", {"to_status": "READY"})
    api.data("POST", f"/work-packages/{wp2['id']}/transition", {"to_status": "IN_PROGRESS"})
    link2 = api.data("POST", "/installed-equipment", {
        "project_id": prj["id"], "equipment_id": equipment["id"], "quantity": 1,
        "model": f"{TAG} Шкаф-4", "location": "Цех 4", "work_package_id": wp2["id"],
        "gate_override_reason": "Добор позиции по тому же распоряжению ГИПа №14"})
    api.data("POST", f"/installed-equipment/{link2['id']}/verify", {"approved": True})
    st, _ = api.try_req("POST", f"/work-packages/{wp2['id']}/transition", {"to_status": "COMPLETED"})
    check("после верификации COMPLETED без override (200)", st == 200, f"status={st}")

    print("\n" + "=" * 72)
    if failures:
        for f in failures:
            print(f"  FAILED: {f}")
        print(f"ИТОГО P1-6: FAILED ({len(failures)})")
        return 1
    print("E2E P1-6: ALL CHECKS PASSED ✓")
    print("Монтаж без поставки невозможен (BLOCKED); превышение — только с явным override;")
    "закрытие пакета с непроверенным монтажом — под воротами с разделением BLOCKED/OVERRIDE."
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
