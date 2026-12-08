#!/usr/bin/env python3
"""W15 BLOCK A1 — ядро Rules Engine и контур поставок (реестр W15: R-10-005,
R-10-006, R-10-034, R-10-038, R-10-039, R-10-041).

Фиксируется изолированный контракт (ТЗ 10.3, 10.6, 10.34, 10.38-10.41):
  W1. Scope-фильтр применимости правил (R-10-005): GLOBAL/ORGANIZATION — все
      сущности org; PROJECT — только совпадение project_id из фактов (для
      entity_type=project — прямое сравнение; иначе fail-closed); домены
      entity-specific scope (DELIVERY → delivery и т.д.). unit + e2e (правило
      PROJECT-scope исполняется на своём проекте и не исполняется на чужом).
  W2. Приоритет tier + конфликт-политика (R-10-006): SYSTEM<ORGANIZATION<
      PROJECT<ENTITY; ALL_EXECUTE — все matched-правила исполняются (прежнее
      поведение); OVERRIDE (из JSON action) подавляет совпадающее более общее
      правило с записью причины; tier пишется в RuleExecution.context_snapshot.
  W3. net_need → CREATE_PURCHASE_REQUEST (R-10-034, ТЗ 10.34): флаг org
      procurement_rules.net_need_rule_active; PR через существующий контур
      (DRAFT, автономер PR-), позиции = net_need, цена/поставщик не выдумываются;
      дедуп открытого PR по (rule, source).
  W4. Delivery Inspection — 8 аспектов (R-10-038, ТЗ 10.38): quantity, equipment,
      article, manufacturer, serial, condition, documentation, substitution в
      summary.aspects; нет данных → NOT_CHECKED (не pass/fail).
  W5. Discrepancy-статусы (R-10-039, ТЗ 10.39): машина DELIVERY + BLOCKED и
      ACCEPTED_WITH_APPROVAL; INSPECTION→BLOCKED требует основания; AWA требует
      approved-замены (EquipmentAlternative) и оставляет аудит-след.
  W6. Execution Readiness (R-10-041, ТЗ 10.41): 5 чеков гейта
      (equipment/documents/wp-approved/prerequisites/permits); READY=false →
      422 со списком блокеров; READY=true фиксируется в wp.readiness.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w15_block_rules.py
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "tests"))

from smoke_common import Api, approve_request_for_order, register_or_login  # noqa: E402

DB_PATH = os.environ.get("MC_DB_PATH", "")
BASE = os.environ.get("MC_SMOKE_BASE", "")
if not BASE or not DB_PATH:
    raise SystemExit("запуск только через tests/run_isolated.py")
# In-process обращения к app.* (ContextVars, unit-level вызов хелперов движка)
# должны смотреть в ту же изолированную БД, что и изолированный backend.
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"

TAG = "W15A"
TODAY = dt.date.today().isoformat()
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


def db_exec(sql: str, args: tuple = ()) -> None:
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute(sql, args)
        con.commit()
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
    """Ждать результат fn() до truthy с дедлайном (реальный конвейер воркера)."""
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


def add_rule(rule_id: str, org_id: str, name: str, entity_type: str, condition: dict,
             action: dict, scope: str = "ORGANIZATION", project_id: str | None = None,
             priority: int = 10) -> None:
    db_exec(
        "INSERT INTO business_rules (id, organization_id, name, description, rule_type, "
        "scope, project_id, entity_type, condition, action, priority, status, "
        "version_number, is_system, created_at, updated_at) "
        "VALUES (?,?,?,'W15A fixture','VALIDATION',?,?,?,?,?,?, 'ACTIVE', 1, 0, "
        "datetime('now'), datetime('now'))",
        (rule_id, org_id, name, scope, project_id, entity_type,
         json.dumps(condition), json.dumps(action), priority))


def add_document(doc_id: str, org_id: str, project_id: str, doc_type: str, name: str) -> None:
    db_exec(
        "INSERT INTO documents (id, organization_id, entity_type, entity_id, document_type, "
        "name, status, review_required, source, created_at, updated_at) "
        "VALUES (?,?,'PROJECT',?,?,?,'UPLOADED',0,'UPLOAD',datetime('now'),datetime('now'))",
        (doc_id, org_id, project_id, doc_type, name))


def rule_executions(rule_id: str, entity_id: str, org_id: str) -> list[dict]:
    rows = db_rows(
        "SELECT condition_result, actions_executed, context_snapshot FROM rule_executions "
        "WHERE rule_id=? AND entity_id=? AND organization_id=? ORDER BY executed_at",
        (rule_id, entity_id, org_id))
    out = []
    for cond, actions, snap in rows:
        out.append({"condition_result": bool(cond),
                    "actions": json.loads(actions) if isinstance(actions, str) else (actions or []),
                    "snapshot": json.loads(snap) if isinstance(snap, str) else (snap or {})})
    return out


# ----------------------------------------------------------------- W1

def w1_scope() -> None:
    print("\n▶ W1. Scope-фильтр применимости правил (R-10-005)")
    from app.services.rule_engine import (RULE_TIER_ENTITY, RULE_TIER_ORGANIZATION,
                                          RULE_TIER_PROJECT, RULE_TIER_SYSTEM,
                                          rule_scope_applies, rule_tier)

    check("W1.1 scope GLOBAL применяется к любой сущности org",
          rule_scope_applies({"scope": "GLOBAL"}, "quote", {}) is True)
    check("W1.2 scope ORGANIZATION применяется (в т.ч. без фактов)",
          rule_scope_applies({"scope": "ORGANIZATION"}, "delivery", None) is True)
    check("W1.3 scope PROJECT: entity_type=project, project_id совпал (прямое сравнение)",
          rule_scope_applies({"scope": "PROJECT", "project_id": "P1"},
                             "project", {"project": {"id": "P1"}}) is True)
    check("W1.4 scope PROJECT: entity_type=project, другой проект → не применяется",
          rule_scope_applies({"scope": "PROJECT", "project_id": "P2"},
                             "project", {"project": {"id": "P1"}}) is False)
    check("W1.5 scope PROJECT: проект из фактов delivery совпал → применяется",
          rule_scope_applies({"scope": "PROJECT", "project_id": "P9"},
                             "delivery", {"delivery": {"id": "D1", "project_id": "P9"}}) is True)
    check("W1.6 scope PROJECT: проект из фактов delivery не совпал → не применяется",
          rule_scope_applies({"scope": "PROJECT", "project_id": "P1"},
                             "delivery", {"delivery": {"id": "D1", "project_id": "P9"}}) is False)
    check("W1.7 scope PROJECT без project_id из фактов (quote) → fail-closed",
          rule_scope_applies({"scope": "PROJECT", "project_id": "P1"},
                             "quote", {"quote": {"id": "Q1"}}) is False)
    check("W1.8 домен DELIVERY: delivery → применяется, quote → нет",
          rule_scope_applies({"scope": "DELIVERY"}, "delivery", {}) is True
          and rule_scope_applies({"scope": "DELIVERY"}, "quote", {}) is False)
    check("W1.9 домен PROCUREMENT: supplier_quote → применяется",
          rule_scope_applies({"scope": "PROCUREMENT"}, "supplier_quote", {}) is True
          and rule_scope_applies({"scope": "PROCUREMENT"}, "quote", {}) is False)
    check("W1.10 tier: SYSTEM=0 < ORGANIZATION=1 < PROJECT=2 < ENTITY=3",
          rule_tier({"is_system": True}) == RULE_TIER_SYSTEM
          and rule_tier({"scope": "ORGANIZATION"}) == RULE_TIER_ORGANIZATION
          and rule_tier({"scope": "PROJECT"}) == RULE_TIER_PROJECT
          and rule_tier({"scope": "DELIVERY"}) == RULE_TIER_ENTITY)


def w1_scope_e2e(api: Api) -> None:
    print("\n▶ W1e. Scope e2e: PROJECT-правило живёт на своём проекте (ТЗ 10.3)")
    org = smoke_org_id()
    suffix = dt.datetime.now().strftime("%H%M%S%f")
    rule_id = f"w15a-scope-{suffix}"
    p1 = api.data("POST", "/projects", {"name": f"{TAG} W1 проект A {suffix}",
                                        "number": f"{TAG}W1A-{suffix}"})
    p2 = api.data("POST", "/projects", {"name": f"{TAG} W1 проект B {suffix}",
                                        "number": f"{TAG}W1B-{suffix}"})
    add_rule(rule_id, org, f"{TAG} W1 scope-правило {suffix}", "PROJECT",
             {"all": [{"field": "project.status", "operator": "eq", "value": "PLANNING"}]},
             {"type": "SEND_NOTIFICATION", "params": {"role": "PM", "title": f"{TAG} W1"}},
             scope="PROJECT", project_id=p1["id"])
    # событие по СВОЕМУ проекту: PLANNING→ACTIVE требует project.update (OWNER — ок)
    api.data("POST", f"/projects/{p1['id']}/transition", {"to_status": "ACTIVE"})
    mine = wait_for(lambda: rule_executions(rule_id, p1["id"], org) or None)
    check("W1.11 PROJECT-правило исполнилось на своём проекте (RuleExecution записан)",
          bool(mine), f"executions={len(mine or [])}")
    import time

    time.sleep(4)  # окно на поздние события чужого проекта
    foreign = rule_executions(rule_id, p2["id"], org)
    check("W1.12 PROJECT-правило НЕ исполнилось на чужом проекте (scope-фильтр)",
          not foreign, f"executions={len(foreign)}")


# ----------------------------------------------------------------- W2

def w2_tier_override(api: Api) -> None:
    print("\n▶ W2. Приоритет tier + конфликт-политика OVERRIDE (R-10-006)")
    org = smoke_org_id()
    suffix = dt.datetime.now().strftime("%H%M%S%f")
    marker = f"{TAG}W2{suffix}"
    r_org = f"w15a-org-{suffix}"
    r_spec = f"w15a-spec-{suffix}"
    r_plain1 = f"w15a-plain1-{suffix}"
    r_plain2 = f"w15a-plain2-{suffix}"
    condition = {"all": [{"field": "quote.title", "operator": "contains", "value": marker}]}
    add_rule(r_org, org, f"{TAG} W2 org-правило {suffix}", "QUOTE", condition,
             {"type": "SEND_NOTIFICATION", "params": {"role": "PM", "title": f"{TAG} W2 org"}})
    add_rule(r_spec, org, f"{TAG} W2 entity-правило {suffix}", "QUOTE", condition,
             {"type": "SEND_NOTIFICATION", "params": {"role": "PM", "title": f"{TAG} W2 spec"},
              "conflict_policy": "OVERRIDE"}, scope="QUOTE")
    q1 = api.data("POST", "/quotes", {"title": f"{marker} OVERRIDE"})
    res = wait_for(lambda: (rule_executions(r_org, q1["id"], org)
                            and rule_executions(r_spec, q1["id"], org)) or None)
    check("W2.1 оба правила оценены на КП (RuleExecution записан)",
          bool(res), "исполнения не появились")
    org_exec = (rule_executions(r_org, q1["id"], org) or [{}])[-1]
    spec_exec = (rule_executions(r_spec, q1["id"], org) or [{}])[-1]
    check("W2.2 OVERRIDE: более общее правило (tier 1) подавлено — skipped=suppressed_by_override",
          org_exec.get("condition_result") is True
          and any(a.get("skipped") == "suppressed_by_override" for a in org_exec.get("actions") or []),
          f"actions={str(org_exec.get('actions'))[:160]}")
    check("W2.3 OVERRIDE: причина подавления записана со ссылкой на подавитель (tier 3)",
          any(a.get("suppressed_by") == r_spec and a.get("reason")
              for a in org_exec.get("actions") or []),
          f"actions={str(org_exec.get('actions'))[:200]}")
    check("W2.4 OVERRIDE: более специфичное правило (tier 3) исполнено штатно",
          spec_exec.get("condition_result") is True
          and any(a.get("type") == "SEND_NOTIFICATION" and "skipped" not in a
                  for a in spec_exec.get("actions") or []),
          f"actions={str(spec_exec.get('actions'))[:160]}")
    check("W2.5 tier в контексте: RuleExecution.context_snapshot.rule_tier 1 vs 3",
          org_exec.get("snapshot", {}).get("rule_tier") == 1
          and spec_exec.get("snapshot", {}).get("rule_tier") == 3,
          f"tiers={org_exec.get('snapshot', {}).get('rule_tier')}/"
          f"{spec_exec.get('snapshot', {}).get('rule_tier')}")
    check("W2.6 политика в контексте: специфичное правило — OVERRIDE из JSON action, "
          "общее — дефолт org ALL_EXECUTE",
          spec_exec.get("snapshot", {}).get("conflict_policy") == "OVERRIDE"
          and org_exec.get("snapshot", {}).get("conflict_policy") == "ALL_EXECUTE",
          f"policies={org_exec.get('snapshot', {}).get('conflict_policy')}/"
          f"{spec_exec.get('snapshot', {}).get('conflict_policy')}")

    # дефолт ALL_EXECUTE: два обычных правила (другой маркер, чтобы их не касался
    # OVERRIDE-подавитель из предыдущего кейса) — оба исполняются (прежнее поведение)
    marker2 = f"{TAG}W2P{suffix}"
    condition_plain = {"all": [{"field": "quote.title", "operator": "contains", "value": marker2}]}
    add_rule(r_plain1, org, f"{TAG} W2 plain1 {suffix}", "QUOTE", condition_plain,
             {"type": "SEND_NOTIFICATION", "params": {"role": "PM", "title": "p1"}})
    add_rule(r_plain2, org, f"{TAG} W2 plain2 {suffix}", "QUOTE", condition_plain,
             {"type": "SEND_NOTIFICATION", "params": {"role": "PM", "title": "p2"}})
    q2 = api.data("POST", "/quotes", {"title": f"{marker2} ALL"})
    wait_for(lambda: (rule_executions(r_plain1, q2["id"], org)
                      and rule_executions(r_plain2, q2["id"], org)) or None)
    p1_exec = (rule_executions(r_plain1, q2["id"], org) or [{}])[-1]
    p2_exec = (rule_executions(r_plain2, q2["id"], org) or [{}])[-1]
    check("W2.7 ALL_EXECUTE (дефолт): оба правила исполнены без подавления",
          p1_exec.get("condition_result") is True and p2_exec.get("condition_result") is True
          and not any(a.get("skipped") for a in p1_exec.get("actions") or [])
          and not any(a.get("skipped") for a in p2_exec.get("actions") or []),
          f"p1={str(p1_exec.get('actions'))[:120]} p2={str(p2_exec.get('actions'))[:120]}")


# ----------------------------------------------------------------- W3

def w3_net_need(api: Api) -> None:
    print("\n▶ W3. net_need → CREATE_PURCHASE_REQUEST + дедуп (R-10-034, ТЗ 10.34)")
    org = smoke_org_id()
    suffix = dt.datetime.now().strftime("%H%M%S%f")
    # безопасный дефолт: правило неактивно без ЯВНОГО флага организации
    st, body = api.try_req("PATCH", "/organization", {
        "settings": {"procurement_rules": {"enabled": True, "net_need_rule_active": True}}})
    cfg = ((body.get("data") or {}).get("settings") or {}).get("procurement_rules") or {}
    check("W3.1 конфигурация org принята (enabled + net_need_rule_active)",
          st == 200 and cfg.get("enabled") is True and cfg.get("net_need_rule_active") is True,
          f"st={st} cfg={cfg}")
    project = api.data("POST", "/projects", {"name": f"{TAG} W3 проект {suffix}",
                                             "number": f"{TAG}W3-{suffix}"})
    eq = api.data("POST", "/equipment", {"name": f"{TAG} W3 позиция {suffix}", "unit": "шт"})
    spec = api.data("POST", "/specifications", {"project_id": project["id"],
                                                "name": f"{TAG} W3 спецификация {suffix}"})
    version = api.data("POST", f"/projects/{project['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": f"{TAG} W3 позиция", "equipment_id": eq["id"],
                   "quantity": 4, "unit": "шт", "unit_price": 1000}]})
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")

    def _net_pr_rows() -> list[tuple]:
        return db_rows(
            "SELECT pr.id, pr.number, pr.status, pr.requested_by FROM procurement_requests pr "
            "JOIN audit_logs a ON a.entity_id = pr.id AND a.entity_type='procurement_request' "
            "AND a.source='RULE' AND a.action='CREATE' "
            "WHERE pr.project_id = ? AND pr.organization_id = ?", (project["id"], org))

    pr_rows = wait_for(lambda: _net_pr_rows() or None, timeout=90)
    check("W3.2 net_need>0 → заявка создана правилом (существующий контур PR)",
          bool(pr_rows), f"rows={pr_rows}")
    if not pr_rows:
        return
    pr_id, pr_number, pr_status, pr_requested_by = pr_rows[0]
    check("W3.3 PR в DRAFT (initial машины PROCUREMENT_REQUEST), автономер PR-*, без исполнителя",
          pr_status == "DRAFT" and pr_number.startswith("PR-") and not pr_requested_by,
          f"number={pr_number} status={pr_status} requested_by={pr_requested_by}")
    rule_rows = db_rows("SELECT id FROM business_rules WHERE name LIKE 'Закупочные правила: непокрытая потребность%'")
    rule_id = rule_rows[0][0] if rule_rows else None
    execs = rule_executions(rule_id, project["id"], org) if rule_id else []
    created = [a for e in execs for a in e["actions"]
               if a.get("type") == "CREATE_PURCHASE_REQUEST" and a.get("created") is True]
    check("W3.4 RuleExecution: CREATE_PURCHASE_REQUEST applied/created=true",
          bool(created) and created[0].get("purchase_request_id") == pr_id,
          f"actions={str(created)[:200]}")
    item = db_rows(
        "SELECT equipment_id, quantity, planned_price, supplier_id, status "
        "FROM procurement_request_items WHERE procurement_request_id = ?", (pr_id,))
    check("W3.5 позиция = net_need (4 шт), цена/поставщик НЕ выдуманы (NULL), status OPEN",
          bool(item) and item[0][0] == eq["id"] and float(item[0][1]) == 4.0
          and item[0][2] is None and item[0][3] is None and item[0][4] == "OPEN",
          f"item={item}")
    st, body = api.try_req("POST", f"/rules/{rule_id}/test",
                           {"entity_type": "PROJECT", "entity_id": project["id"]})
    check("W3.6 Rule Test на фактах проекта: matched=true (demand_net_need_max>0)",
          st == 200 and (body.get("data") or {}).get("matched") is True, f"st={st}")
    # дедуп: повторный прогон правила по тому же (rule, source) не создаёт второй PR
    api.data("POST", f"/projects/{project['id']}/transition", {"to_status": "ACTIVE"})
    wait_for(lambda: (lambda exs: exs if len(exs) > len(execs) else None)(
        rule_executions(rule_id, project["id"], org)), timeout=90)
    dedup = [a for e in rule_executions(rule_id, project["id"], org) for a in e["actions"]
             if a.get("type") == "CREATE_PURCHASE_REQUEST" and a.get("deduplicated") is True]
    pr_count = db_rows("SELECT COUNT(*) FROM procurement_requests WHERE project_id = ?",
                       (project["id"],))[0][0]
    check("W3.7 дедуп открытого PR по (rule, source): второй PR не создан, deduplicated=true",
          pr_count == 1 and bool(dedup),
          f"pr_count={pr_count} dedup={str(dedup)[:160]}")


# ----------------------------------------------------------------- W4

def w4_aspects(api: Api) -> None:
    print("\n▶ W4. Delivery Inspection: 8 аспектов, NOT_CHECKED без данных (R-10-038)")
    suffix = dt.datetime.now().strftime("%H%M%S%f")
    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} W4 поставщик {suffix}"})
    project = api.data("POST", "/projects", {"name": f"{TAG} W4 проект {suffix}",
                                             "number": f"{TAG}W4-{suffix}"})
    eq_full = api.data("POST", "/equipment", {"name": f"{TAG} W4 полный {suffix}", "unit": "шт"})
    eq_bare = api.data("POST", "/equipment", {"name": f"{TAG} W4 пустой {suffix}", "unit": "шт"})

    def _audit_of(delivery_id: str) -> dict:
        st, body = api.try_req("GET", f"/deliveries/{delivery_id}/audit")
        return (body.get("data") or {}) if st == 200 else {}

    # поставка 1: полные данные позиции (serial, condition) — но без заказа и документов
    d1 = api.data("POST", "/deliveries", {"project_id": project["id"],
                                          "supplier_id": supplier["id"],
                                          "number": f"{TAG}W4A-{suffix}",
                                          "delivery_date": TODAY})
    api.data("POST", f"/deliveries/{d1['id']}/receive", {
        "delivery_date": TODAY,
        "items": [{"equipment_id": eq_full["id"], "description": f"{TAG} W4 позиция A",
                   "ordered_quantity": 2, "delivered_quantity": 2,
                   "condition": "OK", "serial_numbers": [f"SN-{suffix}-1"]}]})
    a1 = wait_for(lambda: _audit_of(d1["id"]).get("summary") or None)
    # a1 — уже summary аудита (ключи deviations/findings/aspects)
    aspects = (a1 or {}).get("aspects") or {}
    check("W4.1 в аудите 8 аспектов осмотра (ТЗ 10.38)",
          set(aspects) == {"quantity", "equipment", "article", "manufacturer",
                           "serial", "condition", "documentation", "substitution"},
          f"aspects={aspects}")
    check("W4.2 serial: номера предоставлены → OK (не NOT_CHECKED)",
          aspects.get("serial") == "OK", f"aspects={aspects}")
    check("W4.3 documentation: документов поставки нет → NOT_CHECKED (не pass/fail)",
          aspects.get("documentation") == "NOT_CHECKED", f"aspects={aspects}")
    check("W4.4 article/manufacturer: заказа нет → NOT_CHECKED (отклонение не выдумывается)",
          aspects.get("article") == "NOT_CHECKED" and aspects.get("manufacturer") == "NOT_CHECKED",
          f"aspects={aspects}")
    check("W4.5 condition: состояние зафиксировано (OK) → OK",
          aspects.get("condition") == "OK", f"aspects={aspects}")
    check("W4.6 quantity: поставлено = заказано → OK",
          aspects.get("quantity") == "OK", f"aspects={aspects}")

    # поставка 2: минимальные данные (без serial/condition)
    d2 = api.data("POST", "/deliveries", {"project_id": project["id"],
                                          "supplier_id": supplier["id"],
                                          "number": f"{TAG}W4B-{suffix}",
                                          "delivery_date": TODAY})
    api.data("POST", f"/deliveries/{d2['id']}/receive", {
        "delivery_date": TODAY,
        "items": [{"equipment_id": eq_bare["id"], "description": f"{TAG} W4 позиция B",
                   "ordered_quantity": 1, "delivered_quantity": 1}]})
    a2 = wait_for(lambda: _audit_of(d2["id"]).get("summary") or None)
    aspects2 = (a2 or {}).get("aspects") or {}
    check("W4.7 serial/condition без данных → NOT_CHECKED (не pass/fail)",
          aspects2.get("serial") == "NOT_CHECKED" and aspects2.get("condition") == "NOT_CHECKED",
          f"aspects={aspects2}")
    ftypes = {f.get("type"): f.get("status") for f in ((a2 or {}).get("findings") or [])}
    check("W4.8 NOT_CHECKED-аспекты видны отдельными findings (SERIAL/CONDITION/DOCUMENTATION)",
          ftypes.get("SERIAL_CHECK") == "NOT_CHECKED"
          and ftypes.get("CONDITION_CHECK") == "NOT_CHECKED"
          and ftypes.get("DOCUMENTATION_CHECK") == "NOT_CHECKED",
          f"findings={ftypes}")


# ----------------------------------------------------------------- W5

def w5_discrepancy(api: Api) -> None:
    print("\n▶ W5. Discrepancy: BLOCKED / ACCEPTED_WITH_APPROVAL (R-10-039, ТЗ 10.39)")
    from app.domain import workflows

    check("W5.1 машина DELIVERY: INSPECTION→BLOCKED разрешён, BLOCKED→AWA разрешён",
          workflows.can_transition("DELIVERY", "INSPECTION", "BLOCKED")
          and workflows.can_transition("DELIVERY", "BLOCKED", "ACCEPTED_WITH_APPROVAL"))
    check("W5.2 машина DELIVERY: ACCEPTED→AWA запрещён (AWA достижим только из BLOCKED)",
          not workflows.can_transition("DELIVERY", "ACCEPTED", "ACCEPTED_WITH_APPROVAL"))
    check("W5.3 машина DELIVERY: из BLOCKED легальны только AWA/REJECTED",
          set(workflows.allowed_targets("DELIVERY", "BLOCKED")) ==
          {"ACCEPTED_WITH_APPROVAL", "REJECTED"},
          f"targets={workflows.allowed_targets('DELIVERY', 'BLOCKED')}")
    check("W5.4 AWA — терминальный статус (переходов из него нет)",
          not workflows.allowed_targets("DELIVERY", "ACCEPTED_WITH_APPROVAL"))

    suffix = dt.datetime.now().strftime("%H%M%S%f")
    org = smoke_org_id()
    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} W5 поставщик {suffix}"})
    project = api.data("POST", "/projects", {"name": f"{TAG} W5 проект {suffix}",
                                             "number": f"{TAG}W5-{suffix}"})
    eq = api.data("POST", "/equipment", {"name": f"{TAG} W5 позиция {suffix}", "unit": "шт"})
    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"],
                                                    "priority": "NORMAL"})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": eq["id"], "quantity": 3, "planned_price": 500})
    approve_request_for_order(api, pr["id"])
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": supplier["id"], "expected_delivery_date": TODAY})
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    dlv = api.data("POST", "/deliveries", {"project_id": project["id"],
                                           "purchase_order_id": po["id"],
                                           "supplier_id": supplier["id"],
                                           "number": f"{TAG}W5-{suffix}",
                                           "delivery_date": TODAY})
    api.data("POST", f"/deliveries/{dlv['id']}/receive", {
        "delivery_date": TODAY,
        "items": [{"purchase_order_item_id": po_items[0]["id"],
                   "equipment_id": eq["id"], "delivered_quantity": 3}]})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "INSPECTION"})
    st, body = api.try_req("POST", f"/deliveries/{dlv['id']}/transition",
                           {"to_status": "BLOCKED"})
    check("W5.5 BLOCKED без основания → 422 (основание блокировки обязательно)",
          st == 422, f"st={st}")
    st, body = api.try_req("POST", f"/deliveries/{dlv['id']}/transition",
                           {"to_status": "BLOCKED",
                            "reason": f"WRONG_ITEM: ожидание {TAG}, поставка иная ({suffix})"})
    check("W5.6 BLOCKED с основанием → 200, статус BLOCKED",
          st == 200 and (body.get("data") or {}).get("status") == "BLOCKED", f"st={st}")
    st, body = api.try_req("POST", f"/deliveries/{dlv['id']}/transition",
                           {"to_status": "ACCEPTED_WITH_APPROVAL",
                            "reason": f"согласование замены {suffix}"})
    check("W5.7 AWA без согласованной замены → 422 (approved substitution обязательна)",
          st == 422, f"st={st} body={str(body)[:140]}")
    # fixture: approved EquipmentAlternative по оборудованию позиции заказа
    alt_eq = api.data("POST", "/equipment", {"name": f"{TAG} W5 альтернатива {suffix}", "unit": "шт"})
    db_exec(
        "INSERT INTO equipment_alternatives (id, organization_id, source_equipment_id, "
        "alternative_equipment_id, classification, reason, approved, created_at, updated_at) "
        "VALUES (?,?,?,?,'EQUIVALENT','W15A approved substitution fixture',1,"
        "datetime('now'),datetime('now'))",
        (str(uuid.uuid4()), org, eq["id"], alt_eq["id"]))
    st, body = api.try_req("POST", f"/deliveries/{dlv['id']}/transition",
                           {"to_status": "ACCEPTED_WITH_APPROVAL",
                            "reason": f"замена согласована (change request), ref {suffix}"})
    check("W5.8 AWA с approved-заменой → 200, статус ACCEPTED_WITH_APPROVAL",
          st == 200 and (body.get("data") or {}).get("status") == "ACCEPTED_WITH_APPROVAL",
          f"st={st} body={str(body)[:140]}")
    audit_row = wait_for(lambda: (lambda r: r if r else None)(
        db_rows("SELECT new_value FROM audit_logs WHERE entity_type='delivery' "
                "AND entity_id=? AND action='TRANSITION' AND new_value LIKE '%approved_substitution%'",
                (dlv["id"],))), timeout=30)
    check("W5.9 аудит перехода несёт след согласованной замены (approved_substitution)",
          bool(audit_row), "аудит-запись не найдена")


# ----------------------------------------------------------------- W6

def w6_readiness(api: Api) -> None:
    print("\n▶ W6. Execution Readiness: 5 чеков, READY=false/true (R-10-041, ТЗ 10.41)")
    suffix = dt.datetime.now().strftime("%H%M%S%f")
    org = smoke_org_id()
    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} W6 поставщик {suffix}"})
    project = api.data("POST", "/projects", {"name": f"{TAG} W6 проект {suffix}",
                                             "number": f"{TAG}W6-{suffix}"})
    eq = api.data("POST", "/equipment", {"name": f"{TAG} W6 позиция {suffix}", "unit": "шт"})
    spec = api.data("POST", "/specifications", {"project_id": project["id"],
                                                "name": f"{TAG} W6 спецификация {suffix}"})
    version = api.data("POST", f"/projects/{project['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": f"{TAG} W6 позиция", "equipment_id": eq["id"],
                   "quantity": 5, "unit": "шт", "unit_price": 100}]})
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")
    wp1 = api.data("POST", "/work-packages", {"project_id": project["id"],
                                              "name": f"{TAG} W6 пакет 1 {suffix}"})
    api.data("POST", f"/work-packages/{wp1['id']}/transition", {"to_status": "READY"})
    st, body = api.try_req("POST", f"/work-packages/{wp1['id']}/transition",
                           {"to_status": "IN_PROGRESS"})
    err = body.get("error") or {}
    blockers = ((err.get("details") or {}).get("blockers") or [])
    check("W6.1 READY=false: переход в IN_PROGRESS → 422 со списком блокеров",
          st == 422 and len(blockers) >= 3, f"st={st} blockers={str(blockers)[:220]}")
    check("W6.2 среди блокеров — Equipment available (потребность есть, поставок нет)",
          any("Equipment available" in b for b in blockers),
          f"blockers={str(blockers)[:220]}")
    check("W6.3 среди блокеров — Documents/permits (нет ни одного документа проекта)",
          any("Documents available" in b for b in blockers)
          and any("permits" in b for b in blockers),
          f"blockers={str(blockers)[:220]}")

    # READY=true: поставка принята (полная), документ проекта + разрешительный документ
    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"],
                                                    "priority": "NORMAL"})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": eq["id"], "quantity": 5, "planned_price": 100})
    approve_request_for_order(api, pr["id"])
    po = api.data("POST", f"/procurement-requests/{pr['id']}/place-order",
                  {"supplier_id": supplier["id"], "expected_delivery_date": TODAY})
    api.data("POST", f"/purchase-orders/{po['id']}/transition", {"to_status": "CONFIRMED"})
    po_items = api.data("GET", f"/purchase-orders/{po['id']}/items")
    dlv = api.data("POST", "/deliveries", {"project_id": project["id"],
                                           "purchase_order_id": po["id"],
                                           "supplier_id": supplier["id"],
                                           "number": f"{TAG}W6-{suffix}",
                                           "delivery_date": TODAY})
    api.data("POST", f"/deliveries/{dlv['id']}/receive", {
        "delivery_date": TODAY,
        "items": [{"purchase_order_item_id": po_items[0]["id"],
                   "equipment_id": eq["id"], "delivered_quantity": 5}]})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "INSPECTION"})
    api.data("POST", f"/deliveries/{dlv['id']}/transition", {"to_status": "ACCEPTED"})
    add_document(str(uuid.uuid4()), org, project["id"], "OTHER", f"{TAG} W6 документ проекта {suffix}")
    add_document(str(uuid.uuid4()), org, project["id"], "PERMIT",
                 f"{TAG} W6 наряд-допуск {suffix}")
    wp2 = api.data("POST", "/work-packages", {"project_id": project["id"],
                                              "name": f"{TAG} W6 пакет 2 {suffix}"})
    api.data("POST", f"/work-packages/{wp2['id']}/transition", {"to_status": "READY"})
    st, body = api.try_req("POST", f"/work-packages/{wp2['id']}/transition",
                           {"to_status": "IN_PROGRESS"})
    check("W6.4 READY=true: после поставки/документов/permits переход разрешён (200 IN_PROGRESS)",
          st == 200 and (body.get("data") or {}).get("status") == "IN_PROGRESS",
          f"st={st} body={str(body)[:160]}")
    readiness = db_rows("SELECT readiness FROM work_packages WHERE id = ?", (wp2["id"],))
    gate = ((json.loads(readiness[0][0]) if readiness and readiness[0][0] else {})
            .get("readiness_gate") or {})
    check("W6.5 результат гейта зафиксирован в wp.readiness (ТЗ 10.41): 5 чеков, все available",
          gate.get("ready") is True and len(gate.get("checks") or {}) == 5
          and all(c.get("available") for c in (gate.get("checks") or {}).values()),
          f"gate={str(gate)[:240]}")


def main() -> int:
    api = Api(register_or_login(Api()))
    w1_scope()
    w1_scope_e2e(api)
    w2_tier_override(api)
    w3_net_need(api)
    w4_aspects(api)
    w5_discrepancy(api)
    w6_readiness(api)
    print()
    if failures:
        print(f"W15 BLOCK A1: {len(failures)} FAIL из {CHECKS['n']}")
        for f in failures:
            print("  -", f)
        return 1
    print(f"W15 BLOCK A1: ALL PASS ({CHECKS['n']} проверок)")
    return 0


# W15-A2: точка входа перенесена в конец файла (после маркера APPEND) — блоки
# W7-W11 добавлены ниже; полный прогон W1-W11 делает main_a2() (см. конец файла).


# --- W15-A2 APPEND BELOW ---
#!/usr/bin/env python3
# =============================================================================
# W15 BLOCK A2 — риски/SLA/версионирование (реестр W15: R-10-051, R-10-071,
# R-10-072, R-10-073, R-10-075, R-10-076/077/078, R-10-088).
#
#   W7. Риск-правила (ТЗ 10.51/10.71/10.72):
#       - sys-critical-delivery-risk (PROJECT): факт critical_equipment_not_delivered
#         (demand-coverage, критичное = equipment.technical_attributes["critical"];
#         пусто → факт None → правило молчит) AND days_to_deadline < N
#         (org settings risk_escalation.deadline_days, дефолт 3) → CREATE_RISK
#         (CRITICAL) → ESCALATE(role=PM, create_task=true);
#       - sys-margin-forecast-risk (PROJECT): forecast_margin_percent =
#         (planned_revenue − current_cost)/planned_revenue·100 (None при
#         planned_revenue<=0) < org minimum_margin → CREATE_RISK(FINANCIAL);
#       - sys-supplier-risk (DELIVERY): supplier_delay_rate (late/total по
#         фактическим приёмкам; приёмок < 3 → None) > порога org
#         (risk_escalation.supplier_delay_rate, дефолт 0.3) AND is_critical →
#         CREATE_RISK(SUPPLY) → TRIGGER_AI_ANALYSIS (Job честно queued).
#   W8. Client Risk (ТЗ 10.73, R-10-073): реальные метрики (платежи-просрочки по
#       Revenue PLANNED в прошлом — честный прокси, цикл переговоров RFQ→КП,
#       изменения ChangeRequest, претензии Issues); нет данных → None; нет метрик
#       вовсе → insufficient_data; пороги org settings client_risk; факты
#       client_risk_* в _rfq_facts; GET /clients/{id}/risk.
#   W9. Лестница эскалации (ТЗ 10.75, R-10-075): overdue_days → ступень из org
#       settings task_escalation_ladder (дефолт 0/1/3/5); тип ESCALATION_LADDER_T{n};
#       дедуп на (task, step); T+0 → ответственному сохранён.
#   W10. SLA Engine (ТЗ 10.77-10.78, R-10-076/077/078): due = N рабочих дней от
#       старта (календарь rule_engine); 4 вида скана; violation → Issue (fingerprint)
#       + ESCALATION-задача (source_id) + notify (24ч); повторный скан — 0 новых;
#       выключенный SLA → 0 действий.
#   W11. Workflow Versioning (ТЗ 10.88, R-10-088): активация версии (NEW_ONLY)
#       через POST /admin/workflows/activate; пиннинг при создании RFQ;
#       старый RFQ не получает v2; resolve пиннинг; аудит.
# =============================================================================

import asyncio as _aio  # noqa: E402

# W15-A2 W9/W10 вызывают поверхности планировщика (overdue_task_escalation,
# SLA-скан) — контракт storage-isolation (SIH) требует ЯВНОГО объявления
# обязательной изоляции тестового процесса. Запуск легален только через
# tests/run_isolated.py, который инъецирует канонический маркер корня и
# изолированные MC_STORAGE_DIR/MC_BACKUP_OFFSITE_DIR; гард ниже валидирует
# объявленный корень и пути (в изолированном контуре — no-op по значениям).
from storage_isolation import require_isolated_storage  # noqa: E402

_A2_STORAGE_ROOT = os.environ.get("MODULCONTROL_TEST_STORAGE_ROOT", "").strip()
if not _A2_STORAGE_ROOT:
    raise SystemExit("запуск только через tests/run_isolated.py (маркер изоляции storage не задан)")
require_isolated_storage(_A2_STORAGE_ROOT,
                         purpose="w15_block_rules A2: поверхности scheduler/SLA")

_ORG_CACHE: dict[str, str] = {}


def a2_org() -> str:
    key = "org"
    if key not in _ORG_CACHE:
        _ORG_CACHE[key] = smoke_org_id()
    return _ORG_CACHE[key]


def run_with_session(fn, org_id: str):
    """Выполнить async fn(session) на СВОЕЙ сессии к изолированной БД теста.

    Отдельный engine (как в regression_demand_event_recalc): in-process вызовы
    сервисов/факт-билдеров смотрят в ту же изолированную БД, что и backend;
    tenant-контекст выставлен на время вызова.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core import db as db_mod

    async def _runner():
        engine = create_async_engine(f"sqlite+aiosqlite:///{DB_PATH}",
                                     connect_args={"timeout": 20})
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as session:
                token = db_mod.current_organization_id.set(org_id)
                try:
                    return await fn(session)
                finally:
                    db_mod.current_organization_id.reset(token)
        finally:
            await engine.dispose()

    return _aio.run(_runner())


