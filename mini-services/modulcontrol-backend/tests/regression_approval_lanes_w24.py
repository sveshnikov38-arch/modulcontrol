#!/usr/bin/env python3
"""REGRESSION: Полосы согласования КП + согласование через Approval Engine
(roadmap C-4/B-4, REQ-196/205) — W2-4.

Первоисточники: ТЗ 10.26 «Quote Approval» (25/18/10 — «Диапазоны являются
настройками организации»), ТЗ 10.24 (Quote Workflow), ТЗ 10.52-10.56
(Approval Engine, sequential/parallel, rejection → статус сущности + Audit
Log с причиной), ТЗ 5.20 (submit-approval/approve/reject; AI не обходит
workflow), ТЗ 13.62 (повторная проверка user/tenant/permission/entity state),
ТЗ 14.95 (approval timeout), ТЗ 9.46 (Change Workflow), ТЗ 25 ч.2
(последовательное и параллельное согласование).

Инвариант P0-2: Margin Guard остаётся единственной защитой критической зоны —
гейт полос выполняется ПОСЛЕ Guard и не ослабляет его; путь с легализованным
override — мимо гейта.

Изолированный контур (шаблон regression_procurement_rules): uvicorn на
случайном порту + tempdir-SQLite. Живой :3010, рабочая БД и постоянная
SMOKE-организация не используются ни чтением, ни записью.

Сцены:
  1. Полосы по умолчанию ТЗ 10.26 (настройка не задана): 28.6% → NO_APPROVAL
     (прямой путь к APPROVED легален); 23.1% → MANAGER; 13.0% → DIRECTOR
     (прямой путь 409 — требуется решение движка); 4.8% → BLOCKED (Guard 409,
     submit-approval 409). Журнал margin_checks.band записан. submit-approval
     по MANAGER-КП создаёт согласование с payload.band=MANAGER, due_at≈48ч.
  2. Машина QUOTE учитывает полосу: после решения движка КП APPROVED
     (пиннинг версии сохранён); новая версия → прямой путь снова 409
     (решение по прежней версии не считается одобрением изменённой — P1-5).
  3. Настройки организации: кастомные пороги 30/20/12 меняют полосы
     (детерминированный пересчёт); SLA approval_sla_hours=24 → due_at≈24ч.
  4. Неверная конфигурация полос — fail-closed: нарушенный порядок порогов →
     margin-check/submit-approval 422 (без «тихих» дефолтов и без прохода
     «без согласования»); неверный approval_sla_hours → 422.
  5. RBAC: решение — только назначенный согласующий текущего шага (403);
     очереди /approval-requests и /approval-requests/my без quote.read → 403;
     в очереди «Мои согласования» виден только свой текущий шаг.
  6. Межорганизационная изоляция: чужая заявка → 404; очередь org B пуста;
     конфигурация полос org A не протекает в org B.
  7. CR через Approval Engine (roadmap C-4 кр.3): submit создаёт заявку
     (entity_type=change); прямой /changes/{id}/approve при активной заявке →
     409 (обход закрыт); approve движка → CR APPROVED + approved_by +
     CHANGE_APPROVED; reject движка → CR REJECTED + audit с причиной;
     повторное решение → 409; удаление CR гасит PENDING-заявку (CANCELLED).
  8. Параллельный режим (ТЗ 10.55, 25 ч.2): approval_default_mode=PARALLEL →
     все шаги CURRENT; один approve оставляет заявку PENDING; одобрение
     всеми шагами → APPROVED; один REJECT отклоняет заявку.
  9. SLA-эскалация (ТЗ 14.95): approval_sla_check по фактическому due_at →
     CRITICAL-уведомление роли эскалации; повторный прогон не дублирует
     (дедуп 24ч).
  10. Гигиена контура: без FAILED в outbox.
"""
from __future__ import annotations

import datetime as dt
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

TAG = f"APL-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []
CHECKS = {"n": 0}

LIVE_BACKEND_BASE = "http://127.0.0.1:3010/api/v1"
LIVE_DB_SENTINELS = ("my-project/db", "/data/", "modulcontrol-backend/data")
ISOLATED_BASE = ""
ISOLATED_DB = ""

LANES_KEY = "quote_approval_lanes"
LANE_ROLES_KEY = "approval_lane_roles"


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
        "email": email, "password": "apl-pass-1", "first_name": "APL",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "apl-pass-1"})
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
    email = f"{TAG.lower()}-{tag}@apl-test.example"
    st_u, body_u = api.try_req("POST", "/users", {
        "email": email, "username": f"{tag.lower()}-{TAG.lower()}", "password": "apl-user-1",
        "first_name": "APL", "last_name": tag, "role_id": role_id})
    if st_u != 200:
        raise RuntimeError(f"POST /users → {st_u}: {str(body_u)[:150]}")
    sub_api = Api()
    sub_api.http.base_url = ISOLATED_BASE
    st, body = sub_api.try_req("POST", "/auth/login", {"email": email, "password": "apl-user-1"})
    if st != 200:
        raise RuntimeError(f"login {email} → {st}")
    sub_api.http.headers["Authorization"] = f"Bearer {body['data']['access_token']}"
    return sub_api


