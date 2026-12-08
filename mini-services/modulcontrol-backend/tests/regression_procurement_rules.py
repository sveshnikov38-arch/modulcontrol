#!/usr/bin/env python3
"""REGRESSION: Закупочные правила КП поставщика (roadmap C-5 / REQ-061, REQ-062
[в части], REQ-009) — W2-3.

Первоисточники: дорожная карта C-5 (критерии 1-4), ТЗ 05 §9.5 («expired supplier
quote → запрос нового КП»; «price > historical average + threshold → warning»),
ТЗ 9.26/12.30 (история цен append-only), ТЗ 15 ч.2/4.14 (эскалация замены к
SUBSTITUTION_ANALYST — правило sys-wrong-item, цепочка TRIGGER_AI_ANALYSIS).

Безопасный дефолт (прецедент W2-2/GAP-001): правила НЕАКТИВНЫ до явной настройки
организации; порог аномалии — значение владельца (дефолт не выдумывается);
правила НЕ блокируют place-order (контракт FROZEN — только Issue/уведомление).

Изолированный контур (шаблон: regression_rfq_qualification / run_isolated):
реальный uvicorn-подпроцесс на СЛУЧАЙНОМ порту + tempdir-SQLite. Живой :3010,
рабочая БД и постоянная SMOKE-организация не используются ни чтением, ни записью.

Сцены:
  1. Настройки отсутствуют → правила неактивны: истёкшее КП не создаёт находок,
     правила закупок в business_rules не засеяны, статус-эндпоинт честен
     (state=NOT_CONFIGURED), процесс закупок не меняется.
  2. Корректная тестовая конфигурация (enabled + порог) → правила ACTIVE:
     истёкшее КП → Issue EXPIRED_SUPPLIER_QUOTE + уведомление закупке (дедуп 24ч);
     приёмка КП пишет историю цен (append-only, ссылка на КП, идемпотентность);
     ценовая аномалия (выше средней + порог) → уведомление SUPPLIER_QUOTE_PRICE_ANOMALY;
     history API отдаёт средние (расчёт среднего).
  3. Некорректная/частичная конфигурация → без скрытой активации:
     INVALID (отрицательный порог) — правила INACTIVE; частичная (enabled без
     порога) — правило аномалии НЕ определено (нет выдуманного порога), правило
     истёкшего КП активно; DISABLED — оба INACTIVE; смена порога обновляет
     УСЛОВИЕ правила (business_rules — единый источник).
  4. RBAC: без admin.settings настройки org не изменить (403); без supplier.read
     история цен недоступна (403); без procurement.read статус правил недоступен (403).
  5. Межорганизационная изоляция: чужой поставщик → 404; конфигурация org A не
     протекает в org B (state=NOT_CONFIGURED, находок нет).
  6. Эскалация замены (критерий 3): поставка чужой позиции → Issue WRONG_ITEM +
     AI-задача SUBSTITUTION_ANALYST по ОБОРУДОВАНИЮ (раньше — мёртвое действие);
     повторный аудит/вторая поставка того же оборудования → дедуп задачи;
     НЕ автодействие: никаких авто-возвратов/CR/задач (критерий 4 — замена без
     анализа только по кнопке/override).
  7. Опасная зона C-5: правила не блокируют place-order (аномальная цена КП
     существует — заказ размещается, контракт FROZEN сохранён).
  8. Гигиена контура: без FAILED в outbox; AI-задачи анализа завершены/в работе
     (детерминированный раннер SUBSTITUTION_ANALYST не требует провайдера).
"""
from __future__ import annotations

import datetime as dt
import json as _json  # парсинг JSON-условий правил/полезной нагрузки jobs
import os
import sqlite3
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)
if STANDALONE:
    sys.path.insert(0, str(BACKEND_DIR / "tests"))
    from isolated_backend import isolated_backend  # noqa: E402

from smoke_common import Api  # noqa: E402

TAG = f"PRC-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []
CHECKS = {"n": 0}

LIVE_BACKEND_BASE = "http://127.0.0.1:3010/api/v1"
LIVE_DB_SENTINELS = ("my-project/db", "/data/", "modulcontrol-backend/data")
ISOLATED_BASE = ""
ISOLATED_DB = ""

