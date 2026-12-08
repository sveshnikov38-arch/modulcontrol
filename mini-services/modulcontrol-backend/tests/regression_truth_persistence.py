#!/usr/bin/env python3
"""PROJECT TRUTH FINALIZATION — изолированная регрессия (P1-3 финализация).

Покрывает 17 обязательных сценариев FINALIZATION §8:
  1.  GET /truth не меняет БД и audit trail (чистое чтение);
  2.  Явная фиксация снимка создаёт запись (POST /truth/snapshots);
  3.  Повторная фиксация того же отпечатка не создаёт дубль;
  4.  Изменение источника создаёт НОВЫЙ исторический снимок (append-only);
  5.  Параллельные записи не нарушают уникальность версий (per-project lock);
  6.  Tenant isolation по организации (чужой проект → 404);
  7.  Недостаточные права не позволяют сохранять/разрешать (403);
  8.  RESOLVED_BY_USER создаётся ТОЛЬКО явным действием (GET не решает);
  9.  Разрешение сохраняет исходный конфликт и историю (audit old→new);
      W2-9: решение фиксируется снапшотом резолюции (состояние с учётом решения);
  10. Повторное применение того же решения не создаёт дубль;
  11. Новое расхождение после решения выявляется заново (новый conflict_id);
  12. Baseline v1 остаётся доступным после появления v2 (planned из v2);
  13. Нет устойчивой связи → UNMATCHED (не эвристика по названию/цене);
  14. old→new корректно отдаётся из API (traceability/changes);
  15. Change Impact идемпотентен (повторный analyze не плодит issues);
  16. PO-2025-0192: 753 340 / 763 340 + правило D-10 (PO_TOTAL_MISMATCH)
      — живая БД только читается (read-only), правило проверяется изолированно;
  17. Финансовые регрессии канона проходят (отдельный изолированный прогон).

ИЗОЛЯЦИЯ: отдельный backend на временной SQLite-БД (isolated_backend /
run_isolated.py). Постоянная БД, живой backend :3010 и SMOKE-организация
постоянного контура НЕ используются (для рабочей БД — только read-only проверка
чисел PO-2025-0192 через sqlite mode=ro).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_truth_persistence.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import datetime as dt
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)

if STANDALONE:
    # Автономный запуск: поднимаем собственный изолированный контур.
    from isolated_backend import isolated_backend  # noqa: E402

# smoke_common читает MC_SMOKE_BASE при импорте — в автономном режиме импортируем
# лениво (после установки env в main()); run_isolated.py задаёт env заранее.
Api = None  # type: ignore[assignment]

TAG = f"TF-{dt.datetime.now():%H%M%S%f}"
# W17-FINAL: governed-БД живого контура перенесена на PolarFS (governed-live);
# канонический repo data/ её не содержит. Порядок: env → governed-live → data/.
LIVE_DB = Path(os.environ.get("MC_LIVE_DB_PATH")
               or "/tmp/my-project/governed-live/modulcontrol.db")
if not LIVE_DB.exists():
    LIVE_DB = BACKEND_DIR / "data" / "modulcontrol.db"

failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


# ---------------------------------------------------------------- утилиты БД

READONLY_TABLES = (
    "audit_logs", "entity_activity", "events", "outbox_events", "security_logs",
    "project_truth_snapshots", "project_truth_conflict_resolutions",
    "projects", "contracts", "specifications", "specification_versions",
    "specification_items", "project_baselines", "purchase_orders",
    "purchase_order_items", "costs", "revenues", "deliveries",
)


def db_counts(db_path: str) -> dict[str, int]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        out = {}
        for t in READONLY_TABLES:
            try:
                out[t] = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            except sqlite3.OperationalError:
                out[t] = -1  # таблица отсутствует (схема без неё)
        return out
    finally:
        con.close()


def register(api: Api, email: str, org: str) -> str:
    token = None
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "finalization-pass-1", "first_name": "TF",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login",
                                 {"email": email, "password": "finalization-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"register/login {email} не удался: {st}/{st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def make_conflict_chain(api: Api) -> dict:
    """Договор 100 000 (SIGNED) vs утверждённая спецификация 10×14 000 = 140 000 → CONFLICT."""
    contract = api.data("POST", "/contracts", {
        "name": f"{TAG} Договор", "contract_value": 100000})
    for st in ("INTERNAL_REVIEW", "LEGAL_REVIEW", "APPROVAL", "SIGNED"):
        contract = api.data("POST", f"/contracts/{contract['id']}/transition", {"to_status": st})
    prj = api.data("POST", "/projects", {
        "name": f"{TAG} Проект", "contract_id": contract["id"], "planned_revenue": 200000})
    eq1 = api.data("POST", "/equipment", {"name": f"{TAG} X1 Позиция", "unit": "шт"})
    eq2 = api.data("POST", "/equipment", {"name": f"{TAG} X2 Только закупка", "unit": "шт"})
    spec = api.data("POST", "/specifications", {
        "project_id": prj["id"], "name": f"{TAG} Спецификация"})
    ver1 = api.data("POST", f"/projects/{prj['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": "X1", "equipment_id": eq1["id"], "quantity": 10,
                   "unit": "шт", "unit_price": 14000}]})
    api.data("POST", f"/specification-versions/{ver1['version_id']}/approve")
    # Baseline v1 (agreed=10 по X1) — для planned-трассировки
    api.data("POST", f"/projects/{prj['id']}/baselines", {"notes": f"{TAG} baseline v1"})
    bl1 = api.data("GET", f"/projects/{prj['id']}/baselines")[0]
    api.data("POST", f"/baselines/{bl1['id']}/approve", {})
    # X2: заявка → согласование → заказ (в спецификации X2 НЕТ — для UNMATCHED)
    sup = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик"})
    pr = api.data("POST", "/procurement-requests", {"project_id": prj["id"]})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": eq2["id"], "quantity": 4})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order", {
        "supplier_id": sup["id"],
        "expected_delivery_date": (dt.date.today() + dt.timedelta(days=10)).isoformat()})
    return {"contract": contract, "project": prj, "eq1": eq1, "eq2": eq2,
            "spec": spec, "ver1": ver1, "baseline_v1": bl1, "po": po}


def spec_item_id(api: Api, version_id: str) -> str:
    return api.data("GET", f"/specifications/{version_id}/items")[0]["id"]


def truth_conflicts(api: Api, project_id: str) -> list[dict]:
    return api.data("GET", f"/projects/{project_id}/truth").get("conflicts") or []


def run_suite(api_owner: Api, db_path: str) -> None:
    data = make_conflict_chain(api_owner)
    prj_id = data["project"]["id"]

    print("\n▶ 1. GET /truth — чистое чтение (БД и audit не меняются)")
    before = db_counts(db_path)
    for _ in range(2):
        api_owner.data("GET", f"/projects/{prj_id}/truth")
    after = db_counts(db_path)
    check("повторный GET /truth не меняет ни одну таблицу (вкл. audit/snapshots/resolutions)",
          before == after,
          f"diff: {json.dumps({k: (before.get(k), after.get(k)) for k in before if before.get(k) != after.get(k)}, ensure_ascii=False)}")
    conflicts = truth_conflicts(api_owner, prj_id)
    check("конфликт CONTRACT vs SPECIFICATION виден, resolution_status=UNRESOLVED",
          len(conflicts) == 1 and conflicts[0]["resolution_status"] == "UNRESOLVED",
          f"n={len(conflicts)}")
    check("у конфликта стабильный conflict_id и обе стороны с приоритетом",
          bool(conflicts and conflicts[0].get("conflict_id", "").startswith("TC-"))
          and conflicts[0]["source_a"]["value"] == 140000 and conflicts[0]["source_b"]["value"] == 100000)
    conflict_id = conflicts[0]["conflict_id"]

    print("\n▶ 2-3. Явная фиксация снимка: создаёт / идемпотентна")
    r1 = api_owner.data("POST", f"/projects/{prj_id}/truth/snapshots")
    check("POST /truth/snapshots создаёт снимок (created=True)",
          r1.get("created") is True and r1["snapshot"]["snapshot_version"] == 1)
    c2 = db_counts(db_path)
    check("снимок в БД: ровно 1 строка, audit + событие созданы",
          c2["project_truth_snapshots"] == 1
          and c2["events"] > before["events"])
    r2 = api_owner.data("POST", f"/projects/{prj_id}/truth/snapshots")
    c3 = db_counts(db_path)
    check("повторная фиксация неизменившегося состояния → created=False, дубля нет",
          r2.get("created") is False and c3["project_truth_snapshots"] == 1)

    print("\n▶ 4. Изменение источника → новый исторический снимок (append-only)")
    spec = data["spec"]
    ver2 = api_owner.data("POST", f"/projects/{prj_id}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": "X1", "equipment_id": data["eq1"]["id"], "quantity": 10,
                   "unit": "шт", "unit_price": 15000}]})
    api_owner.data("POST", f"/specification-versions/{ver2['version_id']}/approve")
    conflicts = truth_conflicts(api_owner, prj_id)
    check("новая версия спеки → НОВЫЙ conflict_id (стороны изменились)",
          len(conflicts) == 1 and conflicts[0]["conflict_id"] != conflict_id
          and conflicts[0]["source_a"]["value"] == 150000)
    r3 = api_owner.data("POST", f"/projects/{prj_id}/truth/snapshots")
    c4 = db_counts(db_path)
    check("изменённое состояние → создан снимок v2 (история append-only)",
          r3.get("created") is True and r3["snapshot"]["snapshot_version"] == 2
          and c4["project_truth_snapshots"] == 2)

    print("\n▶ 5. Параллельные записи снимка — без дублей версий")
    ver3 = api_owner.data("POST", f"/projects/{prj_id}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": "X1", "equipment_id": data["eq1"]["id"], "quantity": 10,
                   "unit": "шт", "unit_price": 16000}]})
    api_owner.data("POST", f"/specification-versions/{ver3['version_id']}/approve")
    results: list[dict] = []

    def _post_snapshot() -> None:
        a = Api(token=api_owner.http.headers["Authorization"].split(" ", 1)[1])
        try:
            results.append(a.data("POST", f"/projects/{prj_id}/truth/snapshots") or {})
        except Exception as exc:  # noqa: BLE001
            results.append({"error": str(exc)})

    threads = [threading.Thread(target=_post_snapshot) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    c5 = db_counts(db_path)
    con5 = sqlite3.connect(db_path)
    versions = [int(v[0]) for v in con5.execute(
        "SELECT snapshot_version FROM project_truth_snapshots").fetchall()]
    con5.close()
    check("параллельные POST: создан ровно один новый снимок",
          sum(1 for r in results if r.get("created") is True) == 1
          and c5["project_truth_snapshots"] == 3, f"results={results}")
    check("версии снимков уникальны (без дублей одной версии)",
          len(versions) == len(set(versions)) and sorted(versions) == [1, 2, 3],
          f"versions={sorted(versions)}")

    print("\n▶ 6. Tenant isolation: чужая организация → 404")
    api_b = Api()
    register(api_b, f"{TAG}-b@tf.example.com", f"{TAG} Org B")
    for method, path, body in (
        ("GET", f"/projects/{prj_id}/truth", None),
        ("GET", f"/projects/{prj_id}/truth/snapshots", None),
        ("POST", f"/projects/{prj_id}/truth/snapshots", {}),
        ("POST", f"/projects/{prj_id}/truth/conflicts/{conflict_id}/resolve",
         {"chosen_source_type": "CONTRACT", "reason": "чужая организация"}),
    ):
        st, _ = api_b.try_req(method, path, body)
        check(f"org B: {method} {path.split('/projects')[1][:40]}… → 404", st == 404, f"статус {st}")

    print("\n▶ 7. Недостаточные права → 403")
    key = api_owner.data("POST", "/api-keys", {"name": f"{TAG} readonly", "scopes": ["project.read"]})
    api_ro = Api()
    api_ro.http.headers["X-API-Key"] = key["key"]
    check("project.read позволяет читать truth", api_ro.req(
        "GET", f"/projects/{prj_id}/truth")[0] == 200)
    st_snap, _ = api_ro.try_req("POST", f"/projects/{prj_id}/truth/snapshots")
    st_res, _ = api_ro.try_req("POST", f"/projects/{prj_id}/truth/conflicts/{conflict_id}/resolve",
                               {"chosen_source_type": "CONTRACT", "reason": "недостаточно прав"})
    check("без project.update сохранение снимка → 403", st_snap == 403, f"статус {st_snap}")
    check("без project.update разрешение конфликта → 403", st_res == 403, f"статус {st_res}")

    print("\n▶ 8-10. RESOLVED_BY_USER: только явное действие; история; идемпотентность")
    conflicts = truth_conflicts(api_owner, prj_id)
    cid = conflicts[0]["conflict_id"]
    check("GET не решает конфликт (остаётся UNRESOLVED, решения нет)",
          conflicts[0]["resolution_status"] == "UNRESOLVED" and "resolution" not in conflicts[0])
    res = api_owner.data("POST", f"/projects/{prj_id}/truth/conflicts/{cid}/resolve", {
        "chosen_source_type": "APPROVED_SPECIFICATION",
        "reason": "Спецификация v3 утверждена заказчиком; договор требует изменения"})
    check("явный resolve → RESOLVED_BY_USER с основанием и ссылкой на источник",
          res.get("created") is True
          and res["resolution"]["chosen_source_type"] == "APPROVED_SPECIFICATION"
          and res["resolution"]["chosen_value"] == 160000
          and bool(res["resolution"]["reason"]))
    snap_counts = db_counts(db_path)
    conflicts = truth_conflicts(api_owner, prj_id)
    check("исходный конфликт сохранён и показан с решением (не скрыт)",
          conflicts[0]["resolution_status"] == "RESOLVED_BY_USER"
          and conflicts[0]["resolution"]["conflict_id"] == cid
          and conflicts[0]["source_a"]["value"] == 160000
          and conflicts[0]["source_b"]["value"] == 100000)
    hist = api_owner.data("GET", f"/projects/{prj_id}/truth/snapshots")
    check("решение зафиксировано снапшотом резолюции (W2-9: v4, append-only, решения в истории)",
          len(hist["snapshots"]) == 4 and len(hist["resolutions"]) == 1
          and hist["snapshots"][0]["snapshot_version"] == 4)
    snap_conf = (hist["snapshots"][0]["summary"].get("conflicts") or [{}])[0]
    check("снапшот резолюции отражает состояние с учётом решения (RESOLVED_BY_USER внутри снимка)",
          snap_conf.get("resolution_status") == "RESOLVED_BY_USER"
          and bool(snap_conf.get("resolution")),
          str({k: snap_conf.get(k) for k in ("resolution_status", "conflict_id")}))
    check("resolution.snapshot_id ссылается на снапшот резолюции",
          hist["resolutions"][0].get("snapshot_id") == hist["snapshots"][0]["id"],
          "resolution.snapshot_id={}, snap={}".format(
              hist["resolutions"][0].get("snapshot_id"), hist["snapshots"][0]["id"]))
    con = sqlite3.connect(db_path)
    audit_row = con.execute(
        "SELECT action, old_value, new_value FROM audit_logs WHERE entity_type='project_truth_conflict' "
        "AND entity_id=? ORDER BY created_at DESC LIMIT 1", (cid,)).fetchone()
    con.close()
    check("аудит решения содержит old (UNRESOLVED, обе стороны) и new (RESOLVED_BY_USER)",
          audit_row is not None and audit_row[0] == "RESOLVE"
          and json.loads(audit_row[1]).get("resolution_status") == "UNRESOLVED"
          and json.loads(audit_row[2]).get("resolution_status") == "RESOLVED_BY_USER")
    res2 = api_owner.data("POST", f"/projects/{prj_id}/truth/conflicts/{cid}/resolve", {
        "chosen_source_type": "APPROVED_SPECIFICATION",
        "reason": "Повторное применение того же решения"})
    c6 = db_counts(db_path)
    check("повторное применение решения идемпотентно (created=False, дублей решений/снапшотов нет)",
          res2.get("created") is False and c6["project_truth_conflict_resolutions"] == 1
          and c6["project_truth_snapshots"] == 4)

    print("\n▶ 11. Новое расхождение после решения выявляется заново")
    ver4 = api_owner.data("POST", f"/projects/{prj_id}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": "X1", "equipment_id": data["eq1"]["id"], "quantity": 10,
                   "unit": "шт", "unit_price": 17000}]})
    api_owner.data("POST", f"/specification-versions/{ver4['version_id']}/approve")
    conflicts = truth_conflicts(api_owner, prj_id)
    check("новый конфликт UNRESOLVED (не скрыт прежним решением), id другой",
          len(conflicts) == 1 and conflicts[0]["resolution_status"] == "UNRESOLVED"
          and conflicts[0]["conflict_id"] != cid)
    hist = api_owner.data("GET", f"/projects/{prj_id}/truth/snapshots")
    check("прежнее решение осталось в истории",
          len(hist["resolutions"]) == 1 and hist["resolutions"][0]["conflict_id"] == cid)

    print("\n▶ 12. Baseline v1 доступен после появления v2; planned берётся из v2")
    # v2 baseline — легальный путь это CR-apply (покрыт e2e_p07); здесь фиксируется
    # ГАРАНТИЯ доступности истории: v2 создаётся напрямую во временной БД.
    con = sqlite3.connect(db_path)
    bl_v2_id = "tf-baseline-v2-0000-0000"
    con.execute(
        "INSERT INTO project_baselines (id, organization_id, project_id, version_number, status, notes, created_at) "
        "VALUES (?,?,?,?,?,?,datetime('now'))",
        (bl_v2_id, con.execute("SELECT organization_id FROM projects WHERE id=?", (prj_id,)).fetchone()[0],
         prj_id, 2, "APPROVED", "TF v2"))
    eq1_id = data["eq1"]["id"]
    con.execute(
        "INSERT INTO project_baseline_items (id, baseline_id, entity_type, entity_id, name, snapshot) "
        "VALUES (?,?,?,?,?,?)",
        ("tf-bi-v2", bl_v2_id, "SPECIFICATION_ITEM", eq1_id, "X1",
         json.dumps({"agreed": 20, "planned": 20, "part_number": "", "manufacturer": None})))
    con.commit()
    con.close()
    bl_list = api_owner.data("GET", f"/projects/{prj_id}/baselines")
    check("baseline v1 остаётся доступным в списке (история, не перезапись)",
          len(bl_list) == 2 and {b["version_number"] for b in bl_list} == {1, 2}
          and any(b["id"] == data["baseline_v1"]["id"] for b in bl_list))
    truth = api_owner.data("GET", f"/projects/{prj_id}/truth")
    x1 = next((l for l in truth["lines"] if l.get("equipment_id") == eq1_id), {})
    check("planned заполнен из ПОСЛЕДНЕГО утверждённого baseline (v2: 20), связь по equipment_id",
          x1.get("planned") == 20 and truth.get("baseline", {}).get("version_number") == 2,
          f"planned={x1.get('planned')}, baseline={truth.get('baseline')}")

    print("\n▶ 13. Нет устойчивой связи → UNMATCHED (не эвристика)")
    trace = api_owner.data("GET", f"/projects/{prj_id}/truth/traceability")
    x2_unmatched = next((u for u in trace["unmatched"] if u["equipment_id"] == data["eq2"]["id"]), None)
    check("позиция закупки без связи со спецификацией → UNMATCHED",
          x2_unmatched is not None and x2_unmatched["match_basis"] == "UNMATCHED")
    check("UNMATCHED-позиция НЕ получила подстановку по названию/цене/сумме",
          x2_unmatched is not None and x2_unmatched["specification"] is None
          and x2_unmatched["baseline"] is None)
    x1_trace = next((l for l in trace["lines"] if l["equipment_id"] == eq1_id), {})
    check("связанная позиция помечена EQUIPMENT_ID (устойчивый идентификатор)",
          x1_trace.get("match_basis") == "EQUIPMENT_ID")

    print("\n▶ 14. old→new корректно отдаётся из API")
    item_id = spec_item_id(api_owner, data["ver1"]["version_id"])
    cr = api_owner.data("POST", "/change-requests", {
        "project_id": prj_id, "type": "QUANTITY", "title": f"{TAG} X1: 10 → 14"})
    api_owner.data("POST", f"/changes/{cr['id']}/items", {
        "entity_type": "specification_item", "entity_id": item_id,
        "field_name": "quantity",
        "old_value": {"quantity": 10}, "new_value": {"quantity": 14},
        "reason": "Требование заказчика"})
    trace = api_owner.data("GET", f"/projects/{prj_id}/truth/traceability")
    x1_trace = next((l for l in trace["lines"] if l["equipment_id"] == eq1_id), {})
    changes = x1_trace.get("changes") or []
    check("изменение позиции связано с ПРАВИЛЬНЫМ источником (spec_item_id, не имя)",
          len(changes) == 1 and changes[0]["change_request_id"] == cr["id"]
          and changes[0]["old_value"] == {"quantity": 10}
          and changes[0]["new_value"] == {"quantity": 14}
          and changes[0]["reason"] == "Требование заказчика",
          f"changes={changes}")

    print("\n▶ 15. Change Impact идемпотентен")
    api_owner.data("POST", f"/changes/{cr['id']}/submit")
    api_owner.data("POST", f"/changes/{cr['id']}/analyze")
    issues1 = api_owner.data("GET", f"/issues?project_id={prj_id}&page=1&page_size=100")
    api_owner.data("POST", f"/changes/{cr['id']}/analyze")
    issues2 = api_owner.data("GET", f"/issues?project_id={prj_id}&page=1&page_size=100")
    sig = lambda rows: sorted(str((r.get("title"), r.get("fingerprint"))) for r in rows)  # noqa: E731
    check("повторный analyze не создаёт дублей issues", sig(issues1) == sig(issues2),
          f"{len(issues1)} → {len(issues2)}")

    print("\n▶ 16. PO-2025-0192: 753 340 / 763 340 + активное правило D-10")
    check(f"живая БД доступна read-only ({LIVE_DB})", LIVE_DB.exists())
    if LIVE_DB.exists():
        con = sqlite3.connect(f"file:{LIVE_DB}?mode=ro", uri=True)
        po = con.execute("SELECT id, total FROM purchase_orders WHERE number='PO-2025-0192'").fetchone()
        items_sum = con.execute(
            "SELECT SUM(quantity*unit_price) FROM purchase_order_items WHERE purchase_order_id=?",
            (po[0],)).fetchone()[0]
        con.close()
        check("заголовок PO = 753 340 (не изменялся)", int(po[1]) == 753340, f"total={po[1]}")
        check("Σ позиций = 763 340 (не изменялась)", int(items_sum) == 763340, f"sum={items_sum}")
        check("расхождение Δ = 10 000 сохраняется (решение владельца: историческая запись)",
              int(po[1]) - int(items_sum) == -10000)
    canon_src = (BACKEND_DIR / "app" / "services" / "finance_canon.py").read_text(encoding="utf-8")
    check("правило D-10 (PO_TOTAL_MISMATCH) активно в каноне (обе суммы + Δ видны)",
          "PO_TOTAL_MISMATCH" in canon_src and "items_total" in canon_src)
    # Изолированное воспроизведение D-10: расхождение total vs Σ позиций на ВРЕМЕННОЙ БД
    po_id = data["po"]["id"]
    con = sqlite3.connect(db_path)
    con.execute("UPDATE purchase_orders SET total = total - 10000 WHERE id=?", (po_id,))
    con.commit()
    con.close()
    fs = api_owner.data("GET", f"/projects/{prj_id}/finance-summary")
    d10 = [w for w in (fs.get("warnings") or []) if w.get("type") == "PO_TOTAL_MISMATCH"]
    check("D-10 воспроизводится изолированно: расхождение детектировано, обе суммы видны",
          len(d10) >= 1 and "po_total" in d10[0] and "items_total" in d10[0]
          and d10[0].get("difference") == -10000,
          f"warnings={fs.get('warnings')}")

    print("\n▶ 17. Финансовые регрессии канона (отдельный изолированный прогон)")
    proc = subprocess.run(
        [sys.executable, str(BACKEND_DIR / "tests" / "regression_financial_canon.py")],
        cwd=str(BACKEND_DIR), capture_output=True, text=True, timeout=600)
    tail = (proc.stdout or "").strip().splitlines()[-1:] or ["(нет вывода)"]
    check("regression_financial_canon проходит без изменения экономического смысла",
          proc.returncode == 0, f"exit={proc.returncode}; {tail[0][:160]}")


def _bootstrap_api():
    """Инициализация Api после установки MC_SMOKE_BASE (ленивый импорт smoke_common)."""
    global Api
    if Api is None:
        from smoke_common import Api as _Api  # noqa: PLC0415
        Api = _Api
    return Api()


def main() -> int:
    print(f"PROJECT TRUTH FINALIZATION regression · tag={TAG}")
    print(f"Изоляция: {'автономный isolated_backend' if STANDALONE else 'run_isolated.py контур'}")
    print("Рабочая БД живого стенда используется ТОЛЬКО read-only (PO-2025-0192).")
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_DB_PATH"] = mc.db_path
            api = _bootstrap_api()
            register(api, f"{TAG}@tf.example.com", f"{TAG} Org A")
            run_suite(api, mc.db_path)
    else:
        api = _bootstrap_api()
        register(api, f"{TAG}@tf.example.com", f"{TAG} Org A")
        run_suite(api, MC_DB)
    print("\n" + "=" * 72)
    for f in failures:
        print(f"  FAILED: {f}")
    print("=" * 72)
    print(f"ИТОГО FINALIZATION: {'ВСЕ ПРОВЕРКИ PASSED' if not failures else f'FAILED={len(failures)}'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