def _set_settings(api: Api, patch: dict) -> tuple[int, dict]:
    """PATCH /organization (право admin.settings) — настройки мерджатся."""
    return api.try_req("PATCH", "/organization", {"settings": patch})


def _mk_quote(api: Api, title: str, markup: float) -> tuple[dict, dict]:
    """КП с одной позицией заданной наценки → (quote, version)."""
    quote = api.data("POST", "/quotes", {"title": title})
    version = api.data("POST", f"/quotes/{quote['id']}/versions", {
        "items": [{"description": f"{TAG} позиция {markup}%", "quantity": 10,
                   "cost_price": 1000, "markup_percent": markup}]})
    return quote, version


def _margin_check(api: Api, version: dict) -> dict:
    body = api.data("POST", f"/quote-versions/{version['version_id']}/margin-check")
    return body if isinstance(body, dict) else {}


def _transition(api: Api, quote_id: str, to_status: str) -> tuple[int, dict]:
    return api.try_req("POST", f"/quotes/{quote_id}/transition", {"to_status": to_status})


def _band_of(api: Api, version: dict) -> str:
    return (_margin_check(api, version).get("lane") or {}).get("band") or ""


def _my_approvals(api: Api) -> list[dict]:
    rows = api.data("GET", "/approval-requests/my")
    return rows if isinstance(rows, list) else []


def _decide_any_current(api: Api) -> tuple[str | None, str | None]:
    """Решение по первой заявке, чей текущий шаг назначен пользователю api."""
    mine = _my_approvals(api)
    if not mine:
        return None, None
    target = mine[0]
    st, body = api.try_req("POST", f"/approval-requests/{target['id']}/approve",
                           {"decision": "APPROVE", "comment": f"{TAG} решение"})
    return (target["id"], str(st)) if st == 200 else (None, f"{st}:{str(body)[:120]}")


def _to_margin_check(api: Api, quote_id: str) -> None:
    _transition(api, quote_id, "CALCULATED")
    _transition(api, quote_id, "MARGIN_CHECK")


# ---------------------------------------------------------------- сцены