def grant_system_role(org: str, email: str, role_name: str) -> None:
    """Фикстура: системная роль пользователю (лестница/эскалации адресуют роли)."""
    users = db_rows("SELECT id FROM users WHERE email=?", (email,))
    roles = db_rows("SELECT id FROM roles WHERE name=? AND organization_id IS NULL", (role_name,))
    if not users or not roles:
        return
    db_exec("INSERT OR IGNORE INTO user_roles (user_id, role_id, organization_id) VALUES (?,?,?)",
            (users[0][0], roles[0][0], org))


def notif_count(ntype: str, entity_id: str) -> int:
    return db_rows("SELECT COUNT(*) FROM notifications WHERE type=? AND entity_id=?",
                   (ntype, entity_id))[0][0]


def _project_facts_unit(org: str, project_id: str) -> dict:
    async def _fn(session):
        from app.services import rule_engine

        return await rule_engine._project_facts(session, org, project_id)

    return run_with_session(_fn, org) or {}


def _delivery_facts_unit(org: str, delivery_id: str) -> dict:
    async def _fn(session):
        from app.services import rule_engine

        return await rule_engine._delivery_facts(session, org, delivery_id)

    return run_with_session(_fn, org) or {}


def _rfq_facts_unit(org: str, rfq_id: str) -> dict:
    async def _fn(session):
        from app.services import rule_engine

        return await rule_engine.build_facts(session, org, "rfq", rfq_id)

    return run_with_session(_fn, org) or {}


