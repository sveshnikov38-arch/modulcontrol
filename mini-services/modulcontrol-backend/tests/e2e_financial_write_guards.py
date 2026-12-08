#!/usr/bin/env python3
"""E2E (FINAL HARDENING): D-3/D-7 — защита ручных финансовых записей.

Матрица:
  A. D-3 ручные ACTUAL-затраты:
     - обязательное основание (description) для ACTUAL;
     - дедуп случайного дублирования первичного события (source_type+source_id);
     - НЕ запрещены независимые затраты с той же суммой/категорией/датой;
     - трассировка: audit-лог CREATE/UPDATE/DELETE с user_id и исходными данными.
  B. D-7 суммы и корректировки:
     - обычные записи: amount > 0 (0/отрицательная → 422);
     - производные источники (PURCHASE_ORDER/ACT) через API не создаются;
     - ручной COMMITTED запрещён (обязательства — из заказа, D-10);
     - CORRECTION: ссылка на исходную строку, отрицательная сумма, защита от
       избыточного сторнирования, запрет корректировки корректировки;
     - PATCH: идентичность (source_type/source_id) неизменяема, факт не
       «расконсервируется» сменой статуса, основание нельзя стереть;
     - канон: корректировка уменьшает факт и бакет исходной записи
       (revenue CORRECTION → бакет исходной записи, а не «прочие»).
  C. Производные записи защищены: PATCH/DELETE Cost(PURCHASE_ORDER) и
     Revenue(ACT) через generic API → 422 (управляются синхронизацией).
  D. Сквозной контроль: удалить PO (CANCELLED) → производный Cost снят;
     удалить акт → производная Revenue снята (нет сирот).

Запуск: tests/run_isolated.py tests/e2e_financial_write_guards.py
(набор НЕ запускается на постоянном контуре — только изолированная БД).
"""
from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import datetime as dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

# Записи в БД через API — запрещён на постоянном контуре (безопасность данных)
MC_SMOKE_BASE_SET = bool(os.environ.get("MC_SMOKE_BASE"))
if not MC_SMOKE_BASE_SET:
    raise SystemExit(
        "MC_SMOKE_BASE не задан: набор выполняет записи и разрешён только на "
        "изолированном контуре (tests/run_isolated.py).")

TAG = f"FWG-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def _rows(resp) -> list[dict]:
    return resp if isinstance(resp, list) else resp.get("items") or resp.get("data") or []


def _audit_rows(api: Api, entity_type: str, entity_id: str) -> list[dict]:
    resp = api.data("GET", f"/audit-logs?entity_type={entity_type}&entity_id={entity_id}&page_size=50")
    return _rows(resp)


def _costs(api: Api, project_id: str) -> list[dict]:
    return _rows(api.data("GET", f"/projects/{project_id}/costs?page_size=100"))


def _revenues(api: Api, project_id: str) -> list[dict]:
    return _rows(api.data("GET", f"/projects/{project_id}/revenues?page_size=100"))