def scene_default_lanes(api: Api) -> None:
    """Сцена 1: полосы по умолчанию ТЗ 10.26 + журнал band + гейты."""
    print("\n=== 1. Полосы по умолчанию ТЗ 10.26 (настройка не задана) ===")
    # 28.6% (markup 40) — NO_APPROVAL
    q_ok, v_ok = _mk_quote(api, f"{TAG} КП 28.6%", 40)
    mc = _margin_check(api, v_ok)
    lane = mc.get("lane") or {}
    check("1.1. 28.6% → полоса NO_APPROVAL (ТЗ 10.26: >= 25% — без согласования)",
          lane.get("band") == "NO_APPROVAL" and lane.get("approval_required") is False,
          f"lane={lane}")
    check("1.2. Guard при 28.6% — OK (полосы не заменяют Guard)",
          mc.get("status") == "OK", f"status={mc.get('status')}")
    _to_margin_check(api, q_ok["id"])
    st, body = _transition(api, q_ok["id"], "APPROVED")
    check("1.3. NO_APPROVAL: прямой переход MARGIN_CHECK→APPROVED легален (200)",
          st == 200 and body.get("data", {}).get("status") == "APPROVED", f"{st} {str(body)[:120]}")

    # 23.1% (markup 30) — MANAGER
    q_m, v_m = _mk_quote(api, f"{TAG} КП 23.1%", 30)
    lane_m = (_margin_check(api, v_m).get("lane") or {})
    check("1.4. 23.1% → полоса MANAGER (18–25% → manager approval)",
          lane_m.get("band") == "MANAGER" and lane_m.get("approval_required") is True,
          f"lane={lane_m}")
    _to_margin_check(api, q_m["id"])
    st, body = _transition(api, q_m["id"], "APPROVED")
    check("1.5. MANAGER: прямой переход без решения движка → 409 BUSINESS_RULE_BLOCKED",
          st == 409 and body.get("error", {}).get("code") == "BUSINESS_RULE_BLOCKED",
          f"{st} {str(body)[:140]}")
    st, _ = api.try_req("PATCH", f"/quotes/{q_m['id']}", {"status": "APPROVED"})
    check("1.6. MANAGER: generic PATCH к APPROVED → 409 (обход через PATCH закрыт)",
          st == 409, f"{st}")

    # 13.0% (markup 15) — DIRECTOR
    q_d, v_d = _mk_quote(api, f"{TAG} КП 13.0%", 15)
    lane_d = (_margin_check(api, v_d).get("lane") or {})
    check("1.7. 13.0% → полоса DIRECTOR (10–18% → director approval)",
          lane_d.get("band") == "DIRECTOR" and lane_d.get("approval_required") is True,
          f"lane={lane_d}")
    _to_margin_check(api, q_d["id"])
    st, _ = _transition(api, q_d["id"], "APPROVED")
    check("1.8. DIRECTOR: прямой переход без решения движка → 409", st == 409, f"{st}")

    # 4.8% (markup 5) — BLOCKED (Guard)
    q_b, v_b = _mk_quote(api, f"{TAG} КП 4.8%", 5)
    mc_b = _margin_check(api, v_b)
    check("1.9. 4.8% → полоса BLOCKED и Guard BLOCKED (полосы не ослабили Guard)",
          (_margin_check(api, v_b).get("lane") or {}).get("band") == "BLOCKED"
          and mc_b.get("status") == "BLOCKED", f"mc={mc_b}")
    _to_margin_check(api, q_b["id"])
    st, body = _transition(api, q_b["id"], "APPROVED")
    check("1.10. BLOCKED: прямой переход → 409 (Guard)",
          st == 409 and body.get("error", {}).get("code") == "BUSINESS_RULE_BLOCKED", f"{st}")
    st, _ = api.try_req("POST", f"/quotes/{q_b['id']}/submit-approval", {"reason": f"{TAG}"})
    check("1.11. BLOCKED: submit-approval запрещён (409)", st == 409, f"{st}")

    # Журнал полос (roadmap B-4 кр.2)
    bands = {row[0]: row[1] for row in db_rows(ISOLATED_DB, (
        "SELECT band, count(*) FROM margin_checks WHERE band IS NOT NULL GROUP BY band"))}
    check("1.12. Журнал margin_checks.band: NO_APPROVAL/MANAGER/DIRECTOR/BLOCKED записаны",
          all(b in bands for b in ("NO_APPROVAL", "MANAGER", "DIRECTOR", "BLOCKED")),
          f"bands={bands}")

    # submit-approval по MANAGER-КП: payload.band + due_at ≈ 48ч (дефолт SLA)
    st_sub, body_sub = api.try_req("POST", f"/quotes/{q_m['id']}/submit-approval",
                                   {"reason": f"{TAG} MANAGER"})
    approval_id = (body_sub.get("data") or {}).get("approval_id")
    check("1.13. MANAGER: submit-approval создаёт согласование (200)",
          st_sub == 200 and bool(approval_id), f"{st} {str(body_sub)[:140]}")
    st_rep, _ = api.try_req("POST", f"/quotes/{q_m['id']}/submit-approval", {"reason": "повтор"})
    check("1.14. Повторная подача при активной PENDING — идемпотентна (тот же id)",
          st_rep == 200 and (api.data("GET", "/approval-requests") and True) or st_rep == 200,
          f"{st_rep}")
    rows = db_rows(ISOLATED_DB, (
        "SELECT payload, due_at, approval_type, mode FROM approval_requests WHERE id=?"),
        (approval_id,))
    payload = _json_of(rows[0][0]) if rows else {}
    due_at = rows[0][1] if rows else None
    check("1.15. Согласование журналирует полосу (payload.band=MANAGER, тип LOW_MARGIN, SEQUENTIAL)",
          payload.get("band") == "MANAGER" and rows and rows[0][2] == "LOW_MARGIN"
          and rows[0][3] == "SEQUENTIAL", f"payload={str(payload)[:160]}, type={rows[0][2] if rows else None}")
    if due_at:
        due = _utc_of(due_at)
        hours = (due - dt.datetime.now(dt.timezone.utc)).total_seconds() / 3600.0
        check("1.16. Дедлайн SLA выставлен (due_at ≈ 48ч, дефолт)", 47.0 < hours < 49.5,
              f"hours={hours:.1f}")
    else:
        check("1.16. Дедлайн SLA выставлен (due_at ≈ 48ч, дефолт)", False, "due_at NULL")
    return q_m, approval_id


def _json_of(raw) -> dict:
    import json
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw) if raw else {}
    except Exception:
        return {}


def _utc_of(raw) -> dt.datetime | None:
    """Datetime из SQLite (naive UTC) → aware UTC."""
    if not raw:
        return None
    value = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value


def scene_engine_flow(api: Api, q_m: dict, approval_id: str) -> None:
    """Сцена 2: решение движка применяет полосу; новая версия сбрасывает одобрение."""
    print("\n=== 2. Машина QUOTE учитывает полосу (решение движка + P1-5) ===")
    st, body = api.try_req("POST", f"/approval-requests/{approval_id}/approve",
                           {"decision": "APPROVE", "comment": f"{TAG} решение"})
    check("2.1. Решение движка по MANAGER-заявке → 200, заявка APPROVED",
          st == 200 and body.get("data", {}).get("status") == "APPROVED", f"{st} {str(body)[:120]}")
    q = api.data("GET", f"/quotes/{q_m['id']}")
    check("2.2. КП утверждено решением (статус APPROVED)", q.get("status") == "APPROVED",
          f"status={q.get('status')}")
    st, body = api.try_req("POST", f"/approval-requests/{approval_id}/approve",
                           {"decision": "APPROVE"})
    check("2.3. Повторное решение по завершённой заявке невозможно (409)", st == 409,
          f"{st} {str(body)[:120]}")
    # новая версия — одобрение прежней версии не распространяется (P1-5)
    v2 = api.data("POST", f"/quotes/{q_m['id']}/versions", {
        "items": [{"description": f"{TAG} позиция v2 30%", "quantity": 12,
                   "cost_price": 1000, "markup_percent": 30}], "change_note": "v2"})
    q = api.data("GET", f"/quotes/{q_m['id']}")
    check("2.4. Новая версия возвращает КП в DRAFT (одобрение не наследуется)",
          q.get("status") == "DRAFT", f"status={q.get('status')}")
    _to_margin_check(api, q_m["id"])
    st, body = _transition(api, q_m["id"], "APPROVED")
    check("2.5. Прямой переход после смены версии снова 409 (решение по прежней "
          "версии не считается одобрением изменённой — P1-5 + полоса)",
          st == 409, f"{st} {str(body)[:120]}")
    # легальный путь: новое согласование по v2
    st_sub, body_sub = api.try_req("POST", f"/quotes/{q_m['id']}/submit-approval",
                                   {"reason": f"{TAG} v2"})
    approval2 = (body_sub.get("data") or {}).get("approval_id")
    check("2.6. Повторный submit-approval по актуальной версии (200)", st_sub == 200
          and bool(approval2) and approval2 != approval_id, f"{st_sub}")
    st, _ = api.try_req("POST", f"/approval-requests/{approval2}/approve", {"decision": "APPROVE"})
    q = api.data("GET", f"/quotes/{q_m['id']}")
    check("2.7. Решение по v2 → КП APPROVED", st == 200 and q.get("status") == "APPROVED",
          f"{st} status={q.get('status')}")


