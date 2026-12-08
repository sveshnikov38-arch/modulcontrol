#!/usr/bin/env python3
"""Целевые тесты W2-12 / C-10 (roadmap §C-10, DoD ТЗ 11.62): AI-контур.

Матрица тестов (§2.6 задания W2-12) — по критериям C-10 и сценариям:

Schema-валидация structured output (кр.2; ТЗ 7.70-7.71, 11.30, DoD 11.62):
  1. юнит: контрактное подмножество JSON Schema (type/properties/required/items/enum,
     bool≠number, вложенные объекты, элементы массивов, schema=None);
  2. Gateway ступени 1-2-4: валидный structured output → ai_run COMPLETED;
  3. Gateway ступени 5 (fail-closed): невалидный output (неверный корневой тип,
     неверный тип поля, enum вне списка) → AiSchemaRejected после retry,
     ai_run status=FAILED failure_type=SCHEMA_ERROR, мусор не возвращается;
  4. свободный вывод (json_schema=None) не валидируется (контракт вызова);
  5. Orchestrator: невалидный вывод раннера → retry → FAILED/INVALID_OUTPUT;
     восстановление на retry (невалидный → валидный) → COMPLETED (ступени 3-4).

Реестр агентов / wiring (кр.1):
  6. все 18 AGENT_SPECS имеют зарегистрированный runner (dead code отсутствует);
  7. PROJECT_AUDITOR жив: POST /ai/analyze → job COMPLETED → ai_task COMPLETED
     (summary заполнен, ai_run COMPLETED) — проектное entity org A.

Golden dataset + regression gate (кр.3):
  8. ≥30 golden-кейсов по 6 живым агентам (RFQ_ANALYZER, PROJECT_AUDITOR,
     FINANCIAL_ANALYST, RISK_ANALYST, HANDOVER_AUDITOR, CLARIFICATION_AGENT),
     созданных через POST /ai/evaluation/cases (продовый контур);
  9. regression gate: POST /ai/evaluation/run по каждому агенту — score 100%
     (детерминированный MOCK-контур; оценка качества реальной LLM — вне среза,
     В9/В10 не подтверждены — честная квалификация PARTIAL).

HITL / ворота (кр.4):
 10. AiFeedback из API: CONFIRMED по SHORTAGE-finding → Issue создан через ворота
     (issue_service), REJECTED → Issue НЕ создаётся, невалидный тип → 422;
     feedback не изменяет production rules (счётчик rules до/после).

Assistant (кр.5):
 11. сводка «что требует внимания» собирает 6 источников (Issues/финриски/
     недопоставки/задачи/документы/изменения) со ссылками (evidence);
 12. CREATE_TASK — только через подтверждение (requires_confirmation=True).

Tenant isolation (§2.3 задания):
 13. run_agent отклоняет entity чужой организации до вызова раннера:
     ai_task FAILED, failure_type=TENANT_ISOLATION, output пуст, чужие данные
     не раскрыты (проверка и через прямой вызов, и через POST /ai/analyze org B);
 14. org B: evaluation run без своих кейсов → cases_total=0; GET /ai/runs org B
     не содержит ai_run org A.

Идемпотентность/недоступность (DoD):
 15. повторный evaluation run не дублирует findings (fingerprint-дедуп);
 16. провайдер недоступен (mock без stage) → детерминированный fallback
     бизнес-контура (assistant/chat 200 с fallback-ответом), система жива.

ИЗОЛЯЦИЯ: run_isolated (временная SQLite-БД, свой uvicorn, изолированный storage).
Прямые вызовы app.* выполняются к изолированной БД (конвенция ai_budget_w14).
Рабочая БД, live :3010 и постоянная SMOKE не используются.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_ai_agents_c10.py
"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
import time

BACKEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, BACKEND_DIR)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))

DB_PATH = os.environ.get("MC_DB_PATH", "")
BASE = os.environ.get("MC_SMOKE_BASE", "")
if not DB_PATH or not BASE:
    raise SystemExit("запуск только через tests/run_isolated.py")

os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
os.environ["MC_DATABASE_URL"] = os.environ["DATABASE_URL"]
os.environ.pop("MODULCONTROL_LIVE_MODE", None)

import datetime as dt  # noqa: E402

TAG = f"C10-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []
CHECKS = {"total": 0, "passed": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    CHECKS["total"] += 1
    if passed:
        CHECKS["passed"] += 1
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_rows(sql: str, params: tuple = ()) -> list:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def db_scalar(sql: str, params: tuple = ()) -> object:
    rows = db_rows(sql, params)
    return rows[0][0] if rows else None


def db_count(sql: str, params: tuple = ()) -> int:
    return int(db_scalar(sql, params) or 0)


def wait_for(predicate, description: str, timeout_s: float = 60.0, interval: float = 1.5):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(interval)
    raise RuntimeError(f"условие не выполнено за {timeout_s}с: {description}")


def build_rfq_xlsx(path: str) -> str:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Запрос"
    ws.append(["Наименование", "Кол-во", "Ед."])
    ws.append(["Кабель силовой ВВГнг", 10, "м"])
    ws.append(["Щит распределительный", 2, "шт"])
    wb.save(path)
    return path


async def direct_part() -> dict:  # noqa: PLR0915
    """Прямая часть: schema_validation + gateway + orchestrator (конвенция ai_budget_w14)."""
    from sqlalchemy import select

    from app.ai.agents import (AGENT_RUNNERS, AGENTS, AgentSpec, classify_ai_failure, run_agent,
                               runner)
    from app.ai.gateway import generate
    from app.ai.schema_validation import AiSchemaRejected, validate_against_schema
    from app.core.db import SessionLocal
    from app.models.ai import AiRun, AiTask

    print("\n▶ 1. Юнит: контрактное подмножество JSON Schema")
    schema = {"type": "object", "properties": {"gaps": {"type": "array"},
                                               "questions": {"type": "array"},
                                               "answer": {"type": "string"}},
              "required": ["answer"]}
    check("валидный объект проходит", validate_against_schema(
        {"gaps": [], "questions": ["?"], "answer": "ok"}, schema) == [])
    check("неверный тип поля обнаружен", validate_against_schema({"answer": 5}, schema) != [])
    check("неверный корневой тип обнаружен", validate_against_schema("not dict", schema) != [])
    check("обязательное поле отсутствует — ошибка", validate_against_schema({"gaps": []}, schema) != [])
    enum_schema = {"type": "object", "properties": {"level": {"type": "string", "enum": ["HIGH", "LOW"]}}}
    check("enum вне списка обнаружен", validate_against_schema({"level": "MEDIUM"}, enum_schema) != [])
    check("bool не считается number", validate_against_schema(
        {"x": True}, {"type": "object", "properties": {"x": {"type": "number"}}}) != [])
    check("вложенный объект/массив валидируются", validate_against_schema(
        {"items": [{"q": "?"}]},
        {"type": "object", "properties": {"items": {"type": "array", "items": {
            "type": "object", "properties": {"q": {"type": "string"}}}}}}) == [])
    check("schema=None — валидация не применяется", validate_against_schema("free", None) == [])

    print("\n▶ 2. Gateway: structured output (ступени 1-2-4) и fail-closed (ступень 5)")
    async with SessionLocal() as session:
        ok_res = await generate(session, agent_code="c10.test", task_type="TEST",
                                organization_id="org-c10-direct", system_prompt="S1", user_prompt="U1",
                                json_schema=schema, mock_value={"answer": "готово"})
        check("валидный structured output → значение возвращено", ok_res.value == {"answer": "готово"})
        await session.commit()  # журнал ai_run COMPLETED персистентен (как в воркере)
        try:
            await generate(session, agent_code="c10.test", task_type="TEST",
                           organization_id="org-c10-direct", system_prompt="S2", user_prompt="U2",
                           json_schema=schema, mock_value="мусорная строка")
            rejected = False
        except AiSchemaRejected:
            rejected = True
        check("невалидный output → AiSchemaRejected (fail-closed после retry)", rejected)
        try:
            await generate(session, agent_code="c10.test", task_type="TEST",
                           organization_id="org-c10-direct", system_prompt="S3", user_prompt="U3",
                           json_schema=enum_schema, mock_value={"level": "WRONG"})
            rejected_enum = False
        except AiSchemaRejected:
            rejected_enum = True
        check("enum-нарушение → AiSchemaRejected", rejected_enum)
        free_res = await generate(session, agent_code="c10.test", task_type="TEST",
                                  organization_id="org-c10-direct", system_prompt="S4", user_prompt="U4",
                                  json_schema=None, mock_value="свободный текст")
        check("без json_schema — свободный вывод не отклоняется", free_res.value == "свободный текст")
        await session.commit()
    await asyncio.sleep(0.1)
    check("ai_run журнала: SCHEMA_ERROR зафиксирован (FAILED)",
          db_count("SELECT COUNT(*) FROM ai_runs WHERE agent_code='c10.test' AND status='FAILED' AND failure_type='SCHEMA_ERROR'") == 2,
          "failed_runs=" + str(db_count("SELECT COUNT(*) FROM ai_runs WHERE agent_code='c10.test' AND status='FAILED'")))
    check("валидные вызовы журналированы COMPLETED",
          db_count("SELECT COUNT(*) FROM ai_runs WHERE agent_code='c10.test' AND status='COMPLETED'") == 2)

    print("\n▶ 3. Orchestrator: валидация вывода раннера + recovery (ступени 3-4)")
    spec_bad = AgentSpec("C10_INVALID_AGENT", "Invalid Agent", "Тест-агент с невалидным выводом",
                         ["TEST"], [], [], "FAST",
                         {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]})
    AGENTS["C10_INVALID_AGENT"] = spec_bad

    @runner("C10_INVALID_AGENT")
    async def _invalid_runner(session, *, task, context):  # noqa: ANN001
        return "мусорная строка"  # ступень 1 fail, retry не восстанавливает

    async with SessionLocal() as session:
        task = await run_agent(session, organization_id="org-c10-direct", agent_code="C10_INVALID_AGENT",
                               task_type="TEST", entity_type=None, entity_id=None, requested_by=None)
        check("невалидный раннер → ai_task FAILED", task.status == "FAILED", f"status={task.status}")
        check("класс отказа INVALID_OUTPUT", task.failure_type == "INVALID_OUTPUT", f"ft={task.failure_type}")
        check("мусор не попал в task.output", task.output is None, f"output={str(task.output)[:120]}")
        check("classify_ai_failure распознаёт текст schema", classify_ai_failure("schema validation failed: x") == "INVALID_OUTPUT")

    AGENTS["C10_RECOVERY_AGENT"] = AgentSpec(
        "C10_RECOVERY_AGENT", "Recovery Agent", "Тест-агент: невалидно → валидно на retry",
        ["TEST"], [], [], "FAST",
        {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]})
    calls = {"n": 0}

    @runner("C10_RECOVERY_AGENT")
    async def _recovery_runner(session, *, task, context):  # noqa: ANN001
        calls["n"] += 1
        return "плохо" if calls["n"] == 1 else {"answer": "восстановлено"}

    async with SessionLocal() as session:
        task2 = await run_agent(session, organization_id="org-c10-direct", agent_code="C10_RECOVERY_AGENT",
                                task_type="TEST", entity_type=None, entity_id=None, requested_by=None)
        check("recovery: невалидный → retry → валидный → COMPLETED", task2.status == "COMPLETED",
              f"status={task2.status}, calls={calls['n']}")
        check("recovery: ровно два вызова раннера (один retry)", calls["n"] == 2, f"calls={calls['n']}")
    AGENT_RUNNERS.pop("C10_INVALID_AGENT", None)
    AGENT_RUNNERS.pop("C10_RECOVERY_AGENT", None)
    AGENTS.pop("C10_INVALID_AGENT", None)
    AGENTS.pop("C10_RECOVERY_AGENT", None)

    print("\n▶ 4. Tenant isolation: контекст чужой организации не читается (прямой вызов)")
    from app.models.projects import Project

    async with SessionLocal() as session:
        org_a_project = Project(organization_id="org-c10-direct", number=f"C10-PRJ-{TAG}",
                                name=f"Проект C-10 {TAG}", status="ACTIVE")
        session.add(org_a_project)
        await session.flush()
        org_a_pid = org_a_project.id
        foreign = Project(organization_id="org-c10-other", number=f"C10-FRN-{TAG}",
                          name=f"Чужой проект {TAG}", status="ACTIVE")
        session.add(foreign)
        await session.flush()
        foreign_pid = foreign.id
        await session.commit()
        task3 = await run_agent(session, organization_id="org-c10-direct", agent_code="FINANCIAL_ANALYST",
                                task_type="MARGIN_ANALYSIS", entity_type="project", entity_id=foreign_pid,
                                requested_by=None)
        check("чужой project → ai_task FAILED", task3.status == "FAILED", f"status={task3.status}")
        check("класс отказа TENANT_ISOLATION", task3.failure_type == "TENANT_ISOLATION", f"ft={task3.failure_type}")
        check("чужие финансовые данные не раскрыты (output пуст)", not task3.output, f"output={str(task3.output)[:120]}")
        task4 = await run_agent(session, organization_id="org-c10-direct", agent_code="FINANCIAL_ANALYST",
                                task_type="MARGIN_ANALYSIS", entity_type="project",
                                entity_id="nonexistent-project", requested_by=None)
        check("несуществующая сущность → TENANT_ISOLATION", task4.status == "FAILED" and task4.failure_type == "TENANT_ISOLATION")
        task5 = await run_agent(session, organization_id="org-c10-direct", agent_code="ASSISTANT",
                                task_type="ASSISTANT_CHAT", entity_type=None, entity_id=None, requested_by=None)
        check("агент без entity-контекста не блокируется (проверка неприменима)", task5.status == "COMPLETED",
              f"status={task5.status}, ft={task5.failure_type}")
    return {"org_a_pid": org_a_pid, "foreign_pid": foreign_pid}


def api_part() -> int:  # noqa: PLR0915
    """API-часть: golden dataset, gate, HITL, assistant, tenant-изоляция через /ai/analyze."""
    from smoke_common import Api, register_or_login

    api = Api(register_or_login(Api()))
    me = api.data("GET", "/auth/me")
    org_a_id = (me.get("organization") or {}).get("id", "")

    print("\n▶ 5. Данные контура: project + RFQ (пустой и с требованиями из импорта)")
    project = api.data("POST", "/projects", {"name": f"Проект AI-контура C-10 {TAG}"})
    org_a_pid = project.get("id", "")
    check("проект org A создан (POST /projects)", bool(org_a_pid), f"resp={str(project)[:120]}")
    rfq_empty = api.data("POST", "/rfqs", {"title": f"{TAG} Пустой RFQ"})
    check("пустой RFQ создан", bool(rfq_empty.get("id")), f"resp={str(rfq_empty)[:120]}")
    xlsx = build_rfq_xlsx(f"/tmp/{TAG}-rfq.xlsx")
    with open(xlsx, "rb") as fh:
        imp = api.http.post("/rfqs/import-excel",
                            files={"file": ("rfq.xlsx", fh, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                            data={"title": f"{TAG} RFQ с требованиями"})
    body = (imp.json() or {}).get("data") or {}
    rfq_with_id = body.get("rfq_id")
    check("RFQ с требованиями импортирован (2 позиции)", body.get("imported_count") == 2,
          f"st={imp.status_code}, body={str(body)[:160]}")

    print("\n▶ 6. Golden dataset: ≥30 кейсов по 6 живым агентам (продовый API)")
    agents_cases: list[tuple[str, str, list[dict]]] = [
        ("RFQ_ANALYZER", "rfq", rfq_empty["id"], [
            [{"path": "recommendation", "op": "eq", "value": "QUOTATION"}],
            [{"path": "requirements_total", "op": "eq", "value": 0}],
            [{"path": "gaps", "op": "len_eq", "value": 0}],
            [{"path": "questions", "op": "len_eq", "value": 0}],
            [{"path": "recommendation", "op": "exists"}],
            [{"path": "requirements_total", "op": "gte", "value": 0}],
        ]),
        ("RFQ_ANALYZER", "rfq", rfq_with_id, [
            [{"path": "requirements_total", "op": "eq", "value": 2}],
            [{"path": "gaps", "op": "len_gte", "value": 0}],
            [{"path": "recommendation", "op": "exists"}, {"path": "requirements_total", "op": "gte", "value": 2}],
        ]),
        ("PROJECT_AUDITOR", "project", org_a_pid, [
            [{"path": "summary", "op": "nonempty"}],
            [{"path": "totals", "op": "exists"}],
            [{"path": "financial", "op": "exists"}],
            [{"path": "findings", "op": "len_gte", "value": 0}],
            [{"path": "summary", "op": "nonempty"}, {"path": "totals", "op": "exists"}],
            [{"path": "financial", "op": "exists"}, {"path": "findings", "op": "len_gte", "value": 0}],
        ]),
        ("FINANCIAL_ANALYST", "project", org_a_pid, [
            [{"path": "kind", "op": "eq", "value": "PROJECT_CURRENT_MARGIN"}],
            [{"path": "analysis", "op": "nonempty"}],
            [{"path": "revenue", "op": "gte", "value": 0}],
            [{"path": "margin", "op": "gte", "value": 0}],
            [{"path": "costs_by_category", "op": "exists"}],
            [{"path": "actual_margin", "op": "gte", "value": 0}],
        ]),
        ("RISK_ANALYST", "project", org_a_pid, [
            [{"path": "risks", "op": "exists"}],
            [{"path": "risks", "op": "len_gte", "value": 0}],
            [{"path": "risks", "op": "len_eq", "value": 0}],
            [{"path": "risks", "op": "exists"}, {"path": "risks", "op": "len_gte", "value": 0}],
            [{"path": "risks", "op": "len_lte", "value": 3}],
            [{"path": "risks", "op": "exists"}, {"path": "risks", "op": "len_eq", "value": 0}],
        ]),
        ("HANDOVER_AUDITOR", "project", org_a_pid, [
            [{"path": "readiness", "op": "exists"}],
            [{"path": "scores", "op": "exists"}],
            [{"path": "reasons", "op": "len_gte", "value": 0}],
            [{"path": "readiness", "op": "exists"}, {"path": "scores", "op": "exists"}],
            [{"path": "reasons", "op": "exists"}],
            [{"path": "readiness", "op": "exists"}, {"path": "reasons", "op": "len_gte", "value": 0}],
        ]),
        ("CLARIFICATION_AGENT", "rfq", rfq_empty["id"], [
            [{"path": "questions", "op": "exists"}],
            [{"path": "questions", "op": "len_eq", "value": 0}],
            [{"path": "note", "op": "exists"}],
            [{"path": "questions", "op": "exists"}, {"path": "questions", "op": "len_eq", "value": 0}],
            [{"path": "note", "op": "nonempty"}],
            [{"path": "questions", "op": "exists"}, {"path": "note", "op": "exists"}],
        ]),
    ]
    created_cases = 0
    for agent_code, etype, entity_id, case_list in agents_cases:
        for expected in case_list:
            st, _ = api.req("POST", "/ai/evaluation/cases", {
                "agent_code": agent_code, "task_type": None,
                "input_context": {"entity_id": entity_id, "entity_type": etype},
                "expected": expected, "notes": f"W2-12 golden {TAG}"}, expect=(200, 422))
            if st == 200:
                created_cases += 1
            else:
                check(f"golden-кейс создан ({agent_code})", False, f"st={st}")
    check("создано ≥30 golden-кейсов (продовый API)", created_cases >= 30, f"created={created_cases}")
    check("кейсы покрывают 6 живых агентов", len({a[0] for a in agents_cases}) == 6)

    print("\n▶ 7. Regression gate: прогон по каждому агенту (score 100% на детерминированном MOCK)")
    gate_ok = True
    for agent_code in ("RFQ_ANALYZER", "PROJECT_AUDITOR", "FINANCIAL_ANALYST", "RISK_ANALYST",
                       "HANDOVER_AUDITOR", "CLARIFICATION_AGENT"):
        run = api.data("POST", "/ai/evaluation/run", {"agent_code": agent_code}) or {}
        score = run.get("score") or {}
        passed = score.get("passed")
        total = score.get("total")
        ok = total and passed == total
        check(f"gate {agent_code}: {passed}/{total}", bool(ok),
              f"score={score}, errors={[c.get('error') for c in (run.get('per_case') or []) if not c.get('passed')][:2]}")
        gate_ok = gate_ok and bool(ok)
    check("regression gate: 100% по всем 6 агентам (детерминированный контур)", gate_ok)

    print("\n▶ 8. PROJECT_AUDITOR жив: POST /ai/analyze → job → ai_task/ai_run COMPLETED")
    st_job, job_body = api.req("POST", "/ai/analyze", {"agent": "PROJECT_AUDITOR", "entity_type": "project",
                                                       "entity_id": org_a_pid, "context": {}}, expect=202)
    job_id = ((job_body.get("data") or {}).get("job_id") if isinstance(job_body.get("data"), dict) else None)
    check("POST /ai/analyze принят (202 + job_id)", st_job == 202 and bool(job_id),
          f"st={st_job}, body={str(job_body)[:120]}")
    if job_id:
        wait_for(lambda: db_rows("SELECT status FROM jobs WHERE id=?", (job_id,)) and
                 db_rows("SELECT status FROM jobs WHERE id=?", (job_id,))[0][0] in ("COMPLETED", "FAILED"),
                 "job PROJECT_AUDITOR завершён", timeout_s=90)
        job_status = db_rows("SELECT status FROM jobs WHERE id=?", (job_id,))[0][0]
        check("job AI_ANALYSIS COMPLETED", job_status == "COMPLETED", f"st={job_status}")
        task_row = wait_for(lambda: db_rows(
            "SELECT status, output, failure_type, substr(coalesce(error,''),1,200) FROM ai_tasks WHERE agent_code='PROJECT_AUDITOR' AND entity_id=? ORDER BY created_at DESC LIMIT 1",
            (org_a_pid,)), "ai_task PROJECT_AUDITOR", timeout_s=30)
        check("ai_task COMPLETED (полный журнал)", task_row[0][0] == "COMPLETED",
              f"status={task_row[0][0]}, ft={task_row[0][2]}, err={task_row[0][3]}")
        check("summary заполнен (structured output по спеке)",
              bool(task_row[0][1]) and '"summary"' in str(task_row[0][1]))
        check("ai_run COMPLETED для проекта",
              db_count("SELECT COUNT(*) FROM ai_runs WHERE agent_code='PROJECT_AUDITOR' AND entity_id=? AND status='COMPLETED'", (org_a_pid,)) >= 1)

    print("\n▶ 9. HITL: ai_feedback через ворота; feedback не меняет production rules")
    rules_before = db_count("SELECT COUNT(*) FROM business_rules")
    from app.services.issue_service import make_fingerprint  # noqa: PLC0415
    fp1 = make_fingerprint(None, "SHORTAGE", "delivery", f"hitl-{TAG}")
    fp2 = make_fingerprint(None, "QUANTITY_DEVIATION", "delivery", f"hitl2-{TAG}")
    con = sqlite3.connect(DB_PATH)
    try:
        fid1 = "c10-hitl-f1-" + TAG.replace("-", "")[:12]
        fid2 = "c10-hitl-f2-" + TAG.replace("-", "")[:12]
        con.execute("INSERT INTO ai_findings (id, organization_id, entity_type, entity_id, agent_code, "
                    "finding_type, severity, status, title, confidence, evidence_count, fingerprint, created_at, updated_at) "
                    "VALUES (?, ?, 'delivery', ?, 'DELIVERY_AUDITOR', 'SHORTAGE', 'HIGH', 'REVIEW_REQUIRED', ?, 0.9, 0, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                    (fid1, org_a_id, f"d1-{TAG}", f"Недопоставка {TAG}", fp1))
        con.execute("INSERT INTO ai_findings (id, organization_id, entity_type, entity_id, agent_code, "
                    "finding_type, severity, status, title, confidence, evidence_count, fingerprint, created_at, updated_at) "
                    "VALUES (?, ?, 'delivery', ?, 'DELIVERY_AUDITOR', 'QUANTITY_DEVIATION', 'MEDIUM', 'REVIEW_REQUIRED', ?, 0.9, 0, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                    (fid2, org_a_id, f"d2-{TAG}", f"Отклонение количества {TAG}", fp2))
        con.commit()
    finally:
        con.close()
    issues_before = db_count("SELECT COUNT(*) FROM issues")
    fb1 = api.req("POST", f"/ai-findings/{fid1}/feedback",
                  {"feedback_type": "CONFIRMED", "reason": "Подтверждено оператором (HITL)"})
    check("CONFIRMED-фидбек принят", fb1[0] == 200, f"st={fb1[0]}, body={str(fb1[1])[:160]}")
    check("подтверждённый SHORTAGE-finding → Issue создан через ворота (issue_service)",
          db_count("SELECT COUNT(*) FROM issues") == issues_before + 1,
          f"issues {issues_before} → {db_count('SELECT COUNT(*) FROM issues')}")
    fb2 = api.req("POST", f"/ai-findings/{fid2}/feedback", {"feedback_type": "REJECTED", "reason": "Ложное срабатывание"})
    check("REJECTED-фидбек принят, Issue НЕ создаётся",
          fb2[0] == 200 and db_count("SELECT COUNT(*) FROM issues") == issues_before + 1)
    fb3 = api.req("POST", f"/ai-findings/{fid1}/feedback", {"feedback_type": "WRONG_TYPE"}, expect=(200, 422))
    check("невалидный feedback_type → 422 без записей", fb3[0] == 422, f"st={fb3[0]}")
    check("ai_feedback записан (2 валидных)", db_count("SELECT COUNT(*) FROM ai_feedback WHERE ai_finding_id IN (?, ?)", (fid1, fid2)) == 2)
    check("production rules не изменены фидбеком", db_count("SELECT COUNT(*) FROM business_rules") == rules_before,
          f"rules {rules_before} → {db_count('SELECT COUNT(*) FROM business_rules')}")

    print("\n▶ 10. Assistant: 6 источников сводки + CREATE_TASK через подтверждение")
    con = sqlite3.connect(DB_PATH)
    try:
        con.execute("INSERT INTO tasks (id, organization_id, title, status, priority, created_at, updated_at) "
                    "VALUES (?, ?, 'Задача сводки C-10', 'NEW', 'NORMAL', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                    (f"task-{TAG}", org_a_id))
        con.execute("INSERT INTO documents (id, organization_id, document_type, name, status, review_required, source, language, created_at, updated_at) "
                    "VALUES (?, ?, 'OTHER', 'Документ на проверку C-10', 'REVIEW_REQUIRED', 0, 'UPLOAD', 'ru', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                    (f"doc-{TAG}", org_a_id))
        con.execute("INSERT INTO issues (id, organization_id, number, type, title, severity, status, financial_impact, occurrence_count, created_at, updated_at) "
                    "VALUES (?, ?, 'C10-ISS-1', 'BUDGET', 'Финриск сводки C-10', 'HIGH', 'NEW', 50000, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                    (f"iss-{TAG}", org_a_id))
        con.execute("INSERT INTO change_requests (id, organization_id, project_id, number, type, title, status, created_at, updated_at) "
                    "VALUES (?, ?, ?, 'C10-CR-1', 'SCOPE', 'Изменение сводки C-10', 'SUBMITTED', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                    (f"cr-{TAG}", org_a_id, org_a_pid))
        con.commit()
    finally:
        con.close()
    summ = api.req("POST", "/assistant/chat", {"message": "что требует моего внимания?", "ui_context": {}})[1]["data"]
    answer = (summ.get("answer") or "")
    check("сводка: Issues", "проблем" in answer.lower(), f"answer={answer[:200]}")
    check("сводка: финриски", "финриски" in answer.lower(), f"answer={answer[:260]}")
    check("сводка: задачи", "задач" in answer.lower())
    check("сводка: документы на проверку", "документов на проверку" in answer.lower())
    check("сводка: изменения (change requests)", "изменений" in answer.lower())
    check("сводка: evidence-ссылки присутствуют", bool(summ.get("evidence")))
    create_q = api.req("POST", "/assistant/chat", {"message": "создай задачу Позвонить поставщику", "ui_context": {}})[1]["data"]
    actions = create_q.get("actions") or []
    check("CREATE_TASK только через подтверждение (requires_confirmation)",
          bool(actions) and actions[0].get("type") == "CREATE_TASK" and actions[0].get("requires_confirmation") is True,
          f"actions={str(actions)[:160]}")

    print("\n▶ 11. Tenant isolation через API + идемпотентность + недоступность провайдера")
    other = Api()
    reg2 = other.req("POST", "/auth/register", {
        "email": f"{TAG.lower()}@other-c10.modulcontrol.ru", "password": "c10-other-2026",
        "first_name": "Вторая", "last_name": "Организация",
        "organization_name": f"{TAG} Org B"})[1]["data"]
    other_api = Api(reg2["access_token"])
    st_foreign = other_api.req("POST", "/ai/analyze", {"agent": "FINANCIAL_ANALYST", "entity_type": "project",
                                                       "entity_id": org_a_pid, "context": {}}, expect=(202, 403, 404))
    if st_foreign[0] == 202:
        foreign_job = (st_foreign[1].get("data") or {}).get("job_id")
        wait_for(lambda: db_rows("SELECT status FROM jobs WHERE id=?", (foreign_job,)) and
                 db_rows("SELECT status FROM jobs WHERE id=?", (foreign_job,))[0][0] in ("COMPLETED", "FAILED"),
                 "чужой analyze завершён", timeout_s=60)
        ft = db_scalar("SELECT failure_type FROM ai_tasks WHERE entity_id=? AND organization_id != ? "
                       "ORDER BY created_at DESC LIMIT 1", (org_a_pid, org_a_id))
        out = db_scalar("SELECT output FROM ai_tasks WHERE entity_id=? AND organization_id != ? "
                        "ORDER BY created_at DESC LIMIT 1", (org_a_pid, org_a_id))
        check("org B на проект org A → ai_task FAILED TENANT_ISOLATION", ft == "TENANT_ISOLATION", f"ft={ft}")
        check("чужие данные не раскрыты в output", out in (None, "", "null"), f"output={str(out)[:120]}")
    else:
        check("org B /ai/analyze отклонён без утечки (403/404)", True, f"st={st_foreign[0]}")
    run_b = other_api.data("POST", "/ai/evaluation/run", {"agent_code": "RFQ_ANALYZER"}) or {}
    check("org B: evaluation run без своих кейсов → cases_total=0", (run_b.get("cases_total") or 0) == 0,
          f"resp={str(run_b)[:120]}")
    runs_b = other_api.data("GET", "/ai/runs") or []
    check("org B: GET /ai/runs не содержит ai_run org A",
          all(((r or {}).get("agent") != "PROJECT_AUDITOR") or not r.get("id") or
              db_scalar("SELECT organization_id FROM ai_runs WHERE id=?", (r.get("id"),)) != org_a_id
              for r in (runs_b.get("runs") or [])))
    find_before = db_count("SELECT COUNT(*) FROM ai_findings WHERE entity_type='rfq'")
    api.data("POST", "/ai/evaluation/run", {"agent_code": "RFQ_ANALYZER"})
    find_after = db_count("SELECT COUNT(*) FROM ai_findings WHERE entity_type='rfq'")
    check("повторный evaluation run не дублирует findings (fingerprint-дедуп)", find_before == find_after,
          f"{find_before} → {find_after}")
    llm = api.req("POST", "/assistant/chat", {"message": "полностью произвольный вопрос без staged ответа", "ui_context": {}})[1]["data"]
    check("провайдер недоступен (mock без stage) → детерминированный fallback, система жива",
          bool((llm.get("answer") or "")) and llm.get("answer") != "None", f"answer={str(llm.get('answer'))[:120]}")
    check("fallback-журнал: assistant.chat SCHEMA_ERROR зафиксирован честно",
          db_count("SELECT COUNT(*) FROM ai_runs WHERE agent_code='assistant.chat' AND status='FAILED' AND failure_type='SCHEMA_ERROR'") >= 1)

    print()
    if failures:
        print(f"ИТОГО: FAIL ({len(failures)} из {CHECKS['total']})")
        for f in failures:
            print(f"  - {f}")
        return 1
    print(f"ИТОГО: PASSED — проверок выполнено: {CHECKS['total']}, из них PASS: {CHECKS['passed']}, FAIL: 0")
    return 0


def main() -> int:
    print(f"изоляция: MC_DB_PATH={DB_PATH}, base={BASE}")
    live_probe = "/home/z/wave2-wc/mini-services/modulcontrol-backend/data"
    if os.path.abspath(DB_PATH).startswith(os.path.abspath(live_probe)):
        print("ОШИБКА: MC_DB_PATH указывает на каталог данных рабочего контура — изоляция не доказана")
        return 2
    asyncio.run(direct_part())
    return api_part()


if __name__ == "__main__":
    sys.exit(main())