def _resolve_workflow_unit(org: str, entity_type: str, entity_id: str):
    async def _fn(session):
        from app.services import workflow_versioning_service as wv

        return await wv.resolve_for_entity(session, org, entity_type, entity_id)

    return run_with_session(_fn, org)


def _sla_scan_once(org: str) -> list[dict]:
    async def _fn(session):
        from app.services import sla_service

        results = await sla_service.run_sla_scan(session, org)
        await session.commit()
        return results

    return run_with_session(_fn, org) or []


def _sla_counts() -> tuple[int, int, int]:
    issues = db_rows("SELECT COUNT(*) FROM issues WHERE source_type='SLA'")[0][0]
    tasks = db_rows("SELECT COUNT(*) FROM tasks WHERE source_type='SLA'")[0][0]
    notifs = db_rows("SELECT COUNT(*) FROM notifications WHERE type='SLA_VIOLATION'")[0][0]
    return int(issues), int(tasks), int(notifs)


def _rule_id_by_name(name_prefix: str) -> str | None:
    rows = db_rows("SELECT id FROM business_rules WHERE name LIKE ?", (name_prefix + "%",))
    return rows[0][0] if rows else None


# ----------------------------------------------------------------- W7

def w7_risk_rules(api: Api) -> None:
    print("\n▶ W7. Риск-правила: критичные поставки / прогнозная маржа / поставщик "
          "(R-10-051/071/072)")
    org = a2_org()
    suffix = dt.datetime.now().strftime("%H%M%S%f")
    user_id = db_rows("SELECT id FROM users WHERE email='smoke@modulcontrol.ru'")[0][0]
    # адресация эскалаций по ролям: у SMOKE-владельца должны быть носители ролей
    grant_system_role(org, "smoke@modulcontrol.ru", "ADMIN")
    grant_system_role(org, "smoke@modulcontrol.ru", "PROJECT_MANAGER")
    # пороги Risk Escalation — org settings (ТЗ 10.89), дефолты как в ТЗ
    st, body = api.try_req("PATCH", "/organization", {
        "settings": {"risk_escalation": {"deadline_days": 3, "supplier_delay_rate": 0.3}}})
    cfg = ((body.get("data") or {}).get("settings") or {}).get("risk_escalation") or {}
    check("W7.0 пороги risk_escalation приняты org settings (deadline_days=3, delay=0.3)",
          st == 200 and float(cfg.get("deadline_days", 0)) == 3.0
          and float(cfg.get("supplier_delay_rate", 0)) == 0.3, f"st={st} cfg={cfg}")

    # --- фикстуры проектов -------------------------------------------------
    eq_crit = api.data("POST", "/equipment", {
        "name": f"{TAG} W7 критичная позиция {suffix}", "unit": "шт",
        "technical_attributes": {"critical": True}})
    eq_plain = api.data("POST", "/equipment", {
        "name": f"{TAG} W7 обычная позиция {suffix}", "unit": "шт"})
    proj_crit = api.data("POST", "/projects", {
        "name": f"{TAG} W7 проект крит-поставки {suffix}", "number": f"{TAG}W7C-{suffix}",
        "planned_end_date": (dt.date.today() + dt.timedelta(days=2)).isoformat()})
    spec = api.data("POST", "/specifications", {"project_id": proj_crit["id"],
                                                "name": f"{TAG} W7 спецификация {suffix}"})
    version = api.data("POST", f"/projects/{proj_crit['id']}/specifications", {
        "specification_id": spec["id"],
        "items": [{"name": f"{TAG} W7 критичная позиция", "equipment_id": eq_crit["id"],
                   "quantity": 2, "unit": "шт", "unit_price": 1000}]})
    api.data("POST", f"/specification-versions/{version['version_id']}/approve")
    proj_margin = api.data("POST", "/projects", {
        "name": f"{TAG} W7 проект маржа {suffix}", "number": f"{TAG}W7M-{suffix}",
        "planned_revenue": 100000})
    # затраты (финансовый канон: ACTUAL через существующий контур costs) — ДО юнит-
    # проверки факта прогнозной маржи
    api.data("POST", "/costs", {
        "project_id": proj_margin["id"], "category": "EQUIPMENT", "amount": 95000,
        "status": "ACTUAL", "source_type": "MANUAL",
        "source_id": f"W15A2-margin-fixture-{suffix}",
        "description": f"{TAG} W7 фиксация затрат проекта (основание {suffix})"})

    # --- юнит факт-билдеров (честные None/списки) ---------------------------
    facts_crit = _project_facts_unit(org, proj_crit["id"])
    check("W7.1 факт critical_equipment_not_delivered: критичная позиция 2 required/0 "
          "delivered → список с shortage, breach=True (дедлайн сегодня+2 < 3)",
          isinstance(facts_crit.get("critical_equipment_not_delivered"), list)
          and len(facts_crit["critical_equipment_not_delivered"]) == 1
          and float(facts_crit["critical_equipment_not_delivered"][0]["shortage"]) == 2.0
          and facts_crit.get("critical_delivery_risk") is True,
          f"facts={str(facts_crit.get('critical_equipment_not_delivered'))[:200]} "
          f"breach={facts_crit.get('critical_delivery_risk')}")
    check("W7.2 факт forecast_margin_percent без planned_revenue → None (правило молчит)",
          facts_crit.get("forecast_margin_percent") is None,
          f"forecast={facts_crit.get('forecast_margin_percent')}")
    facts_margin = _project_facts_unit(org, proj_margin["id"])
    check("W7.3 факт forecast_margin_percent = (100000−95000)/100000·100 ≈ 5% "
          "(канонические агрегаты: план сделки + current_cost)",
          facts_margin.get("forecast_margin_percent") is not None
          and abs(float(facts_margin["forecast_margin_percent"]) - 5.0) < 0.5,
          f"forecast={facts_margin.get('forecast_margin_percent')}")
    check("W7.4 факт critical_equipment_not_delivered без критичных позиций → None, "
          "breach=False (правило молчит, не выдумывает)",
          facts_margin.get("critical_equipment_not_delivered") is None
          and facts_margin.get("critical_delivery_risk") is False,
          f"crit={facts_margin.get('critical_equipment_not_delivered')} "
          f"breach={facts_margin.get('critical_delivery_risk')}")

    # --- e2e R-10-051: риск + эскалация по событию проекта ------------------
    api.data("POST", f"/projects/{proj_crit['id']}/transition", {"to_status": "ACTIVE"})
    rule_risk = _rule_id_by_name("Риск: критичное оборудование")
    risk_rows = wait_for(lambda: (lambda r: r if r else None)(db_rows(
        "SELECT id, category, risk_level, status FROM risks WHERE project_id=? AND "
        "source_type='RULE' AND source_id=?", (proj_crit["id"], f"{rule_risk}:{proj_crit['id']}"))),
        timeout=90)
    check("W7.5 e2e R-10-051: CREATE_RISK по правилу — риск CRITICAL/SCHEDULE создан",
          bool(risk_rows) and risk_rows[0][2] == "CRITICAL" and risk_rows[0][1] == "SCHEDULE",
          f"rows={risk_rows}")
    task_rows = wait_for(lambda: (lambda r: r if r else None)(db_rows(
        "SELECT id, status, assignee_id FROM tasks WHERE source_type='RULE' AND source_id=?",
        (f"{rule_risk}:{proj_crit['id']}",))), timeout=90)
    check("W7.6 e2e R-10-051: ESCALATE create_task=true — авто-задача правила создана",
          bool(task_rows) and task_rows[0][1] in ("NEW", "IN_PROGRESS"),
          f"rows={task_rows}")
    notif_ok = wait_for(lambda: notif_count("RISK_ESCALATION", proj_crit["id"]) or None,
                        timeout=60)
    check("W7.7 e2e R-10-051: уведомление роли (RISK_ESCALATION) отправлено",
          bool(notif_ok), f"count={notif_count('RISK_ESCALATION', proj_crit['id'])}")

    # --- e2e R-10-071: FINANCIAL-риск по прогнозной марже -------------------
    api.data("POST", f"/projects/{proj_margin['id']}/transition", {"to_status": "ACTIVE"})
    rule_margin = _rule_id_by_name("Риск: прогнозная маржа")
    margin_risk = wait_for(lambda: (lambda r: r if r else None)(db_rows(
        "SELECT id, category, risk_level FROM risks WHERE project_id=? AND "
        "source_type='RULE' AND source_id=?",
        (proj_margin["id"], f"{rule_margin}:{proj_margin['id']}"))), timeout=90)
    check("W7.8 e2e R-10-071: MARGIN_RISK — риск FINANCIAL создан (прогноз 5% < минимума)",
          bool(margin_risk) and margin_risk[0][1] == "FINANCIAL",
          f"rows={margin_risk}")

    # --- e2e R-10-072: поставщик с систематическими срывами -----------------
    supplier = api.data("POST", "/suppliers", {"name": f"{TAG} W7 срывающий поставщик {suffix}"})
    supplier2 = api.data("POST", "/suppliers", {"name": f"{TAG} W7 новый поставщик {suffix}"})

    def _make_delivery(sup_id: str, dnum: str, promised_days_ago: int, eq_id: str) -> dict:
        d = api.data("POST", "/deliveries", {
            "project_id": proj_crit["id"], "supplier_id": sup_id, "number": dnum,
            "delivery_date": (dt.date.today() - dt.timedelta(days=promised_days_ago)).isoformat()})
        # приёмка БЕЗ delivery_date в теле: обещанная дата сохраняется (receive не
        # перезаписывает), received_at=сейчас → приёмка позже обещанного = late
        api.data("POST", f"/deliveries/{d['id']}/receive", {
            "items": [{"equipment_id": eq_id, "description": dnum,
                       "ordered_quantity": 1, "delivered_quantity": 1}]})
        return d

    # 2 приёмки у нового поставщика: статистика < 3 → rate None (не выдумывается)
    d_s1 = _make_delivery(supplier2["id"], f"{TAG}W7S2A-{suffix}", 1, eq_plain["id"])
    d_s2 = _make_delivery(supplier2["id"], f"{TAG}W7S2B-{suffix}", 1, eq_plain["id"])
    facts_s2 = _delivery_facts_unit(org, d_s2["id"])
    check("W7.9 факт supplier_delay_rate при < 3 приёмок → None (статистика честная), "
          "total=2",
          facts_s2.get("supplier_delay_rate") is None
          and facts_s2.get("supplier_deliveries_total") == 2,
          f"rate={facts_s2.get('supplier_delay_rate')} total={facts_s2.get('supplier_deliveries_total')}")
    check("W7.10 факт delivery.is_critical без критичного оборудования → False "
          "(не выдумываем критичность)",
          facts_s2.get("is_critical") is False, f"is_critical={facts_s2.get('is_critical')}")

    # 3 просроченные + 1 критичная просроченная поставка у основного поставщика
    for i in (1, 2, 3):
        _make_delivery(supplier["id"], f"{TAG}W7L{i}-{suffix}", 5, eq_plain["id"])
    d_crit = _make_delivery(supplier["id"], f"{TAG}W7C-{suffix}", 2, eq_crit["id"])
    facts_d4 = _delivery_facts_unit(org, d_crit["id"])
    check("W7.11 факт supplier_delay_rate = 1.0 (4/4 поздних) > порога 0.3 → breach, "
          "is_critical=True",
          facts_d4.get("supplier_delay_rate") == 1.0
          and facts_d4.get("supplier_delay_breach") is True
          and facts_d4.get("is_critical") is True,
          f"rate={facts_d4.get('supplier_delay_rate')} breach={facts_d4.get('supplier_delay_breach')} "
          f"crit={facts_d4.get('is_critical')}")
    rule_supplier = _rule_id_by_name("Риск: систематические срывы")
    sup_risk = wait_for(lambda: (lambda r: r if r else None)(db_rows(
        "SELECT id, category, risk_level FROM risks WHERE project_id=? AND "
        "source_type='RULE' AND source_id=?",
        (proj_crit["id"], f"{rule_supplier}:{d_crit['id']}"))), timeout=90)
    check("W7.12 e2e R-10-072: CREATE_RISK(SUPPLY) по критичной поставке срывающего "
          "поставщика",
          bool(sup_risk) and sup_risk[0][1] == "SUPPLY", f"rows={sup_risk}")
    job_rows = wait_for(lambda: (lambda r: r if r else None)(db_rows(
        "SELECT id, status FROM jobs WHERE job_type='AI_ANALYSIS' AND payload LIKE ?",
        (f"%{d_crit['id']}%",))), timeout=90)
    check("W7.13 e2e R-10-072: TRIGGER_AI_ANALYSIS — AI-задача поставлена в очередь "
          "(Job существует; результат не выдумывается)",
          bool(job_rows) and job_rows[0][1] in ("QUEUED", "RUNNING", "RETRYING", "FAILED",
                                                "COMPLETED"),
          f"rows={job_rows}")