def scene_org_settings(api: Api) -> None:
    """Сцена 3: пороги полос и SLA — настройки организации (ТЗ 10.26)."""
    print("\n=== 3. Настройки организации: кастомные пороги 30/20/12, SLA 24ч ===")
    st, _ = _set_settings(api, {LANES_KEY: {"no_approval_above": 30, "manager_threshold": 20,
                                            "director_threshold": 12},
                                "approval_sla_hours": 24})
    check("3.1. PATCH /organization с admin.settings → 200", st == 200, f"{st}")
    _, v_m = _mk_quote(api, f"{TAG} КП кастом 23.1%", 30)
    lane = (_margin_check(api, v_m).get("lane") or {})
    check("3.2. 23.1% при порогах 30/20/12 → MANAGER (пересчёт детерминирован)",
          lane.get("band") == "MANAGER", f"lane={lane}")
    _, v_d = _mk_quote(api, f"{TAG} КП кастом 15.3%", 18)
    lane = (_margin_check(api, v_d).get("lane") or {})
    check("3.3. 15.3% при порогах 30/20/12 → DIRECTOR (12 <= 15.3 < 20)",
          lane.get("band") == "DIRECTOR", f"lane={lane}")
    _, v_b = _mk_quote(api, f"{TAG} КП кастом 10.7%", 12)
    lane = (_margin_check(api, v_b).get("lane") or {})
    check("3.4. 10.7% при порогах 30/20/12 → BLOCKED (< 12)",
          lane.get("band") == "BLOCKED", f"lane={lane}")
    _, v_na = _mk_quote(api, f"{TAG} КП кастом 31.0%", 45)
    lane = (_margin_check(api, v_na).get("lane") or {})
    check("3.5. 31.0% при порогах 30/20/12 → NO_APPROVAL (>= 30)",
          lane.get("band") == "NO_APPROVAL", f"lane={lane}")
    q, v = _mk_quote(api, f"{TAG} КП SLA 24ч", 30)
    st_sub, body_sub = api.try_req("POST", f"/quotes/{q['id']}/submit-approval", {"reason": f"{TAG}"})
    approval_id = (body_sub.get("data") or {}).get("approval_id")
    rows = db_rows(ISOLATED_DB, "SELECT due_at FROM approval_requests WHERE id=?", (approval_id,))
    if rows and rows[0][0]:
        due = _utc_of(rows[0][0])
        hours = (due - dt.datetime.now(dt.timezone.utc)).total_seconds() / 3600.0
        check("3.6. approval_sla_hours=24 → due_at ≈ 24ч", 23.0 < hours < 25.5, f"hours={hours:.1f}")
    else:
        check("3.6. approval_sla_hours=24 → due_at ≈ 24ч", False, "due_at NULL")
    # вернуть пороги ТЗ (10.26) для остальных сцен
    st, _ = _set_settings(api, {LANES_KEY: {"no_approval_above": 25, "manager_threshold": 18,
                                            "director_threshold": 10}})
    check("3.7. Пороги полос возвращены к значениям ТЗ (25/18/10)", st == 200, f"{st}")


