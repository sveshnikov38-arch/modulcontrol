#!/usr/bin/env python3
"""C-7 набор (as-built: сверка, согласование, ворота акта) — контракт данных и защиты UI.

Предмет (по инвентаризации C-7 и мастер-сверке 22.10 «C-7 остаток: as-built
MISSING/CHANGED в UI, ворота акта над D-3»):

  Backend-классификации ТЗ 6.29/§40 (MISSING/CHANGED/EXTRA/MATCHED) реализованы
  (W2-8, execution.py /as-built/{id}/check) — здесь НЕ дублируются сценарии целиком,
  а проверяется КОНТРАКТ ДАННЫХ, который потребляет UI среза C-7, и непрерывность защит:

  S1  Подготовка: спецификация APPROVED (связь с оборудованием) → PO → приёмка
      ACCEPTED → монтаж 10 (в пределах принятого, материальные ворота P1-6)
  S2  MISSING: сверка без позиций → CONFLICT; conflict_summary (conflicts+summary)
      возвращается GET /as-built-documents (список) и GET /as-built-documents/{id}
      — поля item/message/типы, из которых UI показывает источник и причину
  S3  CHANGED: qty 12 ≠ смонтированным 10 → CONFLICT; сводка counts; дедуп снимка
  S4  EXTRA: позиция вне спецификации → EXTRA (легальный путь появления класса)
  S5  MATCHED → CHECKED; conflicts=[] при заполненной сводке — «Расхождений нет»
  S6  Машина цела: CONFLICT→APPROVED 422; APPROVED терминален (аннулирование —
      решение владельца GAP-047, безопасный дефолт не ослаблен)
  S7  Обход: generic PATCH статуса → 409; утверждение API-ключом → 403 (REQ-T029)
  S8  Tenant isolation: чужая org — 404 на карточку, снимок позиций и пустой список
  S9  Обе формы conflict_summary в БД: форма сверки {conflicts,summary} и форма
      сид-данных {items:[{type,description,resolution}]} — API возвращает обе,
      UI обязан показывать честно (контролируемый UPDATE изолированной БД)
  S9b Снимок позиций GET /as-built/{id}/items — серверная истина ТЗ 6.29 для UI
      (E2E-находка: legacy-документ с расходящимися сводкой и снимком)
  S10 UI-структура (src/components/mc/views/operations.tsx): различимые подписи
      классов MISSING/CHANGED/EXTRA (дефект G1 исправлен), abConflictEntries +
      conflict_summary в AbDocRow (остаток G2), кнопка утверждения только из CHECKED,
      отсутствует старая маскирующая метка «всё, кроме EXTRA = расхождение количества»
  S11 Гигиена: 0 FAILED в outbox изолированного контура

Ворота акта (В6: требовать CHECKED as-built/ACCEPTED WP перед APPROVED акта,
заморозка суммы APPROVED) — ОТКРЫТОЕ решение владельца (roadmap §455, W2-8 «за
границами среза»): семантика не изобретается, существующая машина ACT не меняется
(контроль непрерывности — обязательный регресс acts_lifecycle + W2-8).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_asbuilt_ui_c7.py
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests"))
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))

import datetime as dt  # noqa: E402

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)
if STANDALONE:
    from isolated_backend import isolated_backend  # noqa: E402

from smoke_common import Api  # noqa: E402

TAG = f"C7-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []
CHECKS = {"n": 0}

LIVE_BACKEND_BASE = "http://127.0.0.1:3010/api/v1"
LIVE_DB_SENTINELS = ("my-project/db", "/data/", "modulcontrol-backend/data")
ISOLATED_BASE = ""
ISOLATED_DB = ""

UI_PATH = (BACKEND_DIR / ".." / ".." / "src" / "components" / "mc" / "views" / "operations.tsx").resolve()


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")


def db_rows(db_path: str, sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def db_exec(db_path: str, sql: str, args: tuple = ()) -> None:
    """WRITE только к изолированной tempdir-БД тестового контура (форма сид-данных S9)."""
    con = sqlite3.connect(db_path, timeout=15)
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()


def _guard_isolation(base: str, db_path: str) -> None:
    if not base:
        raise RuntimeError("ISOLATED_BASE пуст — write-тест запрещён")
    if ":3010" in base or base == LIVE_BACKEND_BASE:
        raise RuntimeError(f"запрещённый контур: {base}")
    if not db_path:
        raise RuntimeError("путь изолированной БД не передан (MC_DB_PATH)")
    resolved = str(Path(db_path).resolve())
    if any(s.lower() in resolved.lower() for s in LIVE_DB_SENTINELS):
        raise RuntimeError(f"запрещённый путь БД: {resolved}")
    if not os.path.exists(db_path):
        raise RuntimeError(f"изолированная БД отсутствует: {db_path}")
    print(f"[iso] base={base}")
    print(f"[iso] db={resolved}")


def register(api: Api, email: str, org: str) -> str:
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "c7-pass-1", "first_name": "C7",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "c7-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def ab_items_by_status(db_path: str, doc_id: str) -> dict[str, int]:
    rows = db_rows(db_path, "SELECT status, count(*) FROM as_built_items "
                            "WHERE as_built_document_id=? GROUP BY status", (doc_id,))
    return {r[0]: int(r[1]) for r in rows}


def ui_source() -> str:
    if not UI_PATH.exists():
        raise RuntimeError(f"operations.tsx не найден: {UI_PATH}")
    return UI_PATH.read_text(encoding="utf-8")


def scene_setup(api: Api) -> tuple[dict, dict]:
    """S1: спецификация APPROVED → PO → приёмка ACCEPTED → монтаж 10."""
    print("\n=== S1. Подготовка цепочки (спека → поставка → монтаж) ===")
    eq = api.data("POST", "/equipment", {"name": f"{TAG} Насос ЦНС", "unit": "шт"})
    project = api.data("POST", "/projects", {"name": f"{TAG} Проект as-built C-7"})
    spec = api.data("POST", "/specifications", {"project_id": project["id"],
                                                "name": f"{TAG} Спецификация C-7"})
    version = api.data("POST", f"/projects/{project['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": f"{TAG} Насос ЦНС", "equipment_id": eq["id"],
                   "quantity": 10, "unit": "шт", "unit_price": 12000}]})
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")
    spec_items = api.data("GET", f"/specifications/{version['version_id']}/items")
    spec_item_id = spec_items[0]["id"] if spec_items else ""
    check("S1.1. Спецификация APPROVED, позиция связана с оборудованием",
          bool(spec_item_id) and spec_items[0].get("equipment_id") == eq["id"], str(spec_item_id))

    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик C-7"})
    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"], "priority": "HIGH"})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": eq["id"], "quantity": 10, "planned_price": 12000,
              "specification_item_id": spec_item_id})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": supplier["id"],
                   "expected_delivery_date": (dt.date.today() + dt.timedelta(days=7)).isoformat()})
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    dlv = api.data("POST", "/deliveries", {"purchase_order_id": po["id"], "project_id": project["id"]})
    api.data("POST", f"/deliveries/{dlv['id']}/receive", {
        "items": [{"purchase_order_item_id": po_items[0]["id"], "equipment_id": eq["id"],
                   "description": f"{TAG} партия 10", "ordered_quantity": 10,
                   "delivered_quantity": 10, "unit_price": 12000,
                   "source_document_ref": " накладная C-7"}]})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "INSPECTION"})
    acc = api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "ACCEPTED"})
    check("S1.2. Поставка ACCEPTED (приём 10 из 10)", acc.get("status") == "ACCEPTED", str(acc)[:120])

    inst = api.data("POST", "/installed-equipment",
                    {"project_id": project["id"], "equipment_id": eq["id"], "quantity": 10,
                     "serial_number": f"{TAG}-SN-01", "model": "ЦНС-10"})
    check("S1.3. Монтаж 10 создан в пределах принятой поставки (ворота P1-6 PASS)",
          bool(inst.get("id")), str(inst)[:140])
    return project, eq


def scene_missing_changed_matched(api: Api, project: dict, eq: dict) -> dict:
    """S2-S5: классификации и контракт conflict_summary, потребляемый UI."""
    print("\n=== S2-S5. Классификации ТЗ 6.29 и контракт conflict_summary ===")
    ab = api.data("POST", "/as-built-documents", {"project_id": project["id"]})
    check("S2.0. As-built создан в RECEIVED", ab.get("status") == "RECEIVED", str(ab)[:100])

    # S2 MISSING: согласованная позиция спецификации не отражена
    res = api.data("POST", f"/as-built/{ab['id']}/check", {"items": []})
    missing_conf = [c for c in (res.get("conflicts") or []) if c.get("type") == "MISSING"]
    check("S2.1. Сверка без позиций → CONFLICT с классом MISSING",
          res.get("status") == "CONFLICT" and bool(missing_conf), str(res.get("conflicts"))[:160])
    check("S2.2. MISSING содержит источник: item=ключ линии, message с именем позицией",
          bool(missing_conf) and bool(missing_conf[0].get("item")) and bool(missing_conf[0].get("message")),
          str(missing_conf[:1]))
    items = ab_items_by_status(ISOLATED_DB, ab["id"])
    check("S2.3. Позиция снимка классифицирована MISSING (ТЗ 6.29)",
          items.get("MISSING") == 1 and sum(items.values()) == 1, str(items))

    # контракт UI: список отдаёт conflict_summary
    row = next((r for r in (api.data("GET", "/as-built-documents?page_size=100") or [])
                if r.get("id") == ab["id"]), None)
    cs = (row or {}).get("conflict_summary")
    check("S2.4. GET /as-built-documents возвращает conflict_summary (поле AbDocRow UI)",
          isinstance(cs, dict) and isinstance(cs.get("conflicts"), list)
          and isinstance(cs.get("summary"), dict), str(cs)[:160])
    check("S2.5. Сводка counts содержит MISSING=1 (чипы «Результат сверки»)",
          cs and int(cs.get("summary", {}).get("MISSING", 0)) == 1, str(cs))
    # C-7 (E2E-находка): снимок позиций — серверная по-классовая истина ТЗ 6.29
    items_api = api.data("GET", f"/as-built/{ab['id']}/items")
    check("S2.6. GET /as-built/{id}/items отдаёт снимок классов ТЗ 6.29 (MISSING после пустой сверки)",
          isinstance(items_api, list) and any(i.get("status") == "MISSING" for i in items_api),
          str(items_api)[:200])

    # S3 CHANGED: qty 12 ≠ смонтированным 10
    res = api.data("POST", f"/as-built/{ab['id']}/check", {
        "items": [{"equipment_id": eq["id"], "description": f"{TAG} Насос", "quantity": 12}]})
    changed = [c for c in (res.get("conflicts") or []) if c.get("type") == "CHANGED"]
    check("S3.1. qty 12 при смонтированных 10 → CHANGED → CONFLICT",
          res.get("status") == "CONFLICT" and bool(changed), str(res.get("conflicts"))[:160])
    check("S3.2. CHANGED message различает стороны (as-built vs смонтировано)",
          bool(changed) and "As-Built" in str(changed[0].get("message", ""))
          and "смонтировано" in str(changed[0].get("message", "")), str(changed[:1]))
    items = ab_items_by_status(ISOLATED_DB, ab["id"])
    check("S3.3. Дедуп: пересверка заменила снимок (1 позиция CHANGED, без дублей)",
          items.get("CHANGED") == 1 and sum(items.values()) == 1, str(items))

    # S4 EXTRA: позиция вне спецификации (на другом документе, легальный путь)
    ab_extra = api.data("POST", "/as-built-documents", {"project_id": project["id"]})
    res = api.data("POST", f"/as-built/{ab_extra['id']}/check", {
        "items": [{"part_number": f"{TAG}-UNKNOWN-PN", "description": f"{TAG} Лишний узел",
                   "quantity": 3}]})
    extra = [c for c in (res.get("conflicts") or []) if c.get("type") == "EXTRA"]
    check("S4.1. Позиция с неизвестным part_number → EXTRA (не маскируется под CHANGED)",
          res.get("status") == "CONFLICT" and bool(extra), str(res.get("conflicts"))[:160])

    # S5 MATCHED → CHECKED; conflicts=[] при заполненной сводке
    res = api.data("POST", f"/as-built/{ab['id']}/check", {
        "items": [{"equipment_id": eq["id"], "description": f"{TAG} Насос", "quantity": 10}]})
    check("S5.1. qty 10 → MATCHED, конфликтов нет → CHECKED («Расхождений нет»)",
          res.get("status") == "CHECKED" and not res.get("conflicts"),
          f"status={res.get('status')} conflicts={res.get('conflicts')}")
    row = next((r for r in (api.data("GET", "/as-built-documents?page_size=100") or [])
                if r.get("id") == ab["id"]), None)
    cs = (row or {}).get("conflict_summary") or {}
    check("S5.2. conflict_summary: summary MATCHED=1 при пустом conflicts (честная сводка)",
          int((cs.get("summary") or {}).get("MATCHED", 0)) == 1 and cs.get("conflicts") == [],
          str(cs)[:160])
    return {"doc": ab, "doc_extra": ab_extra}


def scene_machine_and_bypass(api: Api, docs: dict, project: dict) -> None:
    """S6-S7: машина AS_BUILT и защита от обхода не ослаблены."""
    print("\n=== S6-S7. Машина AS_BUILT и защита от обхода ===")
    ab = docs["doc"]
    st, body = api.try_req("POST", f"/as-built/{ab['id']}/transition", {"to_status": "APPROVED"})
    check("S6.1. CHECKED→APPROVED → 200 (легальный путь, атрибуция сервером)", st == 200, f"{st} {str(body)[:120]}")
    row = db_rows(ISOLATED_DB, "SELECT status, approved_by, approved_at FROM as_built_documents WHERE id=?",
                  (ab["id"],))
    check("S6.2. APPROVED с серверной атрибуцией (approved_by/at заполнены)",
          row and row[0][0] == "APPROVED" and bool(row[0][1]) and bool(row[0][2]), str(row))
    st, _ = api.try_req("POST", f"/as-built/{ab['id']}/transition", {"to_status": "RECEIVED"})
    check("S6.3. Аннулирование APPROVED → 422 (терминален; карта — решение владельца GAP-047)",
          st == 422, f"{st}")

    ab_extra = docs["doc_extra"]
    st, body = api.try_req("POST", f"/as-built/{ab_extra['id']}/transition", {"to_status": "APPROVED"})
    check("S6.4. CONFLICT→APPROVED → 422 (утверждение только из CHECKED)",
          st == 422, f"{st} {str(body)[:120]}")

    st, body = api.try_req("PATCH", f"/as-built-documents/{ab_extra['id']}", {"status": "CHECKED"})
    check("S7.1. Generic PATCH статуса as-built → 409 (ENDPOINT_ONLY не ослаблен)",
          st == 409, f"{st} {str(body)[:120]}")
    act = api.data("POST", "/acts", {"project_id": project["id"], "type": "WORKS", "amount": 1000})
    st, body = api.try_req("PATCH", f"/acts/{act['id']}", {"status": "APPROVED"})
    check("S7.2. Generic PATCH статуса акта → 409 (машина ACT, ENDPOINT_ONLY)",
          st == 409, f"{st} {str(body)[:120]}")

    # утверждение API-ключом → 403 (REQ-T029) на CHECKED-документе;
    # проект БЕЗ спецификации: сверка пустых items не даёт MISSING → CHECKED
    proj_b = api.data("POST", "/projects", {"name": f"{TAG} Проект без спеки"})
    ab3 = api.data("POST", "/as-built-documents", {"project_id": proj_b["id"]})
    st_chk, body_chk = api.try_req("POST", f"/as-built/{ab3['id']}/check", {"items": []})
    check("S7.3a. Документ проекта без спеки после сверки → CHECKED",
          st_chk == 200 and (body_chk.get("data") or {}).get("status") == "CHECKED",
          f"{st_chk} {str(body_chk)[:120]}")
    st, body = api.try_req("POST", "/api-keys", {"name": f"{TAG} key", "scopes": ["execution.update"]})
    key_plain = (body.get("data") or {}).get("key", "")
    check("S7.3. Ключ с execution.update создан", st == 200 and bool(key_plain), f"{st}")
    key_api = Api(token=None)
    key_api.http.base_url = ISOLATED_BASE
    key_api.http.headers["X-API-Key"] = key_plain
    st, body = key_api.try_req("POST", f"/as-built/{ab3['id']}/transition", {"to_status": "APPROVED"})
    check("S7.4. Утверждение API-ключом → 403 (утверждает пользователь, REQ-065/T029)",
          st == 403, f"{st} {str(body)[:120]}")
    key_api.http.close()


def scene_tenant(api: Api, docs: dict) -> None:
    """S8: tenant isolation — чужие документы недоступны."""
    print("\n=== S8. Tenant isolation ===")
    other = Api()
    other.http.base_url = ISOLATED_BASE
    register(other, f"{TAG.lower()}-org-b@c7-test.example", f"{TAG} Org B")
    rows_b = other.data("GET", "/as-built-documents?page_size=100") or []
    check("S8.1. Список as-built чужой org пуст (данные org A не протекают)", rows_b == [], f"{len(rows_b)}")
    st, _ = other.try_req("GET", f"/as-built-documents/{docs['doc']['id']}")
    check("S8.2. Карточка чужого as-built → 404", st == 404, f"{st}")
    st, _ = other.try_req("POST", f"/as-built/{docs['doc']['id']}/check", {"items": []})
    check("S8.3. Сверка чужого as-built → 404 (write-путь тоже изолирован)", st == 404, f"{st}")
    st, _ = other.try_req("GET", f"/as-built/{docs['doc']['id']}/items")
    check("S8.4. Снимок позиций чужого as-built → 404 (read-эндпоинт C-7 изолирован)", st == 404, f"{st}")
    other.http.close()


def scene_summary_shapes(api: Api, docs: dict) -> None:
    """S9: обе формы conflict_summary в БД — API возвращает обе, UI обязан понимать."""
    print("\n=== S9. Обе формы conflict_summary (сверка и сид-данные) ===")
    shape_a = next((r for r in (api.data("GET", "/as-built-documents?page_size=100") or [])
                    if r.get("id") == docs["doc"]["id"]), {}).get("conflict_summary")
    check("S9.1. Форма A (сверка): conflicts[]+summary{} от /check",
          isinstance(shape_a, dict) and "conflicts" in shape_a and "summary" in shape_a, str(shape_a)[:120])
    # форма B (сид-данные прежней эпохи, bootstrap.py:967): контролируемый UPDATE
    # ИЗОЛИРОВАННОЙ БД тестового контура — имитация исторической записи
    db_exec(ISOLATED_DB,
            "UPDATE as_built_documents SET conflict_summary=? WHERE id=?",
            ('{"items": [{"type": "CHANGED", "description": "Кабель КВВГЭнг(А)-LS вместо КВВГнг(А)-LS", '
             '"resolution": "Требуется согласование с клиентом"}]}', docs["doc_extra"]["id"]))
    row_b = next((r for r in (api.data("GET", "/as-built-documents?page_size=100") or [])
                  if r.get("id") == docs["doc_extra"]["id"]), {})
    cs_b = row_b.get("conflict_summary")
    check("S9.2. Форма B (сид): items[{type,description,resolution}] возвращается API как есть",
          isinstance(cs_b, dict) and isinstance(cs_b.get("items"), list)
          and cs_b["items"][0].get("type") == "CHANGED", str(cs_b)[:160])


def scene_ui_structure() -> None:
    """S10: UI-структура — различимые подписи классов и потребление conflict_summary."""
    print("\n=== S10. UI-структура operations.tsx (дефекты G1/G2 закрыты) ===")
    src = ui_source()
    check("S10.1. AB_CONFLICT_LABELS: MISSING = «Отсутствует в as-built» (не «расхождение количества»)",
          'MISSING: "Отсутствует в as-built"' in src, "")
    check("S10.2. AB_CONFLICT_LABELS: CHANGED = «Расхождение количества»",
          'CHANGED: "Расхождение количества"' in src, "")
    check("S10.3. AB_CONFLICT_LABELS: EXTRA = «Лишняя позиция»",
          'EXTRA: "Лишняя позиция"' in src, "")
    check("S10.4. Дефект G1 устранён: старая маскирующая метка «всё кроме EXTRA» отсутствует",
          'c.type === "EXTRA" ? "Лишняя позиция" : "Расхождение количества"' not in src, "")
    check("S10.5. Диалог сверки использует различимые подписи (AB_CONFLICT_LABELS[c.type])",
          "AB_CONFLICT_LABELS[c.type]" in src, "")
    check("S10.6. Остаток G2: AbDocRow содержит conflict_summary (потребление серверных данных)",
          "conflict_summary" in src and "AbConflictSummary" in src, "")
    check("S10.7. abConflictEntries разворачивает обе формы (conflicts и items)",
          "cs.conflicts" in src.replace("cs?.conflicts", "cs.conflicts") and "cs.items" in src
          and "abConflictEntries" in src, "")
    check("S10.8. Честные пустые состояния: «Сверка ещё не выполнялась» и «Расхождений нет»",
          "Сверка ещё не выполнялась" in src and "Расхождений нет" in src, "")
    # C-7 (E2E-находка): UI потребляет СНИМОК позиций (серверная истина ТЗ 6.29),
    # а не только conflict_summary — иначе legacy-документы с расходящимися
    # сводкой и снимком показываются недостоверно
    check("S10.10. UI читает снимок позиций GET /as-built/{id}/items (серверная истина ТЗ 6.29)",
          "/as-built/${d.id}/items" in src and "AbItemSnapshot" in src, "")
    check("S10.11. abConflictEntries принимает снимок вторым аргументом (мердж без дублей)",
          "abConflictEntries(d.conflict_summary, abItems[d.id])" in src, "")
    # непрерывность W1-6: кнопка утверждения по-прежнему заперта на CHECKED
    check("S10.9. Утверждение по-прежнему только из CHECKED (d.status === \"CHECKED\" у asBuiltApprove)",
          'd.status === "CHECKED"' in src and "asBuiltApprove" in src
          and 'to_status: "APPROVED"' in src, "")


def scene_hygiene() -> None:
    print("\n=== S11. Гигиена ===")
    failed = db_rows(ISOLATED_DB, "SELECT count(*) FROM outbox_events WHERE status='FAILED'")[0][0]
    check("S11.1. Нет FAILED в outbox изолированного контура", failed == 0, f"failed={failed}")


def _run() -> int:
    _guard_isolation(ISOLATED_BASE, ISOLATED_DB)
    api = Api()
    api.http.base_url = ISOLATED_BASE
    register(api, f"{TAG.lower()}@c7-test.example", f"{TAG} Org A")
    # PKT-2/D-6 (Z-1): утверждение as-built CHECKED→APPROVED — execution.approve;
    # ключ выдаётся роли OWNER изолированной БД (реестр пополняет ветка PKT-7).
    from pkt_grants import grant
    grant(os.environ["MC_DB_PATH"], "OWNER", "execution.submit", "execution.approve")
    project, eq = scene_setup(api)
    docs = scene_missing_changed_matched(api, project, eq)
    scene_machine_and_bypass(api, docs, project)
    scene_tenant(api, docs)
    scene_summary_shapes(api, docs)
    scene_ui_structure()
    scene_hygiene()

    print(f"\n{'=' * 74}")
    print(f"ИТОГО C-7 (as-built: сверка, согласование, ворота акта): {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASSED")
    if failures:
        print("ПРОВАЛЫ:")
        for f in failures:
            print(f"  - {f}")
        return 1
    return 0


def main() -> int:
    global ISOLATED_BASE, ISOLATED_DB
    if STANDALONE:
        with isolated_backend() as mc:
            ISOLATED_BASE = mc.base
            ISOLATED_DB = mc.db_path
            return _run()
    ISOLATED_BASE = MC_BASE
    ISOLATED_DB = MC_DB
    return _run()


if __name__ == "__main__":
    raise SystemExit(main())