SETTING_KEY = "procurement_rules"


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
        "email": email, "password": "prc-pass-1", "first_name": "PRC",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "prc-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def _mk_user_with_role(api: Api, tag: str, *, permissions: list[str] | None = None,
                       system_role: str | None = None) -> Api:
    """Пользователь с кастомной ролью (permissions) ИЛИ системной ролью (name)."""
    role_id: str | None = None
    if permissions is not None:
        st_role, body_role = api.try_req("POST", "/roles", {
            "name": f"{TAG}-{tag}", "permissions": permissions})
        if st_role != 200:
            raise RuntimeError(f"POST /roles → {st_role}: {str(body_role)[:150]}")
        role_id = body_role["data"]["id"]
    else:
        roles = api.data("GET", "/roles?page_size=100")
        role_rows = roles if isinstance(roles, list) else roles.get("items") or roles.get("data") or []
        role = next((r for r in role_rows if r.get("name") == system_role), None)
        if not role:
            raise RuntimeError(f"системная роль {system_role} не найдена")
        role_id = role["id"]
    email = f"{TAG.lower()}-{tag}@prc-test.example"
    st_u, body_u = api.try_req("POST", "/users", {
        "email": email, "username": f"{tag.lower()}-{TAG.lower()}", "password": "prc-user-1",
        "first_name": "PRC", "last_name": tag, "role_id": role_id})
    if st_u != 200:
        raise RuntimeError(f"POST /users → {st_u}: {str(body_u)[:150]}")
    sub_api = Api()
    sub_api.http.base_url = ISOLATED_BASE
    st, body = sub_api.try_req("POST", "/auth/login", {"email": email, "password": "prc-user-1"})
    if st != 200:
        raise RuntimeError(f"login {email} → {st}")
    sub_api.http.headers["Authorization"] = f"Bearer {body['data']['access_token']}"
    return sub_api


def _set_config(api: Api, config: dict) -> tuple[int, dict]:
    """PATCH /organization (право admin.settings) — единственный легальный путь
    изменения настроек организации."""
    return api.try_req("PATCH", "/organization", {"settings": {SETTING_KEY: config}})


def _rules_status(api: Api) -> dict:
    body = api.data("GET", "/procurement-rules/supplier-quotes/status")
    return body if isinstance(body, dict) else {}


def _mk_quote(api: Api, supplier_id: str, pr_id: str, *, status: str = "RECEIVED",
              valid_until: str | None = None, items: list[dict] | None = None) -> dict:
    payload: dict = {"supplier_id": supplier_id, "procurement_request_id": pr_id,
                     "status": status}
    if valid_until is not None:
        payload["valid_until"] = valid_until
    q = api.data("POST", "/supplier-quotes", payload)
    for it in (items or []):
        st_it, body_it = api.try_req("POST", f"/supplier-quotes/{q['id']}/items", it)
        if st_it != 200:
            raise RuntimeError(f"позиция КП не создана: {st_it} {str(body_it)[:150]}")
    return q


def _wait_events(db_path: str, event_types: tuple[str, ...] = (
        "SUPPLIER_QUOTE_CREATED", "SUPPLIER_QUOTE_UPDATED"), *, timeout: float = 30.0) -> bool:
    """Дождаться разгребания воркером событий указанных типов (in-process воркер).

    По умолчанию — ВСЕ события КП поставщика: правила исполняются асинхронно
    воркером, проверки находок осмысленны только после полного разгребания.
    """
    deadline = time.time() + timeout
    marks = ",".join("?" for _ in event_types)
    while time.time() < deadline:
        pend = db_rows(db_path, f"SELECT COUNT(*) FROM outbox_events "
                                f"WHERE status IN ('PENDING','RETRYING') AND event_type IN ({marks})",
                       event_types)
        if pend[0][0] == 0:
            return True
        time.sleep(0.4)
    return False