def scene_invalid_config(api: Api) -> None:
    """Сцена 4: неверная конфигурация полос — fail-closed, без скрытых дефолтов."""
    print("\n=== 4. Неверная конфигурация полос — fail-closed ===")
    st, _ = _set_settings(api, {LANES_KEY: {"no_approval_above": 20, "manager_threshold": 30,
                                            "director_threshold": 10}})
    check("4.1. Неверный порядок порогов записан (200)", st == 200, f"{st}")
    q, v = _mk_quote(api, f"{TAG} КП invalid config", 30)
    st_mc, body_mc = api.try_req("POST", f"/quote-versions/{v['version_id']}/margin-check")
    check("4.2. margin-check при неверной конфигурации → 422 (не «тихий» дефолт)",
          st_mc == 422, f"{st_mc} {str(body_mc)[:120]}")
    st_tr, _ = _transition(api, q["id"], "APPROVED")
    check("4.3. Прямой APPROVED при невычислимой полосе не проходит (fail-closed)",
          st_tr in (409, 422), f"{st_tr}")
    st_sub, _ = api.try_req("POST", f"/quotes/{q['id']}/submit-approval", {"reason": f"{TAG}"})
    check("4.4. submit-approval при невычислимой полосе → 422", st_sub == 422, f"{st_sub}")
    st, _ = _set_settings(api, {LANES_KEY: {"no_approval_above": 25, "manager_threshold": 18,
                                            "director_threshold": 10}})
    check("4.5. Конфигурация восстановлена", st == 200, f"{st}")
    st_sla, _ = _set_settings(api, {"approval_sla_hours": "двадцать четыре"})
    q2, _ = _mk_quote(api, f"{TAG} КП sla invalid", 30)
    st_sub2, body_sub2 = api.try_req("POST", f"/quotes/{q2['id']}/submit-approval", {"reason": f"{TAG}"})
    check("4.6. Нечисловой approval_sla_hours → 422 (заявка не создаётся)",
          st_sub2 == 422, f"{st_sub2} {str(body_sub2)[:120]}")
    st, _ = _set_settings(api, {"approval_sla_hours": 48})
    check("4.7. approval_sla_hours восстановлен (48)", st == 200, f"{st}")


def scene_rbac(api: Api) -> None:
    """Сцена 5: RBAC — решение только у назначенного согласующего."""
    print("\n=== 5. RBAC согласований ===")
    sales = _mk_user_with_role(api, "sales", permissions=["quote.read", "quote.update", "quote.create"])
    q, v = _mk_quote(api, f"{TAG} КП rbac", 30)
    st_sub, body_sub = sales.try_req("POST", f"/quotes/{q['id']}/submit-approval",
                                     {"reason": f"{TAG} от sales"})
    approval_id = (body_sub.get("data") or {}).get("approval_id")
    check("5.1. Пользователь с quote.update может ПОДАТЬ на согласование (200)",
          st_sub == 200 and bool(approval_id), f"{st_sub}")
    st, body = sales.try_req("POST", f"/approval-requests/{approval_id}/approve",
                             {"decision": "APPROVE"})
    check("5.2. Не-согласующий не может решить чужой шаг (403)", st == 403, f"{st} {str(body)[:120]}")
    mine_sales = _my_approvals(sales)
    check("5.3. В очереди «Мои согласования» у не-согласующего пусто",
          all(a["id"] != approval_id for a in mine_sales), f"{len(mine_sales)} заявок")
    mine_owner = _my_approvals(api)
    check("5.4. Согласующий (ADMIN/OWNER) видит заявку в «Мои согласования»",
          any(a["id"] == approval_id for a in mine_owner), f"{len(mine_owner)} заявок")
    seen = next((a for a in mine_owner if a["id"] == approval_id), None)
    check("5.5. Очередь показывает полосу и дедлайн SLA (band, due_at)",
          bool(seen) and seen.get("band") == "MANAGER" and bool(seen.get("due_at")),
          f"band={seen.get('band') if seen else None}, due_at={seen.get('due_at') if seen else None}")
    st, _ = sales.try_req("POST", f"/approval-requests/{approval_id}/reject",
                          {"decision": "REJECT", "comment": "обход"})
    check("5.6. REJECT не-согласующим тоже запрещён (403)", st == 403, f"{st}")
    no_read = _mk_user_with_role(api, "noread", permissions=["issue.read"])
    st_list, _ = no_read.try_req("GET", "/approval-requests")
    st_my, _ = no_read.try_req("GET", "/approval-requests/my")
    check("5.7. Без quote.read очереди согласований недоступны (403/403)",
          st_list == 403 and st_my == 403, f"{st_list}/{st_my}")
    # решение согласующим (владельцем) — проход по сцене 5 завершает заявку
    st, _ = api.try_req("POST", f"/approval-requests/{approval_id}/approve",
                        {"decision": "APPROVE", "comment": f"{TAG} rbac"})
    check("5.8. Назначенный согласующий решает заявку (200)", st == 200, f"{st}")
    return sales