# ----------------------------------------------------------------- W8

def w8_client_risk(api: Api) -> None:
    print("\n▶ W8. Client Risk: метрики по фактическим данным, insufficient_data "
          "(R-10-073)")
    org = a2_org()
    suffix = dt.datetime.now().strftime("%H%M%S%f")
    client_empty = api.data("POST", "/clients", {"name": f"{TAG} W8 клиент пустой {suffix}"})
    r = api.data("GET", f"/clients/{client_empty['id']}/risk")
    check("W8.1 клиент без проектов/данных → verdict insufficient_data, метрики None "
          "(честно: данных нет)",
          r.get("verdict") == "insufficient_data" and r.get("data_state") == "INSUFFICIENT_DATA"
          and r.get("metrics", {}).get("payment_overdue") is None
          and r.get("metrics", {}).get("negotiation_cycle_days") is None
          and r.get("metrics", {}).get("change_frequency") is None
          and r.get("metrics", {}).get("claims") is None,
          f"verdict={r.get('verdict')} metrics={r.get('metrics')}")
    check("W8.2 методика в ответе (доказательность вывода — ТЗ 10.73)",
          isinstance(r.get("methodology"), dict)
          and "payment_overdue" in r["methodology"], f"keys={list(r.keys())}")

    client = api.data("POST", "/clients", {"name": f"{TAG} W8 клиент {suffix}"})
    project = api.data("POST", "/projects", {
        "name": f"{TAG} W8 проект клиента {suffix}", "number": f"{TAG}W8-{suffix}",
        "client_id": client["id"]})
    r2 = api.data("GET", f"/clients/{client['id']}/risk")
    m2 = r2.get("metrics") or {}
    check("W8.3 проекты есть, данных нет: change_frequency=0 и claims=0 (реальный "
          "«ноль»), payment/negotiation None; verdict low",
          m2.get("change_frequency") == 0 and (m2.get("claims") or {}).get("total") == 0
          and m2.get("payment_overdue") is None
          and m2.get("negotiation_cycle_days") is None
          and r2.get("verdict") == "low",
          f"metrics={m2} verdict={r2.get('verdict')}")

    api.data("POST", "/revenues", {
        "project_id": project["id"], "amount": 50000, "status": "PLANNED",
        "source_type": "CONTRACT",
        "date": (dt.date.today() - dt.timedelta(days=30)).isoformat(),
        "description": f"{TAG} W8 плановый платёж по договору (просрочен) {suffix}"})
    r3 = api.data("GET", f"/clients/{client['id']}/risk")
    pay = (r3.get("metrics") or {}).get("payment_overdue") or {}
    check("W8.4 просроченный ожидаемый платёж (Revenue PLANNED в прошлом): count=1 → "
          "verdict medium (дефолт-порог medium=1)",
          pay.get("count") == 1 and float(pay.get("amount") or 0) == 50000.0
          and r3.get("verdict") == "medium",
          f"pay={pay} verdict={r3.get('verdict')}")

    rfq = api.data("POST", "/rfqs", {"title": f"{TAG} W8 RFQ клиента {suffix}",
                                     "client_id": client["id"]})
    api.data("POST", "/quotes", {"title": f"{TAG} W8 КП по RFQ {suffix}",
                                 "rfq_id": rfq["id"], "client_id": client["id"]})
    r4 = api.data("GET", f"/clients/{client['id']}/risk")
    cycle = (r4.get("metrics") or {}).get("negotiation_cycle_days")
    check("W8.5 цикл переговоров (RFQ→КП) посчитан по реальной паре (не None)",
          cycle is not None and float(cycle) >= 0, f"cycle={cycle}")

    st, body = api.try_req("PATCH", "/organization", {
        "settings": {"client_risk": {"payment_overdue_medium": 5, "payment_overdue_high": 10}}})
    r5 = api.data("GET", f"/clients/{client['id']}/risk")
    check("W8.6 пороги org settings client_risk применены: 1 просрочка < medium=5 → "
          "verdict low",
          st == 200 and r5.get("verdict") == "low"
          and float((r5.get("thresholds") or {}).get("payment_overdue_medium", 0)) == 5.0,
          f"verdict={r5.get('verdict')} thresholds={r5.get('thresholds')}")

    facts = _rfq_facts_unit(org, rfq["id"]) or {}
    rfq_facts = facts.get("rfq") or {}
    check("W8.7 факты client_risk_* в _rfq_facts (Rules Engine): verdict/платежи/"
          "цикл/changes/claims",
          "client_risk_verdict" in rfq_facts
          and "client_risk_payment_overdue_count" in rfq_facts
          and "client_risk_negotiation_cycle_days" in rfq_facts
          and "client_risk_change_frequency" in rfq_facts
          and "client_risk_claims" in rfq_facts,
          f"keys={[k for k in rfq_facts if k.startswith('client_risk')]}")


