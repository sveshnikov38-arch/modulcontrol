#!/usr/bin/env python3
"""P1.5 REGRESSION: контрактная заморозка (contract freeze).

Блоки:
  A. P0-8 FINAL: place-order — официальный производный путь APPROVED PR → PO SENT.
     - легальный путь: PO SENT + PR ORDERED + COMMITTED Cost;
     - структурные маркеры аудита: PO CREATE {derived_from_request: true, pr_status: APPROVED};
       PR TRANSITION {status: APPROVED→ORDERED, via: place-order};
     - workflow-метаданные (note в WORKFLOW_DEFINITIONS) — контракт выражен формально;
     - bypass закрыт: place-order из IN_REVIEW → 422 WORKFLOW_ERROR; повтор → 422.
  B. Act → REVENUE (финансовый контракт, P1.5 FLAG 2):
     - APPROVED акт с суммой → производная Revenue(ACTUAL, source_type=ACT);
     - изменение суммы акта → Revenue обновлена (идемпотентно, без дублей);
     - статус из APPROVED → Revenue снята; возврат в APPROVED → создана снова;
     - DRAFT-акт → Revenue нет;
     - удаление акта → производная Revenue удалена (нет сироты).
  C. Финансовая семантика без смешивания (P1.5 FLAG 1/3/4):
     - ручная PLANNED-выручка НЕ попадает в ACTUAL (finance-summary / derived);
     - /projects/{id}/margin: kind=PROJECT_CURRENT_MARGIN (канон), без двойного счёта (committed+actual
       не суммируются: actual 400 + committed 1000 → cost 1000, не 1400);
     - analytics overview: kind ACTUAL_BASED при наличии фактов (не projects.actual_*).

Запуск (пример, изолированный инстанс):
  MC_SMOKE_BASE=http://127.0.0.1:3011/api/v1 /home/z/.venv/bin/python3 tests/p15_contract_freeze.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

import datetime as dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"P15-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def _audit_rows(api: Api, entity_type: str, entity_id: str) -> list[dict]:
    resp = api.data("GET", f"/audit-logs?entity_type={entity_type}&entity_id={entity_id}&page_size=50")
    return resp if isinstance(resp, list) else resp.get("items") or resp.get("data") or []


def main() -> int:
    api = Api(register_or_login(Api()))
    suffix = dt.datetime.now().strftime("%H%M%S%f")

    # ---------- общий стенд: client → project → equipment → supplier ----------
    print("\n▶ 0. Стенд: клиент, проект, оборудование, поставщик")
    client = api.data("POST", "/clients", {"name": f"{TAG} Клиент"})
    project = api.data("POST", "/projects", {"name": f"{TAG} Проект", "number": f"P15-{suffix}",
                                             "client_id": client["id"]})
    equipment = api.data("POST", "/equipment", {"name": f"{TAG} Щит", "unit": "шт"})
    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик"})
    check("стенд создан", bool(project.get("id") and equipment.get("id") and supplier.get("id")))

    # ======================================================================
    print("\n▶ A. P0-8 FINAL: place-order = производный путь APPROVED PR → PO SENT")
    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"],
                                                    "title": f"{TAG} Заявка"})
    check("PR создана (DRAFT)", pr.get("status") == "DRAFT", f"status={pr.get('status')}")
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": equipment["id"], "quantity": 2, "planned_price": 500})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})

    # A1. bypass: place-order из IN_REVIEW → 422 WORKFLOW_ERROR
    status, body = api.try_req("POST", f"/procurement-requests/{pr['id']}/place-order",
                               {"supplier_id": supplier["id"]})
    check("place-order из IN_REVIEW → 422 WORKFLOW_ERROR",
          status == 422 and body.get("error", {}).get("code") == "WORKFLOW_ERROR",
          f"status={status} code={body.get('error', {}).get('code')}")

    # A2. легальное согласование: IN_REVIEW → APPROVED (procurement.approve)
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    pr_after = api.data("GET", f"/procurement-requests/{pr['id']}")
    check("PR согласована (APPROVED)", pr_after.get("status") == "APPROVED",
          f"status={pr_after.get('status')}")

    # A3. place-order: PO SENT — производный результат утверждённой заявки
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": supplier["id"]})
    check("place-order → PO SENT", po.get("status") == "SENT", f"po={po}")
    # P0 INTEGRITY HARDENING: приёмка требует подтверждённого заказа
    # (машина PURCHASE_ORDER, ТЗ 10.36 — SENT→CONFIRMED до приёмки)
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    pr_ordered = api.data("GET", f"/procurement-requests/{pr['id']}")
    check("PR → ORDERED", pr_ordered.get("status") == "ORDERED", f"status={pr_ordered.get('status')}")
    po_full = api.data("GET", f"/purchase-orders/{po['id']}")
    check("PO ссылается на заявку-источник (procurement_request_id)",
          po_full.get("procurement_request_id") == pr["id"],
          f"po.pr={po_full.get('procurement_request_id')} pr={pr['id']}")

    # A4. аудит PO: структурный маркер derived_from_request
    po_audit = [a for a in _audit_rows(api, "purchase_order", po["id"]) if a.get("action") == "CREATE"]
    nv = (po_audit[0].get("new_value") or {}) if po_audit else {}
    check("аудит PO CREATE: derived_from_request=true",
          nv.get("derived_from_request") is True, f"new_value={nv}")
    check("аудит PO CREATE: pr_status=APPROVED (источник одобрения зафиксирован)",
          nv.get("pr_status") == "APPROVED", f"pr_status={nv.get('pr_status')}")
    check("аудит PO CREATE: from_request = номер заявки",
          nv.get("from_request") == pr_ordered.get("number"), f"from_request={nv.get('from_request')}")

    # A5. аудит PR: TRANSITION APPROVED→ORDERED (parity, P1.5-1)
    pr_audit = [a for a in _audit_rows(api, "procurement_request", pr["id"]) if a.get("action") == "TRANSITION"]
    pr_nv = (pr_audit[0].get("new_value") or {}) if pr_audit else {}
    check("аудит PR TRANSITION: APPROVED→ORDERED via place-order",
          pr_nv.get("status") == "ORDERED" and pr_nv.get("via") == "place-order"
          and (pr_audit[0].get("old_value") or {}).get("status") == "APPROVED",
          f"old={pr_audit[0].get('old_value') if pr_audit else None} new={pr_nv}")

    # A6. COMMITTED Cost создан (P1-4 цепочка не задета)
    summary = api.data("GET", f"/projects/{project['id']}/finance-summary")
    committed = (summary.get("committed") or 0)
    check("COMMITTED Cost = 2×500 = 1000 (place-order → COMMITTED)",
          abs(float(committed) - 1000.0) < 0.01, f"committed={committed}")

    # A7. idempotency: повторный place-order → 422
    status, body = api.try_req("POST", f"/procurement-requests/{pr['id']}/place-order",
                               {"supplier_id": supplier["id"]})
    check("повторный place-order → 422", status == 422,
          f"status={status} code={body.get('error', {}).get('code')}")

    # A8. workflow-метаданные: контракт выражен формально (note)
    try:
        os.environ.setdefault("MC_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from app.domain.workflows import WORKFLOW_DEFINITIONS  # noqa: E402

        note = (WORKFLOW_DEFINITIONS.get("PROCUREMENT_REQUEST") or {}).get("note") or ""
        check("WORKFLOW_DEFINITIONS[PROCUREMENT_REQUEST].note фиксирует производный путь",
              "place-order" in note and "derived" in note, f"note={note!r}")
    except Exception as exc:  # pragma: no cover
        check("WORKFLOW_DEFINITIONS доступен", False, f"import error: {exc}")

    # ======================================================================
    print("\n▶ B. Act → REVENUE: производная выручка синхронна акту")
    # ACC-T6 (финальная приёмка): ворота закрывающего акта (D-1, PKT-2/W5)
    # требуют для SUBMITTED→APPROVED: as-built проекта CHECKED и пакет работ
    # ACCEPTED с привязкой act.work_package_id. Инвариант среза (freeze
    # APPROVED-акта, производная Revenue, generic PATCH 409) не меняется —
    # строим минимальный легальный D-1-путь: WP без монтажа (материальные
    # ворота P1-6 неприменимы → PASS) и as-built-сверка без позиций
    # (спецификации нет → MISSING не возникает → CHECKED).
    # W17-FINAL: execution gate (W16) — документ проекта + permit до WP-переходов
    for _dt, _fn in (("CONTRACT", "p15cf-contract.txt"), ("PERMIT", "p15cf-permit.txt")):
        api.http.post("/documents/upload",
                    files={"file": (_fn, f"gate doc {_dt}".encode(), "text/plain")},
                    data={"document_type": _dt, "entity_type": "PROJECT",
                          "entity_id": project["id"]})
    wp15 = api.data("POST", "/work-packages", {"project_id": project["id"],
                                               "name": f"{TAG} Пакет акта"})
    for st_wp in ("READY", "IN_PROGRESS", "COMPLETED"):
        api.data("POST", f"/work-packages/{wp15['id']}/transition", {"to_status": st_wp})
    api.data("POST", f"/work-packages/{wp15['id']}/transition", {"to_status": "ACCEPTED"})
    ab15 = api.data("POST", "/as-built-documents", {"project_id": project["id"]})
    ab_checked = api.data("POST", f"/as-built/{ab15['id']}/check", {"items": []})
    check("D-1 путь: as-built без позиций (спецификации нет) → CHECKED",
          ab_checked.get("status") == "CHECKED", str(ab_checked.get("status")))
    # B1. DRAFT-акт → Revenue НЕТ
    act = api.data("POST", "/acts", {"project_id": project["id"], "type": "WORKS",
                                     "status": "DRAFT", "amount": 7000,
                                     "work_package_id": wp15["id"],
                                     "act_date": dt.date.today().isoformat()})
    check("акт создан (DRAFT)", act.get("status") == "DRAFT", f"status={act.get('status')}")

    def _act_revenues(act_id: str) -> list[dict]:
        rows = api.data("GET", "/revenues?page_size=100")
        items = rows if isinstance(rows, list) else rows.get("items") or rows.get("data") or []
        return [r for r in items if r.get("source_type") == "ACT" and r.get("source_id") == act_id]

    check("DRAFT-акт без суммы выручки — Revenue не создана", len(_act_revenues(act["id"])) == 0,
          f"rows={_act_revenues(act['id'])}")

    # B2. акт → SUBMITTED → APPROVED → Revenue(ACTUAL) появилась
    # (roadmap §15: единственный легальный путь смены статуса акта —
    # POST /acts/{id}/transition; generic PATCH статуса → 409)
    st, err = api.try_req("PATCH", f"/acts/{act['id']}", {"status": "APPROVED"})
    check("B2a. generic PATCH статуса акта → 409 WORKFLOW_TRANSITION_REQUIRED",
          st == 409 and (err.get("error") or {}).get("code") == "WORKFLOW_TRANSITION_REQUIRED",
          f"status={st}")
    api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "SUBMITTED"})
    api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "APPROVED"})
    revs = _act_revenues(act["id"])
    check("APPROVED-акт → Revenue(ACTUAL, source_type=ACT) создана",
          len(revs) == 1 and revs[0].get("status") == "ACTUAL", f"rows={revs}")

    # B3. сумма утверждённого акта ЗАМОРОЖЕНА (D-1, W5): generic PATCH → 409
    # ACT_AMOUNT_FROZEN; легальная коррекция — отдельная запись-версия
    # POST /acts/{id}/correct (см. pkt2_act_versioning_test).
    # ACC-T6 (финальная приёмка): прежнее ожидание «PATCH суммы → Revenue
    # обновлена» соответствовало продукту до решения D-1; производный инвариант
    # «Revenue синхронна акту, без дублей» сохранён — выручка остаётся на
    # сумме исходного утверждения (7000), вторая запись не создаётся.
    st_frozen, err_frozen = api.try_req("PATCH", f"/acts/{act['id']}", {"amount": 9000})
    check("сумма утверждённого акта заморожена → 409 ACT_AMOUNT_FROZEN (D-1)",
          st_frozen == 409 and (err_frozen.get("error") or {}).get("code") == "ACT_AMOUNT_FROZEN",
          f"status={st_frozen} code={(err_frozen.get('error') or {}).get('code')}")
    revs = _act_revenues(act["id"])
    check("Revenue синхронна замороженному акту: одна запись, сумма 7000, без дублей",
          len(revs) == 1 and abs(float(revs[0].get("amount") or 0) - 7000.0) < 0.01, f"rows={revs}")

    # B4. аннулирование утверждённого → Revenue снята
    api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "REJECTED"})
    check("акт REJECTED → производная Revenue снята", len(_act_revenues(act["id"])) == 0,
          f"rows={_act_revenues(act['id'])}")

    # B5. возврат в APPROVED → Revenue создана снова (доработка → подача → утверждение)
    api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "DRAFT"})
    api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "SUBMITTED"})
    api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "APPROVED"})
    check("акт снова APPROVED → Revenue создана снова", len(_act_revenues(act["id"])) == 1,
          f"rows={_act_revenues(act['id'])}")

    # B6. удаление акта → производная Revenue удалена (нет сироты)
    api.data("DELETE", f"/acts/{act['id']}")
    check("акт удалён → производная Revenue удалена", len(_act_revenues(act["id"])) == 0,
          f"rows={_act_revenues(act['id'])}")

    # ======================================================================
    print("\n▶ C. Финансовая семантика: без смешивания PLANNED/COMMITTED/ACTUAL")
    # C1. ручная PLANNED-выручка не попадает в ACTUAL
    api.data("POST", "/revenues", {"project_id": project["id"], "amount": 50000,
                                   "status": "PLANNED", "description": "P1.5 план (не факт)"})
    summary2 = api.data("GET", f"/projects/{project['id']}/finance-summary")
    actual_revenue = float((summary2.get("actual") or {}).get("revenue") or 0)
    check("finance-summary actual.revenue не включает PLANNED (≈9000-компоненты акта нет; факт только ACTUAL)",
          actual_revenue == 0.0, f"actual.revenue={actual_revenue}")

    # C2. /margin: kind=PROJECT_CURRENT_MARGIN (канон, F-02/FINAL HARDENING —
    #     устаревший общий kind="CURRENT" заменён явным значением),
    #     без двойного счёта.
    #    Сейчас: committed=1000 (PO, Σ позиций), actual_cost=0 → cost=1000 (не 1000+0 дубля),
    #    revenue ACTUAL=0 → margin=-1000.
    margin = api.data("GET", f"/projects/{project['id']}/margin")
    check("/margin kind=PROJECT_CURRENT_MARGIN (каноническая семантика зафиксирована)",
          margin.get("kind") == "PROJECT_CURRENT_MARGIN", f"kind={margin.get('kind')}")
    check("/margin cost = CURRENT (actual 0 + committed 1000 → 1000, без двойного счёта)",
          abs(float(margin.get("cost") or 0) - 1000.0) < 0.01, f"cost={margin.get('cost')}")
    check("/margin revenue = ACTUAL-only (0: PLANNED 50000 не подмешан)",
          float(margin.get("revenue") or 0) == 0.0, f"revenue={margin.get('revenue')}")

    # C3. ACTUAL-поставка добавит фактическую часть БЕЗ двойного счёта:
    #     приёмка половины заказа (1 шт × 500) → actual=500, committed=1000 → cost=1000 (не 1500).
    dlv = api.data("POST", "/deliveries", {"purchase_order_id": po["id"],
                                           "project_id": project["id"]})
    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    pi = (po_items if isinstance(po_items, list) else po_items.get("items") or [])[0]
    api.data("POST", f"/deliveries/{dlv['id']}/receive",
             {"items": [{"purchase_order_item_id": pi["id"], "equipment_id": equipment["id"],
                         "description": pi.get("description") or "Щит",
                         "ordered_quantity": 2, "delivered_quantity": 1, "accepted_quantity": 1,
                         "unit_price": 500}]})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "ACCEPTED"})
    margin2 = api.data("GET", f"/projects/{project['id']}/margin")
    check("после частичной приёмки cost = CURRENT 1000 (actual 500 + committed 1000 → не 1500)",
          abs(float(margin2.get("cost") or 0) - 1000.0) < 0.01,
          f"cost={margin2.get('cost')} actual={margin2.get('actual_cost')} committed={margin2.get('committed')}")

    # C4. analytics overview: честная метка источника
    overview = api.data("GET", "/analytics/dashboard")
    kind = (overview.get("finance") or {}).get("kind")
    check("analytics.finance.kind = ACTUAL_BASED (факты есть; projects.actual_* не читаются)",
          kind == "ACTUAL_BASED", f"kind={kind}")

    # ======================================================================
    print()
    if failures:
        print(f"P1.5 CONTRACT FREEZE: FAILED ({len(failures)})")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("P1.5 CONTRACT FREEZE: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