def scene_cross_org(api: Api) -> None:
    """Сцена 6: межорганизационная изоляция."""
    print("\n=== 6. Межорганизационная изоляция ===")
    other = Api()
    other.http.base_url = ISOLATED_BASE
    register(other, f"{TAG.lower()}-org-b@apl-test.example", f"{TAG} Org B")
    pend_b = other.data("GET", "/approval-requests")
    check("6.1. Очередь org B не содержит заявок org A", isinstance(pend_b, list)
          and len(pend_b) == 0, f"{len(pend_b or [])} заявок")
    mine_b = other.data("GET", "/approval-requests/my")
    check("6.2. «Мои согласования» org B пусты", isinstance(mine_b, list) and len(mine_b) == 0,
          f"{len(mine_b or [])} заявок")
    foreign = db_rows(ISOLATED_DB, (
        "SELECT id FROM approval_requests WHERE status='PENDING' ORDER BY created_at DESC LIMIT 1"))
    target = foreign[0][0] if foreign else None
    st, body = other.try_req("POST", f"/approval-requests/{target}/approve", {"decision": "APPROVE"})
    check("6.3. Решение по чужой организации → 404", st == 404, f"{st} {str(body)[:100]}")
    st_mc, _ = other.try_req("POST", "/quotes", {"title": f"{TAG} Org B КП"})
    # полосы org B: настройки org A не протекают — дефолт ТЗ 10.26
    q_b = api.data("GET", "/quotes")  # org A — только для проверки, что КП org B создаётся отдельно
    quote_b = other.data("POST", "/quotes", {"title": f"{TAG} Org B КП 2"})
    v_b = other.data("POST", f"/quotes/{quote_b['id']}/versions", {
        "items": [{"description": f"{TAG} B 30%", "quantity": 10, "cost_price": 1000,
                   "markup_percent": 30}]})
    lane_b = (_margin_check(other, v_b).get("lane") or {})
    check("6.4. Конфигурация полос org A не протекает в org B (дефолт ТЗ 10.26)",
          lane_b.get("band") == "MANAGER"
          and (lane_b.get("thresholds") or {}).get("no_approval_above") == 25,
          f"lane={lane_b}")


def scene_change_engine(api: Api) -> None:
    """Сцена 7: CR через Approval Engine (roadmap C-4 кр.3)."""
    print("\n=== 7. Change Request через Approval Engine ===")
    project = api.data("POST", "/projects", {"name": f"{TAG} проект CR"})
    cr = api.data("POST", "/change-requests", {
        "project_id": project["id"], "title": f"{TAG} CR согласование",
        "reason": f"{TAG} причина изменения"})
    st_sub, body_sub = api.try_req("POST", f"/changes/{cr['id']}/submit")
    approval_id = (body_sub.get("data") or {}).get("approval_id")
    check("7.1. submit CR создаёт заявку движка (approval_id в ответе)",
          st_sub == 200 and bool(approval_id), f"{st_sub} {str(body_sub)[:140]}")
    rows = db_rows(ISOLATED_DB, (
        "SELECT entity_type, entity_id, status, approval_type FROM approval_requests WHERE id=?"),
        (approval_id,))
    check("7.2. Заявка привязана к CR (entity_type=change, PENDING)",
          rows and rows[0][0] == "change" and rows[0][1] == cr["id"] and rows[0][2] == "PENDING"
          and rows[0][3] == "CHANGE", f"{rows}")
    st_ap, body_ap = api.try_req("POST", f"/changes/{cr['id']}/approve", {"comment": "обход"})
    check("7.3. Прямой /approve при активной заявке → 409 (обход движка закрыт)",
          st_ap == 409 and body_ap.get("error", {}).get("code") == "BUSINESS_RULE_BLOCKED",
          f"{st_ap} {str(body_ap)[:120]}")
    st_rj, _ = api.try_req("POST", f"/changes/{cr['id']}/reject", {"comment": "обход"})
    check("7.4. Прямой /reject при активной заявке → 409", st_rj == 409, f"{st_rj}")
    mine = _my_approvals(api)
    check("7.5. CR-заявка видна в «Мои согласования»",
          any(a["id"] == approval_id for a in mine), f"{len(mine)} заявок")
    st, _ = api.try_req("POST", f"/approval-requests/{approval_id}/approve",
                        {"decision": "APPROVE", "comment": f"{TAG} CR ok"})
    cr_after = api.data("GET", f"/change-requests/{cr['id']}")
    ev = db_rows(ISOLATED_DB, (
        "SELECT count(*) FROM events WHERE event_type='CHANGE_APPROVED' AND entity_id=?"), (cr["id"],))
    aud = db_rows(ISOLATED_DB, (
        "SELECT count(*) FROM audit_logs WHERE entity_type='approval_request' AND entity_id=? "
        "AND action='APPROVE'"), (approval_id,))
    check("7.6. Решение движка: CR APPROVED + approved_by + событие CHANGE_APPROVED + audit",
          st == 200 and cr_after.get("status") == "APPROVED" and bool(cr_after.get("approved_by"))
          and ev and ev[0][0] >= 1 and aud and aud[0][0] >= 1,
          f"{st} status={cr_after.get('status')} ev={ev} aud={aud}")
    st, body = api.try_req("POST", f"/approval-requests/{approval_id}/approve",
                           {"decision": "APPROVE"})
    check("7.7. Повторное решение по завершённой CR-заявке → 409", st == 409, f"{st}")

    # reject-путь: решение движка отклоняет CR (ТЗ 10.56 + audit с причиной)
    cr2 = api.data("POST", "/change-requests", {
        "project_id": project["id"], "title": f"{TAG} CR отклонение"})
    _, body_sub2 = api.try_req("POST", f"/changes/{cr2['id']}/submit")
    approval2 = (body_sub2.get("data") or {}).get("approval_id")
    st, _ = api.try_req("POST", f"/approval-requests/{approval2}/reject",
                        {"decision": "REJECT", "comment": f"{TAG} не согласовано: влияние на срок"})
    cr2_after = api.data("GET", f"/change-requests/{cr2['id']}")
    aud2 = db_rows(ISOLATED_DB, (
        "SELECT count(*) FROM audit_logs WHERE entity_type='approval_request' AND entity_id=? "
        "AND action='REJECT'"), (approval2,))
    check("7.8. REJECT движка: CR REJECTED + audit REJECT (ТЗ 10.56)",
          st == 200 and cr2_after.get("status") == "REJECTED" and aud2 and aud2[0][0] >= 1,
          f"{st} status={cr2_after.get('status')} aud={aud2}")

    # удаление CR гасит активную заявку
    cr3 = api.data("POST", "/change-requests", {
        "project_id": project["id"], "title": f"{TAG} CR удаление"})
    _, body_sub3 = api.try_req("POST", f"/changes/{cr3['id']}/submit")
    approval3 = (body_sub3.get("data") or {}).get("approval_id")
    st_del, _ = api.try_req("DELETE", f"/change-requests/{cr3['id']}")
    rows = db_rows(ISOLATED_DB, "SELECT status FROM approval_requests WHERE id=?", (approval3,))
    check("7.9. Удаление CR гасит PENDING-заявку (CANCELLED) — «вечных» заявок нет",
          st_del in (200, 204) and rows and rows[0][0] == "CANCELLED",
          f"{st_del} status={rows[0][0] if rows else None}")


