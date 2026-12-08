"""E2E (P0-7, финальная приёмка): APPLY после APPROVED запускает полный жизненный цикл.

Доказываемая цепочка (ТЗ приёмки P0-7):

  Change Request → APPROVED → APPLY
    → новая версия Specification (v2 = 14)
    → предыдущая версия остаётся неизменной (v1 = immutable 10)
    → новая версия становится current
    → Demand пересчитывается / видит новую версию (REQUIRED 10 → 14, GAP 0 → 4)
    → Procurement impact становится актуальным (re-analyze: additional_need=4, Δcost=0)
    → финансовые показатели актуальны (margin-слой жив, apply финансовых корректировок НЕ делает)
    → связанные Issues актуализируются (существующий Issue Engine, дедуп)
    → Project Truth показывает новое состояние (agreed 10 → 14)
    → Baseline остаётся неизменным (тот же id, APPROVED, снимок agreed=10)
    → события + audit записаны (CHANGE_IMPLEMENTED, SPECIFICATION_CHANGED,
      SPECIFICATION_APPROVED, audit APPLY: APPROVED → IMPLEMENTED)

Запуск: /home/z/.venv/bin/python3 tests/e2e_p07_apply_chain.py
Изоляция: SMOKE-организация (register_or_login из smoke_common), уникальный тег прогона.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

import datetime as dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

# ПРЯМОЕ ЧТЕНИЕ БД (events/audit/baseline-items/change_impact_runs) — только изолированная
# БД изолированного контура (FINAL HARDENING §5: чтение постоянной БД запрещено).
# Запуск: tests/run_isolated.py tests/e2e_p07_apply_chain.py — задаёт MC_DB_PATH.
DB_PATH = os.environ.get("MC_DB_PATH", "")
TODAY = dt.date.today().isoformat()
TAG = f"E2E-{dt.datetime.now():%Y%m%d-%H%M%S}"

failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def items_of(data):
    if isinstance(data, list):
        return data
    return data.get("items", data.get("rows", []))


def db_rows(sql: str, params: tuple = ()) -> list[dict]:
    if not DB_PATH:
        raise StepFailure(
            "MC_DB_PATH не задан: прямое чтение постоянной БД запрещено политикой "
            "изоляции (FINAL HARDENING §5). Запускайте тест через tests/run_isolated.py "
            "(изолированный контур задаёт MC_DB_PATH на временную БД).")
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def baseline_snapshot(baseline_id: str) -> dict:
    """Снимок baseline по entity_id (items не отдаются через API — читаем журнал снимка)."""
    return {r["entity_id"]: json.loads(r["snapshot"]) if isinstance(r["snapshot"], str)
            else r["snapshot"]
            for r in db_rows("SELECT entity_id, snapshot FROM project_baseline_items "
                             "WHERE baseline_id = ?", (baseline_id,))}


def spec_versions(api: Api, project_id: str) -> dict:
    """{version_number: {"id":..., "status":..., "qty":...}} по единственной спецификации."""
    specs = api.data("GET", f"/projects/{project_id}/specifications")
    out: dict = {}
    for s in specs:
        for v in s["versions"]:
            items = api.data("GET", f"/specifications/{v['id']}/items")
            out[v["version_number"]] = {
                "id": v["id"], "status": v["status"],
                "qty": sum(float(i["quantity"]) for i in items),
            }
    return out


def demand_row(api: Api, project_id: str, equipment_id: str) -> dict:
    rows = api.data("GET", f"/projects/{project_id}/demand")
    return next((r for r in rows if r.get("equipment_id") == equipment_id), {})


def truth_line(api: Api, project_id: str, equipment_id: str) -> dict:
    truth = api.data("GET", f"/projects/{project_id}/truth")
    return next((l for l in truth.get("lines", []) if l.get("equipment_id") == equipment_id), {})


def cost_sum(api: Api, project_id: str) -> float:
    rows = api.data("GET", f"/projects/{project_id}/costs")
    return round(sum(float(c.get("amount") or 0) for c in rows), 2)


def main() -> int:
    api = Api()
    token = register_or_login(api)
    api.http.headers["Authorization"] = f"Bearer {token}"
    print(f"E2E P0-7 APPLY-CHAIN · tag={TAG}")

    # ================= 0. Изолированный тестовый проект: X = 10 =================
    eq = api.data("POST", "/equipment", {"name": f"{TAG} X Позиция", "unit": "шт"})
    prj = api.data("POST", "/projects", {"name": f"{TAG} Проект", "planned_revenue": 20000})
    spec = api.data("POST", "/specifications", {"project_id": prj["id"],
                                                "name": f"{TAG} Спецификация"})
    ver1 = api.data("POST", f"/projects/{prj['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": "X", "equipment_id": eq["id"], "quantity": 10,
                   "unit": "шт", "unit_price": 1000}]})
    api.data("POST", f"/specification-versions/{ver1['version_id']}/approve")
    spec_item = api.data("GET", f"/specifications/{ver1['version_id']}/items")[0]
    assert spec_item["id"], "spec item не создан"
    print(f"  проект {prj['id']} · спецификация v1 APPROVED, X=10×1000₽, item={spec_item['id'][:8]}…")

    # Baseline ДО изменения: снимок согласованного (agreed=10), затем approve
    api.data("POST", f"/projects/{prj['id']}/baselines", {"notes": f"{TAG} baseline"})
    bl_id = api.data("GET", f"/projects/{prj['id']}/baselines")[0]["id"]
    api.data("POST", f"/baselines/{bl_id}/approve", {})
    baseline = api.data("GET", f"/projects/{prj['id']}/baselines")[0]
    bl_snap_before = baseline_snapshot(baseline["id"])
    check("0. Baseline создан и утверждён ДО изменения (снимок agreed=10)",
          baseline["status"] == "APPROVED"
          and abs(float(bl_snap_before.get(eq["id"], {}).get("agreed", 0)) - 10) < 1e-9,
          f"baseline={baseline['id'][:8]}, snap={bl_snap_before.get(eq['id'])}")

    # Purchase настроен: заявка → согласование (P1-2) → заказ 10 шт → CONFIRMED
    sup = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик"})
    pr = api.data("POST", "/procurement-requests", {"project_id": prj["id"]})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": eq["id"], "quantity": 10})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": sup["id"],
                   "expected_delivery_date": (dt.date.today() + dt.timedelta(days=14)).isoformat()})
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    po_item = api.data("GET", f"/purchase-orders/{po['id']}/items")[0]
    print(f"  закупка: PR {pr['number']} → PO {po['number']} CONFIRMED, 10 шт")

    # ================= 1. Change Request: X 10 → 14 =================
    cr = api.data("POST", "/change-requests", {
        "project_id": prj["id"], "type": "QUANTITY", "title": f"{TAG} X: 10 → 14"})
    api.data("POST", f"/changes/{cr['id']}/items", {
        "entity_type": "specification_item", "entity_id": spec_item["id"],
        "field_name": "quantity",
        "old_value": {"quantity": 10}, "new_value": {"quantity": 14},
        "reason": "доп. объём по запросу заказчика"})
    print(f"  CR {cr['number']} ({cr['id'][:8]}…): X 10 → 14")

    # ================= 2. ДО APPLY =================
    an1 = api.data("POST", f"/changes/{cr['id']}/analyze", {"auto_issues": True})
    tech1 = next(f for f in an1["findings"] if f["category"] == "TECHNICAL"
                 and f["kind"] == "QUANTITY_CHANGE")
    proc1 = next(f for f in an1["findings"] if f["category"] == "PROCUREMENT"
                 and f["kind"] == "ADDITIONAL_ORDER")
    check("ДО·Analyze: показывает +4 (TECHNICAL 10→14, Δ=+4)",
          tech1["before"]["quantity"] == 10 and tech1["after"]["quantity"] == 14
          and tech1["delta"]["quantity"] == 4,
          f"tech={tech1['before']}/{tech1['after']}/{tech1['delta']}")
    check("ДО·Analyze: procurement +4 (доп. закупка 4×1000=4000₽)",
          proc1["delta"]["additional_need"] == 4
          and abs(proc1["delta"]["planned_cost"] - 4000) < 0.01,
          f"proc={proc1['delta']}")
    check("ДО·Analyze: totals Δcost=4000, revenue UNKNOWN (без выдумок)",
          abs(an1["totals"]["delta_cost"] - 4000) < 0.01
          and an1["totals"]["revenue_delta"] is None,
          f"totals={an1['totals']}")

    issues_1 = [i for i in items_of(api.data(
        "GET", f"/issues?project_id={prj['id']}&page=1&page_size=100"))
        if i.get("type") == "CHANGE_IMPACT"]
    an2 = api.data("POST", f"/changes/{cr['id']}/analyze", {"auto_issues": True})
    issues_2 = [i for i in items_of(api.data(
        "GET", f"/issues?project_id={prj['id']}&page=1&page_size=100"))
        if i.get("type") == "CHANGE_IMPACT"]
    check("ДО·Issues: повторный анализ НЕ плодит дубли (дедуп Issue Engine)",
          an2["issues"]["created"] == [] and len(an2["issues"]["updated"]) >= 1
          and len(issues_2) == len(issues_1),
          f"created={an2['issues']['created']}, count {len(issues_1)}→{len(issues_2)}")

    # Снимки ДО APPLY
    versions_before = spec_versions(api, prj["id"])
    demand_before = demand_row(api, prj["id"], eq["id"])
    truth_before = truth_line(api, prj["id"], eq["id"])
    po_item_before = api.data("GET", f"/purchase-orders/{po['id']}/items")[0]
    costs_before = cost_sum(api, prj["id"])
    margin_before = api.data("GET", f"/projects/{prj['id']}/margin")
    print(f"  ДО APPLY: спецификация v{list(versions_before)[-1]}="
          f"{versions_before[max(versions_before)]['qty']:g}; "
          f"REQUIRED={demand_before.get('required'):g} GAP={demand_before.get('gap'):g}; "
          f"Truth agreed={truth_before.get('agreed'):g}; "
          f"PO={po_item_before['quantity']:g}; costs={costs_before:g}")

    check("ДО·APPLY: текущая спецификация остаётся 10 (одна версия, ANALYZE её не менял)",
          len(versions_before) == 1
          and abs(versions_before[1]["qty"] - 10) < 1e-9,
          f"versions={ {k: (v['qty'], v['status']) for k, v in versions_before.items()} }")
    check("ДО·APPLY: Demand REQUIRED=10, GAP=0 (заказано 10 покрывает потребность)",
          abs(float(demand_before.get("required", -1)) - 10) < 1e-9
          and abs(float(demand_before.get("gap", -1))) < 1e-9,
          f"demand={ {k: demand_before.get(k) for k in ('required', 'stock', 'ordered', 'gap')} }")
    check("ДО·APPLY: Project Truth agreed=10 (согласованный факт)",
          abs(float(truth_before.get("agreed", -1)) - 10) < 1e-9,
          f"truth={ {k: truth_before.get(k) for k in ('agreed', 'ordered')} }")
    check("ДО·APPLY: PO и Cost не изменены анализом",
          abs(float(po_item_before["quantity"]) - 10) < 1e-9 and costs_before == 0.0,
          f"po_item={po_item_before['quantity']}, costs={costs_before}")

    # ================= 3. APPROVE → APPLY =================
    status, code = api.error_code("POST", f"/changes/{cr['id']}/apply", {})
    check("APPLY без согласования → 409 (анализ ≠ применение, ворота соблюдены)",
          status == 409 and code == "BUSINESS_RULE_BLOCKED", f"получено {status} {code}")

    api.data("POST", f"/changes/{cr['id']}/submit", {})
    # W2-4 (пост-написание теста): прямое утверждение CR при активной заявке
    # запрещено — решение только через Approval Engine (мастер-спецификация S3
    # использует тот же легальный путь). Находим заявку CR и утверждаем её.
    approvals = api.data("GET", f"/approval-requests?entity_type=change_request&entity_id={cr['id']}")
    arows = approvals if isinstance(approvals, list) else (approvals.get("items") or approvals.get("data") or [])
    api.data("POST", f"/approval-requests/{arows[0]['id']}/approve", {"decision": "APPROVE"})
    cr_mid = next(c for c in api.data("GET", f"/change-requests?project_id={prj['id']}&page_size=100")
                  if c["id"] == cr["id"])
    check("CR согласован: статус APPROVED (легальный путь submit → Approval Engine)",
          cr_mid["status"] == "APPROVED", f"status={cr_mid['status']}")

    applied = api.data("POST", f"/changes/{cr['id']}/apply", {})
    check("APPLY: применено, новая версия v2, items_changed=1, статус IMPLEMENTED",
          applied.get("applied") is True and applied.get("version_number") == 2
          and applied.get("items_changed") == 1 and applied.get("status") == "IMPLEMENTED",
          f"applied={applied}")

    # ================= 4. ПОСЛЕ APPLY =================
    versions_after = spec_versions(api, prj["id"])
    check("ПОСЛЕ·Спецификация: создана новая версия = 14 (APPROVED), старая immutable = 10",
          abs(versions_after[1]["qty"] - 10) < 1e-9
          and abs(versions_after[2]["qty"] - 14) < 1e-9
          and versions_after[1]["status"] == "APPROVED"
          and versions_after[2]["status"] == "APPROVED",
          f"versions={ {k: (v['qty'], v['status']) for k, v in versions_after.items()} }")
    specs_now = api.data("GET", f"/projects/{prj['id']}/specifications")
    current_version_id = specs_now[0].get("current_version_id")
    check("ПОСЛЕ·Спецификация: новая версия стала current (current_version_id = v2)",
          current_version_id == versions_after[2]["id"],
          f"current={str(current_version_id)[:8]}, v2={versions_after[2]['id'][:8]}")

    demand_after = demand_row(api, prj["id"], eq["id"])
    print("  ┌ Demand Coverage (GET /projects/{id}/demand) ─────────────")
    print(f"  │ REQUIRED: before={demand_before.get('required'):g} → "
          f"after={demand_after.get('required'):g}")
    print(f"  │ ORDERED : before={demand_before.get('ordered'):g} → "
          f"after={demand_after.get('ordered'):g}")
    print(f"  │ GAP     : before={demand_before.get('gap'):g} → "
          f"after={demand_after.get('gap'):g} (статус {demand_after.get('row_status')})")
    print("  └──────────────────────────────────────────────────────────")
    check("ПОСЛЕ·Demand: REQUIRED 10 → 14 (новая версия видна движку потребности)",
          abs(float(demand_after.get("required", -1)) - 14) < 1e-9,
          f"required={demand_after.get('required')}")
    check("ПОСЛЕ·Demand: GAP 0 → 4 — система показывает дополнительные 4 единицы потребности "
          "(частично покрыты заказом — статус PARTIAL)",
          abs(float(demand_after.get("gap", -1)) - 4) < 1e-9
          and demand_after.get("row_status") == "PARTIAL",
          f"gap={demand_after.get('gap')}, row_status={demand_after.get('row_status')}")

    rec = api.data("POST", f"/projects/{prj['id']}/demand/recalculate", {})
    rec_row = next((r for r in rec["rows"] if r["equipment_id"] == eq["id"]), {})
    shortage_issues = [i for i in items_of(api.data(
        "GET", f"/issues?project_id={prj['id']}&page=1&page_size=100"))
        if i.get("type") == "SUPPLY_SHORTAGE"]
    check("ПОСЛЕ·Demand: пересчёт подтверждает REQUIRED=14 и поднимает Issue дефицита "
          "через существующий Issue Engine",
          float(rec_row.get("required", -1)) == 14 and len(shortage_issues) >= 1,
          f"required={rec_row.get('required')}, shortage_issues={len(shortage_issues)}")

    proc_after = None
    an3 = api.data("POST", f"/changes/{cr['id']}/analyze", {"auto_issues": True})
    tech_after = [f for f in an3["findings"] if f["category"] == "TECHNICAL"]
    proc_f = [f for f in an3["findings"] if f["category"] == "PROCUREMENT"
              and f["kind"] == "ADDITIONAL_ORDER"]
    proc_after = proc_f[0]["delta"]["additional_need"] if proc_f else None
    ci_after = [i for i in items_of(api.data(
        "GET", f"/issues?project_id={prj['id']}&page=1&page_size=100"))
        if i.get("type") == "CHANGE_IMPACT"]
    check("ПОСЛЕ·Procurement impact актуален: re-analyze → дополнительная потребность = 4 "
          "(заказано 10, требуется 14)",
          proc_after == 4,
          f"additional_need={proc_after}")
    check("ПОСЛЕ·Financial impact актуален: proposed==current → Δcost=0 (слой пересчитан)",
          an3["totals"]["delta_cost"] == 0
          and any("не изменяются" in t["title"] for t in tech_after),
          f"delta_cost={an3['totals']['delta_cost']}, tech={[t['title'] for t in tech_after][:1]}")
    check("ПОСЛЕ·Issues: dedup — повторный анализ не создаёт новых CHANGE_IMPACT Issues",
          an3["issues"]["created"] == [] and len(ci_after) == len(issues_2),
          f"created={an3['issues']['created']}, count {len(issues_2)}→{len(ci_after)}")

    margin_after = api.data("GET", f"/projects/{prj['id']}/margin")
    costs_after = cost_sum(api, prj["id"])
    check("ПОСЛЕ·Финансы: apply НЕ делает финансовых корректировок "
          "(margin/costs/revenue без изменений — бизнес-решения отдельно)",
          margin_before.get("revenue") == margin_after.get("revenue")
          and margin_before.get("cost") == margin_after.get("cost")
          and costs_after == costs_before
          and abs(float(prj["planned_revenue"]) - 20000) < 1e-9,
          f"margin {margin_before.get('cost')}→{margin_after.get('cost')}, "
          f"costs {costs_before}→{costs_after}")

    po_item_after = api.data("GET", f"/purchase-orders/{po['id']}/items")[0]
    po_after = api.data("GET", "/purchase-orders?page=1&page_size=100")
    po_now = next(p for p in items_of(po_after) if p["id"] == po["id"])
    check("ПОСЛЕ·PO: заказ НЕ изменён и НЕ отменён автоматикой (10 шт, CONFIRMED)",
          abs(float(po_item_after["quantity"]) - 10) < 1e-9 and po_now["status"] == "CONFIRMED",
          f"po={po_now['status']}, item={po_item_after['quantity']}")

    truth_after = truth_line(api, prj["id"], eq["id"])
    print("  ┌ Project Truth (GET /projects/{id}/truth) ────────────────")
    print(f"  │ agreed  : before={truth_before.get('agreed'):g} → "
          f"after={truth_after.get('agreed'):g}")
    print(f"  │ ordered : before={truth_before.get('ordered'):g} → "
          f"after={truth_after.get('ordered'):g}")
    print(f"  │ delivered: {truth_after.get('delivered'):g} · "
          f"shortage: {truth_after.get('shortage'):g}")
    lineage_spec = [l for l in truth_after.get("lineage", []) if l["stage"] == "SPECIFICATION"]
    print(f"  │ SPECIFICATION lineage: {[l['ref'] for l in lineage_spec]}")
    print("  └──────────────────────────────────────────────────────────")
    check("ПОСЛЕ·Project Truth: показывает НОВОЕ состояние (agreed 10 → 14)",
          abs(float(truth_after.get("agreed", -1)) - 14) < 1e-9
          and any("v2" in (l.get("ref") or "") for l in lineage_spec),
          f"agreed={truth_after.get('agreed')}, lineage={[l['ref'] for l in lineage_spec]}")

    bl_after_list = api.data("GET", f"/projects/{prj['id']}/baselines")
    bl_items = baseline_snapshot(baseline["id"])
    bl_snap_after = bl_items
    check("ПОСЛЕ·Baseline: остаётся неизменным (тот же id, APPROVED, снимок agreed=10)",
          len(bl_after_list) == 1 and bl_after_list[0]["id"] == baseline["id"]
          and bl_after_list[0]["status"] == "APPROVED"
          and abs(float(bl_snap_after.get(eq["id"], {}).get("agreed", 0)) - 10) < 1e-9,
          f"baselines={len(bl_after_list)}, snap={bl_snap_after.get(eq['id'])}")

    cr_after = next(c for c in api.data("GET", f"/change-requests?project_id={prj['id']}&page_size=100")
                    if c["id"] == cr["id"])
    check("ПОСЛЕ·CR: статус IMPLEMENTED, история (number) сохранена",
          cr_after["status"] == "IMPLEMENTED" and cr_after["number"] == cr["number"],
          f"status={cr_after['status']}, number={cr_after['number']}")

    # ================= 5. События и аудит (прямое чтение журналов) =================
    ev = db_rows("SELECT event_type, payload FROM events WHERE entity_id = ? "
                 "ORDER BY created_at", (cr["id"],))
    ev_types = [r["event_type"] for r in ev]
    check("ПОСЛЕ·События: CHANGE_IMPLEMENTED записан для CR",
          "CHANGE_IMPLEMENTED" in ev_types, f"events(CR)={ev_types}")
    ev_spec = db_rows("SELECT event_type, payload FROM events WHERE entity_id = ? "
                      "ORDER BY created_at", (spec["id"],))
    ev_spec_types = [r["event_type"] for r in ev_spec]
    changed_events = [json.loads(r["payload"]) if isinstance(r["payload"], str) else r["payload"]
                      for r in ev_spec if r["event_type"] == "SPECIFICATION_CHANGED"]
    payload_changed = changed_events[-1] if changed_events else {}  # последний = от APPLY
    check("ПОСЛЕ·События: SPECIFICATION_CHANGED + SPECIFICATION_APPROVED записаны "
          "(source=CHANGE_APPLY, CR в payload)",
          "SPECIFICATION_CHANGED" in ev_spec_types
          and "SPECIFICATION_APPROVED" in ev_spec_types
          and payload_changed.get("source") == "CHANGE_APPLY"
          and payload_changed.get("change_request") == cr["number"],
          f"events(spec)={ev_spec_types}, payload={payload_changed}")
    audit_rows = db_rows("SELECT action, old_value, new_value FROM audit_logs "
                         "WHERE entity_type='change_request' AND entity_id = ? "
                         "ORDER BY created_at", (cr["id"],))
    apply_audit = next((r for r in audit_rows if r["action"] == "APPLY"), None)
    old_v = json.loads(apply_audit["old_value"]) if apply_audit and isinstance(apply_audit["old_value"], str) else (apply_audit or {}).get("old_value", {})
    new_v = json.loads(apply_audit["new_value"]) if apply_audit and isinstance(apply_audit["new_value"], str) else (apply_audit or {}).get("new_value", {})
    check("ПОСЛЕ·Audit: запись APPLY (APPROVED → IMPLEMENTED, version_id, changed)",
          bool(apply_audit) and old_v.get("status") == "APPROVED"
          and new_v.get("status") == "IMPLEMENTED"
          and new_v.get("version_id") == versions_after[2]["id"],
          f"audit={ [(r['action'], old_v, new_v) for r in audit_rows] }")

    history = api.data("GET", f"/changes/{cr['id']}/impact")
    runs_total = len(db_rows("SELECT id FROM change_impact_runs WHERE change_request_id = ?",
                             (cr["id"],)))
    check("ПОСЛЕ·История: 3 прогона анализа сохранены (2 ДО + 1 ПОСЛЕ), "
          "impact-журнал возвращает последний прогон",
          runs_total == 3 and history.get("run") is not None
          and abs(history["totals"].get("delta_cost", -1)) < 1e-9,
          f"runs={runs_total}, last_run={bool(history.get('run'))}")

    # ================= Итог =================
    print()
    if failures:
        print(f"E2E P0-7 APPLY-CHAIN: FAILED ({len(failures)})")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("E2E P0-7 APPLY-CHAIN: ALL CHECKS PASSED ✓")
    print("Полная цепочка доказана: Analyze → Approve → Apply → New Specification (v2, "
          "v1 immutable) → Demand Refresh (10→14, GAP 0→4) → Downstream State "
          "(Procurement/Financial актуальны, Truth=14, Issues дедуплицированы, "
          "Baseline=10 неизменен, события+audit записаны).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