# ----------------------------------------------------------------- W9

def w9_escalation_ladder(api: Api) -> None:
    print("\n▶ W9. Лестница эскалации просроченных задач (R-10-075)")
    from app.workers.scheduler import DEFAULT_TASK_ESCALATION_LADDER, _task_escalation_ladder

    check("W9.1 юнит: лестница по умолчанию 0/1/3/5 (assignee → MANAGER → PM → DIRECTOR)",
          [(s["days"], s["role"]) for s in DEFAULT_TASK_ESCALATION_LADDER] ==
          [(0, "assignee"), (1, "MANAGER"), (3, "PM"), (5, "DIRECTOR")],
          f"ladder={DEFAULT_TASK_ESCALATION_LADDER}")
    check("W9.2 юнит: битая лестница org (не список/мусорные ступени) → безопасный "
          "дефолт",
          _task_escalation_ladder({"task_escalation_ladder": "garbage"}) ==
          [dict(s) for s in DEFAULT_TASK_ESCALATION_LADDER]
          and _task_escalation_ladder({"task_escalation_ladder": [
              {"days": -1, "role": "PM"}, {"days": "x", "role": "PM"},
              {"days": 2, "role": "PM"}]}) == [{"days": 2, "role": "PM"}],
          f"got={_task_escalation_ladder({'task_escalation_ladder': 'x'})}")

    org = a2_org()
    suffix = dt.datetime.now().strftime("%H%M%S%f")
    user_id = db_rows("SELECT id FROM users WHERE email='smoke@modulcontrol.ru'")[0][0]
    grant_system_role(org, "smoke@modulcontrol.ru", "ADMIN")
    st, body = api.try_req("PATCH", "/organization", {
        "settings": {"task_escalation_ladder": [
            {"days": 0, "role": "assignee"}, {"days": 1, "role": "MANAGER"},
            {"days": 3, "role": "PM"}, {"days": 5, "role": "DIRECTOR"}]}})
    check("W9.3 лестница org принята (настройка конфигурируема — ТЗ 10.75)",
          st == 200, f"st={st}")

    project = api.data("POST", "/projects", {"name": f"{TAG} W9 проект {suffix}",
                                             "number": f"{TAG}W9-{suffix}"})

    def _make_overdue_task(title: str, overdue_days: int) -> str:
        task = api.data("POST", "/tasks", {
            "project_id": project["id"], "title": title, "assignee_id": user_id,
            "status": "NEW"})
        past = (dt.datetime.utcnow() - dt.timedelta(days=overdue_days)).strftime("%Y-%m-%d %H:%M:%S")
        db_exec("UPDATE tasks SET due_date=? WHERE id=?", (past, task["id"]))
        return task["id"]

    def _ladder_types(task_id: str) -> set[str]:
        return {r[0] for r in db_rows(
            "SELECT DISTINCT type FROM notifications WHERE entity_type='task' AND entity_id=? "
            "AND type LIKE 'ESCALATION_LADDER_T%'", (task_id,))}

    def _run_ladder() -> int:
        async def _fn(session):
            from app.workers import scheduler

            return await scheduler.overdue_task_escalation(session)

        return int(run_with_session(_fn, org) or 0)

    task6 = _make_overdue_task(f"{TAG} W9 задача overdue 6д {suffix}", 6)
    _run_ladder()
    types6 = wait_for(lambda: (lambda t: t if len(t) >= 4 else None)(_ladder_types(task6)),
                      timeout=30) or _ladder_types(task6)
    check("W9.4 задача overdue 6 дней: ступени T+0/T+1/T+3/T+5 уведомлены "
          "(ESCALATION_LADDER_T0..T3)",
          types6 == {"ESCALATION_LADDER_T0", "ESCALATION_LADDER_T1",
                     "ESCALATION_LADDER_T2", "ESCALATION_LADDER_T3"},
          f"types={sorted(types6)}")
    t0_rows = db_rows("SELECT user_id FROM notifications WHERE entity_type='task' AND "
                      "entity_id=? AND type='ESCALATION_LADDER_T0'", (task6,))
    check("W9.5 T+0 → ответственному исполнителю (assignee) — сохранено",
          bool(t0_rows) and t0_rows[0][0] == user_id, f"rows={t0_rows}")

    before = db_rows("SELECT COUNT(*) FROM notifications WHERE entity_type='task' AND "
                     "entity_id=?", (task6,))[0][0]
    created2 = _run_ladder()
    after = db_rows("SELECT COUNT(*) FROM notifications WHERE entity_type='task' AND "
                    "entity_id=?", (task6,))[0][0]
    check("W9.6 дедуп на (task, step): повторный прогон лестницы не добавляет "
          "уведомлений",
          created2 == 0 and before == after, f"created={created2} {before}→{after}")

    task2 = _make_overdue_task(f"{TAG} W9 задача overdue 2д {suffix}", 2)
    _run_ladder()
    types2 = _ladder_types(task2)
    check("W9.7 задача overdue 2 дня: честная лестница — только T+0/T+1 (T+3/T+5 ещё "
          "не наступили)",
          types2 == {"ESCALATION_LADDER_T0", "ESCALATION_LADDER_T1"},
          f"types={sorted(types2)}")

    st, _ = api.try_req("PATCH", "/organization", {
        "settings": {"task_escalation_ladder": [
            {"days": 0, "role": "assignee"}, {"days": 2, "role": "PM"}]}})
    taskc = _make_overdue_task(f"{TAG} W9 задача кастом {suffix}", 2)
    _run_ladder()
    typesc = _ladder_types(taskc)
    check("W9.8 кастомная лестница org (0/2) применяется: T0+T1, дефолтные 3/5 ступени "
          "не срабатывают",
          st == 200 and typesc == {"ESCALATION_LADDER_T0", "ESCALATION_LADDER_T1"},
          f"types={sorted(typesc)}")
    api.data("PATCH", "/organization", {"settings": {"task_escalation_ladder": [
        {"days": 0, "role": "assignee"}, {"days": 1, "role": "MANAGER"},
        {"days": 3, "role": "PM"}, {"days": 5, "role": "DIRECTOR"}]}})