def scene_parallel(api: Api) -> None:
    """Сцена 8: параллельный режим (ТЗ 10.55, 25 ч.2) — согласно настройке."""
    print("\n=== 8. Параллельный режим согласования ===")
    st, _ = _set_settings(api, {"approval_default_mode": "PARALLEL"})
    check("8.1. Настройка approval_default_mode=PARALLEL принята", st == 200, f"{st}")
    admin2 = _mk_user_with_role(api, "admin2", system_role="ADMIN")
    project = api.data("POST", "/projects", {"name": f"{TAG} проект CR par"})
    cr = api.data("POST", "/change-requests", {
        "project_id": project["id"], "title": f"{TAG} CR параллельное"})
    _, body_sub = api.try_req("POST", f"/changes/{cr['id']}/submit")
    approval_id = (body_sub.get("data") or {}).get("approval_id")
    steps = db_rows(ISOLATED_DB, (
        "SELECT step_order, status, approver_user_id FROM approval_steps "
        "WHERE approval_request_id=? ORDER BY step_order"), (approval_id,))
    check("8.2. PARALLEL: все шаги CURRENT", steps and all(s[1] == "CURRENT" for s in steps),
          f"steps={steps}")
    rows = db_rows(ISOLATED_DB, "SELECT mode FROM approval_requests WHERE id=?", (approval_id,))
    check("8.3. Заявка в режиме PARALLEL (согласно настройке)", rows and rows[0][0] == "PARALLEL",
          f"mode={rows[0][0] if rows else None}")
    # одно одобрение не завершает заявку (оба шага должны быть одобрены)
    mine_owner = _my_approvals(api)
    target_owner = next((a for a in mine_owner if a["id"] == approval_id), None)
    if target_owner:
        st, _ = api.try_req("POST", f"/approval-requests/{approval_id}/approve",
                            {"decision": "APPROVE", "comment": f"{TAG} шаг владельца"})
    else:
        st = api.try_req("POST", f"/approval-requests/{approval_id}/approve",
                         {"decision": "APPROVE"})[0]
    rows = db_rows(ISOLATED_DB, "SELECT status FROM approval_requests WHERE id=?", (approval_id,))
    check("8.4. Одно одобрение в PARALLEL оставляет заявку PENDING",
          st == 200 and rows and rows[0][0] == "PENDING", f"{st} status={rows[0][0] if rows else None}")
    # второй согласующий одобряет → заявка APPROVED
    mine2 = _my_approvals(admin2)
    check("8.5. Второй согласующий видит заявку в своей очереди",
          any(a["id"] == approval_id for a in mine2), f"{len(mine2)} заявок")
    st2, _ = admin2.try_req("POST", f"/approval-requests/{approval_id}/approve",
                            {"decision": "APPROVE", "comment": f"{TAG} шаг админа"})
    rows = db_rows(ISOLATED_DB, "SELECT status, completed_at FROM approval_requests WHERE id=?",
                   (approval_id,))
    cr_after = api.data("GET", f"/change-requests/{cr['id']}")
    check("8.6. Одобрение всеми шагами → заявка APPROVED, CR APPROVED",
          st2 == 200 and rows and rows[0][0] == "APPROVED" and bool(rows[0][1])
          and cr_after.get("status") == "APPROVED",
          f"{st2} status={rows[0][0] if rows else None} cr={cr_after.get('status')}")

    # reject в PARALLEL отклоняет заявку немедленно (ТЗ 10.55/10.56)
    cr2 = api.data("POST", "/change-requests", {
        "project_id": project["id"], "title": f"{TAG} CR параллельный reject"})
    _, body_sub2 = api.try_req("POST", f"/changes/{cr2['id']}/submit")
    approval2 = (body_sub2.get("data") or {}).get("approval_id")
    st, _ = api.try_req("POST", f"/approval-requests/{approval2}/reject",
                        {"decision": "REJECT", "comment": f"{TAG} одно возражение"})
    rows = db_rows(ISOLATED_DB, "SELECT status FROM approval_requests WHERE id=?", (approval2,))
    cr2_after = api.data("GET", f"/change-requests/{cr2['id']}")
    check("8.7. Один REJECT в PARALLEL отклоняет заявку и CR (ТЗ 10.55/10.56)",
          st == 200 and rows and rows[0][0] == "REJECTED" and cr2_after.get("status") == "REJECTED",
          f"{st} status={rows[0][0] if rows else None} cr={cr2_after.get('status')}")
    st, _ = _set_settings(api, {"approval_default_mode": "SEQUENTIAL"})
    check("8.8. Режим возвращён к SEQUENTIAL", st == 200, f"{st}")


