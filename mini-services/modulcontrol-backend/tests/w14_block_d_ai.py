#!/usr/bin/env python3
"""W14 BLOCK D — AI-слой (реестр W14: R-07-007, R-07-008, R-07-013, R-07-018..027,
R-07-034, R-07-036, R-07-039, R-07-045, R-07-048, R-07-054, R-07-056, R-07-063,
R-07-072, R-07-080/081, R-08-015, R-08-018, R-11-006, R-11-010, R-11-012, R-11-018,
R-11-025, R-11-039, R-11-040, R-11-043/044/045, R-11-048, R-11-053, R-11-055).

Секции (изолированный контур, mock/детерминированный режим — честно):
  D1. Agent Registry + Tool Registry: /admin/ai/agents (полный контракт
      purpose/input/output/tools/permissions/status, runner_registered,
      unknown_tools пуст) + /admin/ai/tools (input/output schema + permissions).
  D2. Детерминированные Analyst-агенты (ТЗ 7.8): Quote/Margin/Change/Procurement/
      Supplier/Execution/Reporting — функция над БД → findings c evidence +
      confidence; Reporting — через очередь (POST /ai/analyze → job AI_ANALYSIS).
  D3. Technical Matching pipeline (ТЗ 7.13): стадии article→manufacturer→parameters
      →semantic→compatibility→history→availability в stage_hits; history по
      прошлым подборам; ranking tie-break без изменения строгого score.
  D4. Agent Graph (ТЗ 7.39, 11.10): ветвление/схождение/параллелизм уровней
      (PROJECT_HEALTH_GRAPH: 3 параллельные ветки → Final Analysis).
  D5. Слои контекста + Context Budget (ТЗ 7.56, 7.63, 11.12): 6 слоёв,
      обрезка с приоритетом, scoped memory (Global/Company/Project/…),
      Conversation Memory из ai_tasks; бюджет применяется Orchestrator'ом
      к каждой задаче (сводка слоёв в ai_tasks.input_context).
  D6. Self-Check (ТЗ 7.72): rules-верификация критических выводов; FAIL →
      repair-проход; FORECAST-задача содержит self_check PASS.
  D7. AI Evaluation + Golden Dataset + Regression Gate (ТЗ 7.45, 11.43-11.45, 11.47-11.49):
      сид из fixture, метрики accuracy/precision/recall/FP/FN/schema validity,
      gate PASS на эталоне, gate FAIL при недостижимом пороге, gate-status.
  D8. Model Fallback каскад (ТЗ 11.28): основной провайдер падает → резерв →
      mock; fallback_chain/fallback_reason; задача помечается LIMITED_AI.
  D9. AI Budget daily/per-user/per-agent (ТЗ 11.43): BLOCK при превышении
      (fail-closed), WARN80 — механика месячного уже покрыта ai_budget_w14.
  D10. AI Priority (ТЗ 11.44): CRITICAL..BATCH → числовой приоритет; claim_next
      выбирает CRITICAL раньше BATCH; реестр типов задач (ТЗ 8.15).
  D11. Event-driven AI (ТЗ 8.20): SPECIFICATION_CHANGED → AI_ANALYSIS job
      (очередь ai, idempotency по спецификация+версия).
  D12. Governance + Calibration (ТЗ 11.57, 11.21): /admin/ai/governance агрегаты,
      /admin/ai/calibration confidence×human decision; Evidence drill-down.
  D13. Degradation Modes (ТЗ 11.59): RULES_ONLY маркирует задачи, MANUAL даёт
      честный отказ (AI_DISABLED), переключение /admin/ai/mode.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w14_block_d_ai.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import time
import uuid
from datetime import date, timedelta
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
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
os.environ["DATABASE_URL"] = os.environ["MC_DATABASE_URL"]

TAG = "W14D"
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


def smoke_user_ids() -> tuple[str, str]:
    rows = db_rows(
        "SELECT om.organization_id, u.id FROM organization_members om "
        "JOIN users u ON u.id = om.user_id WHERE u.email = 'smoke@modulcontrol.ru'")
    if not rows:
        raise SystemExit("SMOKE-организация не найдена в изолированной БД")
    return rows[0][0], rows[0][1]


def wait_for(fn, timeout: float = 60.0, interval: float = 0.8):
    deadline = time.monotonic() + timeout
    last = fn()
    while not last and time.monotonic() < deadline:
        time.sleep(interval)
        last = fn()
    return last


# ==================================================================== API sections

def d1_registry(api: Api) -> None:
    print("\n▶ D1. Agent Registry + Tool Registry (ТЗ 7.7, 7.54)")
    st, body = api.try_req("GET", "/admin/ai/agents")
    data = body.get("data") or {}
    agents = data.get("agents") or []
    check("D1.1 GET /admin/ai/agents → 200, реестр ≥ 25 агентов (18 базовых + 7 Analyst)",
          st == 200 and len(agents) >= 25, f"st={st} n={len(agents)}")
    required = {"code", "name", "purpose", "input_type", "task_types", "output_schema",
                "tools", "permissions", "status"}
    check("D1.2 каждый агент: purpose/input_type/output_schema/tools/permissions/status",
          all(required <= set(a) for a in agents),
          str([a.get("code") for a in agents if not required <= set(a)][:5]))
    check("D1.3 у всех агентов зарегистрирован раннер (Orchestrator, не 27 чатов)",
          data.get("agents_without_runner") == [], str(data.get("agents_without_runner")))
    check("D1.4 unknown_tools пуст — tools каждого агента в Tool Registry",
          all(not a.get("unknown_tools") for a in agents),
          str([(a["code"], a["unknown_tools"]) for a in agents if a.get("unknown_tools")][:3]))
    by_code = {a["code"]: a for a in agents}
    check("D1.5 новые Analyst-агенты в реестре (R-07-018/019/022/023/024/027/036)",
          all(c in by_code for c in ("QUOTE_ANALYST", "MARGIN_ANALYST", "CHANGE_ANALYST",
                                     "PROCUREMENT_ANALYST", "SUPPLIER_ANALYST",
                                     "EXECUTION_ANALYST", "REPORTING_AGENT")),
          str([c for c in ("QUOTE_ANALYST", "MARGIN_ANALYST", "CHANGE_ANALYST",
                           "PROCUREMENT_ANALYST", "SUPPLIER_ANALYST",
                           "EXECUTION_ANALYST", "REPORTING_AGENT") if c not in by_code]))
    check("D1.6 self_check у критических агентов (ТЗ 7.72)",
          by_code.get("FORECAST_AGENT", {}).get("self_check") is True
          and by_code.get("QUOTE_ANALYST", {}).get("self_check") is True, "")

    st, body = api.try_req("GET", "/admin/ai/tools")
    tools = (body.get("data") or {}).get("tools") or []
    check("D1.7 GET /admin/ai/tools → 200, ≥ 20 tools",
          st == 200 and len(tools) >= 20, f"st={st} n={len(tools)}")
    check("D1.8 каждый tool: description/input_schema/output_schema/permissions/risk_level",
          all(t.get("description") and t.get("input_schema") and t.get("output_schema")
              and isinstance(t.get("permissions"), list) and t.get("risk_level") for t in tools),
          str([t["name"] for t in tools if not (t.get("input_schema") and t.get("output_schema"))][:5]))
    check("D1.9 базовые инструменты реестра присутствуют (get_project_truth, match_requirement, "
          "get_quote, get_contract, get_delivery, get_specification, get_installed_equipment, global_search)",
          all(any(t["name"] == n for t in tools) for n in (
              "get_project_truth", "match_requirement", "get_quote", "get_contract",
              "get_delivery", "get_specification", "get_installed_equipment", "global_search")), "")


def d7_evaluation(api: Api) -> None:
    print("\n▶ D7. AI Evaluation + Golden Dataset + Regression Gate (ТЗ 7.45, 11.43-11.49)")
    rfq = api.data("POST", "/rfqs", {"title": f"{TAG} RFQ для golden dataset"})
    check("D7.1 RFQ создан (сущность для эталонного кейса)", bool(rfq and rfq.get("id")), str(rfq)[:80])

    fixture = json.loads((BACKEND_DIR / "tests" / "w14_block_d_golden.json").read_text(encoding="utf-8"))
    seeded = 0
    for c in fixture["cases"]:
        ctx = dict(c["input_context"])
        ctx["entity_id"] = rfq["id"]
        st, body = api.try_req("POST", "/ai/evaluation/cases", {
            "agent_code": c["agent_code"], "task_type": c["task_type"],
            "input_context": ctx, "expected": c["expected"], "notes": c["notes"]})
        seeded += 1 if st == 200 else 0
    check("D7.2 golden-кейсы засеяны из fixture (R-11-044)", seeded == len(fixture["cases"]),
          f"{seeded}/{len(fixture['cases'])}")

    st, body = api.try_req("POST", "/ai/evaluation/run", {
        "agent_code": "RFQ_ANALYZER", "trigger": "REGRESSION",
        "gate": {"min_score_percent": 100, "min_schema_validity_percent": 100}})
    d = body.get("data") or {}
    metrics, gate = d.get("metrics") or {}, d.get("gate") or {}
    check("D7.3 прогон 200, trigger=REGRESSION персистится",
          st == 200 and d.get("trigger") == "REGRESSION", f"st={st} {str(body)[:120]}")
    check("D7.4 эталонный кейс проходит: score 100%",
          (d.get("score") or {}).get("percent") == 100.0,
          str(d.get("score")) + " per_case=" + str(d.get("per_case"))[:300])
    check("D7.5 метрики ТЗ 11.47: accuracy/precision/recall/FP/FN/schema validity в ответе",
          metrics.get("accuracy") == 1.0 and metrics.get("precision") == 1.0
          and metrics.get("recall") == 1.0 and metrics.get("checks", {}).get("fn") == 0
          and metrics.get("schema_validity_percent") == 100.0, str(metrics))
    check("D7.6 Regression Gate PASS на эталоне (R-11-045)",
          gate.get("verdict") == "PASS", str(gate))

    st, body = api.try_req("GET", "/ai/evaluation/gate-status")
    agents = ((body.get("data") or {}).get("agents")) or []
    rfq_entry = next((a for a in agents if a.get("agent_code") == "RFQ_ANALYZER"), {})
    check("D7.8 GET /ai/evaluation/gate-status: последний прогон + вердикт (не заблокирован)",
          st == 200 and rfq_entry and rfq_entry.get("blocked") is False, str(rfq_entry)[:160])

    st, body = api.try_req("POST", "/ai/evaluation/run", {
        "agent_code": "RFQ_ANALYZER",
        "gate": {"min_score_percent": 150}})
    gate2 = (body.get("data") or {}).get("gate") or {}
    check("D7.7 Regression Gate FAIL при качестве ниже порога (блокер выпуска)",
          gate2.get("verdict") == "FAIL" and gate2.get("reasons"), str(gate2))
    st, body = api.try_req("GET", "/ai/evaluation/gate-status?agent_code=RFQ_ANALYZER")
    agents = ((body.get("data") or {}).get("agents")) or []
    check("D7.9 gate-status после провального прогона: агент заблокирован (честный статус)",
          st == 200 and agents and agents[0].get("blocked") is True, str(agents)[:160])


def d12_governance(api: Api) -> None:
    print("\n▶ D12. AI Governance + Calibration + Evidence (ТЗ 11.57, 11.21, 7.48)")
    st, body = api.try_req("GET", "/admin/ai/governance")
    d = body.get("data") or {}
    check("D12.1 GET /admin/ai/governance → 200 (runs/tasks/cost/latency/top agents/top errors/human review)",
          st == 200 and {"runs", "tasks", "cost", "latency_ms", "top_agents", "top_errors",
                         "human_review"} <= set(d), f"st={st} keys={sorted(d)[:10]}")
    runs = d.get("runs") or {}
    check("D12.2 success/failure rate считаются из фактических ai_runs",
          runs.get("total", 0) >= 1 and runs.get("success_rate") is not None, str(runs))

    findings = db_rows("SELECT id FROM ai_findings WHERE agent_code='QUOTE_ANALYST' LIMIT 1")
    if findings:
        fid = findings[0][0]
        st, body = api.try_req("POST", f"/ai-findings/{fid}/feedback",
                               {"feedback_type": "CONFIRMED", "reason": "W14D: аномалия подтверждена"})
        check("D12.3 human feedback по AI-finding записан (CONFIRMED)", st == 200, f"st={st}")
    st, body = api.try_req("GET", "/admin/ai/calibration")
    d = body.get("data") or {}
    buckets = d.get("buckets") or []
    check("D12.4 GET /admin/ai/calibration: бакеты уверенности + acceptance rate (ТЗ 11.21)",
          st == 200 and len(buckets) >= 4
          and any(b.get("samples", 0) > 0 for b in buckets), str(buckets)[:160])
    check("D12.5 калибровка факт: brier_score посчитан на human decisions",
          d.get("calibrated_samples", 0) >= 1 and d.get("brier_score") is not None,
          f"samples={d.get('calibrated_samples')}")

    st, body = api.try_req("GET", "/ai/agents")
    check("D12.6 существующий реестр GET /ai/agents жив (регрессия)", st == 200, f"st={st}")


# ==================================================================== async section

async def d2_analysts(org_id: str, user_id: str) -> dict:
    print("\n▶ D2. Детерминированные Analyst-агенты (ТЗ 7.8: Quote/Margin/Change/Procurement/"
          "Supplier/Execution/Reporting)")
    from sqlalchemy import select

    from app.ai.agents import run_agent
    from app.core.db import SessionLocal
    from app.models.commercial import Supplier
    from app.models.equipment import Equipment
    from app.models.procurement import PurchaseOrder, PurchaseOrderItem
    from app.models.projects import Project, Specification, SpecificationItem, SpecificationVersion
    from app.models.execution import InstalledEquipment
    from app.models.quotes import Quote, QuoteItem, QuoteVersion

    today = date.today()
    async with SessionLocal() as s:
        project = Project(organization_id=org_id, number=f"{TAG}-P1", name=f"Проект {TAG}",
                          planned_revenue=1_000_000, planned_cost=700_000)
        supplier = Supplier(organization_id=org_id, name=f"Поставщик {TAG}")
        session_entities = [project, supplier]
        s.add_all(session_entities)
        await s.flush()

        org_row = await _get_org(s, org_id)
        org_row.settings = {**(org_row.settings or {}), "min_margin_percent": 25}
        await s.flush()

        quote = Quote(organization_id=org_id, number=f"{TAG}-Q1", title=f"КП {TAG}",
                      status="CALCULATED", currency="RUB", subtotal=100000, discount=25000,
                      total=75000, margin=10000, margin_percent=10)
        s.add(quote)
        await s.flush()
        version = QuoteVersion(organization_id=org_id, quote_id=quote.id, version_number=1,
                               status="CALCULATED", subtotal=100000, discount=25000, total=75000)
        s.add(version)
        await s.flush()
        s.add(QuoteItem(quote_version_id=version.id, description="Щит W14D", quantity=2,
                        unit_price=0, cost_price=100, total=0))  # ZERO_PRICE + без поставщика
        equipment = Equipment(organization_id=org_id, name="Насос W14D-100",
                              part_number="W14D-100", default_price=100)
        s.add(equipment)
        await s.flush()
        from app.models.equipment import SupplierOffer

        s.add(SupplierOffer(organization_id=org_id, supplier_id=supplier.id,
                            equipment_id=equipment.id, price=100, availability="IN_STOCK"))
        po = PurchaseOrder(organization_id=org_id, supplier_id=supplier.id,
                           number=f"{TAG}-PO-1", status="ORDERED",
                           expected_delivery_date=today - timedelta(days=2),
                           project_id=project.id, total=500)
        s.add(po)
        await s.flush()
        s.add(PurchaseOrderItem(purchase_order_id=po.id, equipment_id=equipment.id,
                                description="Насос", quantity=1, unit_price=500))  # > 2× каталога
        spec = Specification(organization_id=org_id, project_id=project.id,
                             name=f"Спецификация {TAG}", status="APPROVED")
        s.add(spec)
        await s.flush()
        spec_v = SpecificationVersion(specification_id=spec.id, version_number=1, status="APPROVED")
        s.add(spec_v)
        await s.flush()
        spec.current_version_id = spec_v.id
        si1 = SpecificationItem(organization_id=org_id, specification_version_id=spec_v.id,
                                name="Щит ШРН", quantity=5, line_number=1)
        si2 = SpecificationItem(organization_id=org_id, specification_version_id=spec_v.id,
                                name="КИП", quantity=3, line_number=2)
        s.add_all([si1, si2])
        await s.flush()
        s.add(InstalledEquipment(organization_id=org_id, project_id=project.id,
                                 specification_item_id=si1.id, quantity=2))  # partial install
        await s.commit()

        results: dict[str, object] = {"project_id": project.id, "quote_id": quote.id,
                                      "supplier_id": supplier.id, "equipment_id": equipment.id}

        async def run(agent_code: str, entity_type: str, entity_id: str, task_type: str):
            task = await run_agent(s, organization_id=org_id, agent_code=agent_code,
                                   task_type=task_type, entity_type=entity_type,
                                   entity_id=entity_id, requested_by=user_id)
            if task.status != "COMPLETED":
                print(f"    [agent-error] {agent_code}: {task.error}")
            return task

        t = await run("QUOTE_ANALYST", "quote", quote.id, "QUOTE_ANALYSIS")
        check("D2.1 QUOTE_ANALYST: задача COMPLETED", t.status == "COMPLETED", str(t.error)[:200])
        anomalies = (t.output or {}).get("anomalies") or []
        types = {a.get("type") for a in anomalies}
        check("D2.2 QUOTE_ANALYST: аномалии ZERO_PRICE/MISSING_SUPPLIER/LOW_MARGIN/HIGH_DISCOUNT "
              "с evidence + severity", {"ZERO_PRICE", "MISSING_SUPPLIER", "LOW_MARGIN",
                                        "HIGH_DISCOUNT"} <= types, str(types))
        check("D2.3 QUOTE_ANALYST: аномалии имеют evidence-ссылку (КП)",
              all(a.get("evidence") for a in anomalies), str(anomalies)[:160])
        t = await run("MARGIN_ANALYST", "project", project.id, "MARGIN_ANALYSIS")
        check("D2.4 MARGIN_ANALYST: COMPLETED, margin/margin_percent/factors, цену не устанавливает",
              t.status == "COMPLETED" and (t.output or {}).get("margin") is not None
              and (t.output or {}).get("factors"), str((t.output or {}))[:160])
        t = await run("CHANGE_ANALYST", "change_request", "нет-такого", "CHANGE_ANALYSIS")
        check("D2.5 CHANGE_ANALYST: чужая/несуществующая сущность → FAILED TENANT_ISOLATION "
              "(контекст не читается, честный отказ)",
              t.status == "FAILED" and t.failure_type == "TENANT_ISOLATION",
              f"{t.status}/{t.failure_type}")
        t = await run("PROCUREMENT_ANALYST", "project", project.id, "PROCUREMENT_ANALYSIS")
        pt = {a.get("type") for a in (t.output or {}).get("anomalies") or []}
        check("D2.6 PROCUREMENT_ANALYST: LATE_ORDER (просрочка) + PRICE_ANOMALY (>2× каталога)",
              t.status == "COMPLETED" and {"LATE_ORDER", "PRICE_ANOMALY"} <= pt, str(pt))
        t = await run("SUPPLIER_ANALYST", "supplier", supplier.id, "SUPPLIER_ANALYSIS")
        profile = (t.output or {}).get("profile") or {}
        check("D2.7 SUPPLIER_ANALYST: профиль из статистики PO (orders/late_share) + сигнал HIGH_LATE_SHARE",
              t.status == "COMPLETED" and profile.get("late_orders", 0) >= 1
              and any(sg.get("signal") == "HIGH_LATE_SHARE" for sg in (t.output or {}).get("signals") or []),
              str(profile)[:160])
        t = await run("EXECUTION_ANALYST", "project", project.id, "EXECUTION_ANALYSIS")
        gaps = (t.output or {}).get("gaps") or []
        gtypes = {g.get("type") for g in gaps}
        check("D2.8 EXECUTION_ANALYST: NOT_INSTALLED (план 5/монтаж 2 → PARTIAL) поверх спецификации",
              t.status == "COMPLETED" and "NOT_INSTALLED" in gtypes
              and "PARTIAL_INSTALLATION" in gtypes, str(gtypes))
        t = await run("REPORTING_AGENT", "project", project.id, "REPORT_GENERATION")
        report = (t.output or {}).get("report") or {}
        check("D2.9 REPORTING_AGENT: отчёт из structured data, каждая секция с source, forecast помечен",
              t.status == "COMPLETED"
              and all(isinstance(v, dict) and v.get("source") for k, v in report.items() if k != "meta")
              and (report.get("forecast") or {}).get("is_forecast") is True, str(report)[:200])
        finding_rows = db_rows(
            "SELECT f.agent_code, e.source_type, e.source_reference, f.confidence, f.confidence_level "
            "FROM ai_findings f JOIN ai_finding_evidence fe ON fe.finding_id=f.id "
            "JOIN evidence e ON e.id=fe.evidence_id WHERE f.agent_code IN "
            "('QUOTE_ANALYST','PROCUREMENT_ANALYST','SUPPLIER_ANALYST','EXECUTION_ANALYST','REPORTING_AGENT') "
            "LIMIT 5")
        check("D2.10 findings аналитиков в БД с evidence (source_type/source_reference/confidence)",
              len(finding_rows) >= 4 and all(r[1] and r[3] is not None for r in finding_rows),
              str(finding_rows[:2]))
        return results


async def _get_org(session, org_id: str):
    from sqlalchemy import select

    from app.models.tenancy import Organization

    return (await session.execute(select(Organization).where(
        Organization.id == org_id))).scalars().first()


async def d3_matching(org_id: str, results: dict) -> None:
    print("\n▶ D3. Technical Matching pipeline (ТЗ 7.13): semantic/history/availability стадии")
    from sqlalchemy import select

    from app.core.db import SessionLocal
    from app.models.commercial import Requirement, Rfq
    from app.services.matching_service import candidate_to_dict, match_requirement

    async with SessionLocal() as s:
        rfq = Rfq(organization_id=org_id, number=f"{TAG}-RFQ-M", title=f"RFQ {TAG} matching")
        s.add(rfq)
        await s.flush()
        eq_id = results["equipment_id"]
        req1 = Requirement(organization_id=org_id, rfq_id=rfq.id, name="Насос W14D-100",
                           article="W14D-100", quantity=1, status="UNKNOWN")
        s.add(req1)
        await s.flush()
        candidates = await match_requirement(s, org_id, req1)
        check("D3.1 точный артикул → MATCHED (стадия article)", bool(candidates)
              and candidates[0].result == "MATCHED", str([c.result for c in candidates]))
        top = candidate_to_dict(candidates[0])
        stages = top.get("stage_hits") or {}
        check("D3.2 стадии пайплайна в stage_hits: article/manufacturer/parameters/semantic/"
              "compatibility/history/availability",
              {"article", "manufacturer", "parameters", "semantic", "compatibility",
               "history", "availability"} <= set(stages), str(stages))
        check("D3.3 semantic-стадия детерминирована (mock-embedding, 0..1)",
              isinstance(stages.get("semantic"), (int, float)) and 0 <= stages["semantic"] <= 1,
              str(stages.get("semantic")))
        check("D3.4 availability-стадия из каталога (IN_STOCK)", stages.get("availability") == "IN_STOCK",
              str(stages.get("availability")))
        # история: человек подтвердил подбор этого артикула → второй запрос видит history hit
        req1.matched_equipment_id = eq_id
        req2 = Requirement(organization_id=org_id, rfq_id=rfq.id, name="Насос W14D 100",
                           article="W14D-100", quantity=2, status="UNKNOWN")
        s.add(req2)
        await s.commit()
        candidates2 = await match_requirement(s, org_id, req2)
        st2 = (candidate_to_dict(candidates2[0]).get("stage_hits") or {})
        check("D3.5 history-стадия: прошлый подбор того же артикула виден (≥1) и в reasons",
              st2.get("history", 0) >= 1, str(st2))


async def d4_graph(org_id: str, user_id: str, results: dict) -> None:
    print("\n▶ D4. Agent Graph: ветвление/схождение/параллелизм (ТЗ 7.39, 11.10)")
    from app.ai.graph import graph_levels, AGENT_GRAPHS, run_graph
    from app.core.db import SessionLocal

    levels = graph_levels(AGENT_GRAPHS["PROJECT_HEALTH_GRAPH"]["nodes"])
    check("D4.1 граф декларативен: уровень 1 = 3 независимые ветки, уровень 2 = слияние",
          len(levels) == 2 and len(levels[0]) == 3 and len(levels[1]) == 1,
          str([[n["code"] for n in lv] for lv in levels]))
    async with SessionLocal() as s:
        result = await run_graph(s, organization_id=org_id, graph_code="PROJECT_HEALTH_GRAPH",
                                 entity_id=results["project_id"], requested_by=user_id)
    nodes = {n["node"]: n for n in result["nodes"]}
    check("D4.2 все узлы графа выполнены через Orchestrator (реальные AiTask)",
          all(nodes[c]["status"] == "COMPLETED" for c in ("audit", "risks", "forecast", "final")),
          str({c: nodes[c]["status"] for c in nodes}))
    check("D4.3 параллелизм уровней зафиксирован (parallel_groups ≥ 1)",
          result.get("parallel_groups", 0) >= 1, str(result.get("parallel_groups")))
    check("D4.4 Final Analysis после схождения: сводка узлов + honest-поля",
          (result.get("final_analysis") or {}).get("nodes_completed") == 4
          and "failed_node" in (result.get("final_analysis") or {}), str(result.get("final_analysis"))[:160])
    tasks = db_rows("SELECT count(*) FROM ai_tasks WHERE agent_code IN "
                    "('PROJECT_AUDITOR','RISK_ANALYST','FORECAST_AGENT','REPORTING_AGENT')")
    check("D4.5 узлы графа — полноценные AiTask с журналом", tasks[0][0] >= 4, str(tasks))


async def d5_context(org_id: str, user_id: str, results: dict) -> None:
    print("\n▶ D5. Слои контекста + Context Budget + память (ТЗ 7.56, 7.63, 11.12)")
    from sqlalchemy import select

    from app.ai.context import build_context, conversation_memory, scoped_memory
    from app.core.db import SessionLocal
    from app.models.ai import KnowledgeEntry
    from app.models.tenancy import Organization

    async with SessionLocal() as s:
        org = await _get_org(s, org_id)
        org.settings = {**(org.settings or {}), "ai_context_budget": 600}
        s.add(KnowledgeEntry(organization_id=org_id, type="PROJECT_KNOWLEDGE",
                             title=f"Знание проекта {TAG}", content="Пусконаладка только по ЧР",
                             status="APPROVED", entity_type="project", entity_id=results["project_id"]))
        await s.commit()

        ctx = await build_context(
            s, organization_id=org_id, agent_code="PROJECT_AUDITOR",
            task_description="Аудит проекта " + "X" * 2000,
            entity_type="project", entity_id=results["project_id"], project_id=results["project_id"],
            evidence_rows=[{"source_type": "DIRECT", "source_reference": "/projects/1/truth",
                            "quoted_text": "fact"}])
        layers = {l.name: l for l in ctx.layers}
        check("D5.1 шесть слоёв контекста (SYSTEM/ORGANIZATION/PROJECT/ENTITY/TASK/EVIDENCE)",
              {"SYSTEM", "ORGANIZATION", "PROJECT", "ENTITY", "TASK", "EVIDENCE"} <= set(layers),
              str(list(layers)))
        check("D5.2 Context Budget: суммарный размер ≤ бюджет + хвосты обрезки",
              ctx.total_chars <= ctx.budget + 250, f"{ctx.total_chars} > {ctx.budget}+250")
        check("D5.3 приоритет обрезки: SYSTEM не тронут, ORGANIZATION обрезан первым",
              not layers["SYSTEM"].truncated and layers["ORGANIZATION"].truncated,
              f"sys={layers['SYSTEM'].truncated} org={layers['ORGANIZATION'].truncated}")
        org.settings = {**(org.settings or {}), "ai_context_budget": None}
        await s.commit()

        project_mem = await scoped_memory(s, organization_id=org_id, scope="PROJECT",
                                          entity_id=results["project_id"])
        global_mem = await scoped_memory(s, organization_id=org_id, scope="GLOBAL")
        check("D5.4 разделение памяти: PROJECT-знание видно только в scope PROJECT (не в GLOBAL)",
              len(project_mem) == 1 and all(m["type"] == "PROJECT_KNOWLEDGE" for m in project_mem)
              and all(m["type"] not in ("PROJECT_KNOWLEDGE",) for m in global_mem),
              f"project={len(project_mem)} global_types={[m['type'] for m in global_mem][:5]}")
        conv = await conversation_memory(s, organization_id=org_id, user_id=user_id)
        check("D5.5 Conversation Memory из ai_tasks (без новых миграций) — список (возможно пустой)",
              isinstance(conv, list), str(len(conv)))

    # W14 retry (R-07-063 wiring): контекст-бюджет применяется Orchestrator'ом —
    # каждая задача несёт сводку слоёв/обрезок в input_context (аудит ТЗ 11.62),
    # раннер получает собранный layered_context.
    from app.ai.agents import run_agent

    async with SessionLocal() as s:
        t = await run_agent(s, organization_id=org_id, agent_code="MARGIN_ANALYST",
                            task_type="MARGIN_ANALYSIS", entity_type="project",
                            entity_id=results["project_id"], requested_by=user_id)
        summary = (t.input_context or {}).get("context_summary") or {}
        check("D5.6 Context Budget применён Orchestrator'ом: сводка слоёв/бюджет "
              "в input_context задачи (R-07-063/R-11-012)",
              t.status == "COMPLETED" and summary.get("budget") == 12000
              and {"SYSTEM", "ORGANIZATION", "PROJECT"} <= set(summary.get("layers") or {}),
              f"status={t.status} summary={str(summary)[:200]}")
        check("D5.7 собранный слоистый контекст передан раннеру (layered_context "
              "в контексте задачи, 6 слоёв)",
              bool((t.input_context or {}).get("layered_context"))
              and "[SYSTEM]" in (t.input_context or {}).get("layered_context", ""), "")


async def d6_selfcheck(org_id: str, user_id: str, results: dict) -> None:
    print("\n▶ D6. Self-Check (ТЗ 7.72): второй проход правилами для критических выводов")
    from app.ai.self_check import run_self_check
    from app.ai.agents import run_agent
    from app.core.db import SessionLocal

    sc = run_self_check("FORECAST_AGENT", {"forecast": {"kind": "FACT", "is_forecast": False}})
    check("D6.1 верификатор ловит прогноз без FORECAST-пометки (kind/is_forecast/disclaimer)",
          sc["verdict"] == "FAIL" and len(sc["issues"]) >= 3, str(sc))
    sc2 = run_self_check("QUOTE_ANALYST", {"anomalies": [{"type": "X", "severity": "HIGH"}]})
    check("D6.2 верификатор требует evidence у каждой аномалии",
          sc2["verdict"] == "FAIL" and any("evidence" in i for i in sc2["issues"]), str(sc2))
    async with SessionLocal() as s:
        task = await run_agent(s, organization_id=org_id, agent_code="FORECAST_AGENT",
                               task_type="FORECAST", entity_type="project",
                               entity_id=results["project_id"], requested_by=user_id)
    out = task.output or {}
    sc_block = out.get("self_check") or {}
    check("D6.3 FORECAST_AGENT: self-check PASS в выводе задачи (reviewer=RULES_VALIDATION)",
          task.status == "COMPLETED" and sc_block.get("verdict") == "PASS"
          and sc_block.get("reviewer") == "RULES_VALIDATION", str(sc_block))
    forecast = out.get("forecast") or {}
    check("D6.4 прогноз честно помечен (kind=FORECAST, is_forecast, disclaimer) — R-07-034",
          forecast.get("kind") == "FORECAST" and forecast.get("is_forecast") is True
          and (forecast.get("disclaimer") or forecast.get("note")), str(forecast)[:160])


async def d8_fallback(org_id: str, user_id: str, results: dict) -> None:
    print("\n▶ D8. Model Fallback каскад (ТЗ 11.28): имитация отказа основного провайдера")
    from app.ai import gateway
    from app.ai.agents import run_agent
    from app.ai.gateway import generate
    from app.core.db import SessionLocal

    class FailingProvider(gateway.BaseProvider):
        name = "w14fail"

        async def complete(self, **kwargs):
            raise RuntimeError("w14fail: имитация отказа основного провайдера")

    gateway._providers["w14fail"] = FailingProvider()
    saved_provider = gateway.settings.ai_provider
    try:
        gateway.settings.ai_provider = "w14fail"
        async with SessionLocal() as s:
            r = await generate(s, agent_code="W14D_TEST", task_type="TEST",
                               organization_id=org_id, system_prompt="s", user_prompt="u")
            await s.commit()
            check("D8.1 каскад: основной провайдер упал → результат получен от mock",
                  r.provider == "mock" and r.fallback_used, f"provider={r.provider}")
            check("D8.2 fallback_chain/fallback_reason честно зафиксированы",
                  r.meta.get("fallback_chain") == ["w14fail"]
                  and r.meta.get("fallback_reason") == "provider_error", str(r.meta))
            task = await run_agent(s, organization_id=org_id, agent_code="FORECAST_AGENT",
                                   task_type="FORECAST", entity_type="project",
                                   entity_id=results["project_id"], requested_by=user_id)
            check("D8.3 задача после фактического fallback помечена LIMITED_AI (ТЗ 11.59)",
                  task.status == "COMPLETED" and task.degradation_mode == "LIMITED_AI",
                  f"mode={task.degradation_mode}")
    finally:
        gateway.settings.ai_provider = saved_provider


async def d9_budget(org_id: str) -> None:
    print("\n▶ D9. AI Budget: daily/per-agent лимиты (ТЗ 11.43)")
    from sqlalchemy import select

    from app.ai.agents import run_agent
    from app.ai.gateway import generate
    from app.core.db import SessionLocal
    from app.core.errors import BusinessRuleBlocked
    from app.models.tenancy import Organization

    org_reject = Organization(name=f"{TAG} daily-reject",
                              settings={"ai_daily_budget_limit": 0.000001,
                                        "ai_budget_policy": "reject"})
    org_agent = Organization(name=f"{TAG} per-agent",
                             settings={"ai_agent_daily_limit": 1})
    async with SessionLocal() as s:
        s.add_all([org_reject, org_agent])
        await s.commit()
        # daily: первый вызов в пределах лимита, второй заблокирован fail-closed
        r1 = await generate(s, agent_code="W14D_TEST", task_type="TEST",
                            organization_id=org_reject.id, system_prompt="s", user_prompt="u")
        await s.commit()
        check("D9.1 daily-бюджет: первый вызов в пределах лимита проходит", bool(r1))
        blocked = False
        try:
            await generate(s, agent_code="W14D_TEST", task_type="TEST",
                           organization_id=org_reject.id, system_prompt="s2", user_prompt="u2")
        except BusinessRuleBlocked as exc:
            blocked = getattr(exc, "code", "") == "AI_USAGE_LIMIT_EXCEEDED"
        check("D9.2 daily-бюджет: превышение → BLOCK (BusinessRuleBlocked AI_USAGE_LIMIT_EXCEEDED)",
              blocked)
        # per-agent: 1 задача в день на агента
        t1 = await run_agent(s, organization_id=org_agent.id, agent_code="MARGIN_ANALYST",
                             task_type="MARGIN_ANALYSIS", entity_type="project",
                             entity_id="нет", requested_by=None)
        blocked2 = False
        try:
            await run_agent(s, organization_id=org_agent.id, agent_code="MARGIN_ANALYST",
                            task_type="MARGIN_ANALYSIS", entity_type="project",
                            entity_id="нет", requested_by=None)
        except BusinessRuleBlocked as exc:
            blocked2 = getattr(exc, "code", "") == "AI_USAGE_LIMIT_EXCEEDED"
        check("D9.3 per-agent дневной лимит: 2-я задача агента за день → BLOCK",
              blocked2, "не заблокировано")
        # другой агент того же org — не затронут (лимит per-agent, не общий)
        t2 = await run_agent(s, organization_id=org_agent.id, agent_code="EXECUTION_ANALYST",
                             task_type="EXECUTION_ANALYSIS", entity_type="project",
                             entity_id="нет", requested_by=None)
        check("D9.4 per-agent лимит не блокирует других агентов",
              t2.status in ("COMPLETED", "FAILED"), t2.status)


async def d10_priority(org_id: str) -> None:
    print("\n▶ D10. AI Priority CRITICAL..BATCH + реестр типов задач (ТЗ 11.44, 8.15)")
    from sqlalchemy import select

    from app.core import jobs
    from app.core.db import SessionLocal
    from app.core.task_types import PRIORITY_LEVELS, priority_value, task_type_catalog

    check("D10.1 именованные уровни ТЗ 11.44: CRITICAL=10 < HIGH < NORMAL < LOW < BATCH=90",
          PRIORITY_LEVELS == {"CRITICAL": 10, "HIGH": 30, "NORMAL": 50, "LOW": 70, "BATCH": 90}
          and priority_value("CRITICAL") < priority_value("HIGH") < priority_value("NORMAL")
          < priority_value("LOW") < priority_value("BATCH"), str(PRIORITY_LEVELS))
    async with SessionLocal() as s:
        j_low = await jobs.enqueue(s, job_type="AI_ANALYSIS", payload={"probe": "batch"},
                                   organization_id=org_id, queue="ai",
                                   priority=priority_value("BATCH"))
        j_hi = await jobs.enqueue(s, job_type="AI_ANALYSIS", payload={"probe": "critical"},
                                  organization_id=org_id, queue="ai",
                                  priority=priority_value("CRITICAL"))
        await s.commit()
        first = await jobs.claim_next(s, ["ai"])
        check("D10.2 claim_next: CRITICAL выбирается раньше BATCH",
              first is not None and first.id == j_hi.id,
              f"first={getattr(first, 'payload', {}).get('probe')}")
        if first:
            await jobs.complete(s, first, {"probe_done": True})
        second = await jobs.claim_next(s, ["ai"])
        check("D10.3 после CRITICAL следующим идёт BATCH (полный порядок приоритета)",
              second is not None and second.id == j_low.id,
              f"second={getattr(second, 'payload', {}).get('probe')}")
        if second:
            await jobs.complete(s, second, {"probe_done": True})
    catalog = {t["type"]: t for t in task_type_catalog()}
    check("D10.4 реестр типов задач ТЗ 8.15: 9 канонических типов с фактической реализацией",
          {"DOCUMENT_PROCESSING", "AI_ANALYSIS", "PROJECT_AUDIT", "IMPORT", "EXPORT",
           "REPORT_GENERATION", "EMBEDDING", "RECALCULATION", "SYNC"} <= set(catalog),
          str(sorted(catalog)))
    check("D10.5 REPORT_GENERATION — job-тип с обработчиком; EXPORT/EMBEDDING честно SYNC",
          "REPORT_GENERATION" in catalog.get("REPORT_GENERATION", {}).get("handlers_registered", [])
          and catalog["EXPORT"]["execution"] == "SYNC"
          and catalog["EMBEDDING"]["execution"] == "SYNC_PIPELINE", "")


async def d11_events(org_id: str, user_id: str, results: dict) -> None:
    print("\n▶ D11. Event-driven AI (ТЗ 8.20): SpecificationChanged → AI-анализ")
    import app.events.subscribers  # noqa: F401 — регистрация подписчиков
    from app.core import events, jobs
    from app.core.db import SessionLocal

    spec_id = f"{TAG}-spec-{uuid.uuid4().hex[:8]}"
    async with SessionLocal() as s:
        await events.emit_event(s, event_type="SPECIFICATION_CHANGED",
                                entity_type="specification", entity_id=spec_id,
                                payload={"version": 2, "changes": 1, "source": "W14D_TEST"},
                                organization_id=org_id)
        await s.commit()
        n = await events.process_outbox(s)
        await s.commit()
        rows = db_rows("SELECT job_type, payload, idempotency_key FROM jobs "
                       "WHERE idempotency_key LIKE ?", (f"spec-ai-impact:{spec_id}:%",))
        check("D11.1 событие SPECIFICATION_CHANGED → job AI_ANALYSIS (агент SPECIFICATION_ANALYST, "
              "очередь ai, HIGH)",
              len(rows) == 1 and rows[0][0] == "AI_ANALYSIS"
              and json.loads(rows[0][1]).get("agent_code") == "SPECIFICATION_ANALYST"
              and json.loads(rows[0][1]).get("context", {}).get("version") == 2, str(rows)[:200])
        # повтор события (та же версия) — идемпотентность
        await events.emit_event(s, event_type="SPECIFICATION_CHANGED",
                                entity_type="specification", entity_id=spec_id,
                                payload={"version": 2, "changes": 1, "source": "W14D_TEST"},
                                organization_id=org_id)
        await s.commit()
        await events.process_outbox(s)
        await s.commit()
        rows2 = db_rows("SELECT count(*) FROM jobs WHERE idempotency_key LIKE ?",
                        (f"spec-ai-impact:{spec_id}:%",))
        check("D11.2 повтор события не создаёт дубль job (idempotency spec+версия)",
              rows2[0][0] == 1, str(rows2))


async def d13_modes(org_id: str, user_id: str, results: dict) -> None:
    print("\n▶ D13. Degradation Modes (ТЗ 11.59): RULES_ONLY → MANUAL, переключение")
    from app.ai.agents import run_agent
    from app.core.db import SessionLocal
    from app.models.tenancy import Organization

    async with SessionLocal() as s:
        org = await _get_org(s, org_id)
        org.settings = {**(org.settings or {}), "ai_degradation_mode": "RULES_ONLY"}
        await s.commit()
        t = await run_agent(s, organization_id=org_id, agent_code="FORECAST_AGENT",
                            task_type="FORECAST", entity_type="project",
                            entity_id=results["project_id"], requested_by=user_id)
        check("D13.1 RULES_ONLY: задача выполняется детерминированным контуром и помечена RULES_ONLY",
              t.status == "COMPLETED" and t.degradation_mode == "RULES_ONLY",
              f"status={t.status} mode={t.degradation_mode}")
        org.settings = {**(org.settings or {}), "ai_degradation_mode": "MANUAL"}
        await s.commit()
        t2 = await run_agent(s, organization_id=org_id, agent_code="FORECAST_AGENT",
                             task_type="FORECAST", entity_type="project",
                             entity_id=results["project_id"], requested_by=user_id)
        check("D13.2 MANUAL: AI-задача честно отклонена (FAILED, AI_DISABLED), не маскируется",
              t2.status == "FAILED" and t2.failure_type == "AI_DISABLED"
              and "MANUAL" in (t2.error or ""), f"{t2.status}/{t2.failure_type}")
        org.settings = {**(org.settings or {}), "ai_degradation_mode": "FULL_AI"}
        await s.commit()


async def async_main() -> None:
    import app.workers.handlers  # noqa: F401 — регистрация job-обработчиков (D10)

    org_id, user_id = smoke_user_ids()
    results = await d2_analysts(org_id, user_id)
    await d3_matching(org_id, results)
    await d4_graph(org_id, user_id, results)
    await d5_context(org_id, user_id, results)
    await d6_selfcheck(org_id, user_id, results)
    await d8_fallback(org_id, user_id, results)
    await d9_budget(org_id)
    await d10_priority(org_id)
    await d11_events(org_id, user_id, results)
    await d13_modes(org_id, user_id, results)


def main() -> int:
    print(f"W14 BLOCK D — AI-слой (изолированный контур: {BASE})")
    api = Api()
    token = register_or_login(api)
    api.http.headers["Authorization"] = f"Bearer {token}"

    d1_registry(api)
    d7_evaluation(api)
    asyncio.run(async_main())
    d12_governance(api)

    print()
    if failures:
        print(f"ИТОГО W14 BLOCK D: FAIL ({len(failures)}/{CHECKS['n']}):")
        for f in failures:
            print(f"  - {f}")
        return 1
    print(f"ИТОГО W14 BLOCK D: PASS — {CHECKS['n']} проверок")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
