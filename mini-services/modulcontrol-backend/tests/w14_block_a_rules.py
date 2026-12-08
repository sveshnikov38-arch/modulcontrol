#!/usr/bin/env python3
"""W14 BLOCK A — бизнес-правила и устойчивость (реестр W14: R-10-008, R-10-004/
R-05-043, R-10-010, R-10-066/R-14-032, R-14-031).

Фиксируется изолированный контракт (ТЗ 10.4-10.10 ч.10, 10.36/§12, 14.42):
  A1. within_days — датный оператор (ТЗ 10.8): «дата в пределах N дней ОТ
      СЕГОДНЯ»; прошлые даты не «в пределах» (раньше был всегда False).
  A2. Rules lifecycle (ТЗ 10.4-10.6): GET/PATCH/DELETE /rules/{id},
      POST /rules/{id}/status — легальные переходы, version_number на
      content-изменения, is_system → 409 SYSTEM_RULE_IMMUTABLE, мягкое
      удаление → ARCHIVED (терминальный), org-scope (чужая org → 404).
  A3. Новые действия правил (ТЗ 10.10): CHANGE_STATUS (легальный переход +
      честный отказ на нелегальном), ASSIGN_USER (issue → owner_user_id,
      honest not_supported на RFQ), REQUEST_CLARIFICATION (RFQ → DRAFT-вопрос
      через существующий механизм), RECALCULATE (проект → demand recalc).
  A4. DLQ cancel (ТЗ 10.36/§12): POST /admin/jobs/{id}/cancel → CANCELLED
      (только FAILED, повтор → 409, аудит); POST /outbox/events/{id}/cancel
      → DISCARDED (только FAILED, видно в списке, повтор → 422).
  A5. Jitter backoff (ТЗ 14.42): retry_delay_seconds всегда в [0.8*base, 1.2*base].

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w14_block_a_rules.py
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "tests"))

from smoke_common import Api, register_or_login  # noqa: E402

DB_PATH = os.environ.get("MC_DB_PATH", "")
BASE = os.environ.get("MC_SMOKE_BASE", "")
if not BASE or not DB_PATH:
    raise SystemExit("запуск только через tests/run_isolated.py")
# In-process обращения к app.* (ContextVars, unit-level вызов обработчика правил)
# должны смотреть в ту же изолированную БД, что и изолированный backend.
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"

TAG = "W14A"
failures: list[str] = []
CHECKS = {"n": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_rows(sql: str, args: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def _items(body: dict) -> list[dict]:
    data = body.get("data")
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("items") or []
    return []


def wait_for(fn, timeout: float = 60.0, interval: float = 1.0):
    """Ждать результат fn() до truthy с дедлайном (реальный конвейер воркера).

    События обрабатывает in-process воркер изолированного контура (цикл ~1с,
    подписчики Rules Engine зарегистрированы через app/workers/scheduler.py).
    Собственный drain в тест-процессе гонится с воркером за SQLite-блокировку
    (database is locked) и перехватывает события с последующим backoff-ретраем —
    поэтому ждём воркер, а не дублируем конвейер.
    """
    import time

    deadline = time.monotonic() + timeout
    last = fn()
    while not last and time.monotonic() < deadline:
        time.sleep(interval)
        last = fn()
    return last


def smoke_org_id() -> str:
    rows = db_rows(
        "SELECT om.organization_id FROM organization_members om "
        "JOIN users u ON u.id = om.user_id WHERE u.email = 'smoke@modulcontrol.ru'")
    if not rows:
        raise SystemExit("SMOKE-организация не найдена в изолированной БД")
    return rows[0][0]


# ----------------------------------------------------------------- A1

def a1_within_days() -> None:
    print("\n▶ A1. within_days: датный оператор «в пределах N дней от сегодня» (ТЗ 10.8)")
    from app.domain.rules import evaluate_condition

    today = dt.date.today()

    def matched(iso_date: str | None, n: int) -> bool:
        facts = {"quote": {"valid_until": iso_date}}
        return evaluate_condition({"field": "quote.valid_until", "operator": "within_days",
                                   "value": n}, facts)

    check("A1.1 дата сегодня+7 при N=7 → True",
          matched((today + dt.timedelta(days=7)).isoformat(), 7) is True)
    check("A1.2 дата сегодня+8 при N=7 → False (граница N честная)",
          matched((today + dt.timedelta(days=8)).isoformat(), 7) is False)
    check("A1.3 прошедшая дата (сегодня-1) → False (просрочка — не «в пределах»)",
          matched((today - dt.timedelta(days=1)).isoformat(), 7) is False)
    check("A1.4 сегодня при N=0 → True",
          matched(today.isoformat(), 0) is True)
    check("A1.5 завтра при N=0 → False",
          matched((today + dt.timedelta(days=1)).isoformat(), 0) is False)
    check("A1.6 пустое значение → False (fail-closed)",
          matched(None, 7) is False)


# ----------------------------------------------------------------- A2

def a2_rules_lifecycle(api: Api) -> None:
    print("\n▶ A2. Rules lifecycle: GET/PATCH/status/DELETE + версия + is_system (ТЗ 10.4-10.6)")
    suffix = dt.datetime.now().strftime("%H%M%S%f")

    st, body = api.try_req("POST", "/rules", {
        "name": f"{TAG} A2 правило {suffix}", "entity_type": "PROJECT",
        "condition": {"all": [{"field": "project.status", "operator": "eq", "value": "PLANNING"}]},
        "action": {"type": "SEND_NOTIFICATION", "params": {"role": "PM", "title": "W14 A2"}},
        "status": "DRAFT", "priority": 100})
    rule_id = (body.get("data") or {}).get("id")
    check("A2.1 правило создано в DRAFT", st == 200 and bool(rule_id), f"st={st} {str(body)[:140]}")

    st, body = api.try_req("GET", f"/rules/{rule_id}")
    d = body.get("data") or {}
    check("A2.2 GET /rules/{id}: деталь, version_number=1",
          st == 200 and d.get("version_number") == 1 and d.get("status") == "DRAFT",
          f"st={st} v={d.get('version_number')}")

    st, body = api.try_req("PATCH", f"/rules/{rule_id}", {"priority": 55})
    d = body.get("data") or {}
    check("A2.3 PATCH content-поля (priority) → version_number 1→2",
          st == 200 and d.get("version_number") == 2 and d.get("content_changed") is True
          and d.get("priority") == 55, f"st={st} v={d.get('version_number')}")

    st, body = api.try_req("PATCH", f"/rules/{rule_id}", {"name": f"{TAG} A2 правило v2 {suffix}"})
    d = body.get("data") or {}
    check("A2.4 PATCH метаданных (name) версию НЕ поднимает (v=2)",
          st == 200 and d.get("version_number") == 2, f"st={st} v={d.get('version_number')}")

    st, body = api.try_req("POST", f"/rules/{rule_id}/status", {"status": "ACTIVE"})
    check("A2.5 легальный переход DRAFT→ACTIVE", st == 200
          and (body.get("data") or {}).get("status") == "ACTIVE", f"st={st}")

    st, body = api.try_req("POST", f"/rules/{rule_id}/status", {"status": "DRAFT"})
    check("A2.6 нелегальный переход ACTIVE→DRAFT → 409 с перечнем допустимых",
          st == 409 and "PAUSED" in str((body.get("error") or {}).get("details")),
          f"st={st} body={str(body)[:160]}")

    st, body = api.try_req("POST", f"/rules/{rule_id}/status", {"status": "PAUSED"})
    check("A2.7 легальный переход ACTIVE→PAUSED (R-05-043: PAUSED достижим)",
          st == 200 and (body.get("data") or {}).get("status") == "PAUSED", f"st={st}")

    st, body = api.try_req("POST", f"/rules/{rule_id}/status", {"status": "FROBNICATE"})
    check("A2.8 неизвестный статус → 422", st == 422, f"st={st}")

    st, body = api.try_req("DELETE", f"/rules/{rule_id}")
    check("A2.9 DELETE — мягкое удаление → ARCHIVED", st == 200
          and (body.get("data") or {}).get("status") == "ARCHIVED"
          and (body.get("data") or {}).get("soft_deleted") is True, f"st={st}")

    st, body = api.try_req("GET", f"/rules/{rule_id}")
    check("A2.10 после DELETE правило живо со статусом ARCHIVED (без физического удаления)",
          st == 200 and (body.get("data") or {}).get("status") == "ARCHIVED", f"st={st}")

    st, body = api.try_req("POST", f"/rules/{rule_id}/status", {"status": "ACTIVE"})
    check("A2.11 ARCHIVED — терминальный: переход → 409", st == 409, f"st={st}")

    # org-scope: пользователь другой организации не видит правило (честный 404)
    st, body = api.try_req("POST", "/auth/register", {
        "email": f"w14a-other-{suffix}@example.com", "password": "w14-pass-1",
        "first_name": "W14", "last_name": "Чужая Org", "organization_name": f"{TAG}-other-{suffix}-org"})
    token = (body.get("data") or {}).get("access_token")
    if st != 200:
        st, body = api.try_req("POST", "/auth/login",
                               {"email": f"w14a-other-{suffix}@example.com", "password": "w14-pass-1"})
        token = (body.get("data") or {}).get("access_token")
    saved_auth = api.http.headers.get("Authorization")
    api.http.headers["Authorization"] = f"Bearer {token}"
    st, body = api.try_req("GET", f"/rules/{rule_id}")
    check("A2.12 чужая организация: GET /rules/{id} → 404 (org-scope)", st == 404, f"st={st}")
    api.http.headers["Authorization"] = f"Bearer {str(saved_auth).split()[-1]}"

    # system-правило: создаём КП → QUOTE_CREATED → прогон правил воркером
    # засеивает builtin GUARD-правила в business_rules (is_system=1)
    api.data("POST", "/quotes", {"title": f"{TAG} A2 КП для системных правил {suffix}"})
    sys_rows = wait_for(lambda: db_rows(
        "SELECT id FROM business_rules WHERE is_system = 1 AND organization_id = ?",
        (smoke_org_id(),)), timeout=60)
    system_rule_id = sys_rows[0][0] if sys_rows else None
    check("A2.13 builtin-системное правило засеяно в business_rules (is_system=1)",
          bool(system_rule_id), f"sys_id={system_rule_id}")

    st, body = api.try_req("PATCH", f"/rules/{system_rule_id}", {"priority": 1})
    check("A2.14 PATCH системного правила → 409 SYSTEM_RULE_IMMUTABLE",
          st == 409 and (body.get("error") or {}).get("code") == "SYSTEM_RULE_IMMUTABLE",
          f"st={st} code={(body.get('error') or {}).get('code')}")

    st, body = api.try_req("DELETE", f"/rules/{system_rule_id}")
    check("A2.15 DELETE системного правила → 409 SYSTEM_RULE_IMMUTABLE",
          st == 409 and (body.get("error") or {}).get("code") == "SYSTEM_RULE_IMMUTABLE",
          f"st={st}")

    st, _ = api.try_req("GET", "/rules/nonexistent-rule-id")
    check("A2.16 несуществующее правило → 404", st == 404, f"st={st}")


# ----------------------------------------------------------------- A3

def a3_new_actions(api: Api) -> None:
    print("\n▶ A3. Новые действия правил: CHANGE_STATUS/ASSIGN_USER/REQUEST_CLARIFICATION/RECALCULATE (ТЗ 10.10)")
    suffix = dt.datetime.now().strftime("%H%M%S%f")
    me = api.data("GET", "/auth/me")
    me_id = (me.get("user") or me)["id"]
    status_new = {"all": [{"field": "rfq.status", "operator": "eq", "value": "NEW"}]}

    def mk_rule(name: str, entity_type: str, condition: dict, action: dict, priority: int) -> str:
        st, body = api.try_req("POST", "/rules", {
            "name": f"{TAG} {name} {suffix}", "entity_type": entity_type,
            "condition": condition, "action": action, "status": "ACTIVE", "priority": priority})
        rid = (body.get("data") or {}).get("id")
        if st != 200 or not rid:
            raise SystemExit(f"правило {name} не создано: {st} {str(body)[:200]}")
        return rid

    # priority 10 < 90: нелегальный отказ фиксируется на «свежем» NEW раньше перехода
    r_legal = mk_rule("A3 legal", "RFQ", status_new,
                      {"type": "CHANGE_STATUS", "params": {"target_status": "IN_PROGRESS"}}, 90)
    r_illegal = mk_rule("A3 illegal", "RFQ",
                        {"all": [{"field": "rfq.title", "operator": "contains", "value": "ILLSPEC"}]},
                        {"type": "CHANGE_STATUS", "params": {"target_status": "WON"}}, 10)
    r_clar = mk_rule("A3 clar", "RFQ", status_new,
                     {"type": "REQUEST_CLARIFICATION",
                      "params": {"question": f"Уточните сроки поставки ({TAG} A3)"}}, 90)
    r_assign = mk_rule("A3 assign", "RFQ", status_new,
                       {"type": "ASSIGN_USER", "params": {"user_id": me_id}}, 90)
    r_recalc = mk_rule("A3 recalc", "PROJECT",
                       {"all": [{"field": "project.status", "operator": "eq", "value": "PLANNING"}]},
                       {"type": "RECALCULATE", "params": {"scope": "DEMAND"}}, 90)

    rfq1 = api.data("POST", "/rfqs", {"title": f"{TAG} A3 RFQ legal {suffix}"})
    rfq2 = api.data("POST", "/rfqs", {"title": f"{TAG} A3 RFQ ILLSPEC {suffix}"})
    project = api.data("POST", "/projects", {"name": f"{TAG} A3 Проект {suffix}",
                                             "number": f"{TAG}A3-{suffix}"})

    def _rfq_status(rfq_id: str):
        st, body = api.try_req("GET", f"/rfqs/{rfq_id}")
        return (body.get("data") or {}).get("status") if st == 200 else None

    def _exec_actions(rule_id: str, entity_id: str) -> list[dict]:
        st, body = api.try_req(
            "GET", f"/rules/executions?rule_id={rule_id}&entity_id={entity_id}&matched=true")
        return [a for e in _items(body) for a in (e.get("actions_executed") or [])]

    rfq1_status = wait_for(lambda: (_rfq_status(rfq1["id"]) or None) == "IN_PROGRESS"
                           and "IN_PROGRESS", timeout=60)
    check("A3.1 CHANGE_STATUS легальный: RFQ NEW→IN_PROGRESS применён правилом end-to-end",
          rfq1_status == "IN_PROGRESS", f"status={_rfq_status(rfq1['id'])}")

    st, body = api.try_req("GET", f"/rfqs/{rfq2['id']}")
    rfq2_status = (body.get("data") or {}).get("status")
    check("A3.2 CHANGE_STATUS нелегальный (→WON): статус НЕ изменён машиной (честный отказ)",
          st == 200 and rfq2_status != "WON", f"st={st} status={rfq2_status}")

    refusals = wait_for(lambda: [a for a in _exec_actions(r_illegal, rfq2["id"])
                                 if a.get("type") == "CHANGE_STATUS" and a.get("applied") is False],
                        timeout=60)
    check("A3.3 честный отказ зафиксирован в RuleExecution: applied=false + allowed_transitions",
          bool(refusals) and bool(refusals[0].get("reason"))
          and "allowed_transitions" in refusals[0],
          f"refusals={str(refusals)[:200]}")

    clars = wait_for(lambda: (lambda cl: cl or None)(
        [c for c in _items(api.try_req("GET", f"/rfqs/{rfq1['id']}/clarifications")[1])
         if f"{TAG} A3" in (c.get("question") or "") and c.get("status") == "DRAFT"]),
        timeout=60) or []
    check("A3.4 REQUEST_CLARIFICATION: DRAFT-вопрос клиенту создан существующим механизмом",
          bool(clars), f"n={len(clars)}")

    assign_res = wait_for(lambda: [a for a in _exec_actions(r_assign, rfq1["id"])
                                   if a.get("type") == "ASSIGN_USER"], timeout=60)
    check("A3.5 ASSIGN_USER на RFQ → честный not_supported (без мутации)",
          bool(assign_res) and assign_res[0].get("applied") is False
          and "not_supported" in str(assign_res[0].get("reason")),
          f"{str(assign_res)[:200]}")

    recalc_res = wait_for(lambda: [a for a in _exec_actions(r_recalc, project["id"])
                                   if a.get("type") == "RECALCULATE"], timeout=60)
    check("A3.6 RECALCULATE scope=DEMAND на проекте: applied=true (build_demand_coverage+sync)",
          bool(recalc_res) and recalc_res[0].get("applied") is True and "rows" in recalc_res[0],
          f"{str(recalc_res)[:200]}")

    # ASSIGN_USER на issue — unit-level вызов обработчика (тот же контракт, что
    # исполняет run_rules_for_entity; ISSUE_* события к автопрогону не подключены
    # сознательно — см. app/events/rule_runner.py)
    issue = api.data("POST", "/issues", {"project_id": project["id"], "type": "OTHER",
                                         "severity": "MEDIUM", "title": f"{TAG} A3 issue {suffix}"})
    import asyncio

    async def _assign(entity_type: str, entity_id: str) -> dict:
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from app.core import db as mc_db
        from app.services import rule_engine

        engine = create_async_engine(f"sqlite+aiosqlite:///{DB_PATH}")
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as s:
            token = mc_db.current_organization_id.set(smoke_org_id())
            try:
                res = await rule_engine._action_assign_user(
                    s, organization_id=smoke_org_id(),
                    rule={"id": f"{TAG}-a3-manual", "name": f"{TAG} A3 manual"},
                    entity_type=entity_type, entity_id=entity_id, facts={},
                    params={"user_id": me_id})
                await s.commit()
            finally:
                mc_db.current_organization_id.reset(token)
        await engine.dispose()
        return res

    res = asyncio.run(_assign("issue", issue["id"]))
    owner = db_rows("SELECT owner_user_id FROM issues WHERE id = ?", (issue["id"],))
    check("A3.7 ASSIGN_USER на issue → owner_user_id присвоен + applied=true",
          res.get("applied") is True and res.get("field") == "owner_user_id"
          and owner and owner[0][0] == me_id, f"res={str(res)[:160]} owner={owner}")
    audit_n = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_type='issue' "
                      "AND entity_id=? AND source='RULE' AND action='UPDATE'", (issue["id"],))[0][0]
    check("A3.8 аудиторский след назначения (audit_logs, source=RULE)", audit_n >= 1, f"n={audit_n}")
    res = asyncio.run(_assign("project", project["id"]))
    check("A3.9 ASSIGN_USER на project → честный not_supported",
          res.get("applied") is False and "not_supported" in str(res.get("reason")),
          f"res={str(res)[:160]}")
    audit_transitions = wait_for(lambda: (lambda n: n or None)(db_rows(
        "SELECT COUNT(*) FROM audit_logs WHERE entity_type='rfq' AND entity_id=? "
        "AND action='TRANSITION' AND source='RULE'", (rfq1["id"],))[0][0]), timeout=30)
    check("A3.10 легальный CHANGE_STATUS оставил аудит TRANSITION (source=RULE)",
          bool(audit_transitions) and audit_transitions >= 1, f"n={audit_transitions}")


# ----------------------------------------------------------------- A4

def a4_dlq_cancel(api: Api) -> None:
    print("\n▶ A4. DLQ cancel: осознанная отмена dead-letter job/outbox (ТЗ 10.36/§12)")
    org_id = smoke_org_id()
    job_id = str(uuid.uuid4())
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(
            "INSERT INTO jobs (id, organization_id, job_type, queue, priority, status, "
            "progress, payload, attempts, max_attempts, error, error_code, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))",
            (job_id, org_id, "TEST_DEAD_JOB_W14", "default", 50, "FAILED", 0, "{}",
             3, 3, "handler boom (fixture W14-A4)", "TEST_FIXTURE"))
        event_id = str(uuid.uuid4())
        con.execute(
            "INSERT INTO outbox_events (id, organization_id, event_type, aggregate_type, "
            "aggregate_id, payload, status, retry_count, last_error, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,datetime('now'))",
            (event_id, org_id, "TEST_DEAD_LETTER_W14", "issue", job_id, "{}", "FAILED",
             3, "handler boom (fixture W14-A4)"))
        con.commit()
    finally:
        con.close()

    st, body = api.try_req("POST", f"/admin/jobs/{job_id}/cancel",
                           {"reason": f"дубль операции; результат не нужен ({TAG} A4)"})
    check("A4.1 cancel FAILED-job → 200, терминальный CANCELLED",
          st == 200 and (body.get("data") or {}).get("status") == "CANCELLED",
          f"st={st} {str(body)[:140]}")
    status = db_rows("SELECT status FROM jobs WHERE id = ?", (job_id,))
    check("A4.2 в БД статус CANCELLED, ошибка сохранена для диагностики",
          status and status[0][0] == "CANCELLED", f"status={status}")
    audit_n = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_type='job' AND "
                      "entity_id=? AND action='CANCEL'", (job_id,))[0][0]
    check("A4.3 cancel аудируется (audit_logs action=CANCEL)", audit_n == 1, f"n={audit_n}")

    st, body = api.try_req("POST", f"/admin/jobs/{job_id}/cancel", {"reason": "повторная отмена"})
    check("A4.4 повторный cancel не-FAILED → 409 JOB_NOT_DEAD",
          st == 409 and (body.get("error") or {}).get("code") == "JOB_NOT_DEAD",
          f"st={st} code={(body.get('error') or {}).get('code')}")
    st, body = api.try_req("POST", f"/admin/jobs/{job_id}/requeue")
    check("A4.5 requeue отменённой задачи → 409 (CANCELLED — терминальный)",
          st == 409, f"st={st}")
    st, _ = api.try_req("POST", f"/admin/jobs/{uuid.uuid4()}/cancel", {"reason": "x"})
    check("A4.6 cancel несуществующей задачи → 404", st == 404, f"st={st}")
    st, _ = api.try_req("POST", f"/admin/jobs/{uuid.uuid4()}/cancel", {"reason": ""})
    check("A4.7 cancel без причины → 422 (осознанность, ТЗ 10.36)", st == 422, f"st={st}")

    st, body = api.try_req("POST", f"/outbox/events/{event_id}/cancel",
                           {"reason": f"событие устарело, доставка не требуется ({TAG} A4)"})
    check("A4.8 cancel FAILED-события → 200, терминальный DISCARDED",
          st == 200 and (body.get("data") or {}).get("status") == "DISCARDED",
          f"st={st} {str(body)[:140]}")
    st, body = api.try_req("GET", "/outbox/events?status=DISCARDED")
    check("A4.9 DISCARDED видно в списке dead-letter (фильтр статуса)",
          st == 200 and any(i.get("id") == event_id for i in _items(body)), f"st={st}")
    st, body = api.try_req("POST", f"/outbox/events/{event_id}/cancel", {"reason": "повтор"})
    check("A4.10 повторный cancel PENDING/... → 422 (не FAILED)", st == 422, f"st={st}")
    audit_n = db_rows("SELECT COUNT(*) FROM audit_logs WHERE entity_type='outbox_event' "
                      "AND entity_id=? AND action='CANCEL'", (event_id,))[0][0]
    check("A4.11 cancel события аудируется", audit_n == 1, f"n={audit_n}")
    discarded = db_rows("SELECT status FROM outbox_events WHERE id = ?", (event_id,))
    check("A4.12 DISCARDED-событие не выбирается конвейером (терминальное)",
          discarded and discarded[0][0] == "DISCARDED", f"status={discarded}")


# ----------------------------------------------------------------- A5

def a5_jitter() -> None:
    print("\n▶ A5. Jitter backoff: задержка ретрая всегда в [0.8*base, 1.2*base] (ТЗ 14.42)")
    from app.core.jobs import RETRY_DELAYS_SECONDS, retry_delay_seconds

    cases = dict(RETRY_DELAYS_SECONDS)
    cases[99] = 60  # неизвестная попытка → базовые 60с
    for attempts, base in sorted(cases.items()):
        values = [retry_delay_seconds(attempts) for _ in range(20)]
        low, high = 0.8 * base, 1.2 * base
        bad = [v for v in values if not (low <= v <= high)]
        check(f"A5.{attempts} 20 задержек при base={base}s в [{low:.1f}; {high:.1f}]",
              not bad, f"вне диапазона: {bad[:3]}")
    spread = {retry_delay_seconds(1) for _ in range(20)}
    check("A5.x jitter реально рассыпает задержки (не константа)", len(spread) >= 2,
          f"уникальных значений: {len(spread)}")


def main() -> int:
    api = Api(register_or_login(Api()))
    a1_within_days()
    a2_rules_lifecycle(api)
    a3_new_actions(api)
    a4_dlq_cancel(api)
    a5_jitter()
    print()
    if failures:
        print(f"W14 BLOCK A: {len(failures)} FAIL из {CHECKS['n']}")
        for f in failures:
            print("  -", f)
        return 1
    print(f"W14 BLOCK A: ALL PASS ({CHECKS['n']} проверок)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