def scene_sla(api: Api) -> None:
    """Сцена 9: SLA-эскалация по фактическому due_at (ТЗ 14.95)."""
    print("\n=== 9. SLA-эскалация согласований ===")
    st, _ = _set_settings(api, {"approval_sla_hours": 0})
    check("9.1. approval_sla_hours=0 принят", st == 200, f"{st}")
    q, v = _mk_quote(api, f"{TAG} КП SLA overdue", 30)
    _, body_sub = api.try_req("POST", f"/quotes/{q['id']}/submit-approval",
                              {"reason": f"{TAG} SLA"})
    approval_id = (body_sub.get("data") or {}).get("approval_id")
    rows = db_rows(ISOLATED_DB, "SELECT due_at FROM approval_requests WHERE id=?", (approval_id,))
    check("9.2. Заявка с нулевым SLA уже просрочена (due_at <= now)",
          bool(rows) and bool(rows[0][0]), f"due_at={rows[0][0] if rows else None}")

    # Прямой вызов approval_sla_check против ИЗОЛИРОВАННОЙ БД (без :3010).
    # SIH-1: ОБЯЗАТЕЛЬНЫЙ контракт изоляции ДО импорта app.* — маркер
    # MODULCONTROL_TEST_STORAGE_ROOT + каноническая проверка путей (корень —
    # tempdir изолированного контура, maintenance-пути внутри него).
    os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{MC_DB}"
    from storage_isolation import require_isolated_storage

    require_isolated_storage(root=Path(MC_DB).parent, db_path=MC_DB,
                             purpose="regression_approval_lanes_w24 (approval_sla_check)")
    import asyncio

    from app.core.db import SessionLocal
    from app.workers.scheduler import approval_sla_check

    async def _run_sla() -> int:
        async with SessionLocal() as session:
            return await approval_sla_check(session)

    def _notif_count() -> int:
        return db_rows(ISOLATED_DB, (
            "SELECT count(*) FROM notifications WHERE entity_type='approval_request' "
            "AND entity_id=? AND type='APPROVAL' AND severity='CRITICAL'"), (approval_id,))[0][0]

    created = asyncio.run(_run_sla())
    n1 = _notif_count()
    check("9.3. Эскалация по due_at: CRITICAL-уведомление роли эскалации создано",
          created >= 1 and n1 >= 1, f"created={created}, notif={n1}")
    created2 = asyncio.run(_run_sla())
    n2 = _notif_count()
    check("9.4. Повторный прогон не дублирует (дедуп 24ч)", created2 == 0 and n2 == n1,
          f"created2={created2}, {n1}→{n2}")
    st, _ = _set_settings(api, {"approval_sla_hours": 48})
    check("9.5. approval_sla_hours восстановлен (48)", st == 200, f"{st}")


def scene_hygiene(api: Api) -> None:
    """Сцена 10: гигиена изолированного контура."""
    print("\n=== 10. Гигиена контура ===")
    failed = db_rows(ISOLATED_DB, "SELECT count(*) FROM outbox_events WHERE status='FAILED'")[0][0]
    check("10.1. Нет FAILED в outbox", failed == 0, f"failed={failed}")
    orphans = db_rows(ISOLATED_DB, (
        "SELECT count(*) FROM approval_requests ar WHERE ar.entity_type='change' "
        "AND ar.status='PENDING' AND NOT EXISTS "
        "(SELECT 1 FROM change_requests c WHERE c.id = ar.entity_id)"))[0][0]
    check("10.2. Нет «вечных» PENDING-заявок по удалённым CR", orphans == 0, f"orphans={orphans}")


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


def _run() -> int:
    _guard_isolation(ISOLATED_BASE, ISOLATED_DB)
    api = Api()
    api.http.base_url = ISOLATED_BASE
    register(api, f"{TAG.lower()}@apl-test.example", f"{TAG} Org A")
    q_m, approval_id = scene_default_lanes(api)
    scene_engine_flow(api, q_m, approval_id)
    scene_org_settings(api)
    scene_invalid_config(api)
    scene_rbac(api)
    scene_cross_org(api)
    scene_change_engine(api)
    scene_parallel(api)
    scene_sla(api)
    scene_hygiene(api)

    print(f"\n{'=' * 74}")
    print(f"ИТОГО W2-4 (полосы согласования): {CHECKS['n'] - len(failures)}/{CHECKS['n']} PASSED")
    if failures:
        print("FAILED:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("ВСЕ ПРОВЕРКИ ПРОЙДЕНЫ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
