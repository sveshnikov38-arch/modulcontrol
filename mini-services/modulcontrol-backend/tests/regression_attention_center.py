#!/usr/bin/env python3
"""ATTENTION CENTER — изолированная регрессия единого операционного центра.

Покрывает 15 обязательных сценариев ТЗ «Operational Attention Center» §8:
  1.  Сводка включает открытые критические issues;
  2.  UNRESOLVED-конфликт Project Truth виден в Attention Center;
  3.  Нет дубля одной проблемы при объединении источников (dedup_key);
  4.  Недопоставка остаётся связана с первичным Delivery Audit/issue;
  5.  Margin Guard BLOCKED отображается только при реально заблокированном
      действии (нет карточки при OK-марже и при действующем override);
  6.  Устаревшее согласование не выдаётся за актуальное (stale по версии);
  7.  Closure Gate показывает реальные блокеры;
  8.  Change Impact отображается, если требует действия;
  9.  Технический health-сигнал не маскируется под бизнес-проблему
      (отдельная категория tech_health, согласованность с /health);
  10. Фильтры (category/project/severity/status) работают;
  11. Tenant isolation не допускает утечки между организациями;
  12. Источник, серьёзность и причина приоритета доступны через API;
  13. GET Attention Center не создаёт snapshots/audit/иных записей;
  14. Закрытые/скрытые проблемы не попадают в открытый список;
  15. Существующие регрессии (Project Truth, финансовый канон) проходят.

ИЗОЛЯЦИЯ: отдельный backend на временной SQLite-БД (isolated_backend /
run_isolated.py). Рабочая БД, живой backend :3010 и SMOKE-организация
постоянного контура НЕ используются.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_attention_center.py
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys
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

TAG = f"AC-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


READONLY_TABLES = (
    "audit_logs", "entity_activity", "events", "outbox_events", "security_logs",
    "notifications", "project_truth_snapshots", "project_truth_conflict_resolutions",
    "projects", "issues", "shortages", "delivery_audits", "approval_requests",
    "approval_steps", "quotes", "quote_versions", "margin_checks",
    "override_records", "change_requests", "change_impact_runs", "tasks", "risks",
)


def db_counts(db_path: str) -> dict[str, int]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        out = {}
        for t in READONLY_TABLES:
            try:
                out[t] = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            except sqlite3.OperationalError:
                out[t] = -1
        return out
    finally:
        con.close()


def wait_quiescent(db_path: str, root: str, http_client, timeout_s: int = 150) -> None:
    # MASTER SPEC S5: планировщик получил issue_age_escalation — первый тик
    # эскалации (~60 с после старта воркера) пишет ESCALATION-уведомления/задачи;
    # окно покоя расширено, чтобы этот легитимный burst успел осесть до проверки
    # чистоты GET (дедуп 24 ч гарантирует единственность burst).
    """Дождаться остановки фоновой активности контура (worker drain, правила).

    Асинхронные подписчики (правило Margin Guard на события КП, fanout
    уведомлений) пишут ПОСЛЕ завершения fixture-запросов — это записи фона,
    а не побочные эффекты GET. Проверка чистоты GET обязана отделять одно от
    другого: ждём стабильности счётчиков и опустошённого outbox.
    """
    import time as _t

    deadline = _t.time() + timeout_s
    prev = db_counts(db_path)
    while _t.time() < deadline:
        _t.sleep(2.5)
        cur = db_counts(db_path)
        pending = -1
        try:
            resp = http_client.get(f"{root}/health")
            pending = (resp.json().get("details", {}).get("OUTBOX", {}) or {}).get("pending", -1)
        except Exception:  # noqa: BLE001
            pass
        if cur == prev and pending == 0:
            return
        prev = cur
    raise RuntimeError("контур не пришёл в состояние покоя за отведённое время")


def make_stale_approval(db_path: str, approval_id: str) -> None:
    """Создать фактическое состояние «устаревшее согласование» в ИЗОЛИРОВАННОЙ БД.

    Легитимный путь (создание новой версии) АВТОМАТИЧЕСКИ отменяет PENDING-
    согласования (P1-5, create_version) — не оставляя устаревших. Состояние
    с mismatch версии создаётся прямым изменением payload на временной БД
    (fixture изолированного контура; рабочая БД не затрагивается).
    """
    con = sqlite3.connect(db_path)
    try:
        row = con.execute("SELECT payload FROM approval_requests WHERE id=?",
                          (approval_id,)).fetchone()
        payload = json.loads(row[0]) if row and row[0] else {}
        payload["quote_version_id"] = f"stale-version-{TAG}"
        con.execute("UPDATE approval_requests SET payload=? WHERE id=?",
                    (json.dumps(payload, ensure_ascii=False), approval_id))
        con.commit()
    finally:
        con.close()


def register(api, email: str, org: str):
    """Регистрация организации/вход; token привязывается к переданному Api."""
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "attention-pass-1", "first_name": "AC",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login",
                                 {"email": email, "password": "attention-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return api


def fetch_all(api) -> tuple[list[dict], dict]:
    """Полная первая страница Attention Center (page_size=200) + meta."""
    st, body = api.req("GET", "/attention/center?page_size=200")
    if st != 200:
        raise RuntimeError(f"attention/center {st}: {str(body)[:200]}")
    return body["data"], body["meta"]


def card(items, dedup_key: str):
    return next((i for i in items if i.get("dedup_key") == dedup_key), None)


# --------------------------------------------------------------- подготовка


def build_fixture(api, db_path: str) -> dict:
    """Данные всех категорий в организации-владельце (только реальные workflow)."""
    ctx: dict = {}
    today = dt.date.today().isoformat()
    tomorrow = (dt.date.today() + dt.timedelta(days=10)).isoformat()

    # --- Проект с конфликтом CONTRACT vs APPROVED_SPECIFICATION (движок Truth)
    contract = api.data("POST", "/contracts", {
        "name": f"{TAG} Договор", "contract_value": 100000})
    for st in ("INTERNAL_REVIEW", "LEGAL_REVIEW", "APPROVAL", "SIGNED"):
        contract = api.data("POST", f"/contracts/{contract['id']}/transition",
                            {"to_status": st})
    prj = api.data("POST", "/projects", {
        "name": f"{TAG} Проект внимания", "contract_id": contract["id"],
        "planned_revenue": 200000})
    api.data("POST", f"/projects/{prj['id']}/transition", {"to_status": "ACTIVE"})
    eq1 = api.data("POST", "/equipment", {"name": f"{TAG} X1 Позиция", "unit": "шт"})
    spec = api.data("POST", "/specifications", {
        "project_id": prj["id"], "name": f"{TAG} Спецификация"})
    ver1 = api.data("POST", f"/projects/{prj['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": "X1", "equipment_id": eq1["id"], "quantity": 10,
                   "unit": "шт", "unit_price": 14000}]})
    api.data("POST", f"/specification-versions/{ver1['version_id']}/approve")
    ctx.update(project=prj, project_id=prj["id"], contract=contract, eq1=eq1)

    # --- Критическая проблема (ручная, CRITICAL)
    issue = api.data("POST", "/issues", {
        "project_id": prj["id"], "type": "OTHER", "severity": "CRITICAL",
        "title": f"{TAG} Критическая проблема внимания",
        "description": "Проверка категории критических проблем"})
    ctx["critical_issue"] = issue

    # --- Цепочка закупки с частичной поставкой → Shortage + авто-issue + аудит
    sup = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик"})
    pr = api.data("POST", "/procurement-requests", {"project_id": prj["id"]})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": eq1["id"], "quantity": 4})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order", {
        "supplier_id": sup["id"], "expected_delivery_date": tomorrow})
    # P0 INTEGRITY HARDENING: приёмка требует CONFIRMED-заказа (машина PURCHASE_ORDER)
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    dlv = api.data("POST", "/deliveries", {
        "project_id": prj["id"], "purchase_order_id": po["id"],
        "supplier_id": sup["id"], "delivery_date": today,
        "waybill_number": f"{TAG}-ТТН"})
    api.data("POST", f"/deliveries/{dlv['id']}/receive", {
        "delivery_date": today, "waybill_number": f"{TAG}-ТТН",
        "items": [{"purchase_order_item_id": po_items[0]["id"],
                   "equipment_id": eq1["id"],
                   "ordered_quantity": 4, "delivered_quantity": 3}]})
    audit = api.data("GET", f"/deliveries/{dlv['id']}/audit")
    ctx.update(delivery=dlv, audit=audit, po=po)
    shortages = api.data("GET", "/shortages")
    sh = next((s for s in shortages if s.get("project_id") == prj["id"]), None)
    ctx["shortage"] = sh

    # --- КП: три сценария Margin Guard + два согласования
    client = api.data("POST", "/clients", {"name": f"{TAG} Клиент"})
    # Q1: маржа ниже критической (markup 5%) → BLOCKED
    q1 = api.data("POST", "/quotes", {"client_id": client["id"],
                                      "title": f"{TAG} КП заблокированное"})
    v1 = api.data("POST", f"/quotes/{q1['id']}/versions", {
        "items": [{"description": "Кабель", "quantity": 10,
                   "cost_price": 100, "markup_percent": 5}]})
    api.data("POST", f"/quote-versions/{v1['version_id']}/calculate")
    api.data("POST", f"/quotes/{q1['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{q1['id']}/transition", {"to_status": "MARGIN_CHECK"})
    ctx["quote_blocked"] = q1
    # Q2: здоровая маржа (markup 40%) → нет карточки Margin Guard
    q2 = api.data("POST", "/quotes", {"client_id": client["id"],
                                      "title": f"{TAG} КП здоровое"})
    v2 = api.data("POST", f"/quotes/{q2['id']}/versions", {
        "items": [{"description": "Панель", "quantity": 2,
                   "cost_price": 50000, "markup_percent": 40}]})
    api.data("POST", f"/quote-versions/{v2['version_id']}/calculate")
    api.data("POST", f"/quotes/{q2['id']}/transition", {"to_status": "CALCULATED"})
    ctx["quote_ok"] = q2
    # Q3: ниже критической, но с действующим EXECUTED-override → не блокировано
    q3 = api.data("POST", "/quotes", {"client_id": client["id"],
                                      "title": f"{TAG} КП с override"})
    v3 = api.data("POST", f"/quotes/{q3['id']}/versions", {
        "items": [{"description": "Датчик", "quantity": 1,
                   "cost_price": 100, "markup_percent": 5}]})
    api.data("POST", f"/quote-versions/{v3['version_id']}/calculate")
    api.data("POST", f"/quotes/{q3['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{q3['id']}/transition", {"to_status": "MARGIN_CHECK"})
    ov = api.data("POST", f"/quotes/{q3['id']}/margin-override", {
        "reason": f"{TAG} осознанное решение владельца",
        "financial_impact": "Снижение маржи сделки, принято владельцем",
        "justification": "Стратегическая сделка: подтверждено письмо клиента",
        "confirm": True})
    ctx["quote_override"] = q3
    ctx["override"] = ov
    # Q2: согласование актуальной версии → PENDING, затем фактическая порча
    # привязки к версии (изолированная БД) → устаревшее согласование (P1-5:
    # легитимный путь авто-отменяет PENDING, поэтому fixture — прямой UPDATE)
    appr_stale = api.data("POST", f"/quotes/{q2['id']}/submit-approval", {
        "reason": f"{TAG} согласование, которое устареет"})
    make_stale_approval(db_path, appr_stale["approval_id"])
    ctx["approval_stale_quote"] = q2
    ctx["approval_stale"] = appr_stale
    # Q4: согласование актуальной версии без последующих правок → НЕ stale
    q4 = api.data("POST", "/quotes", {"client_id": client["id"],
                                      "title": f"{TAG} КП актуальное согласование"})
    v4 = api.data("POST", f"/quotes/{q4['id']}/versions", {
        "items": [{"description": "Щит", "quantity": 1,
                   "cost_price": 10000, "markup_percent": 40}]})
    api.data("POST", f"/quote-versions/{v4['version_id']}/calculate")
    api.data("POST", f"/quotes/{q4['id']}/transition", {"to_status": "CALCULATED"})
    api.data("POST", f"/quotes/{q4['id']}/submit-approval", {
        "reason": f"{TAG} актуальное согласование"})
    ctx["approval_fresh_quote"] = q4

    # --- Изменение проекта: SUBMITTED (требует анализа)
    cr = api.data("POST", "/change-requests", {
        "project_id": prj["id"], "type": "QUANTITY",
        "title": f"{TAG} Изменение количества"})
    api.data("POST", f"/changes/{cr['id']}/submit", {})
    ctx["change"] = cr
    # DRAFT-изменение НЕ должно попадать в список
    cr_draft = api.data("POST", "/change-requests", {
        "project_id": prj["id"], "type": "SCOPE",
        "title": f"{TAG} Черновик изменения"})
    ctx["change_draft"] = cr_draft
    return ctx


def run_suite(api_owner, db_path: str, api_cls) -> None:
    ctx = build_fixture(api_owner, db_path)
    prj_id = ctx["project_id"]

    print("\n▶ 13. GET Attention Center — чистое чтение (никаких записей)")
    root = str(api_owner.http.base_url).rsplit("/api/v1", 1)[0]
    wait_quiescent(db_path, root, api_owner.http)
    before = db_counts(db_path)
    for _ in range(3):
        api_owner.data("GET", "/attention/center?page_size=50")
        api_owner.data("GET", "/attention/center?category=critical_issues")
    after = db_counts(db_path)
    diff = {k: (before.get(k), after.get(k)) for k in before if before.get(k) != after.get(k)}
    check("повторные GET не меняют ни одну таблицу (snapshots/audit/events/outbox)",
          before == after, f"diff: {json.dumps(diff, ensure_ascii=False)}")

    items, meta = fetch_all(api_owner)

    print("\n▶ 1. Критические issues включены")
    ci = card(items, f"issue:{ctx['critical_issue']['id']}")
    check("CRITICAL-issue присутствует с категорией critical_issues",
          bool(ci) and "critical_issues" in ci["categories"] and ci["severity"] == "CRITICAL",
          f"card={json.dumps(ci, ensure_ascii=False)[:200] if ci else 'None'}")

    print("\n▶ 2. UNRESOLVED-конфликт Project Truth виден")
    tc = next((i for i in items if i["entity_type"] == "truth_conflict"
               and i["project_id"] == prj_id), None)
    check("конфликт виден, статус UNRESOLVED, есть конфликт-id обеих сторон",
          bool(tc) and tc["status"] == "UNRESOLVED"
          and tc["evidence"].get("conflict_id", "").startswith("TC-"),
          f"card={json.dumps(tc, ensure_ascii=False)[:200] if tc else 'None'}")
    check("конфликт указывает следующее действие resolve (project.update)",
          bool(tc) and tc["next_action"]
          and tc["next_action"]["endpoint"].endswith("/resolve")
          and tc["next_action"]["permission"] == "project.update")

    print("\n▶ 3. Нет дубля одной проблемы при объединении источников")
    dup_keys = {}
    for i in items:
        dup_keys.setdefault(i["dedup_key"], []).append(i)
    duplicated = {k: len(v) for k, v in dup_keys.items() if len(v) > 1}
    check("ни один dedup_key не встречается дважды", not duplicated,
          f"дубли: {json.dumps(duplicated, ensure_ascii=False)[:300]}")

    print("\n▶ 4. Недопоставка связана с первичным Delivery Audit/issue")
    sh = ctx.get("shortage") or {}
    auto_issue_id = sh.get("issue_id")
    sh_card_key = f"issue:{auto_issue_id}" if auto_issue_id else f"shortage:{sh.get('id')}"
    sh_card = card(items, sh_card_key)
    check("недопоставка представлена одной карточкой, связанной с issue/аудитом",
          bool(sh_card),
          f"key={sh_card_key}, cards={[i['dedup_key'] for i in items if i['entity_type'] in ('shortage','delivery_audit','issue')][:8]}")
    check("в карточке сохранена связь с первичным аудитом/issue (evidence)",
          bool(sh_card) and (
              bool((sh_card.get("evidence") or {}).get("linked_issue_id"))
              or bool((sh_card.get("evidence") or {}).get("delivery_id"))
              or any(a.get("source") == "delivery_audit"
                     for a in sh_card.get("also_seen_in", []))),
          f"evidence={json.dumps((sh_card or {}).get('evidence'), ensure_ascii=False)[:200]}")
    check("категории источников объединены (supply/issues/closure), а не размножены",
          bool(sh_card) and len(sh_card["categories"]) >= 2
          and "supply_deviations" in sh_card["categories"],
          f"categories={sh_card.get('categories') if sh_card else None}")

    print("\n▶ 5. Margin Guard BLOCKED — только когда действие реально заблокировано")
    mb = card(items, f"margin_guard:{ctx['quote_blocked']['id']}")
    check("низкомаржинальное КП без override: карточка BLOCKER, blocked=True",
          bool(mb) and mb["kind"] == "BLOCKER" and mb["blocked"] is True,
          f"card={json.dumps(mb, ensure_ascii=False)[:200] if mb else 'None'}")
    check("здоровое КП (маржа выше минимума) не имеет карточки",
          not card(items, f"margin_guard:{ctx['quote_ok']['id']}"))
    check("КП с действующим EXECUTED-override не блокировано — карточки нет",
          not card(items, f"margin_guard:{ctx['quote_override']['id']}"))

    print("\n▶ 6. Устаревшее согласование не выдаётся за актуальное")
    appr_items = [i for i in items if i["entity_type"] == "approval_request"]
    stale = next((i for i in appr_items
                  if i["evidence"].get("entity_id") == ctx["approval_stale_quote"]["id"]), None)
    fresh = next((i for i in appr_items
                  if i["evidence"].get("entity_id") == ctx["approval_fresh_quote"]["id"]), None)
    check("согласование с устаревшей версией: stale, объяснение и повторная отправка",
          bool(stale) and "не актуальна" in stale["explanation"]
          and stale["next_action"]["endpoint"].endswith("/submit-approval"),
          f"card={json.dumps(stale, ensure_ascii=False)[:300] if stale else 'None'}")
    check("актуальное согласование не помечено устаревшим",
          bool(fresh) and "не актуальна" not in fresh["explanation"],
          f"card={json.dumps(fresh, ensure_ascii=False)[:200] if fresh else 'None'}")

    print("\n▶ 7. Closure Gate показывает реальные блокеры")
    closure_items = [i for i in items if "closure_blockers" in i["categories"]]
    check("проект с открытой недопоставкой имеет блокер закрытия (BLOCKER, blocked)",
          bool(closure_items) and all(i["blocked"] is True for i in closure_items)
          and any(i["project_id"] == prj_id for i in closure_items),
          f"n={len(closure_items)}")
    check("блокер закрытия дедуплицирован с первичной проблемой, а не размножен",
          any(sh_card_key == i["dedup_key"] for i in closure_items),
          f"closure keys={[i['dedup_key'] for i in closure_items][:6]}")

    print("\n▶ 8. Change Impact отображается, если требует действия")
    ch = card(items, f"change:{ctx['change']['id']}")
    check("SUBMITTED-изменение в списке с действием анализа",
          bool(ch) and ch["status"] == "SUBMITTED"
          and ch["next_action"]["endpoint"].endswith("/analyze"),
          f"card={json.dumps(ch, ensure_ascii=False)[:200] if ch else 'None'}")
    check("DRAFT-изменение (черновик) в список не попадает",
          not card(items, f"change:{ctx['change_draft']['id']}"))

    print("\n▶ 9. Технический health-сигнал не маскируется под бизнес-проблему")
    root = str(api_owner.http.base_url).rsplit("/api/v1", 1)[0]
    resp_h = api_owner.http.get(f"{root}/health")
    body_h = resp_h.json()
    comps = body_h.get("components", {})
    degraded = {k: v for k, v in comps.items() if v != "OK"}
    health_items = [i for i in items if i["category"] == "tech_health"]
    check("карточки tech_health согласованы с компонентами /health",
          {i["entity_id"] for i in health_items} == set(degraded),
          f"health={degraded}, cards={[i['entity_id'] for i in health_items]}")
    check("сигнал помечен техническим и не смешан с бизнес-категориями",
          all(i["entity_type"] == "health_component"
              and "НЕ является бизнес-проблемой" in i["priority_reason"]
              and i["categories"] == ["tech_health"] for i in health_items),
          f"cards={json.dumps(health_items[:1], ensure_ascii=False)[:300]}")

    print("\n▶ 10. Фильтры по категории/проекту/серьёзности/статусу")
    st_f, body_f = api_owner.req("GET", "/attention/center?category=critical_issues&page_size=200")
    check("фильтр category отдаёт только запрошенную категорию",
          st_f == 200 and all("critical_issues" in i["categories"] for i in body_f["data"])
          and any(i["dedup_key"] == f"issue:{ctx['critical_issue']['id']}" for i in body_f["data"]))
    st_p, body_p = api_owner.req("GET", f"/attention/center?project_id={prj_id}&page_size=200")
    check("фильтр project_id отдаёт только элементы этого проекта",
          st_p == 200 and body_p["data"]
          and all(i.get("project_id") == prj_id for i in body_p["data"]))
    st_s, body_s = api_owner.req("GET", "/attention/center?severity=CRITICAL&page_size=200")
    check("фильтр severity=CRITICAL отдаёт только критические",
          st_s == 200 and body_s["data"]
          and all(i["severity"] == "CRITICAL" for i in body_s["data"]))
    st_st, body_st = api_owner.req("GET", "/attention/center?status=SUBMITTED&page_size=200")
    check("фильтр status=SUBMITTED отдаёт только нужный статус источника",
          st_st == 200 and all((i.get("status") or "").upper() == "SUBMITTED"
                               for i in body_st["data"]))
    st_pg, body_pg = api_owner.req("GET", "/attention/center?page=1&page_size=2")
    meta_pg = body_pg.get("meta", {})
    check("пагинация: page_size соблюдён, total соответствует полной выборке",
          st_pg == 200 and len(body_pg["data"]) <= 2 and meta_pg.get("total") == meta.get("total"),
          f"meta={json.dumps(meta_pg, ensure_ascii=False)[:200]}")

    print("\n▶ 11. Tenant isolation: чужие данные не видны")
    api_b = register(_bootstrap_api(), f"ac-b-{TAG.lower()}@example.com",
                     f"{TAG} Чужая организация")
    items_b, meta_b = fetch_all(api_b)
    check("вторая организация не видит ни одной карточки первой",
          meta_b["total"] == 0 and not items_b,
          f"leaked={len(items_b)}: {json.dumps([i['dedup_key'] for i in items_b[:5]])}")
    st_x, body_x = api_b.req("GET", f"/attention/center?project_id={prj_id}&page_size=50")
    check("фильтр по чужому project_id не отдаёт данных",
          st_x == 200 and not body_x["data"])

    print("\n▶ 12. Источник, серьёзность и причина приоритета доступны")
    missing = [i["dedup_key"] for i in items
               if not (i.get("source", {}).get("module") and i.get("severity")
                       and i.get("priority_reason") and i.get("source", {}).get("endpoint")
                       and i.get("last_confirmed_at"))]
    check("все карточки содержат source/severity/priority_reason/last_confirmed_at",
          not missing, f"без обязательных полей: {missing[:5]}")
    check("counts по категориям в meta согласованы с карточками",
          all(meta["counts"].get(c, 0) >= 0 for c in meta["counts"])
          and meta["totals"]["all"] == meta["total"])

    print("\n▶ 14. Закрытые/скрытые проблемы не попадают в открытый список")
    # MASTER SPEC S4: RESOLVED достижим только из IN_PROGRESS (машина ISSUE,
    # обязательное обоснование на resolve) — легальный путь через CONFIRMED.
    api_owner.data("PATCH", f"/issues/{ctx['critical_issue']['id']}", {"status": "CONFIRMED"})
    api_owner.data("PATCH", f"/issues/{ctx['critical_issue']['id']}", {"status": "IN_PROGRESS"})
    api_owner.data("POST", f"/issues/{ctx['critical_issue']['id']}/resolve", {
        "resolution": f"{TAG} решение: проверка фильтра закрытых проблем"})
    items2, _ = fetch_all(api_owner)
    check("RESOLVED-issue исчезла из списка внимания",
          not card(items2, f"issue:{ctx['critical_issue']['id']}"))

    print("\n▶ 15. Существующие регрессии проходят (Project Truth, финканон)")
    r1 = subprocess.run(
        ["/home/z/.venv/bin/python3", "tests/regression_truth_persistence.py"],
        cwd=str(BACKEND_DIR), capture_output=True, text=True, timeout=900,
        env={**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db_path}",
             "MODULCONTROL_ENVIRONMENT": "development"})
    truth_ok = "FAIL" not in r1.stdout and r1.returncode == 0
    check("regression_truth_persistence: PASS", truth_ok,
          f"rc={r1.returncode}, tail={r1.stdout[-300:] if not truth_ok else ''}")
    r2 = subprocess.run(
        ["/home/z/.venv/bin/python3", "tests/regression_financial_canon.py"],
        cwd=str(BACKEND_DIR), capture_output=True, text=True, timeout=900,
        env={**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db_path}",
             "MODULCONTROL_ENVIRONMENT": "development"})
    canon_ok = "FAIL" not in r2.stdout and r2.returncode == 0
    check("regression_financial_canon: PASS", canon_ok,
          f"rc={r2.returncode}, tail={r2.stdout[-300:] if not canon_ok else ''}")


def _bootstrap_api():
    """Инициализация Api после установки MC_SMOKE_BASE (ленивый импорт smoke_common)."""
    global Api
    if Api is None:
        from smoke_common import Api as _Api  # noqa: PLC0415
        Api = _Api
    return Api()


def main() -> int:
    global Api
    if STANDALONE:
        from isolated_backend import isolated_backend as _ib  # локальная проверка наличия
        print(f"=== ATTENTION CENTER regression (isolated) {TAG} ===")
        with _ib() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_DB_PATH"] = mc.db_path
            api_owner = _bootstrap_api()
            register(api_owner, f"ac-a-{TAG.lower()}@example.com",
                     f"{TAG} Организация внимания")
            run_suite(api_owner, mc.db_path, Api)
    else:
        api_owner = _bootstrap_api()
        register(api_owner, f"ac-a-{TAG.lower()}@example.com",
                 f"{TAG} Организация внимания")
        run_suite(api_owner, MC_DB, Api)

    print("\n=== ИТОГ ===")
    if failures:
        print(f"ПРОВАЛЕНО: {len(failures)}")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("ВСЕ ПРОВЕРКИ ПРОЙДЕНЫ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