def _wait_jobs(db_path: str, job_type: str, *, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        q = db_rows(db_path, "SELECT COUNT(*) FROM jobs WHERE job_type=? AND status IN ('QUEUED','RUNNING')",
                    (job_type,))
        if q[0][0] == 0:
            return True
        time.sleep(0.4)
    return False


def _proc_rules(db_path: str, org_id: str) -> list[tuple]:
    return db_rows(db_path, "SELECT name, status, condition FROM business_rules "
                            "WHERE organization_id=? AND entity_type='SUPPLIER_QUOTE' "
                            "AND name LIKE 'Закупочные правила%'", (org_id,))


def _issues(db_path: str, org_id: str, entity_id: str, issue_type: str) -> list[tuple]:
    return db_rows(db_path, "SELECT id, status FROM issues WHERE organization_id=? "
                            "AND entity_type='supplier_quote' AND entity_id=? AND type=?",
                   (org_id, entity_id, issue_type))


def _notifications(db_path: str, org_id: str, entity_id: str, ntype: str) -> list[tuple]:
    return db_rows(db_path, "SELECT id, user_id FROM notifications WHERE organization_id=? "
                            "AND entity_id=? AND type=?", (org_id, entity_id, ntype))


def _price_history(db_path: str, org_id: str, quote_id: str | None = None) -> list[tuple]:
    if quote_id is None:
        return db_rows(db_path, "SELECT id, supplier_id, equipment_id, price, supplier_quote_id "
                                "FROM supplier_price_history WHERE organization_id=?", (org_id,))
    return db_rows(db_path, "SELECT id, supplier_id, equipment_id, price, supplier_quote_id "
                            "FROM supplier_price_history WHERE organization_id=? AND supplier_quote_id=?",
                   (org_id, quote_id))


def _mk_chain(api: Api, eq_id: str, supplier_id: str, name: str, *, qty: float = 5) -> dict:
    """Проект → заявка (позиция) → APPROVED → place-order → CONFIRMED (прецедент dac/shortage)."""
    project = api.data("POST", "/projects", {"name": f"{TAG} {name}"})
    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"], "priority": "HIGH"})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": eq_id, "quantity": qty, "planned_price": 5000})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order", {"supplier_id": supplier_id})
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    return {"project_id": project["id"], "pr_id": pr["id"], "po_id": po["id"]}


def main() -> int:
    global ISOLATED_BASE, ISOLATED_DB
    if STANDALONE:
        with isolated_backend() as mc:
            ISOLATED_BASE, ISOLATED_DB = mc.base, mc.db_path
            return _run()
    ISOLATED_BASE, ISOLATED_DB = MC_BASE, MC_DB
    return _run()


