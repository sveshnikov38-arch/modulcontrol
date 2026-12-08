#!/usr/bin/env python3
"""W2-9 (roadmap C-8/D-4): сквозная цепочка конфликта Project Truth + кейс D-10.

Целевой набор среза W2-9 — доказывает СКВОЗНОЙ путь обработки конфликта
(roadmap D-4 кр.1–4 на независимо реализуемой части; канон-override — решение
владельца В8, не реализуется, тест фиксирует его ОТСУТСТВИЕ как защитное):

  A. Детекция и происхождение: конфликт CONTRACT vs APPROVED_SPECIFICATION в
     GET /truth — обе стороны (значение/ранг/label/ref/статус/evidence),
     priority, impact с дельтой, action_required, UNRESOLVED, стабильный
     conflict_id при пересчётах (без дублей); чистота GET.
  B. Видимость: Attention Center показывает неразрешённый конфликт; снимок
     до решения фиксирует UNRESOLVED-состояние.
  C. Решение уполномоченного пользователя: RESOLVED_BY_USER с основанием,
     автором, временем, обеими сторонами; СНАПШОТ РЕЗОЛЮЦИИ (W2-9) — новая
     версия снимка отражает состояние С УЧЁТОМ решения; resolution.snapshot_id
     → снапшот; аудит old(UNRESOLVED)→new(RESOLVED_BY_USER); событие;
     Attention больше не повторяет решённый конфликт.
  D. Первичные данные и канон НЕ изменены решением (В8): суммы договора и
     спецификации байт-в-байт; канон (margin/warnings) идентичен до/после.
  E. Идемпотентность и конкуренция: повторное решение → created=False без
     дублей записей/снимков; параллельные решения → ровно одна запись.
  F. Негативы: без права project.update → 403; чужая org → 404; неизвестный
     conflict_id («решение вслепую») → 404; не-сторона конфликта → 422;
     короткое основание → 422; отказы не оставляют записей.
  G. Reopen по изменению данных: новая версия спецификации → НОВЫЙ conflict_id
     (UNRESOLVED); прежнее решение остаётся в истории и к новому конфликту
     НЕ применяется (В5-семантика Truth-конфликтов уже реализована).
  H. Кейс D-10 на изолированной фикстуре (значения канона 753 340/763 340,
     ПОЛНОСТЬЮ независимый тестовый заказ): детекция расхождения заголовка и
     Σ позиций со ЗНАКОМ (header − items = −10 000), обе суммы, канон берёт
     обязательство по Σ позиций (D-10 утверждён владельцем), производная
     Cost(COMMITTED) = po.total как ОТДЕЛЬНАЯ запись, статус PARTIALLY_RECEIVED
     сохранён, предупреждение стабильно при пересчётах (без дублей);
     контролируемое исправление заголовка → предупреждение уходит, канон и
     статус не скачут; канонический PO-2025-0192 рабочей БД — ТОЛЬКО чтение.

ИЗОЛЯЦИЯ: отдельный backend на временной SQLite-БД (isolated_backend /
run_isolated.py). Живой backend :3010, рабочая БД и SMOKE-организация не
используются ни чтением, ни записью; постоянные данные канона (PO-2025-0192)
не изменяются — фикстура D-10 создаётся С НУЛЯ в изолированной БД.
Прямые записи в изолированную БД — только симуляция легаси-данных (заголовок
заказа вне валидации API) и контролируемого исправления, с пометками в выводе.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_truth_conflict_chain_w29.py
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import sys
import threading
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)

if STANDALONE:
    from isolated_backend import isolated_backend  # noqa: E402

Api = None  # type: ignore[assignment]

TAG = f"W29-{dt.datetime.now():%H%M%S%f}"

failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


# ---------------------------------------------------------------- утилиты БД

COUNTED_TABLES = (
    "projects", "contracts", "specification_versions", "specification_items",
    "purchase_orders", "purchase_order_items", "costs", "revenues",
    "deliveries", "delivery_items", "shortages",
    "project_truth_snapshots", "project_truth_conflict_resolutions",
    "audit_logs", "events",
)


def db_counts(db_path: str) -> dict[str, int]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        out = {}
        for t in COUNTED_TABLES:
            try:
                out[t] = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            except sqlite3.OperationalError:
                out[t] = -1
        return out
    finally:
        con.close()


def db_q(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def db_exec(db_path: str, sql: str, args: tuple = ()) -> None:
    """Прямая запись в ИЗОЛИРОВАННУЮ БД — только симуляция легаси-данных
    (заголовок заказа вне валидации API) и контролируемого исправления.
    Рабочая/постоянная БД этим путём не трогается никогда."""
    con = sqlite3.connect(db_path)
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()


def register(api: Api, email: str, org: str) -> str:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "w29-chain-pass-1", "first_name": "W29",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login",
                                 {"email": email, "password": "w29-chain-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"register/login {email} не удался: {st}/{st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def truth_conflicts(api: Api, project_id: str) -> list[dict]:
    return api.data("GET", f"/projects/{project_id}/truth").get("conflicts") or []


def attention_dedup_keys(api: Api) -> set[str]:
    body = api.data("GET", "/attention/center?page_size=200")
    items = body.get("data") if isinstance(body, dict) else body
    return {i.get("dedup_key") for i in (items or [])}


def margin_of(api: Api, project_id: str) -> dict:
    return api.data("GET", f"/projects/{project_id}/margin")


# ------------------------------------------------------------------- цепочки

def make_conflict_project(api: Api) -> dict:
    """Проект с конфликтом источников: договор 1 200 000 (SIGNED) vs
    утверждённая спецификация 10 × 135 000 = 1 350 000 → CONFLICT (дельта 150 000)."""
    contract = api.data("POST", "/contracts", {
        "name": f"{TAG} Договор", "contract_value": 1200000})
    for st in ("INTERNAL_REVIEW", "LEGAL_REVIEW", "APPROVAL", "SIGNED"):
        contract = api.data("POST", f"/contracts/{contract['id']}/transition", {"to_status": st})
    prj = api.data("POST", "/projects", {
        "name": f"{TAG} Проект конфликта", "contract_id": contract["id"],
        "planned_revenue": 2000000})
    eq1 = api.data("POST", "/equipment", {"name": f"{TAG} Позиция X1", "unit": "шт"})
    spec = api.data("POST", "/specifications", {
        "project_id": prj["id"], "name": f"{TAG} Спецификация"})
    ver1 = api.data("POST", f"/projects/{prj['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": "X1", "equipment_id": eq1["id"], "quantity": 10,
                   "unit": "шт", "unit_price": 135000}]})
    api.data("POST", f"/specification-versions/{ver1['version_id']}/approve")
    return {"contract": contract, "project": prj, "eq1": eq1,
            "spec": spec, "ver1": ver1}


def make_d10_fixture(api: Api, db_path: str) -> dict:
    """Изолированная фикстура кейса D-10: заказ с позициями Σ = 763 340 и
    заголовком 753 340 (легаси-расхождение класса D-10, создаётся ПРЯМОЙ
    записью в изолированную БД — валидация API корректно не позволяет
    создать такое расхождение новыми данными). Статус доводится до
    PARTIALLY_RECEIVED легальным путём (частичная поставка)."""
    sup = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик D10"})
    prj = api.data("POST", "/projects", {"name": f"{TAG} Проект D10",
                                         "planned_revenue": 900000})
    eq_a = api.data("POST", "/equipment", {"name": f"{TAG} D10 Позиция A", "unit": "шт"})
    eq_b = api.data("POST", "/equipment", {"name": f"{TAG} D10 Позиция B", "unit": "шт"})
    pr = api.data("POST", "/procurement-requests", {"project_id": prj["id"]})
    api.data("POST", f"/procurement-requests/{pr['id']}/items", {
        "equipment_id": eq_a["id"], "quantity": 2, "planned_price": 300000})
    api.data("POST", f"/procurement-requests/{pr['id']}/items", {
        "equipment_id": eq_b["id"], "quantity": 1, "planned_price": 163340})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order", {
        "supplier_id": sup["id"],
        "expected_delivery_date": (dt.date.today() + dt.timedelta(days=10)).isoformat()})
    check("фикстура D-10: заказ создан согласованной заявкой, Σ позиций = 763 340",
          abs(float(po.get("total") or 0) - 763340.0) < 0.01, f"total={po.get('total')}")
    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    item_a = next(i for i in po_items if i.get("equipment_id") == eq_a["id"])

    # Легаси-симуляция: заголовок 753 340 при Σ позиций 763 340 (расхождение −10 000).
    db_exec(db_path, "UPDATE purchase_orders SET total=? WHERE id=?", (753340.0, po["id"]))
    # Пере-синхронизация производной Cost(COMMITTED) легальным событием (transition):
    # производная запись следует за po.total (=753 340) — семантика канона D-10.
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})

    # Частичная поставка (1 из 2 позиции A) → PO PARTIALLY_RECEIVED.
    dlv = api.data("POST", "/deliveries", {"purchase_order_id": po["id"],
                                           "project_id": prj["id"]})
    api.data("POST", f"/deliveries/{dlv['id']}/receive", {
        "items": [{"purchase_order_item_id": item_a["id"], "equipment_id": eq_a["id"],
                   "description": f"{TAG} Партия 1 (1 из 2)",
                   "ordered_quantity": 2, "delivered_quantity": 1, "unit_price": 300000,
                   "source_document_ref": " накладная W29-1"}]})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "PARTIALLY_ACCEPTED"})
    po_now = api.data("GET", f"/purchase-orders/{po['id']}")
    check("фикстура D-10: заказ в статусе PARTIALLY_RECEIVED (легальный путь)",
          po_now.get("status") == "PARTIALLY_RECEIVED", str(po_now.get("status")))
    return {"project": prj, "po": po, "po_items": po_items, "delivery": dlv,
            "eq_a": eq_a, "eq_b": eq_b}


# --------------------------------------------------------------------- suite

def run_suite(api_owner: Api, db_path: str) -> None:
    # ======== Часть I: сквозная цепочка конфликта Truth (roadmap D-4 кр.1) ========

    print("\n▶ A. Детекция конфликта и происхождение значений (без записей)")
    data = make_conflict_project(api_owner)
    prj_id = data["project"]["id"]
    before_counts = db_counts(db_path)
    for _ in range(2):
        api_owner.data("GET", f"/projects/{prj_id}/truth")
    after_counts = db_counts(db_path)
    check("GET /truth — чистое чтение (ни одной таблицы не меняет)",
          before_counts == after_counts,
          f"diff: {json.dumps({k: (before_counts.get(k), after_counts.get(k)) for k in before_counts if before_counts.get(k) != after_counts.get(k)}, ensure_ascii=False)}")
    conflicts = truth_conflicts(api_owner, prj_id)
    check("конфликт обнаружен и единственный (нет дублей при пересчёте)",
          len(conflicts) == 1, f"n={len(conflicts)}")
    c = conflicts[0]
    cid = c.get("conflict_id") or ""
    check("conflict_id стабильный (TC-…, детерминированный хеш сторон)",
          cid.startswith("TC-") and truth_conflicts(api_owner, prj_id)[0]["conflict_id"] == cid)
    sa, sb = c.get("source_a") or {}, c.get("source_b") or {}
    check("сторона A — APPROVED_SPECIFICATION: значение 1 350 000, ранг 10, ref версии, evidence",
          sa.get("source_type") == "APPROVED_SPECIFICATION"
          and abs(float(sa.get("value") or 0) - 1350000.0) < 0.01
          and int(sa.get("rank") or 0) == 10
          and data["spec"]["name"] in str(sa.get("source_ref") or "")
          and (sa.get("evidence") or {}).get("specification_id") == data["spec"]["id"]
          and (sa.get("evidence") or {}).get("version_id") == data["ver1"]["version_id"]
          and sa.get("status") == "APPROVED")
    check("сторона B — CONTRACT: значение 1 200 000, ранг 30, ref договора, evidence",
          sb.get("source_type") == "CONTRACT"
          and abs(float(sb.get("value") or 0) - 1200000.0) < 0.01
          and int(sb.get("rank") or 0) == 30
          and (sb.get("evidence") or {}).get("contract_id") == data["contract"]["id"])
    impact_txt = str(c.get("impact") or "")
    check("приоритет/влияние заполнены: дельта 150000, оба источника и влияние на финансы названы",
          "ранг" in str(c.get("priority") or "")
          and "150000" in impact_txt
          and "спецификац" in impact_txt.lower() and "договор" in impact_txt.lower()
          and "финанс" in impact_txt.lower(),
          impact_txt[:160])
    check("impact/action_required указывают на явное решение пользователя",
          "решени" in str(c.get("action_required") or "").lower())
    check("статус UNRESOLVED, авторитетное значение по рангу (спецификация), решение отсутствует",
          c.get("resolution_status") == "UNRESOLVED" and "resolution" not in c
          and abs(float(c.get("authoritative_value") or 0) - 1350000.0) < 0.01)

    print("\n▶ B. Видимость: Attention Center + снимок до решения")
    keys = attention_dedup_keys(api_owner)
    check("неразрешённый конфликт виден в Attention Center (truth_conflicts)",
          f"truth_conflict:{cid}" in keys, str(sorted(k or "" for k in keys))[:200])
    snap1 = api_owner.data("POST", f"/projects/{prj_id}/truth/snapshots")
    check("снимок до решения создан (v1, конфликт в состоянии UNRESOLVED)",
          snap1.get("created") is True and snap1["snapshot"]["snapshot_version"] == 1
          and (snap1["snapshot"]["summary"].get("conflicts") or [{}])[0].get("resolution_status") == "UNRESOLVED")
    fin_before = dict(margin_of(api_owner, prj_id))

    print("\n▶ C. Решение уполномоченного пользователя (RESOLVED_BY_USER + снапшот резолюции)")
    res = api_owner.data("POST", f"/projects/{prj_id}/truth/conflicts/{cid}/resolve", {
        "chosen_source_type": "CONTRACT",
        "reason": "Договор подписан с суммой 1 200 000; спецификация требует изменения по CR"})
    r = res.get("resolution") or {}
    check("решение создано: chosen сторона CONTRACT, значение 1 200 000, основание сохранено",
          res.get("created") is True and r.get("chosen_source_type") == "CONTRACT"
          and abs(float(r.get("chosen_value") or 0) - 1200000.0) < 0.01
          and "1 200 000" in str(r.get("reason") or ""))
    check("решение атрибутировано: resolved_by, label, время, обе стороны на момент решения",
          bool(r.get("resolved_by")) and bool(r.get("resolved_by_label"))
          and bool(r.get("resolved_at"))
          and abs(float((r.get("source_a") or {}).get("value") or 0) - 1350000.0) < 0.01
          and abs(float((r.get("source_b") or {}).get("value") or 0) - 1200000.0) < 0.01)
    hist = api_owner.data("GET", f"/projects/{prj_id}/truth/snapshots")
    snaps = hist.get("snapshots") or []
    check("снапшот резолюции создан (v2, append-only, решение внутри снимка)",
          len(snaps) == 2 and snaps[0]["snapshot_version"] == 2
          and (snaps[0]["summary"].get("conflicts") or [{}])[0].get("resolution_status") == "RESOLVED_BY_USER")
    check("fingerprint изменился: «решён» и «открыт» — разные состояния",
          snaps[0]["fingerprint"] != snaps[1]["fingerprint"])
    check("resolution.snapshot_id ссылается на снапшот резолюции",
          r.get("snapshot_id") == snaps[0]["id"],
          "resolution.snapshot_id={}, snap id={}".format(r.get("snapshot_id"), snaps[0]["id"]))
    conflicts = truth_conflicts(api_owner, prj_id)
    check("конфликт показан с решением, стороны НЕ искажены (история не переписана)",
          conflicts[0]["resolution_status"] == "RESOLVED_BY_USER"
          and conflicts[0]["resolution"]["conflict_id"] == cid
          and abs(float(conflicts[0]["source_a"]["value"]) - 1350000.0) < 0.01
          and abs(float(conflicts[0]["source_b"]["value"]) - 1200000.0) < 0.01)
    a_row = db_q(db_path, "SELECT action, old_value, new_value FROM audit_logs "
                          "WHERE entity_type='project_truth_conflict' AND entity_id=? "
                          "ORDER BY created_at DESC LIMIT 1", (cid,))
    check("аудит решения: old=UNRESOLVED(обе стороны) → new=RESOLVED_BY_USER(+снапшот)",
          bool(a_row) and a_row[0][0] == "RESOLVE"
          and json.loads(a_row[0][1]).get("resolution_status") == "UNRESOLVED"
          and json.loads(a_row[0][2]).get("resolution_status") == "RESOLVED_BY_USER"
          and json.loads(a_row[0][2]).get("snapshot_id") == snaps[0]["id"])
    ev = db_q(db_path, "SELECT COUNT(*) FROM events WHERE event_type='TRUTH_CONFLICT_RESOLVED' "
                       "AND entity_id=?", (prj_id,))
    check("событие TRUTH_CONFLICT_RESOLVED записано", bool(ev) and ev[0][0] >= 1)
    keys = attention_dedup_keys(api_owner)
    check("решённый конфликт больше не повторяется в Attention Center",
          f"truth_conflict:{cid}" not in keys)

    print("\n▶ D. Первичные данные и финансовый канон НЕ изменены решением (В8)")
    contract_now = api_owner.data("GET", f"/contracts/{data['contract']['id']}")
    spec_items = api_owner.data("GET", f"/specifications/{data['ver1']['version_id']}/items")
    spec_sum = sum(float(i["unit_price"]) * float(i["quantity"]) for i in spec_items)
    check("договор не переписан: contract_value = 1 200 000",
          abs(float(contract_now.get("contract_value") or 0) - 1200000.0) < 0.01)
    check("спецификация не переписана: Σ позиций = 1 350 000",
          abs(spec_sum - 1350000.0) < 0.01, f"spec_sum={spec_sum}")
    fin_after = margin_of(api_owner, prj_id)
    fin_keys = ("revenue", "cost", "margin", "committed", "actual_cost", "committed_open")
    check("канон не изменился от решения (В8 не подтверждён — канон не читает RESOLVED_BY_USER)",
          all(abs(float(fin_before.get(k) or 0) - float(fin_after.get(k) or 0)) < 1e-9
              for k in fin_keys),
          str({k: (fin_before.get(k), fin_after.get(k)) for k in fin_keys}))
    canon_src = (BACKEND_DIR / "app" / "services" / "finance_canon.py").read_text(encoding="utf-8")
    check("в коде канона нет чтения RESOLVED_BY_USER (статическая проверка защитного контракта В8)",
          "RESOLVED_BY_USER" not in canon_src)

    print("\n▶ E. Идемпотентность и конкурентные решения")
    res2 = api_owner.data("POST", f"/projects/{prj_id}/truth/conflicts/{cid}/resolve", {
        "chosen_source_type": "CONTRACT", "reason": "Повторное применение того же решения"})
    counts = db_counts(db_path)
    check("повторное решение идемпотентно (created=False; ровно 1 запись и 2 снимка)",
          res2.get("created") is False
          and counts["project_truth_conflict_resolutions"] == 1
          and counts["project_truth_snapshots"] == 2)
    results: list[dict] = []

    def _resolve_parallel() -> None:
        a = Api(token=api_owner.http.headers["Authorization"].split(" ", 1)[1])
        try:
            st, body = a.try_req(
                "POST", f"/projects/{prj_id}/truth/conflicts/{cid}/resolve",
                {"chosen_source_type": "CONTRACT", "reason": "Параллельное применение решения"})
            results.append({"status": st, "created": (body.get("data") or {}).get("created")})
        except Exception as exc:  # noqa: BLE001
            results.append({"status": -1, "err": str(exc)[:80]})

    threads = [threading.Thread(target=_resolve_parallel) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    counts = db_counts(db_path)
    check("параллельные решения не создают дублей (UNIQUE org+conflict_id; created=False/409)",
          all(x.get("created") is False for x in results if x.get("status") == 200)
          and counts["project_truth_conflict_resolutions"] == 1
          and counts["project_truth_snapshots"] == 2,
          f"results={results}")

    print("\n▶ F. Негативы: права, изоляция, «решение вслепую», не-сторона, основание")
    # Подготовка НЕгативных акторов завершается ДО замера «before»: между before/after
    # только сами отказы — они не должны оставлять бизнес-записей.
    key = api_owner.data("POST", "/api-keys", {"name": f"{TAG} ro", "scopes": ["project.read"]})
    api_ro = Api()
    api_ro.http.headers["X-API-Key"] = key["key"]
    api_b = Api()
    register(api_b, f"{TAG}-b@w29.example.com", f"{TAG} Org B")
    before = db_counts(db_path)
    st_ro, _ = api_ro.try_req("POST", f"/projects/{prj_id}/truth/conflicts/{cid}/resolve",
                              {"chosen_source_type": "CONTRACT", "reason": "Недостаточно прав для решения"})
    check("без project.update решение → 403", st_ro == 403, f"статус {st_ro}")
    st_b, _ = api_b.try_req("POST", f"/projects/{prj_id}/truth/conflicts/{cid}/resolve",
                            {"chosen_source_type": "CONTRACT", "reason": "Чужая организация"})
    st_b2, _ = api_b.try_req("GET", f"/projects/{prj_id}/truth/snapshots")
    check("чужая org: решение → 404, история снимков → 404",
          st_b == 404 and st_b2 == 404, f"статусы {st_b}/{st_b2}")
    st_ghost, _ = api_owner.try_req(
        "POST", f"/projects/{prj_id}/truth/conflicts/TC-00000000000000000000/resolve",
        {"chosen_source_type": "CONTRACT", "reason": "Попытка решения несуществующего конфликта"})
    check("устаревший/несуществующий conflict_id → 404 («решение вслепую» невозможно)",
          st_ghost == 404, f"статус {st_ghost}")
    st_party, _ = api_owner.try_req(
        "POST", f"/projects/{prj_id}/truth/conflicts/{cid}/resolve",
        {"chosen_source_type": "USER_CONFIRMED", "reason": "Источник не является стороной конфликта"})
    check("не-сторона конфликта → 422", st_party == 422, f"статус {st_party}")
    st_reason, _ = api_owner.try_req(
        "POST", f"/projects/{prj_id}/truth/conflicts/{cid}/resolve",
        {"chosen_source_type": "CONTRACT", "reason": "нет"})
    check("основание короче 5 символов → 422", st_reason == 422, f"статус {st_reason}")
    after = db_counts(db_path)
    check("отказы не оставляют записей (решения/снимки/аудит/события — без изменений)",
          all(after[k] == before[k] for k in ("project_truth_conflict_resolutions",
                                              "project_truth_snapshots", "audit_logs", "events")),
          f"diff: {json.dumps({k: (before.get(k), after.get(k)) for k in before if before.get(k) != after.get(k)}, ensure_ascii=False)}")

    print("\n▶ G. Reopen по изменению данных: новая версия → новый конфликт (В5-семантика)")
    ver2 = api_owner.data("POST", f"/projects/{prj_id}/specifications", {
        "specification_id": data["spec"]["id"],
        "items": [{"name": "X1", "equipment_id": data["eq1"]["id"], "quantity": 10,
                   "unit": "шт", "unit_price": 150000}]})
    api_owner.data("POST", f"/specification-versions/{ver2['version_id']}/approve")
    conflicts = truth_conflicts(api_owner, prj_id)
    check("новая версия → НОВЫЙ conflict_id в состоянии UNRESOLVED (не скрыт прежним решением)",
          len(conflicts) == 1 and conflicts[0]["conflict_id"] != cid
          and conflicts[0]["resolution_status"] == "UNRESOLVED")
    hist = api_owner.data("GET", f"/projects/{prj_id}/truth/snapshots")
    check("прежнее решение осталось в истории (append-only) и не применено к новому конфликту",
          len(hist.get("resolutions") or []) == 1
          and hist["resolutions"][0]["conflict_id"] == cid)
    snap3 = api_owner.data("POST", f"/projects/{prj_id}/truth/snapshots")
    check("изменившееся состояние фиксируется новым снимком (v3)",
          snap3.get("created") is True and snap3["snapshot"]["snapshot_version"] == 3)

    # ======== Часть II: кейс D-10 на изолированной фикстуре (roadmap D-4 кр.2) ========

    print("\n▶ H. Кейс D-10: детекция расхождения заголовок/позиции (знак и величина)")
    fix = make_d10_fixture(api_owner, db_path)
    po_id = fix["po"]["id"]
    tc = api_owner.data("GET", f"/purchase-orders/{po_id}/total-check")
    check("total-check: расхождение обнаружено, обе суммы, знак header − items = −10 000",
          tc.get("total_mismatch") is True
          and abs(float(tc.get("po_total") or 0) - 753340.0) < 0.01
          and abs(float(tc.get("items_total") or 0) - 763340.0) < 0.01
          and abs(float(tc.get("total_difference") or 0) - (-10000.0)) < 0.01
          and tc.get("po_status") == "PARTIALLY_RECEIVED",
          str({k: tc.get(k) for k in ("po_total", "items_total", "total_difference", "po_status")}))
    m1 = margin_of(api_owner, fix["project"]["id"])
    warns = [w for w in (m1.get("warnings") or []) if w.get("type") == "PO_TOTAL_MISMATCH"]
    check("канон: ровно одно PO_TOTAL_MISMATCH с обеими суммами и знаковой разницей −10 000",
          len(warns) == 1
          and abs(float(warns[0].get("po_total") or 0) - 753340.0) < 0.01
          and abs(float(warns[0].get("items_total") or 0) - 763340.0) < 0.01
          and abs(float(warns[0].get("difference") or 0) - (-10000.0)) < 0.01,
          str(warns))
    check("канон: обязательство по Σ позиций (D-10, POSITIONS) = 763 340 — не по заголовку",
          abs(float(m1.get("committed") or 0) - 763340.0) < 0.01,
          f"committed={m1.get('committed')}")
    cost_row = db_q(db_path, "SELECT amount FROM costs WHERE source_type='PURCHASE_ORDER' "
                             "AND source_id=? AND status='COMMITTED'", (po_id,))
    check("производная Cost(COMMITTED) — ОТДЕЛЬНАЯ запись по po.total = 753 340 (не канон)",
          bool(cost_row) and abs(float(cost_row[0][0]) - 753340.0) < 0.01,
          str(cost_row))
    actual_row = db_q(db_path, "SELECT SUM(c.amount) FROM costs c WHERE c.status='ACTUAL' "
                               "AND c.source_type='DELIVERY' AND c.project_id=?",
                      (fix["project"]["id"],))
    check("факт ACTUAL по принятой поставке = 300 000 (не смешивается с обязательством)",
          bool(actual_row) and abs(float(actual_row[0][0] or 0) - 300000.0) < 0.01,
          str(actual_row))
    m2 = margin_of(api_owner, fix["project"]["id"])
    warns2 = [w for w in (m2.get("warnings") or []) if w.get("type") == "PO_TOTAL_MISMATCH"]
    check("пересчёт канона стабилен: предупреждение не дублируется (ровно одно)",
          len(warns2) == 1 and json.dumps(warns2, sort_keys=True) == json.dumps(warns, sort_keys=True))
    po_now = api_owner.data("GET", f"/purchase-orders/{po_id}")
    check("статус заказа остаётся PARTIALLY_RECEIVED (расхождение не меняет статус)",
          po_now.get("status") == "PARTIALLY_RECEIVED", str(po_now.get("status")))

    print("\n▶ I. Кейс D-10: контролируемое исправление заголовка (канон сходится, статус не скачет)")
    db_exec(db_path, "UPDATE purchase_orders SET total=? WHERE id=?", (763340.0, po_id))
    m3 = margin_of(api_owner, fix["project"]["id"])
    warns3 = [w for w in (m3.get("warnings") or []) if w.get("type") == "PO_TOTAL_MISMATCH"]
    check("после исправления заголовка → Σ позиций: предупреждение уходит (не «живёт вечно»)",
          len(warns3) == 0, str(warns3))
    check("канон сходится: committed = 763 340 (та же Σ позиций — без двойного счёта)",
          abs(float(m3.get("committed") or 0) - 763340.0) < 0.01)
    tc2 = api_owner.data("GET", f"/purchase-orders/{po_id}/total-check")
    check("total-check: total_mismatch=False, разница 0",
          tc2.get("total_mismatch") is False and abs(float(tc2.get("total_difference") or 0)) < 0.01)
    po_now = api_owner.data("GET", f"/purchase-orders/{po_id}")
    check("статус PARTIALLY_RECEIVED сохранён после исправления данных",
          po_now.get("status") == "PARTIALLY_RECEIVED", str(po_now.get("status")))
    st_wrong, body_wrong = api_owner.try_req(
        "GET", f"/purchase-orders/{po_id}/total-check")
    check("API детекции отвечает 200 после исправления (контракт стабилен)",
          st_wrong == 200)

    print("\n▶ J. Кейс D-10: изоляция (чужая org не видит чужое расхождение)")
    st_fx, _ = api_b.try_req("GET", f"/purchase-orders/{po_id}/total-check")
    st_fp, _ = api_b.try_req("GET", f"/projects/{fix['project']['id']}/margin")
    check("чужая org: total-check → 404, канон проекта → 404 (расхождение не раскрывается)",
          st_fx == 404 and st_fp == 404, f"статусы {st_fx}/{st_fp}")

    print("\n▶ K. Канонический контроль: PO-2025-0192 рабочей БД — только чтение")
    live = BACKEND_DIR / "data" / "modulcontrol.db"
    if live.exists():
        rows = db_q(str(live), "SELECT total, status FROM purchase_orders WHERE number='PO-2025-0192'")
        items_sum = db_q(str(live), "SELECT SUM(unit_price*quantity) FROM purchase_order_items "
                                    "WHERE purchase_order_id=(SELECT id FROM purchase_orders "
                                    "WHERE number='PO-2025-0192')")
        check("PO-2025-0192: 753 340 / PARTIALLY_RECEIVED / Σ позиций 763 340 (не изменялся)",
              bool(rows) and abs(float(rows[0][0]) - 753340.0) < 0.01
              and rows[0][1] == "PARTIALLY_RECEIVED"
              and bool(items_sum) and abs(float(items_sum[0][0] or 0) - 763340.0) < 0.01,
              str(rows) + str(items_sum))
    else:
        check("канонический контроль PO-2025-0192 пропущен (ro-копия БД отсутствует в WC)",
              False, "data/modulcontrol.db не найден — восстановите ro-копию по отчёту W2-2 §Г")

    print("\n▶ L. Гигиена: отсутствие FAILED-задач/событий")
    failed_outbox = db_q(db_path, "SELECT COUNT(*) FROM outbox_events WHERE status='FAILED'")
    failed_jobs = db_q(db_path, "SELECT COUNT(*) FROM jobs WHERE status='FAILED'")
    ok_failed = (not failed_outbox or failed_outbox[0][0] == 0) and (not failed_jobs or failed_jobs[0][0] == 0)
    check("0 FAILED задач/исходящих событий в изолированном контуре", ok_failed,
          f"outbox={failed_outbox}, jobs={failed_jobs}")


def _bootstrap_api() -> Api:
    from smoke_common import Api as _Api  # noqa: PLC0415

    global Api
    Api = _Api
    return _Api()


def main() -> int:
    print(f"W2-9 TRUTH CONFLICT CHAIN (D-4) · tag={TAG}")
    print(f"Изоляция: {'автономный isolated_backend' if STANDALONE else 'run_isolated.py контур'}")
    print("Живой backend :3010 и рабочая БД не используются; PO-2025-0192 — только чтение.")
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_DB_PATH"] = mc.db_path
            api = _bootstrap_api()
            register(api, f"{TAG}@w29.example.com", f"{TAG} Org A")
            run_suite(api, mc.db_path)
    else:
        api = _bootstrap_api()
        register(api, f"{TAG}@w29.example.com", f"{TAG} Org A")
        run_suite(api, MC_DB)
    print("\n" + "=" * 72)
    for f in failures:
        print(f"  FAILED: {f}")
    print("=" * 72)
    print(f"ИТОГО W2-9 D-4: {'ВСЕ ПРОВЕРКИ PASSED' if not failures else f'FAILED={len(failures)}'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