# ----------------------------------------------------------------- W10

def w10_sla(api: Api) -> None:
    print("\n▶ W10. SLA Engine: рабочие дни, violation → issue+task+notify, "
          "идемпотентность (R-10-076/077/078)")
    from datetime import date as _date

    from app.services.sla_service import add_working_days

    friday = _date(2026, 11, 6)  # пятница
    check("W10.1 юнит: due = N рабочих дней от старта (пятница + 2 раб. дня → вторник)",
          add_working_days(friday, 2) == _date(2026, 11, 10)
          and add_working_days(_date(2026, 11, 9), 1) == _date(2026, 11, 10),
          f"got={add_working_days(friday, 2)}")
    check("W10.2 юнит: календарь переопределяет день (рабочая суббота/праздник — ТЗ 10.76)",
          add_working_days(friday, 1, {_date(2026, 11, 7): True}) == _date(2026, 11, 7)
          and add_working_days(_date(2026, 11, 9), 1, {_date(2026, 11, 10): False})
          == _date(2026, 11, 11),
          f"sat={add_working_days(friday, 1, {_date(2026, 11, 7): True})} "
          f"hol={add_working_days(_date(2026, 11, 9), 1, {_date(2026, 11, 10): False})}")

    org = a2_org()
    suffix = dt.datetime.now().strftime("%H%M%S%f")
    grant_system_role(org, "smoke@modulcontrol.ru", "ADMIN")
    grant_system_role(org, "smoke@modulcontrol.ru", "PROJECT_MANAGER")

    # выключенный SLA (безопасный дефолт) → 0 действий
    base_counts = _sla_counts()
    res_off = _sla_scan_once(org)
    check("W10.3 SLA выключен (дефолт org settings) → скан возвращает [] и не создаёт "
          "записей",
          res_off == [] and _sla_counts() == base_counts, f"res={res_off}")

    st, body = api.try_req("PATCH", "/organization", {
        "settings": {"sla": {"enabled": True,
                             "rfq_clarification_response_days": 2,
                             "supplier_quote_response_days": 5,
                             "issue_resolution_days": 5,
                             "approval_decision_days": 3}}})
    check("W10.4 конфиг SLA org принят (enabled + пороги видов)",
          st == 200 and (((body.get("data") or {}).get("settings") or {}).get("sla") or {})
          .get("enabled") is True, f"st={st}")

    # --- фикстуры нарушений (все 4 вида) ------------------------------------
    project = api.data("POST", "/projects", {"name": f"{TAG} W10 проект {suffix}",
                                             "number": f"{TAG}W10-{suffix}"})
    rfq = api.data("POST", "/rfqs", {"title": f"{TAG} W10 RFQ {suffix}"})
    clar = api.data("POST", f"/rfqs/{rfq['id']}/clarifications", {
        "question": f"{TAG} W10 уточнение без ответа {suffix}"})
    api.data("POST", f"/rfqs/clarifications/{clar['id']}/action", {"action": "APPROVE"})
    api.data("POST", f"/rfqs/clarifications/{clar['id']}/action", {"action": "SEND"})
    past5 = (dt.datetime.utcnow() - dt.timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S")
    db_exec("UPDATE clarification_requests SET sent_at=? WHERE id=?", (past5, clar["id"]))

    issue = api.data("POST", "/issues", {"project_id": project["id"], "type": "OTHER",
                                         "title": f"{TAG} W10 проблема без решения {suffix}"})
    past10 = (dt.datetime.utcnow() - dt.timedelta(days=10)).strftime("%Y-%m-%d %H:%M:%S")
    db_exec("UPDATE issues SET created_at=? WHERE id=?", (past10, issue["id"]))

    approval_id = str(uuid.uuid4())
    db_exec(
        "INSERT INTO approval_requests (id, organization_id, entity_type, entity_id, "
        "approval_type, title, mode, status, created_at, updated_at) "
        "VALUES (?,?, 'rfq', ?, 'OTHER', ?, 'SEQUENTIAL', 'PENDING', ?, ?)",
        (approval_id, org, rfq["id"], f"{TAG} W10 согласование без решения {suffix}",
         past10, past10))

    pr = api.data("POST", "/procurement-requests", {"project_id": project["id"],
                                                    "priority": "NORMAL"})
    approve_request_for_order(api, pr["id"])  # DRAFT → IN_REVIEW → APPROVED
    db_exec("UPDATE procurement_requests SET created_at=? WHERE id=?", (past10, pr["id"]))

    violations = _sla_scan_once(org)
    kinds = sorted({v["kind"] for v in violations})
    check("W10.5 скан нашёл нарушения всех 4 видов (clarification/supplier/issue/approval)",
          len(violations) >= 4 and set(kinds) == {
              "approval_decision_days", "issue_resolution_days",
              "rfq_clarification_response_days", "supplier_quote_response_days"},
          f"kinds={kinds} n={len(violations)}")
    check("W10.6 файринг нарушения: issue_created=true и task_created=true "
          "(ESCALATION-задача)",
          bool(violations) and all(v.get("issue_created") and v.get("task_created")
                                   for v in violations),
          f"flags={[(v.get('kind'), v.get('issue_created'), v.get('task_created')) for v in violations]}")
    sla_issues = db_rows("SELECT id, source_id, entity_type, entity_id FROM issues "
                         "WHERE source_type='SLA'")
    check("W10.7 Issue нарушения: source_type='SLA', source_id='sla:<kind>:<entity_id>'",
          bool(sla_issues) and all(
              (row[1] or "").startswith("sla:") and ":" in (row[1] or "")[4:]
              for row in sla_issues),
          f"rows={[(r[1], r[2]) for r in sla_issues][:6]}")
    sla_tasks = db_rows("SELECT id, source_id, status FROM tasks WHERE source_type='SLA'")
    check("W10.8 ESCALATION-задача по source_id нарушения создана (дедуп-ключ SLA)",
          bool(sla_tasks) and {t[1] for t in sla_tasks} ==
          {r["source_id"] for r in violations},
          f"tasks={[(t[1], t[2]) for t in sla_tasks][:6]}")
    notif_before = db_rows("SELECT COUNT(*) FROM notifications WHERE type='SLA_VIOLATION'")[0][0]
    check("W10.9 уведомление роли о нарушении отправлено (дедуп 24ч)",
          int(notif_before) >= 1, f"notified={notif_before}")

    issues_n, tasks_n, notifs_n = _sla_counts()
    violations2 = _sla_scan_once(org)
    issues_n2, tasks_n2, notifs_n2 = _sla_counts()
    check("W10.10 идемпотентность: повторный скан того же состояния — 0 новых записей "
          "(issue/task/notify дедуплицированы)",
          (issues_n, tasks_n, notifs_n) == (issues_n2, tasks_n2, notifs_n2)
          and bool(violations2) and all(not v.get("issue_created") and not v.get("task_created")
                                        for v in violations2),
          f"counts={issues_n}/{tasks_n}/{notifs_n} → {issues_n2}/{tasks_n2}/{notifs_n2} "
          f"flags={[(v.get('issue_created'), v.get('task_created')) for v in violations2][:4]}")

    api.data("PATCH", "/organization", {"settings": {"sla": {"enabled": False}}})
    counts_before = _sla_counts()
    res_disabled = _sla_scan_once(org)
    check("W10.11 выключенный SLA → скан молчит ([] и записи не меняются)",
          res_disabled == [] and _sla_counts() == counts_before, f"res={res_disabled}")


# ----------------------------------------------------------------- W11

def w11_workflow_versioning(api: Api) -> None:
    print("\n▶ W11. Workflow Versioning: активация v2 (NEW_ONLY), пиннинг, resolve "
          "(R-10-088)")
    org = a2_org()
    suffix = dt.datetime.now().strftime("%H%M%S%f")
    v1_id, v2_id = str(uuid.uuid4()), str(uuid.uuid4())
    definition = json.dumps({"initial": "NEW",
                             "states": ["NEW", "QUALIFICATION", "QUOTATION", "WON"],
                             "transitions": []})

    def _insert_workflow(wf_id: str, name: str, ver: int) -> None:
        # 9 колонок = 7 плейсхолдеров + 2 datetime('now'); name/entity_type/status
        # — параметры (UNIQUE(org, entity_type, name) различим по суффиксу)
        db_exec(
            "INSERT INTO workflows (id, organization_id, name, entity_type, status, "
            "version_number, definition, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,datetime('now'),datetime('now'))",
            (wf_id, org, name, "RFQ", "ACTIVE", ver, definition))

    # старый RFQ создаётся в «эпоху v1»: v2 ещё не существует (семантика NEW_ONLY —
    # пин фиксиует версию, действовавшую на момент создания сущности)
    _insert_workflow(v1_id, f"{TAG} W11 RFQ Workflow v1 {suffix}", 1)
    old_rfq = api.data("POST", "/rfqs", {"title": f"{TAG} W11 старый RFQ (эпоха v1) {suffix}"})
    _insert_workflow(v2_id, f"{TAG} W11 RFQ Workflow v2 {suffix}", 2)
    pin_rows = wait_for(lambda: (lambda r: r if r else None)(db_rows(
        "SELECT workflow_id FROM workflow_instances WHERE entity_type='RFQ' AND entity_id=?",
        (old_rfq["id"],))), timeout=30)
    check("W11.1 пиннинг при создании: RFQ эпохи v1 привязан к v1 (WorkflowInstance)",
          bool(pin_rows) and pin_rows[0][0] == v1_id, f"pin={pin_rows}")

    # админ-эндпоинт живёт в app/api/v1/admin.py без префикса /admin
    # (роутер смонтирован в /api/v1): фактический путь /api/v1/workflows/activate
    st, body = api.try_req("POST", "/workflows/activate", {
        "entity_type": "RFQ", "workflow_id": v2_id, "mode": "NEW_ONLY"})
    data = body.get("data") or {}
    check("W11.2 активация v2 админ-эндпоинтом → 200: active=v2, previous=v1, mode=NEW_ONLY",
          st == 200 and data.get("active_workflow_id") == v2_id
          and data.get("previous_workflow_id") == v1_id
          and data.get("mode") == "NEW_ONLY", f"st={st} data={str(data)[:200]}")

    resolve_old = _resolve_workflow_unit(org, "RFQ", old_rfq["id"])
    check("W11.3 resolve_for_entity: старый RFQ (с пином) остаётся на v1 — не прыгает "
          "на v2 (ТЗ 10.88)",
          resolve_old == v1_id, f"resolve={resolve_old}")

    new_rfq = api.data("POST", "/rfqs", {"title": f"{TAG} W11 новый RFQ (после v2) {suffix}"})
    new_pin = wait_for(lambda: (lambda r: r if r and r[0][0] == v2_id else None)(db_rows(
        "SELECT workflow_id FROM workflow_instances WHERE entity_type='RFQ' AND entity_id=?",
        (new_rfq["id"],))), timeout=30)
    check("W11.4 новый RFQ получает v2 (пин на версию на момент создания)",
          bool(new_pin) and new_pin[0][0] == v2_id, f"pin={new_pin}")

    db_exec("DELETE FROM workflow_instances WHERE entity_type='RFQ' AND entity_id=?",
            (old_rfq["id"],))  # симуляция legacy-RFQ до внедрения пиннинга
    resolve_legacy = _resolve_workflow_unit(org, "RFQ", old_rfq["id"])
    check("W11.5 legacy RFQ без пина → previous-версия v1 (политика NEW_ONLY: старые "
          "не получают v2)",
          resolve_legacy == v1_id, f"resolve={resolve_legacy}")

    audit_rows = db_rows("SELECT id FROM audit_logs WHERE entity_type='workflow_definition' "
                         "AND action='ACTIVATE' AND entity_id=?", (v2_id,))
    check("W11.6 активация оставила аудит-след (audit ACTIVATE через app.core.audit)",
          bool(audit_rows), f"rows={audit_rows}")

    st404, _ = api.try_req("POST", "/workflows/activate", {
        "entity_type": "RFQ", "workflow_id": str(uuid.uuid4()), "mode": "NEW_ONLY"})
    st422, _ = api.try_req("POST", "/workflows/activate", {
        "entity_type": "RFQ", "workflow_id": v2_id, "mode": "MIGRATE_ALL"})
    check("W11.7 негативные активации: чужая/несуществующая версия → 404, "
          "неподдержанный mode → 422",
          st404 == 404 and st422 == 422, f"st404={st404} st422={st422}")

    versions = api.data("GET", "/workflows/versions?entity_type=RFQ")
    v_items = ({v["id"]: v for v in versions} if isinstance(versions, list) else {})
    check("W11.8 GET /admin/workflows/versions: v2 активная, v1 previous",
          isinstance(versions, list) and v_items.get(v2_id, {}).get("is_active_version") is True
          and v_items.get(v1_id, {}).get("was_previous_version") is True,
          f"items={str(versions)[:220]}")

    api.data("PATCH", f"/rfqs/{new_rfq['id']}", {"description": f"{TAG} W11 patch {suffix}"})
    pin_count = db_rows("SELECT COUNT(*) FROM workflow_instances WHERE entity_type='RFQ' "
                        "AND entity_id=?", (new_rfq["id"],))[0][0]
    check("W11.9 пиннинг идемпотентен: PATCH RFQ не создаёт второй WorkflowInstance",
          pin_count == 1, f"count={pin_count}")


def main_a2() -> int:
    api = Api(register_or_login(Api()))
    w1_scope()
    w1_scope_e2e(api)
    w2_tier_override(api)
    w3_net_need(api)
    w4_aspects(api)
    w5_discrepancy(api)
    w6_readiness(api)
    w7_risk_rules(api)
    w8_client_risk(api)
    w9_escalation_ladder(api)
    w10_sla(api)
    w11_workflow_versioning(api)
    print()
    if failures:
        print(f"W15 BLOCK A1+A2: {len(failures)} FAIL из {CHECKS['n']}")
        for f in failures:
            print("  -", f)
        return 1
    print(f"W15 BLOCK A1+A2: ALL PASS ({CHECKS['n']} проверок)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_a2())