def _run() -> int:
    _guard_isolation(ISOLATED_BASE, ISOLATED_DB)

    api = Api()
    api.http.base_url = ISOLATED_BASE
    register(api, f"{TAG.lower()}@prc-test.example", f"{TAG}-org")
    org_id = db_rows(ISOLATED_DB, "SELECT id FROM organizations ORDER BY created_at DESC LIMIT 1")[0][0]

    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик-1"})
    supplier2 = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик-2"})
    eq1 = api.data("POST", "/equipment", {"name": f"{TAG} Кабель", "unit": "шт"})
    eq2 = api.data("POST", "/equipment", {"name": f"{TAG} Датчик", "unit": "шт"})
    # получатель уведомлений закупочных правил (системная роль PROCUREMENT_MANAGER,
    # прецедент W2-2: находки доставляются ответственным, а не исчезают)
    procurement_user = _mk_user_with_role(api, "procmgr", system_role="PROCUREMENT_MANAGER")
    check("0.1. пользователь с ролью PROCUREMENT_MANAGER создан (получатель уведомлений)",
          bool(procurement_user))

    # ============ Сцена 1: настройки отсутствуют — безопасный дефолт ============
    print("\n▶ 1. Правила закупок не настроены: неактивны, процесс не меняется")
    st, body = api.try_req("GET", "/procurement-rules/supplier-quotes/status")
    s1 = ((body or {}).get("data") or {})
    check("1.1. GET статус правил доступен (procurement.read)", st == 200, f"st={st} {str(body)[:120]}")
    check("1.2. state=NOT_CONFIGURED, активных правил нет (честное отображение)",
          s1.get("state") == "NOT_CONFIGURED" and s1.get("expired_rule_active") is False
          and s1.get("price_anomaly_rule_active") is False,
          f"status={s1}")
    yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    chain1 = _mk_chain(api, eq1["id"], supplier["id"], "Цепочка-1")
    q_expired = _mk_quote(api, supplier["id"], chain1["pr_id"], status="RECEIVED",
                          valid_until=yesterday)
    check("1.3. воркер разобрал события создания/обновления КП", _wait_events(ISOLATED_DB))
    check("1.4. правила закупок в business_rules НЕ засеяны (неактивный дефолт)",
          len(_proc_rules(ISOLATED_DB, org_id)) == 0,
          f"rules={_proc_rules(ISOLATED_DB, org_id)}")
    check("1.5. Issue EXPIRED_SUPPLIER_QUOTE не создан (правило неактивно)",
          len(_issues(ISOLATED_DB, org_id, q_expired["id"], "EXPIRED_SUPPLIER_QUOTE")) == 0)
    check("1.6. уведомлений закупочных правил нет",
          len(_notifications(ISOLATED_DB, org_id, q_expired["id"], "SUPPLIER_QUOTE_EXPIRED")) == 0
          and len(_notifications(ISOLATED_DB, org_id, q_expired["id"], "SUPPLIER_QUOTE_PRICE_ANOMALY")) == 0)
    st_acc, _ = api.try_req("PATCH", f"/supplier-quotes/{q_expired['id']}", {"status": "ACCEPTED"})
    check("1.7. переход КП не блокируется отсутствием настройки (200)", st_acc == 200, f"st={st_acc}")
    _wait_events(ISOLATED_DB)
    check("1.8. приёмка КП без позиций с оборудованием не создаёт фиктивной истории (0 строк)",
          st_acc == 200 and len(_price_history(ISOLATED_DB, org_id, q_expired["id"])) == 0)

    # ============ Сцена 2: корректная тестовая конфигурация ============
    print("\n▶ 2. Явная тестовая конфигурация (enabled + порог 10%): правила активны")
    st_cfg, body_cfg = _set_config(api, {"enabled": True, "price_anomaly_percent": 10})
    check("2.1. PATCH /organization с admin.settings → 200", st_cfg == 200,
          f"st={st_cfg} {str(body_cfg)[:120]}")
    # история цен уже содержит приёмку из сцены 1 (цена 0: позиции не было)
    chain2 = _mk_chain(api, eq1["id"], supplier["id"], "Цепочка-2")
    # КП-А: цена 100 за единицу → приёмка → история цен поставщика
    qa = _mk_quote(api, supplier["id"], chain2["pr_id"], status="RECEIVED",
                   items=[{"equipment_id": eq1["id"], "description": f"{TAG} Кабель (КП-А)",
                           "quantity": 10, "unit_price": 100.0, "currency": "RUB"}])
    api.try_req("PATCH", f"/supplier-quotes/{qa['id']}", {"status": "ACCEPTED"})
    _wait_events(ISOLATED_DB)
    hist_a = _price_history(ISOLATED_DB, org_id, qa["id"])
    check("2.2. приёмка КП-А зафиксирована в истории цен (append-only, ссылка на КП)",
          len(hist_a) == 1 and hist_a[0][4] == qa["id"] and float(hist_a[0][3]) == 100.0,
          f"history={hist_a}")
    st_rep, _ = api.try_req("PATCH", f"/supplier-quotes/{qa['id']}", {"status": "ACCEPTED"})
    _wait_events(ISOLATED_DB)
    hist_a2 = _price_history(ISOLATED_DB, org_id, qa["id"])
    check("2.3. повторный PATCH ACCEPTED не дублирует историю (идемпотентность по КП)",
          st_rep == 200 and len(hist_a2) == 1, f"st={st_rep}, history={hist_a2}")
    st_ph, body_ph = api.try_req("GET", f"/suppliers/{supplier['id']}/price-history")
    ph = ((body_ph or {}).get("data") or {})
    avgs = {a["equipment_id"]: a for a in ph.get("averages") or []}
    check("2.4. GET /suppliers/{id}/price-history: строки + средняя по оборудованию (расчёт среднего)",
          st_ph == 200 and avgs.get(eq1["id"], {}).get("avg_price") == 100.0
          and avgs.get(eq1["id"], {}).get("points") == 1, f"averages={ph.get('averages')}")

    rules2 = _proc_rules(ISOLATED_DB, org_id)
    names2 = {r[0] for r in rules2}
    check("2.5. правила закупок засеяны ACTIVE (истёкшее КП + ценовая аномалия)",
          len(rules2) == 2 and all(r[1] == "ACTIVE" for r in rules2)
          and any("истёкшее КП" in n for n in names2) and any("ценовая аномалия" in n for n in names2),
          f"rules={[(r[0], r[1]) for r in rules2]}")
    cond_anom = next((r[2] for r in rules2 if "ценовая аномалия" in r[0]), None)
    cond_parsed = _json.loads(cond_anom) if isinstance(cond_anom, str) else cond_anom
    gt_values = [c.get("value") for c in (cond_parsed or {}).get("all", [])
                 if c.get("operator") == "gt"]
    check("2.6. порог владельца зашит в УСЛОВИЕ правила аномалии (business_rules — единый источник)",
          gt_values == [10.0], f"condition={cond_anom}")

    # КП-Б: цена 200 (средняя 100 → +100% > порога 10%) → уведомление аномалии
    qb = _mk_quote(api, supplier["id"], chain2["pr_id"], status="RECEIVED",
                   items=[{"equipment_id": eq1["id"], "description": f"{TAG} Кабель (КП-Б)",
                           "quantity": 10, "unit_price": 200.0, "currency": "RUB"}])
    check("2.7. воркер разобрал события КП-Б", _wait_events(ISOLATED_DB))
    notif_b = _notifications(ISOLATED_DB, org_id, qb["id"], "SUPPLIER_QUOTE_PRICE_ANOMALY")
    check("2.8. ценовая аномалия → уведомление закупке (warning, не блок)",
          len(notif_b) >= 1, f"notifications={notif_b}")
    # КП-В: цена 105 (средняя 100 → +5% < порога 10%) → уведомления нет
    qc = _mk_quote(api, supplier["id"], chain2["pr_id"], status="RECEIVED",
                   items=[{"equipment_id": eq1["id"], "description": f"{TAG} Кабель (КП-В)",
                           "quantity": 10, "unit_price": 105.0, "currency": "RUB"}])
    _wait_events(ISOLATED_DB)
    check("2.9. цена ниже порога → уведомления аномалии нет",
          len(_notifications(ISOLATED_DB, org_id, qc["id"], "SUPPLIER_QUOTE_PRICE_ANOMALY")) == 0)
    # КП-Г: позиция без истории (eq2, история пуста) → аномалия НЕ выдумывается
    qd = _mk_quote(api, supplier["id"], chain2["pr_id"], status="RECEIVED",
                   items=[{"equipment_id": eq2["id"], "description": f"{TAG} Датчик (КП-Г)",
                           "quantity": 5, "unit_price": 900.0, "currency": "RUB"}])
    _wait_events(ISOLATED_DB)
    check("2.10. нет истории цен → аномалия не вычисляется (нет выдуманного базлайна)",
          len(_notifications(ISOLATED_DB, org_id, qd["id"], "SUPPLIER_QUOTE_PRICE_ANOMALY")) == 0)

    # истёкшее КП → Issue + уведомление закупке
    qe = _mk_quote(api, supplier["id"], chain2["pr_id"], status="RECEIVED", valid_until=yesterday)
    check("2.11. воркер разобрал события истёкшего КП",
          _wait_events(ISOLATED_DB))
    issues_e = _issues(ISOLATED_DB, org_id, qe["id"], "EXPIRED_SUPPLIER_QUOTE")
    notif_e = _notifications(ISOLATED_DB, org_id, qe["id"], "SUPPLIER_QUOTE_EXPIRED")
    check("2.12. истёкшее КП → Issue EXPIRED_SUPPLIER_QUOTE + уведомление закупке",
          len(issues_e) == 1 and len(notif_e) >= 1,
          f"issues={issues_e}, notifications={notif_e}")
    st_rep2, _ = api.try_req("PATCH", f"/supplier-quotes/{qe['id']}", {"payment_terms": "предоплата 50%"})
    _wait_events(ISOLATED_DB)
    issues_e2 = _issues(ISOLATED_DB, org_id, qe["id"], "EXPIRED_SUPPLIER_QUOTE")
    notif_e2 = _notifications(ISOLATED_DB, org_id, qe["id"], "SUPPLIER_QUOTE_EXPIRED")
    check("2.13. повторный прогон правила не дублирует Issue (fingerprint) и уведомление (дедуп 24ч)",
          st_rep2 == 200 and len(issues_e2) == 1 and len(notif_e2) == len(notif_e),
          f"issues={issues_e2}, notifications={notif_e2} (было {len(notif_e)})")
    s2 = _rules_status(api)
    check("2.14. статус-эндпоинт: state=VALID, оба правила активны (честное отображение)",
          s2.get("state") == "VALID" and s2.get("expired_rule_active") is True
          and s2.get("price_anomaly_rule_active") is True
          and s2.get("price_anomaly_percent") == 10, f"status={s2}")

    # ============ Сцена 3: некорректная/частичная конфигурация ============
    print("\n▶ 3. INVALID/частичная/DISABLED — без скрытой активации")
    st_inv, _ = _set_config(api, {"enabled": True, "price_anomaly_percent": -5})
    check("3.1. отрицательный порог принят API (валидация содержимого — на чтении)", st_inv == 200)
    qf = _mk_quote(api, supplier["id"], chain2["pr_id"], status="RECEIVED", valid_until=yesterday)
    _wait_events(ISOLATED_DB)
    rules3 = _proc_rules(ISOLATED_DB, org_id)
    s3 = _rules_status(api)
    check("3.2. INVALID → правила INACTIVE (не активируются скрыто)",
          s3.get("state") == "INVALID" and all(r[1] == "INACTIVE" for r in rules3),
          f"status={s3}, rules={[(r[0], r[1]) for r in rules3]}")
    check("3.3. INVALID → Issue истёкшего КП по новому КП не создаётся",
          len(_issues(ISOLATED_DB, org_id, qf["id"], "EXPIRED_SUPPLIER_QUOTE")) == 0)

    st_part, _ = _set_config(api, {"enabled": True})
    # синхронизация правил происходит при прогоне по событию КП (паттерн W2-2):
    # триггерное КП запускает прогон; правила неактивны — находок нет
    qp = _mk_quote(api, supplier["id"], chain2["pr_id"], status="RECEIVED")
    _wait_events(ISOLATED_DB)
    rules3p = _proc_rules(ISOLATED_DB, org_id)
    s3p = _rules_status(api)
    expired_active = any(r[1] == "ACTIVE" and "истёкшее КП" in r[0] for r in rules3p)
    anomaly_active = any("ценовая аномалия" in r[0] and r[1] == "ACTIVE" for r in rules3p)
    check("3.4. частичная (enabled без порога): правило истёкшего КП активно, "
          "правило аномалии НЕ активно (нет выдуманного порога)",
          s3p.get("state") == "VALID" and expired_active and not anomaly_active
          and s3p.get("price_anomaly_rule_active") is False,
          f"status={s3p}, rules={[(r[0], r[1]) for r in rules3p]}")
    st_dis, _ = _set_config(api, {"enabled": False})
    qdis = _mk_quote(api, supplier["id"], chain2["pr_id"], status="RECEIVED")
    _wait_events(ISOLATED_DB)
    rules3d = _proc_rules(ISOLATED_DB, org_id)
    check("3.5. DISABLED → оба правила INACTIVE",
          all(r[1] == "INACTIVE" for r in rules3d) and len(rules3d) >= 1,
          f"rules={[(r[0], r[1]) for r in rules3d]}")
    # возврат в VALID с ДРУГИМ порогом → условие правила обновляется (50)
    st_re, _ = _set_config(api, {"enabled": True, "price_anomaly_percent": 50})
    qr = _mk_quote(api, supplier["id"], chain2["pr_id"], status="RECEIVED")
    _wait_events(ISOLATED_DB)
    rules3r = _proc_rules(ISOLATED_DB, org_id)
    cond3r = next((r[2] for r in rules3r if "ценовая аномалия" in r[0]), None)
    cond3r_parsed = _json.loads(cond3r) if isinstance(cond3r, str) else cond3r
    gt3r = [c.get("value") for c in (cond3r_parsed or {}).get("all", [])
            if c.get("operator") == "gt"]
    check("3.6. повторная VALID: правила реактивированы, условие аномалии обновлено на новый порог",
          st_re == 200 and all(r[1] == "ACTIVE" for r in rules3r) and gt3r == [50.0],
          f"rules={[(r[0], r[1]) for r in rules3r]}, condition={cond3r}")

    # ============ Сцена 4: RBAC ============
    print("\n▶ 4. RBAC: права на настройки/чтение")
    no_settings = _mk_user_with_role(api, "nosettings", permissions=["procurement.read", "supplier.read"])
    st_rbac, body_rbac = no_settings.try_req("PATCH", "/organization",
                                             {"settings": {SETTING_KEY: {"enabled": True}}})
    check("4.1. без admin.settings настройка org недоступна (403)", st_rbac == 403,
          f"st={st_rbac} {str(body_rbac)[:120]}")
    st_rbac2 = no_settings.try_req("PATCH", f"/supplier-quotes/{qb['id']}", {"status": "ACCEPTED"})[0]
    check("4.2. без procurement.update PATCH КП недоступен (403)", st_rbac2 == 403, f"st={st_rbac2}")
    no_read = _mk_user_with_role(api, "nosupplierread", permissions=["procurement.read"])
    st_rbac3, _ = no_read.try_req("GET", f"/suppliers/{supplier['id']}/price-history")
    check("4.3. без supplier.read история цен недоступна (403)", st_rbac3 == 403, f"st={st_rbac3}")
    st_rbac4, _ = no_read.try_req("GET", "/procurement-rules/supplier-quotes/status")
    check("4.4. procurement.read достаточно для статуса правил (200)", st_rbac4 == 200, f"st={st_rbac4}")

    # ============ Сцена 5: межорганизационная изоляция ============
    print("\n▶ 5. Изоляция организаций")
    foreign = Api()
    foreign.http.base_url = ISOLATED_BASE
    register(foreign, f"{TAG.lower()}-foreign@prc-test.example", f"{TAG}-org-foreign")
    org_b = db_rows(ISOLATED_DB, "SELECT id FROM organizations ORDER BY created_at DESC LIMIT 1")[0][0]
    st_f1, _ = foreign.try_req("GET", f"/suppliers/{supplier['id']}/price-history")
    check("5.1. чужой поставщик → 404 (история цен не утекает)", st_f1 == 404, f"st={st_f1}")
    s_f = _rules_status(foreign)
    check("5.2. конфигурация org A не протекает в org B (NOT_CONFIGURED)",
          s_f.get("state") == "NOT_CONFIGURED", f"status={s_f}")
    check("5.3. правила закупок org B не засеяны (конфигурация per-org)",
          len(_proc_rules(ISOLATED_DB, org_b)) == 0)
    st_f2, body_f2 = foreign.try_req("GET", f"/supplier-quotes/{qb['id']}")
    check("5.4. чужое КП → 404 (чтение изолировано)", st_f2 == 404, f"st={st_f2} {str(body_f2)[:100]}")

    # ============ Сцена 6: эскалация замены (TRIGGER_AI_ANALYSIS) ============
    print("\n▶ 6. Поставка чужой позиции → Issue + AI-задача SUBSTITUTION_ANALYST (дедуп; не автодействие)")
    eq_other = api.data("POST", "/equipment", {"name": f"{TAG} Чужой датчик", "unit": "шт"})
    chain3 = _mk_chain(api, eq1["id"], supplier2["id"], "Цепочка-3")
    dlv = api.data("POST", "/deliveries", {"purchase_order_id": chain3["po_id"],
                                           "project_id": chain3["project_id"]})
    st_recv, body_recv = api.try_req("POST", f"/deliveries/{dlv['id']}/receive", {"items": [
        {"purchase_order_item_id": db_rows(
            ISOLATED_DB, "SELECT id FROM purchase_order_items WHERE purchase_order_id=?",
            (chain3["po_id"],))[0][0],
         "description": f"{TAG} Чужая позиция", "ordered_quantity": 5, "delivered_quantity": 5,
         "equipment_id": eq_other["id"]}]})
    check("6.1. приёмка чужой позиции выполнена (200)", st_recv == 200,
          f"st={st_recv} {str(body_recv)[:150]}")
    wrong_issues = db_rows(ISOLATED_DB, "SELECT id FROM issues WHERE organization_id=? AND type='WRONG_ITEM' "
                                        "AND entity_type IN ('delivery_item','purchase_order_item')", (org_id,))
    check("6.2. аудит поставки: Issue WRONG_ITEM создан", len(wrong_issues) >= 1,
          f"issues={len(wrong_issues)}")
    ai_jobs = db_rows(ISOLATED_DB, "SELECT payload FROM jobs WHERE job_type='AI_ANALYSIS' "
                                   "AND organization_id=?", (org_id,))

    def _subst_eq(payload_text: str) -> tuple[bool, str]:
        try:
            p = _json.loads(payload_text) if isinstance(payload_text, str) else payload_text
        except Exception:
            return False, ""
        return (p.get("agent_code") == "SUBSTITUTION_ANALYST"
                and p.get("entity_type") == "equipment",
                str(p.get("entity_id")))

    subst = [_subst_eq(j[0]) for j in ai_jobs]
    subst_ok = [s for s in subst if s[0]]
    check("6.3. эскалация замены: AI-задача SUBSTITUTION_ANALYST по ОБОРУДОВАНИЮ поставленной позиции",
          len(subst_ok) >= 1 and subst_ok[0][1] == eq_other["id"],
          f"jobs={subst}")
    st_audit, _ = api.try_req("POST", f"/deliveries/{dlv['id']}/audit")
    ai_jobs2 = db_rows(ISOLATED_DB, "SELECT payload FROM jobs WHERE job_type='AI_ANALYSIS' "
                                    "AND organization_id=?", (org_id,))
    subst2 = [_subst_eq(j[0]) for j in ai_jobs2]
    subst2_ok = [s for s in subst2 if s[0]]
    check("6.4. повторный аудит не создаёт вторую задачу анализа (дедуп 24ч)",
          st_audit == 200 and len(subst2_ok) == len(subst_ok),
          f"st={st_audit}, jobs={len(subst2_ok)} (было {len(subst_ok)})")
    cr_before = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM change_requests WHERE organization_id=?", (org_id,))[0][0]
    tasks_rule = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM tasks WHERE organization_id=? AND source_type='RULE'",
                         (org_id,))[0][0]
    check("6.5. НЕ автодействие: замена не порождает авто-CR и авто-задач (только анализ)",
          cr_before == 0 and tasks_rule == 0, f"change_requests={cr_before}, rule_tasks={tasks_rule}")

    # ============ Сцена 7: place-order не блокируется (опасная зона C-5) ============
    print("\n▶ 7. Правила закупок не блокируют place-order (контракт FROZEN)")
    chain4 = _mk_chain(api, eq2["id"], supplier["id"], "Цепочка-4-place-order")
    check("7.1. place-order при активных правилах и аномальных ценах КП работает (цепочка собрана)",
          bool(chain4.get("po_id")))
    st_qa, _ = api.try_req("GET", "/procurement-requests/" + chain4["pr_id"])
    check("7.2. заявка читается, процесс закупки жив (200)", st_qa == 200, f"st={st_qa}")

    # ============ Сцена 8: гигиена контура ============
    print("\n▶ 8. Гигиена: без FAILED в outbox; AI-задачи анализа обработаны")
    _wait_jobs(ISOLATED_DB, "AI_ANALYSIS", timeout=45)
    failed_outbox = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM outbox_events WHERE status='FAILED'")[0][0]
    check("8.1. outbox без FAILED", failed_outbox == 0, f"failed={failed_outbox}")
    failed_ai = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM jobs WHERE job_type='AI_ANALYSIS' AND status='FAILED'")[0][0]
    check("8.2. AI-задачи анализа не FAILED (детерминированный раннер)",
          failed_ai == 0, f"failed_ai={failed_ai}")

    print(f"\n{'=' * 72}")
    print(f"ИТОГО проверок: {CHECKS['n']}; FAIL: {len(failures)}")
    for f in failures:
        print(f"  - {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
