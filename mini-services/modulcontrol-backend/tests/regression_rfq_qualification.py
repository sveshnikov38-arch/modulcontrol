#!/usr/bin/env python3
"""REGRESSION: Qualification RFQ — три правила ТЗ 10.22 (GAP-001 / REQ-195),
C-1 дорожной карты: конфигурация per-org, безопасный неактивный дефолт,
ворота переходов, RBAC, изоляция организаций, дедуп, повторный анализ
после ответа на уточнение (ТЗ 10.23).

Изолированный контур (шаблон: regression_demand_event_recalc / run_isolated):
реальный uvicorn-подпроцесс на СЛУЧАЙНОМ порту + tempdir-SQLite. Живой :3010,
рабочая БД и постоянная SMOKE-организация не используются ни чтением, ни записью.

Сценарии (группы задания W2-2 §6):
  1. Настройки отсутствуют  → правила неактивны: переходы RFQ не блокируются,
     находок нет, config.state=NOT_CONFIGURED, правил квалификации в business_rules нет.
  2. Корректная тестовая конфигурация (WARN, явные параметры) → предупреждение
     о дедлайне (уведомление), Issue INCOMPLETE_RFQ, уведомление BLOCK_RFQ-находки;
     переходы НЕ блокируются (WARN).
  3. Дедуп: повторные прогоны правил (события переходов) не штормят
     уведомлениями (dedup_hours=24) и не дублируют Issue (fingerprint).
  4. Некорректная/частичная конфигурация → правила не активируются скрыто:
     INVALID/DISABLED/NOT_CONFIGURED — находок нет; частичная (без min_prep_days) —
     правило дедлайна НЕактивно (нет выдуманного дефолта), правило оборудования
     активно (не требует значений владельца).
  5. RBAC: без admin.settings настройки org не изменить (403); без rfq.read
     статус квалификации недоступен (403); без rfq.update переход запрещён (403).
  6. Межорганизационная изоляция: чужой RFQ → 404; конфигурация org A не
     влияет на org B (никаких находок/блокировок/уведомлений).
  7. Режим BLOCK (механизм; активация в production — отдельное решение
     владельца): blacklist → 409 на продвижение (LOST/ARCHIVED открыты),
     INCOMPLETE_RFQ → 409 на QUOTATION; generic PATCH закрыт теми же воротами;
     с привязанным оборудованием и без blacklist — полный путь до QUOTATION
     работает (регрессия процесса).
  8. Clarification-цикл (ТЗ 10.23/C-1): ответ на уточнение → событие
     RFQ_CLARIFICATION_ANSWERED → AI-задача RFQ_ANALYZER (дедуп активных).
  9. Гигиена контура: без FAILED в outbox (AI-задачи вне критериев — их
     жизненный цикл зависит от AI-контура, а не среза) и вне AI_ANALYSIS в jobs.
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

TAG = f"QUA-{dt.datetime.now():%H%M%S%f}"
_OWNER_ID = {"v": ""}  # id владельца org — получатель находок по своим RFQ
failures: list[str] = []
CHECKS = {"n": 0}

LIVE_BACKEND_BASE = "http://127.0.0.1:3010/api/v1"
LIVE_DB_SENTINELS = ("my-project/db", "/data/", "modulcontrol-backend/data")
ISOLATED_BASE = ""
ISOLATED_DB = ""

SETTING_KEY = "rfq_qualification"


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
        "email": email, "password": "qua-pass-1", "first_name": "QUA",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login", {"email": email, "password": "qua-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"login {email} не удался: {st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


def _mk_user_with_role(api: Api, role_name: str, tag: str, *,
                       permissions: list[str] | None = None) -> tuple[Api | None, str]:
    """Пользователь с системной ролью role_name ИЛИ кастомной ролью (permissions)."""
    role_id: str | None = None
    if permissions is not None:
        st_role, body_role = api.try_req("POST", "/roles", {
            "name": f"{TAG}-{tag}", "permissions": permissions})
        if st_role != 200:
            return None, f"POST /roles → {st_role}: {str(body_role)[:150]}"
        role_id = body_role["data"]["id"]
    else:
        roles = api.data("GET", "/roles?page_size=100")
        role_rows = roles if isinstance(roles, list) else roles.get("items") or roles.get("data") or []
        role = next((r for r in role_rows if r.get("name") == role_name), None)
        if not role:
            return None, f"роль {role_name} не найдена"
        role_id = role["id"]
    email = f"{TAG.lower()}-{tag}@qua-test.example"
    st_u, body_u = api.try_req("POST", "/users", {
        "email": email, "username": f"{tag.lower()}-{TAG.lower()}", "password": "qua-user-1",
        "first_name": "QUA", "last_name": tag, "role_id": role_id})
    if st_u != 200:
        return None, f"POST /users → {st_u}: {str(body_u)[:150]}"
    created = body_u.get("data") or {}
    sub_api = Api()
    sub_api.http.base_url = ISOLATED_BASE
    st, body = sub_api.try_req("POST", "/auth/login", {"email": created.get("email") or email,
                                                       "password": "qua-user-1"})
    if st != 200:
        return None, f"login → {st}"
    sub_api.http.headers["Authorization"] = f"Bearer {body['data']['access_token']}"
    return sub_api, ""


def _set_config(api: Api, config: dict) -> tuple[int, dict]:
    """PATCH /organization (право admin.settings) — единственный легальный путь
    изменения настроек организации; валидация содержимого — на чтении/воротах."""
    return api.try_req("PATCH", "/organization", {"settings": {SETTING_KEY: config}})


def _qual(api: Api, rfq_id: str) -> dict:
    body = api.data("GET", f"/rfqs/{rfq_id}/qualification")
    return body if isinstance(body, dict) else {}


def _me_id(api: Api) -> str:
    body = api.data("GET", "/auth/me")
    return (body.get("id") if isinstance(body, dict) else None) or (body or {}).get("user", {}).get("id", "")


def _mk_rfq(api: Api, name: str, *, client_id: str | None = None,
            deadline_in_days: int | None = None) -> dict:
    payload: dict = {"title": f"{TAG} {name}", "owner_user_id": _OWNER_ID["v"]}
    if client_id:
        payload["client_id"] = client_id
    if deadline_in_days is not None:
        payload["deadline"] = (dt.datetime.now(dt.timezone.utc)
                               + dt.timedelta(days=deadline_in_days)).isoformat()
    return api.data("POST", "/rfqs", payload)


def _transition(api: Api, rfq_id: str, to_status: str) -> tuple[int, dict]:
    return api.try_req("POST", f"/rfqs/{rfq_id}/transition", {"to_status": to_status})


def _patch_status(api: Api, rfq_id: str, to_status: str) -> tuple[int, dict]:
    return api.try_req("PATCH", f"/rfqs/{rfq_id}", {"status": to_status})


def _import_rfq(api: Api, client_id: str, rows: list[tuple[str, float, str]]) -> dict:
    """RFQ + требования из Excel (продуктовый путь импорта)."""
    from openpyxl import Workbook

    xlsx = f"/tmp/{TAG}-{len(rows)}-request.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["Наименование", "Кол-во", "Ед. изм."])
    for name, qty, unit in rows:
        ws.append([name, qty, unit])
    wb.save(xlsx)
    with open(xlsx, "rb") as fh:
        resp = api.http.post(
            "/rfqs/import-excel",
            files={"file": (f"{TAG}-request.xlsx", fh,
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"client_id": client_id, "title": f"{TAG} Заявка (Excel)"})
    return resp.json().get("data") or {}


def _reqs(api: Api, rfq_id: str) -> list[dict]:
    rows = api.data("GET", f"/rfqs/{rfq_id}/requirements")
    return rows if isinstance(rows, list) else []


def _wait_events(db_path: str, event_types: tuple[str, ...], *, timeout: float = 30.0) -> bool:
    """Дождаться разгребания воркером событий указанных типов (in-process воркер)."""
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


def _notifications(db_path: str, org_id: str, rfq_id: str, ntype: str) -> list[tuple]:
    return db_rows(db_path, "SELECT id, user_id FROM notifications WHERE organization_id=? "
                            "AND entity_id=? AND type=?", (org_id, rfq_id, ntype))


def _issues(db_path: str, org_id: str, rfq_id: str, issue_type: str) -> list[tuple]:
    return db_rows(db_path, "SELECT id, status FROM issues WHERE organization_id=? "
                            "AND entity_type='rfq' AND entity_id=? AND type=?",
                   (org_id, rfq_id, issue_type))


def _qual_rules(db_path: str, org_id: str) -> list[tuple]:
    return db_rows(db_path, "SELECT name, status FROM business_rules WHERE organization_id=? "
                            "AND entity_type='RFQ' AND name LIKE 'Qualification RFQ%'", (org_id,))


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
    register(api, f"{TAG.lower()}@qua-test.example", f"{TAG}-org")
    org_id = db_rows(ISOLATED_DB, "SELECT id FROM organizations ORDER BY created_at DESC LIMIT 1")[0][0]
    _OWNER_ID["v"] = _me_id(api)
    check("0.1. владелец определён (получатель находок квалификации)", bool(_OWNER_ID["v"]),
          f"owner={_OWNER_ID['v']}")

    client_a = api.data("POST", "/clients", {"name": f"{TAG} Клиент-А"})
    client_b = api.data("POST", "/clients", {"name": f"{TAG} Клиент-Б"})
    eq1 = api.data("POST", "/equipment", {"name": f"{TAG} Кабель", "unit": "шт"})
    eq2 = api.data("POST", "/equipment", {"name": f"{TAG} Датчик", "unit": "шт"})

    # ============ Сцена 1: настройки отсутствуют — безопасный дефолт ============
    print("\n▶ 1. Квалификация не настроена: правила неактивны, процесс не меняется")
    rfq1 = _mk_rfq(api, "RFQ-без-настройки", client_id=client_a["id"], deadline_in_days=1)
    st, body = api.try_req("GET", f"/rfqs/{rfq1['id']}/qualification")
    q1 = (body or {}).get("data") or {}
    check("1.1. GET /qualification доступен (rfq.read)", st == 200, f"st={st} {str(body)[:120]}")
    check("1.2. config.state=NOT_CONFIGURED, active=false (честное отображение)",
          q1.get("config", {}).get("state") == "NOT_CONFIGURED" and q1.get("active") is False,
          f"config={q1.get('config')}, active={q1.get('active')}")
    check("1.3. находок нет без настройки (нет выдуманных дефолтов)",
          q1.get("findings") == [], f"findings={q1.get('findings')}")
    st_a, _ = _transition(api, rfq1["id"], "QUALIFICATION")
    st_b, _ = _transition(api, rfq1["id"], "IN_PROGRESS")
    check("1.4. переходы RFQ не блокируются отсутствием настройки (200)",
          st_a == 200 and st_b == 200, f"{st_a}/{st_b}")
    check("1.5. Issue INCOMPLETE_RFQ не создан (правило неактивно)",
          len(_issues(ISOLATED_DB, org_id, rfq1["id"], "INCOMPLETE_RFQ")) == 0)
    check("1.6. правил квалификации в business_rules нет (не засеяны)",
          len(_qual_rules(ISOLATED_DB, org_id)) == 0, f"rules={_qual_rules(ISOLATED_DB, org_id)}")
    check("1.7. уведомлений квалификации нет",
          len(_notifications(ISOLATED_DB, org_id, rfq1["id"], "RFQ_QUALIFICATION")) == 0
          and len(_notifications(ISOLATED_DB, org_id, rfq1["id"], "RFQ_QUALIFICATION_BLOCK")) == 0)

    # ============ Сцена 2: корректная тестовая конфигурация (WARN) ============
    print("\n▶ 2. Явная тестовая конфигурация (WARN): предупреждения и находки, без блокировок")
    cfg_warn = {"enabled": True, "min_prep_days": 3,
                "blacklist_clients": [client_a["id"]], "mode": "WARN"}
    st_cfg, body_cfg = _set_config(api, cfg_warn)
    check("2.1. PATCH /organization с admin.settings → 200", st_cfg == 200,
          f"st={st_cfg} {str(body_cfg)[:120]}")
    check("2.2. до первого прогона правил по RFQ org правил квалификации ещё нет "
          "(засеивание — единый источник business_rules, при прогоне движка)",
          len(_qual_rules(ISOLATED_DB, org_id)) == 0,
          f"rules={_qual_rules(ISOLATED_DB, org_id)}")
    rfq2 = _mk_rfq(api, "RFQ-WARN-все-находки", client_id=client_a["id"], deadline_in_days=1)
    check("2.3. воркер разобрал событие создания", _wait_events(ISOLATED_DB, ("RFQ_CREATED",)))
    rules2 = _qual_rules(ISOLATED_DB, org_id)
    check("2.4. 3 правила квалификации ACTIVE после конфигурации",
          len(rules2) == 3 and all(r[1] == "ACTIVE" for r in rules2), f"rules={rules2}")
    q2 = _qual(api, rfq2["id"])
    codes2 = {f.get("code") for f in q2.get("findings") or []}
    check("2.5. активна (mode=WARN); все 3 находки: дедлайн/INCOMPLETE_RFQ/blacklist",
          q2.get("active") is True and q2.get("mode") == "WARN"
          and codes2 == {"DEADLINE_BELOW_MIN_PREP", "INCOMPLETE_RFQ", "CLIENT_BLACKLISTED"},
          f"mode={q2.get('mode')}, findings={q2.get('findings')}")
    check("2.6. would_block=false в режиме WARN", q2.get("would_block") is False,
          f"would_block={q2.get('would_block')}")
    st_t, _ = _transition(api, rfq2["id"], "QUALIFICATION")
    st_t2, _ = _transition(api, rfq2["id"], "IN_PROGRESS")
    check("2.7. WARN не блокирует переходы (200)", st_t == 200 and st_t2 == 200, f"{st_t}/{st_t2}")
    check("2.8. воркер разобрал события переходов", _wait_events(ISOLATED_DB, ("RFQ_STATUS_CHANGED",)))
    notif_warn = _notifications(ISOLATED_DB, org_id, rfq2["id"], "RFQ_QUALIFICATION")
    notif_block = _notifications(ISOLATED_DB, org_id, rfq2["id"], "RFQ_QUALIFICATION_BLOCK")
    check("2.9. предупреждение о дедлайне — уведомление RFQ_QUALIFICATION (ТЗ 10.22 CREATE_WARNING)",
          len(notif_warn) > 0, f"notifications={len(notif_warn)}")
    check("2.10. находка BLOCK_RFQ — CRITICAL-уведомление RFQ_QUALIFICATION_BLOCK",
          len(notif_block) > 0, f"notifications={len(notif_block)}")
    issues2 = _issues(ISOLATED_DB, org_id, rfq2["id"], "INCOMPLETE_RFQ")
    check("2.11. Issue INCOMPLETE_RFQ создан правилом (source RULE)",
          len(issues2) == 1, f"issues={issues2}")

    # ============ Сцена 3: дедуп уведомлений и Issue ============
    print("\n▶ 3. Дедуп: повторные прогоны правил не штормят (dedup_hours, fingerprint)")
    st3, _ = _transition(api, rfq2["id"], "QUOTATION")  # IN_PROGRESS→QUOTATION: WARN пропустит
    check("3.1. переход IN_PROGRESS→QUOTATION в WARN принят (rfq2 без оборудования — находка, не блок)",
          st3 == 200, f"st={st3}")
    check("3.2. воркер разобрал событие", _wait_events(ISOLATED_DB, ("RFQ_STATUS_CHANGED",)))
    notif_warn2 = _notifications(ISOLATED_DB, org_id, rfq2["id"], "RFQ_QUALIFICATION")
    issues2b = _issues(ISOLATED_DB, org_id, rfq2["id"], "INCOMPLETE_RFQ")
    check("3.3. уведомлений о дедлайне не прибавилось (dedup_hours=24)",
          len(notif_warn2) == len(notif_warn),
          f"before={len(notif_warn)}, after={len(notif_warn2)}")
    check("3.4. Issue INCOMPLETE_RFQ не задублирован (fingerprint issue_service)",
          len(issues2b) == 1, f"issues={issues2b}")

    # ============ Сцена 4: некорректная/частичная конфигурация ============
    print("\n▶ 4. Некорректная/частичная конфигурация: скрытой активации нет")
    st_bad, _ = _set_config(api, {"enabled": True, "min_prep_days": "abc",
                                  "mode": "SUPER", "blacklist_clients": [42]})
    check("4.1. PATCH некорректной конфигурации принят (соглашение settings — merge без ревизии)",
          st_bad == 200, f"st={st_bad}")
    rfq3 = _mk_rfq(api, "RFQ-при-INVALID", client_id=client_a["id"], deadline_in_days=1)
    check("4.2. воркер разобрал событие", _wait_events(ISOLATED_DB, ("RFQ_CREATED",)))
    q3 = _qual(api, rfq3["id"])
    check("4.3. config.state=INVALID, active=false, режим не активируется скрыто",
          q3.get("config", {}).get("state") == "INVALID" and q3.get("active") is False
          and q3.get("findings") == [],
          f"config={q3.get('config')}, findings={q3.get('findings')}")
    st4a, _ = _transition(api, rfq3["id"], "QUALIFICATION")
    st4b, _ = _transition(api, rfq3["id"], "IN_PROGRESS")
    check("4.4. переходы при INVALID не блокируются и находок не создают",
          st4a == 200 and st4b == 200
          and len(_issues(ISOLATED_DB, org_id, rfq3["id"], "INCOMPLETE_RFQ")) == 0,
          f"{st4a}/{st4b}, issues={_issues(ISOLATED_DB, org_id, rfq3['id'], 'INCOMPLETE_RFQ')}")
    rules_bad = _qual_rules(ISOLATED_DB, org_id)
    check("4.5. правила квалификации переведены в INACTIVE (интерфейс не показывает активную квалификацию)",
          len(rules_bad) == 3 and all(r[1] == "INACTIVE" for r in rules_bad), f"rules={rules_bad}")
    # частичная конфигурация: без min_prep_days (правило дедлайна НЕактивно), без blacklist
    st_part, _ = _set_config(api, {"enabled": True})
    check("4.6. частичная конфигурация принята", st_part == 200, f"st={st_part}")
    rfq4 = _mk_rfq(api, "RFQ-частичная", client_id=client_a["id"], deadline_in_days=1)
    check("4.7. воркер разобрал событие", _wait_events(ISOLATED_DB, ("RFQ_CREATED",)))
    q4 = _qual(api, rfq4["id"])
    codes4 = {f.get("code") for f in q4.get("findings") or []}
    check("4.8. активна; дедлайн-правило НЕактивно (нет выдуманного порога), blacklist НЕактивен",
          q4.get("active") is True and q4.get("mode") == "WARN"
          and "DEADLINE_BELOW_MIN_PREP" not in codes4 and "CLIENT_BLACKLISTED" not in codes4
          and q4.get("config", {}).get("deadline_rule_active") is False
          and q4.get("config", {}).get("blacklist_rule_active") is False,
          f"findings={q4.get('findings')}, config={q4.get('config')}")
    check("4.9. правило оборудования активно (не требует значений владельца): INCOMPLETE_RFQ в находках",
          "INCOMPLETE_RFQ" in codes4 and len(_issues(ISOLATED_DB, org_id, rfq4["id"], "INCOMPLETE_RFQ")) == 1,
          f"findings={codes4}")
    check("4.10. уведомления дедлайна/блокировки не созданы",
          len(_notifications(ISOLATED_DB, org_id, rfq4["id"], "RFQ_QUALIFICATION")) == 0
          and len(_notifications(ISOLATED_DB, org_id, rfq4["id"], "RFQ_QUALIFICATION_BLOCK")) == 0)
    # DISABLED и пустой dict — различимые неактивные состояния
    _set_config(api, {"enabled": False, "min_prep_days": 3})
    check("4.11. enabled=false → DISABLED",
          _qual(api, rfq4["id"]).get("config", {}).get("state") == "DISABLED")
    _set_config(api, {})
    check("4.12. пустая настройка → NOT_CONFIGURED",
          _qual(api, rfq4["id"]).get("config", {}).get("state") == "NOT_CONFIGURED")

    # ============ Сцена 5: RBAC ============
    print("\n▶ 5. RBAC: настройки — admin.settings; статус — rfq.read; переход — rfq.update")
    comm, err = _mk_user_with_role(api, "COMMERCIAL_MANAGER", "comm")
    check("5.1. COMMERCIAL_MANAGER создан", comm is not None, err)
    if comm:
        st, _ = comm.try_req("PATCH", "/organization",
                             {"settings": {SETTING_KEY: {"enabled": True, "min_prep_days": 999}}})
        check("5.2. без admin.settings → 403 (настройки не изменить)", st == 403, f"st={st}")
    limited, err = _mk_user_with_role(api, "", "lim", permissions=["project.read"])
    check("5.3. кастомная роль только с project.read создана", limited is not None, err)
    if limited:
        st, _ = limited.try_req("GET", f"/rfqs/{rfq1['id']}/qualification")
        check("5.4. без rfq.read → 403", st == 403, f"st={st}")
        st2, _ = limited.try_req("PATCH", "/organization", {"settings": {SETTING_KEY: {}}})
        check("5.5. без admin.settings → 403", st2 == 403, f"st={st2}")
    viewer, err = _mk_user_with_role(api, "VIEWER", "vw")
    check("5.6. VIEWER создан", viewer is not None, err)
    if viewer:
        st, _ = viewer.try_req("GET", f"/rfqs/{rfq1['id']}/qualification")
        check("5.7. VIEWER (rfq.read) видит статус квалификации → 200", st == 200, f"st={st}")
        st2, _ = viewer.try_req("POST", f"/rfqs/{rfq1['id']}/transition", {"to_status": "ARCHIVED"})
        check("5.8. без rfq.update переход → 403", st2 == 403, f"st={st2}")
    # восстановим конфигурацию WARN для сцен 6-8
    _set_config(api, cfg_warn)
    check("5.9. конфигурация WARN восстановлена", _qual(api, rfq2["id"]).get("active") is True)

    # ============ Сцена 6: режим BLOCK (механизм ворот) ============
    print("\n▶ 6. BLOCK: blacklist → 409 (выходы открыты), INCOMPLETE_RFQ → 409 на QUOTATION")
    _set_config(api, {"enabled": True, "min_prep_days": 3,
                      "blacklist_clients": [client_a["id"]], "mode": "BLOCK"})
    rfq5 = _mk_rfq(api, "RFQ-BLOCK-blacklist", client_id=client_a["id"], deadline_in_days=1)
    check("6.1. воркер разобрал событие", _wait_events(ISOLATED_DB, ("RFQ_CREATED",)))
    q5 = _qual(api, rfq5["id"])
    check("6.2. режим BLOCK, would_block=true",
          q5.get("mode") == "BLOCK" and q5.get("would_block") is True,
          f"mode={q5.get('mode')}, would_block={q5.get('would_block')}")
    st6a, body6a = _transition(api, rfq5["id"], "QUALIFICATION")
    d6a = ((body6a or {}).get("error") or {}).get("details") or {}
    check("6.3. продвижение заблокированного клиента → 409 BUSINESS_RULE_BLOCKED, код CLIENT_BLACKLISTED",
          st6a == 409 and (body6a or {}).get("error", {}).get("code") == "BUSINESS_RULE_BLOCKED"
          and "CLIENT_BLACKLISTED" in (d6a.get("codes") or []),
          f"st={st6a}, body={str(body6a)[:200]}")
    st6b, _ = _patch_status(api, rfq5["id"], "QUALIFICATION")
    check("6.4. generic PATCH статуса закрыт теми же воротами → 409",
          st6b == 409, f"st={st6b}")
    # Remediation-путь: вывод клиента из blacklist → продвижение открывается;
    # повторное включение blacklist → терминальный выход LOST остаётся открыт
    # (машина RFQ даёт LOST из QUALIFICATION; из NEW — только продвижение)
    _set_config(api, {"enabled": True, "min_prep_days": 3, "blacklist_clients": [], "mode": "BLOCK"})
    st6r, _ = _transition(api, rfq5["id"], "QUALIFICATION")
    check("6.5. remediation: клиент вне blacklist → продвижение открыто (200)", st6r == 200, f"st={st6r}")
    _set_config(api, {"enabled": True, "min_prep_days": 3,
                      "blacklist_clients": [client_a["id"]], "mode": "BLOCK"})
    check("6.6. воркер разобрал событие (факты/ворота по актуальной конфигурации)",
          _wait_events(ISOLATED_DB, ("RFQ_STATUS_CHANGED",)))
    st6c, _ = _transition(api, rfq5["id"], "LOST")
    check("6.7. терминальный выход LOST открыт даже при blacklist (RFQ закрываем)",
          st6c == 200, f"st={st6c}")
    # INCOMPLETE_RFQ: клиент Б (не в blacklist), без оборудования → QUOTATION запрещён
    rfq6 = _mk_rfq(api, "RFQ-BLOCK-incomplete", client_id=client_b["id"])
    check("6.8. воркер разобрал событие", _wait_events(ISOLATED_DB, ("RFQ_CREATED",)))
    check("6.9. путь до IN_PROGRESS открыт (не в blacklist; дедлайн-предупреждение не блокер)",
          _transition(api, rfq6["id"], "QUALIFICATION")[0] == 200
          and _transition(api, rfq6["id"], "IN_PROGRESS")[0] == 200)
    st6d, body6d = _transition(api, rfq6["id"], "QUOTATION")
    d6d = ((body6d or {}).get("error") or {}).get("details") or {}
    check("6.10. QUOTATION без оборудования → 409 INCOMPLETE_RFQ (backlog: «не уходит в QUOTATION»)",
          st6d == 409 and "INCOMPLETE_RFQ" in (d6d.get("codes") or []),
          f"st={st6d}, body={str(body6d)[:200]}")
    # регрессия процесса: квалифицированный RFQ проходит весь путь
    imp = _import_rfq(api, client_b["id"], [(f"{TAG} Кабель АВБбШв", 10.0, "м")])
    rfq7_id = imp.get("rfq_id")
    check("6.11. импорт RFQ с требованием выполнен", bool(rfq7_id), f"imp={str(imp)[:120]}")
    reqs7 = _reqs(api, rfq7_id)
    st_m, body_m = api.try_req("POST", f"/rfqs/{rfq7_id}/requirements/{reqs7[0]['id']}/match",
                               {"equipment_id": eq1["id"]})
    check("6.12. ручной подбор оборудования требования → 200", st_m == 200, f"st={st_m} {str(body_m)[:120]}")
    check("6.13. путь NEW→…→QUOTATION с привязанным оборудованием открыт (BLOCK не мешает квалифицированным)",
          _transition(api, rfq7_id, "QUALIFICATION")[0] == 200
          and _transition(api, rfq7_id, "IN_PROGRESS")[0] == 200
          and _transition(api, rfq7_id, "QUOTATION")[0] == 200)
    q7 = _qual(api, rfq7_id)
    check("6.14. находок у квалифицированного RFQ нет", q7.get("findings") == [],
          f"findings={q7.get('findings')}")

    # ============ Сцена 7: межорганизационная изоляция ============
    print("\n▶ 7. Изоляция организаций: конфигурация org A не влияет на org B")
    api_b = Api()
    api_b.http.base_url = ISOLATED_BASE
    register(api_b, f"{TAG.lower()}-b@qua-test.example", f"{TAG}-org-B")
    org_b_id = db_rows(ISOLATED_DB, "SELECT id FROM organizations WHERE name=?", (f"{TAG}-org-B",))[0][0]
    client_b2 = api_b.data("POST", "/clients", {"name": f"{TAG}B Клиент"})
    rfqB = api_b.data("POST", "/rfqs", {"title": f"{TAG} RFQ-org-B",
                                        "client_id": client_b2["id"], "deadline": (
                                            dt.datetime.now(dt.timezone.utc)
                                            + dt.timedelta(days=1)).isoformat()})
    st7a, _ = api_b.try_req("GET", f"/rfqs/{rfq1['id']}/qualification")
    check("7.1. чужой RFQ → 404", st7a == 404, f"st={st7a}")
    qB = _qual(api_b, rfqB["id"])
    check("7.2. у org B квалификация не настроена (config org A не протекает)",
          qB.get("config", {}).get("state") == "NOT_CONFIGURED" and qB.get("active") is False,
          f"config={qB.get('config')}")
    st7b, _ = api_b.try_req("POST", f"/rfqs/{rfqB['id']}/transition", {"to_status": "QUALIFICATION"})
    check("7.3. переходы org B не блокируются настройкой org A", st7b == 200, f"st={st7b}")
    check("7.4. воркер разобрал событие org B", _wait_events(ISOLATED_DB, ("RFQ_CREATED", "RFQ_STATUS_CHANGED")))
    check("7.5. уведомлений квалификации org A в org B нет",
          len(_notifications(ISOLATED_DB, org_b_id, rfqB["id"], "RFQ_QUALIFICATION")) == 0
          and len(_notifications(ISOLATED_DB, org_b_id, rfqB["id"], "RFQ_QUALIFICATION_BLOCK")) == 0)
    check("7.6. правил квалификации у org B нет (sync — per-org)",
          len(_qual_rules(ISOLATED_DB, org_b_id)) == 0, f"rules={_qual_rules(ISOLATED_DB, org_b_id)}")

    # ============ Сцена 8: Clarification-цикл — повторный анализ (ТЗ 10.23) ============
    print("\n▶ 8. Ответ на уточнение → событие → AI-задача RFQ_ANALYZER (дедуп активных)")
    imp8 = _import_rfq(api, client_b["id"], [(f"{TAG} Датчик давления", 5.0, "шт")])
    rfq8_id = imp8.get("rfq_id")
    reqs8 = _reqs(api, rfq8_id)
    clar = api.data("POST", f"/rfqs/{rfq8_id}/clarifications",
                    {"question": f"{TAG} Уточнить марку кабеля?", "requirement_id": reqs8[0]["id"]})
    st8a, _ = api.try_req("POST", f"/rfqs/clarifications/{clar['id']}/action",
                          {"action": "ANSWER", "text": f"{TAG} Ответ: ВБШв 3х2.5"})
    check("8.1. ANSWER уточнения принят", st8a == 200, f"st={st8a}")
    check("8.2. событие RFQ_CLARIFICATION_ANSWERED зафиксировано в outbox",
          _wait_events(ISOLATED_DB, ("RFQ_CLARIFICATION_ANSWERED",)))
    ai_jobs = db_rows(ISOLATED_DB, "SELECT id, status, payload FROM jobs WHERE job_type='AI_ANALYSIS'")
    rfq8_jobs = [j for j in ai_jobs
                 if isinstance(j[2], str) and rfq8_id in j[2] and "RFQ_ANALYZER" in j[2]]
    check("8.3. AI-задача повторного анализа RFQ_ANALYZER поставлена",
          len(rfq8_jobs) >= 1, f"jobs={[(j[0], j[1]) for j in ai_jobs]}")
    check("8.4. воркер разобрал AI-очередь", _wait_jobs(ISOLATED_DB, "AI_ANALYSIS"))
    failed_clar = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM outbox_events WHERE status='FAILED' "
                                       "AND event_type='RFQ_CLARIFICATION_ANSWERED'")[0][0]
    check("8.5. событие уточнения без FAILED", failed_clar == 0, f"failed={failed_clar}")

    # ============ Сцена 9: гигиена контура ============
    print("\n▶ 9. Гигиена: без FAILED в outbox; job-очередь без хвостов (кроме AI-контура)")
    failed_outbox = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM outbox_events WHERE status='FAILED'")[0][0]
    check("9.1. ни одного FAILED события", failed_outbox == 0, f"failed_outbox={failed_outbox}")
    failed_jobs = db_rows(ISOLATED_DB, "SELECT COUNT(*) FROM jobs WHERE status='FAILED' "
                                       "AND job_type != 'AI_ANALYSIS'")[0][0]
    check("9.2. без FAILED job вне AI-контура (AI-задачи вне критериев среза)",
          failed_jobs == 0, f"failed_jobs={failed_jobs}")
    rules_final = _qual_rules(ISOLATED_DB, org_id)
    check("9.3. правила квалификации org A согласованы с финальной конфигурацией (3×ACTIVE)",
          len(rules_final) == 3 and all(r[1] == "ACTIVE" for r in rules_final),
          f"rules={rules_final}")

    print("\n" + "=" * 72)
    print(f"ИТОГО: проверок {CHECKS['n']}, провалено {len(failures)}")
    if failures:
        print("ПРОВАЛЕННЫЕ ПРОВЕРКИ:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("ВЕРДИКТ: PASS — Qualification RFQ (GAP-001/ТЗ 10.22) соответствует критериям W2-2")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