def main() -> int:
    api = Api(register_or_login(Api()))
    # D-1/Z-1 (W5): приёмка пакета работ (COMPLETED→ACCEPTED) требует
    # execution.approve. На ветке PKT-2 (реестр без ключей PKT-7) ключи
    # выдаются роли изолированной БД напрямую; на интегрированном дереве
    # (PKT-7) OWNER владеет каталогом — выдача идемпотентна.
    _db_path = os.environ.get("MC_DB_PATH", "")
    if _db_path:
        try:
            from pkt_grants import grant as _grant

            _grant(_db_path, "OWNER", "execution.submit", "execution.approve")
        except Exception:
            pass

    # ---------- стенд ----------
    print("\n▶ 0. Стенд: клиент + проект + оборудование")
    client = api.data("POST", "/clients", {"name": f"{TAG} Клиент"})
    project = api.data("POST", "/projects", {
        "name": f"{TAG} Проект", "number": f"FWG-{dt.datetime.now():%H%M%S%f}",
        "client_id": client["id"]})
    check("проект создан", bool(project.get("id")))
    pid = project["id"]
    category = api.data("POST", "/equipment-categories", {"name": f"{TAG} Категория"})
    equipment = api.data("POST", "/equipment", {
        "name": f"{TAG} Изделие", "category_id": category["id"], "unit": "шт"})
    check("оборудование создано", bool(equipment.get("id")))

    # ================= A. D-3: ручные ACTUAL-затраты =================
    print("\n▶ A. D-3: ручные ACTUAL-затраты — основание, дедуп, независимость")
    st, body = api.try_req("POST", "/costs", {
        "project_id": pid, "category": "LOGISTICS", "amount": 52000,
        "status": "ACTUAL", "source_type": "MANUAL"})
    check("A1. MANUAL ACTUAL без основания → 422", st == 422, f"status={st} {body}")

    c1 = api.data("POST", "/costs", {
        "project_id": pid, "category": "LOGISTICS", "amount": 52000,
        "status": "ACTUAL", "source_type": "MANUAL", "source_id": "TTN-FWG-7701",
        "description": "Доставка до склада заказчика (ТТН ФГУ-7701)"})
    check("A2. MANUAL ACTUAL с основанием создана", bool(c1.get("id")), str(c1)[:120])

    st, body = api.try_req("POST", "/costs", {
        "project_id": pid, "category": "LOGISTICS", "amount": 52000,
        "status": "ACTUAL", "source_type": "MANUAL", "source_id": "TTN-FWG-7701",
        "description": "Повторный ввод той же ТТН"})
    check("A3. дубль первичного события (тот же source_id) → 422", st == 422, f"status={st}")

    c2 = api.data("POST", "/costs", {
        "project_id": pid, "category": "LOGISTICS", "amount": 52000,
        "status": "ACTUAL", "source_type": "MANUAL",
        "description": "Независимая доставка отдельной машины (совпадает сумма/дата)"})
    check("A4. независимая затрата с той же суммой/категорией — разрешена "
          "(дедуп только по первичному событию)", bool(c2.get("id")), str(c2)[:120])

    audit_create = [a for a in _audit_rows(api, "costs", c1["id"]) if a.get("action") == "CREATE"]
    check("A5. трассировка автора: audit CREATE с user_id и исходными данными",
          bool(audit_create) and bool(audit_create[0].get("user_id"))
          and (audit_create[0].get("new_value") or {}).get("amount") == 52000.0,
          f"rows={len(audit_create)}")

    # ================= B. D-7: суммы, статусы, корректировки =================
    print("\n▶ B. D-7: суммы/статусы/корректировки")
    st, _ = api.try_req("POST", "/costs", {
        "project_id": pid, "amount": -100, "status": "ACTUAL",
        "source_type": "MANUAL", "description": "Отрицательная обычная"})
    check("B1. обычная затрата с отрицательной суммой → 422", st == 422, f"status={st}")
    st, _ = api.try_req("POST", "/costs", {
        "project_id": pid, "amount": 0, "status": "ACTUAL",
        "source_type": "MANUAL", "description": "Ноль"})
    check("B2. нулевая обычная затрата → 422", st == 422, f"status={st}")
    st, _ = api.try_req("POST", "/costs", {
        "project_id": pid, "amount": 1000, "status": "ACTUAL",
        "source_type": "PURCHASE_ORDER", "description": "Подделка производной"})
    check("B3. source_type=PURCHASE_ORDER через API → 422", st == 422, f"status={st}")
    st, _ = api.try_req("POST", "/costs", {
        "project_id": pid, "amount": 1000, "status": "COMMITTED",
        "source_type": "MANUAL", "description": "Ручное обязательство"})
    check("B4. ручной COMMITTED запрещён (обязательства из заказа, D-10) → 422",
          st == 422, f"status={st}")

    st, _ = api.try_req("PATCH", f"/costs/{c1['id']}", {"amount": -5})
    check("B5. PATCH amount на отрицательную → 422", st == 422, f"status={st}")
    st, _ = api.try_req("PATCH", f"/costs/{c1['id']}", {"description": ""})
    check("B6. стирание основания ACTUAL-затраты → 422", st == 422, f"status={st}")
    st, _ = api.try_req("PATCH", f"/costs/{c1['id']}", {"source_id": "TTN-OTHER"})
    check("B7. PATCH source_id (идентичность события) → 422", st == 422, f"status={st}")
    st, _ = api.try_req("PATCH", f"/costs/{c1['id']}", {"status": "PLANNED"})
    check("B8. факт ACTUAL → PLANNED через PATCH → 422", st == 422, f"status={st}")

    pl = api.data("POST", "/costs", {
        "project_id": pid, "category": "LABOR", "amount": 5000, "status": "PLANNED"})
    st, _ = api.try_req("PATCH", f"/costs/{pl['id']}", {"status": "ACTUAL"})
    check("B9. PLANNED → ACTUAL без основания → 422", st == 422, f"status={st}")
    api.data("PATCH", f"/costs/{pl['id']}", {"status": "ACTUAL",
                                             "description": "Подтверждено мастером, наряд №17"})
    pl_after = [c for c in _costs(api, pid) if c["id"] == pl["id"]][0]
    check("B10. PLANNED → ACTUAL с основанием → подтверждено",
          pl_after.get("status") == "ACTUAL", str(pl_after)[:120])

    print("\n▶ B11-B15. CORRECTION: ссылка на исходную строку, избыточность")
    corr = api.data("POST", "/costs", {
        "project_id": pid, "source_type": "CORRECTION", "source_id": c1["id"],
        "amount": -2000, "description": "Сторнирование: ошибка ТТН (лишние 2 позиции)"})
    check("B11. корректировка создана, категория наследована",
          bool(corr.get("id")) and corr.get("category") == c1["category"], str(corr)[:140])
    st, _ = api.try_req("POST", "/costs", {
        "project_id": pid, "source_type": "CORRECTION", "source_id": c1["id"],
        "amount": -60000, "description": "Избыточное сторнирование"})
    check("B12. избыточное сторнирование (> исходной) → 422", st == 422, f"status={st}")
    st, _ = api.try_req("POST", "/costs", {
        "project_id": pid, "source_type": "CORRECTION", "source_id": corr["id"],
        "amount": -1, "description": "Корректировка корректировки"})
    check("B13. корректировка корректировки → 422", st == 422, f"status={st}")
    st, _ = api.try_req("POST", "/costs", {
        "project_id": pid, "source_type": "CORRECTION",
        "amount": -100, "description": "Без ссылки"})
    check("B14. корректировка без source_id → 422", st == 422, f"status={st}")
    st, _ = api.try_req("POST", "/costs", {
        "project_id": pid, "source_type": "CORRECTION", "source_id": c1["id"],
        "amount": 500, "description": "Положительная корректировка"})
    check("B15. CORRECTION с положительной суммой → 422", st == 422, f"status={st}")

    # частичное сторнирование выручки и канонические бакеты
    print("\n▶ B16-B18. Выручка: ACT-защита, CONTRACT, CORRECTION бакета")
    st, _ = api.try_req("POST", "/revenues", {
        "project_id": pid, "amount": 7000, "status": "ACTUAL",
        "source_type": "ACT", "description": "Подделка выручки акта"})
    check("B16. source_type=ACT через API → 422", st == 422, f"status={st}")
    prep = api.data("POST", "/revenues", {
        "project_id": pid, "amount": 30000, "status": "ACTUAL",
        "source_type": "CONTRACT", "description": "Аванс по договору"})
    check("B17. аванс CONTRACT создан", bool(prep.get("id")))
    rev_corr = api.data("POST", "/revenues", {
        "project_id": pid, "source_type": "CORRECTION", "source_id": prep["id"],
        "amount": -5000, "description": "Возврат части аванса (корсоглашение №4)"})
    check("B18. сторнирование аванса создано", bool(rev_corr.get("id")))
    margin = api.data("GET", f"/projects/{pid}/margin")
    rev = margin.get("revenue_breakdown") or {}
    check("B19. канон: сторнирование уменьшило бакет ИСХОДНОЙ записи "
          "(аванс 25000, прочие 0, recorded 25000)",
          abs(float(rev.get("prepayments") or 0) - 25000.0) < 0.01
          and abs(float(rev.get("other_inflows") or 0)) < 0.01
          and abs(float(rev.get("recorded_total") or 0) - 25000.0) < 0.01,
          str(rev)[:200])

    # ================= C. канон и производные записи =================
    print("\n▶ C. Канон по затратам + защита производных записей")
    costs = _costs(api, pid)
    actual_sum = sum(float(c.get("amount") or 0) for c in costs
                     if c.get("status") == "ACTUAL")
    # 52000 + 52000 + 5000 − 2000 = 107000
    check("C1. сумма ACTUAL-затрат с корректировкой = 107 000",
          abs(actual_sum - 107000.0) < 0.01, f"sum={actual_sum}")
    m = api.data("GET", f"/projects/{pid}/margin")
    check("C2. канон actual_total = 107 000 (корректировка уменьшает факт)",
          abs(float(m.get("actual_cost") or 0) - 107000.0) < 0.01,
          str({k: m.get(k) for k in ("actual_cost", "cost", "committed")}))

    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик"})
    pr = api.data("POST", "/procurement-requests", {"project_id": pid,
                                                    "title": f"{TAG} Заявка"})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": equipment["id"], "quantity": 2, "planned_price": 500})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": supplier["id"]})
    check("C3. заказ размещён (SENT)", po.get("status") == "SENT", str(po)[:120])
    derived_costs = [c for c in _costs(api, pid) if c.get("source_type") == "PURCHASE_ORDER"
                     and c.get("source_id") == po["id"]]
    check("C4. производный COMMITTED Cost заказа существует", len(derived_costs) == 1,
          f"rows={len(derived_costs)}")
    if derived_costs:
        st, _ = api.try_req("PATCH", f"/costs/{derived_costs[0]['id']}", {"amount": 1})
        check("C5. PATCH производной затраты → 409 BUSINESS_RULE_BLOCKED", st == 409,
              f"status={st}")
        st, _ = api.try_req("DELETE", f"/costs/{derived_costs[0]['id']}")
        check("C6. DELETE производной затраты → 409", st == 409, f"status={st}")
        st, _ = api.try_req("POST", "/costs", {
            "project_id": pid, "amount": 999, "status": "ACTUAL",
            "source_type": "DELIVERY", "description": "Подделка факта поставки"})
        check("C7. source_type=DELIVERY через API → 422", st == 422, f"status={st}")

    act = api.data("POST", "/acts", {"project_id": pid, "type": "WORKS",
                                     "status": "DRAFT", "amount": 9000,
                                     "act_date": dt.date.today().isoformat()})
    # D-1 (W5): утверждение акта проходит ворота закрывающего акта — пакет
    # работ ACCEPTED + as-built CHECKED. Контекст ворот создаётся штатными
    # путями (адаптация к канону D-1; проверки гардов D-3/D-7 не ослаблены).
    # W17-FINAL: гейт READY (execution_gate, W16) требует документ проекта +
    # permit — загружаем до переходов (актуализация ожиданий, не ослабление)
    for dtype, fname in (("CONTRACT", f"fwg-contract-{int(time.time())}.txt"),
                         ("PERMIT", f"fwg-permit-{int(time.time())}.txt")):
        api.http.post("/documents/upload",
                      files={"file": (fname, f"FWG gate doc {dtype}".encode(), "text/plain")},
                      data={"document_type": dtype, "entity_type": "PROJECT", "entity_id": pid})
    wp_fwg = api.data("POST", "/work-packages", {"project_id": pid, "name": "FWG"})
    for t in ("READY", "IN_PROGRESS", "COMPLETED", "ACCEPTED"):
        api.data("POST", f"/work-packages/{wp_fwg['id']}/transition", {"to_status": t})
    ab_fwg = api.data("POST", "/as-built-documents", {"project_id": pid})
    api.data("POST", f"/as-built/{ab_fwg['id']}/check", {"items": []})
    api.data("PATCH", f"/acts/{act['id']}", {"work_package_id": wp_fwg["id"]})
    # roadmap §15: статус акта — только через POST /acts/{id}/transition
    api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "SUBMITTED"})
    api.data("POST", f"/acts/{act['id']}/transition", {"to_status": "APPROVED"})
    act_revs = [r for r in _revenues(api, pid) if r.get("source_type") == "ACT"
                and r.get("source_id") == act["id"]]
    check("C8. APPROVED-акт создал производную Revenue", len(act_revs) == 1,
          f"rows={len(act_revs)}")
    if act_revs:
        st, _ = api.try_req("PATCH", f"/revenues/{act_revs[0]['id']}", {"amount": 1})
        check("C9. PATCH производной выручки акта → 409", st == 409, f"status={st}")
        st, _ = api.try_req("DELETE", f"/revenues/{act_revs[0]['id']}")
        check("C10. DELETE производной выручки акта → 409", st == 409, f"status={st}")
        st, _ = api.try_req("POST", "/revenues", {
            "project_id": pid, "source_type": "CORRECTION", "source_id": act_revs[0]["id"],
            "amount": -1, "description": "Сторнирование ACT"})
        check("C11. CORRECTION производной ACT-записи → 422 (снимается актом)", st == 422,
              f"status={st}")

    # ================= D. жизненный цикл источников =================
    print("\n▶ D. Снятие производных записей жизненным циклом источника")
    api.data("PATCH", f"/purchase-orders/{po['id']}", {"status": "CANCELLED"})
    derived_after = [c for c in _costs(api, pid) if c.get("source_type") == "PURCHASE_ORDER"
                     and c.get("source_id") == po["id"]]
    check("D1. отмена заказа сняла производный Cost (нет сироты)", len(derived_after) == 0,
          f"rows={len(derived_after)}")
    api.data("DELETE", f"/acts/{act['id']}")
    act_revs_after = [r for r in _revenues(api, pid) if r.get("source_type") == "ACT"
                      and r.get("source_id") == act["id"]]
    check("D2. удаление акта сняло производную Revenue", len(act_revs_after) == 0,
          f"rows={len(act_revs_after)}")

    # удаление обычной записи аудируется (нет «незаметного» удаления)
    api.data("DELETE", f"/costs/{c2['id']}")
    audit_delete = [a for a in _audit_rows(api, "costs", c2["id"]) if a.get("action") == "DELETE"]
    check("D3. удаление обычной затраты зафиксировано в аудите с полными данными",
          bool(audit_delete) and (audit_delete[0].get("old_value") or {}).get("amount") == 52000.0,
          f"rows={len(audit_delete)}")
    margin_final = api.data("GET", f"/projects/{pid}/margin")
    check("D4. канон после удаления: факт 55 000 (52 000 + 5 000 − 2 000)",
          abs(float(margin_final.get("actual_cost") or 0) - 55000.0) < 0.01,
          f"actual_cost={margin_final.get('actual_cost')}")

    print("\n" + "=" * 72)
    if failures:
        for f in failures:
            print(f"  FAILED: {f}")
        print(f"ИТОГО FWG: FAILED ({len(failures)})")
        return 1
    print("E2E FINANCIAL WRITE GUARDS (D-3/D-7): ALL CHECKS PASSED ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
