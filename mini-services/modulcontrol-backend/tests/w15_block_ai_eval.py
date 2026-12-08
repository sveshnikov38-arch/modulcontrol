#!/usr/bin/env python3
"""W15 BLOCK C — AI eval / golden / gate (реестр W15: R-03-048, R-03-049, R-03-050,
R-07-045, R-11-004, R-11-043, R-11-044, R-11-045, R-14-019, R-14-066).

Секции (изолированный контур, детерминированный/mock провайдер — честно;
live-LLM ключей нет — все метрики на детерминированных раннерах, EXTERNAL):
  C1. 19 AI task types ТЗ §11.4 (R-11-004): покрытие реестром
      app/ai/task_coverage.py; PROJECT_SUMMARY + REQUIREMENT_ANALYSIS +
      QUOTE_ASSISTANCE + LOSS/WIN_ANALYSIS — новые детерминированные runner'ы.
  C2. PROJECT_SUMMARY runner: честная сводка проекта из Project Truth (факты).
  C3. Golden Dataset версии (R-03-049, R-11-044, ТЗ 11.48): seed 6 категорий
      (RFQ/Specification/Contract/Delivery/Equipment/Quote), манифест +
      content_hash, list/detail, контентные эталоны, tenant-isolation сида.
  C4. Evaluation run — полный набор метрик ТЗ 11.47 (R-03-048, R-07-045,
      R-11-043): accuracy/precision/recall/FPR/FNR/калибровка/schema validity/
      completion; согласованность с confusion per_case; персистенция run
      (details.metrics) + binding prompt/model/agent-hash/dataset.
  C5. Regression Gate (R-11-045, ТЗ 11.49): пороги min_accuracy/min_recall/
      max_fp_rate/max_critical_errors; blocking_policy (recommendative-режим);
      gate-status.
  C6. Compare runA vs runB (R-03-050, ТЗ 7.45): FAIL при деградации с причинами;
      PASS на равных прогонах; cost/latency — отдельный НЕ-блокирующий компонент;
      unit-тест verdict-логики на синтетике.
  C7. Human acceptance/correction/hallucination (R-14-019, ТЗ 14.23): агрегаты
      из фактических ai_feedback/ai_findings; insufficient до записей.
  C8. Cost/performance данные (R-14-066, ТЗ 14.80-14.81): cost_per_task из
      фактических ai_runs (mock → маркер), latency per-task.
  C9. Release gate скрипт (R-03-050, ТЗ ч.3 §50): exit 0/2/3, --help README,
      рекомендательный режим не блокирует.
  C10. Финальный сквозной: rerun PASS → release gate exit 0 (все агенты).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w15_block_ai_eval.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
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
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
os.environ["DATABASE_URL"] = os.environ["MC_DATABASE_URL"]

TAG = "W15C"
DATASET = "w15-golden"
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


# ==================================================================== C1/C2

def c1_coverage_19_types() -> None:
    print("\n▶ C1. 19 AI task types ТЗ §11.4 — покрытие runner'ами (R-11-004)")
    from app.ai.task_coverage import task_type_coverage

    cov = task_type_coverage()
    check("C1.1 реестр покрывает ровно 19 типов ТЗ §11.4", cov["total"] == 19, str(cov["total"]))
    check("C1.2 все 19 типов IMPLEMENTED — у сопоставленного агента зарегистрирован раннер",
          cov["implemented"] == 19 and cov["missing"] == [], str(cov["missing"]))
    tz_types = [r["type"] for r in cov["rows"]]
    check("C1.3 состав типов точно §11.4 (PROJECT_SUMMARY в списке)",
          "PROJECT_SUMMARY" in tz_types and "QUOTE_ASSISTANCE" in tz_types
          and "LOSS_ANALYSIS" in tz_types and "WIN_ANALYSIS" in tz_types
          and "REQUIREMENT_ANALYSIS" in tz_types, str(tz_types))

    from app.ai.agents import AGENT_RUNNERS, AGENTS

    check("C1.4 PROJECT_SUMMARIZER: агент в реестре + runner зарегистрирован + PROJECT_SUMMARY в task_types",
          "PROJECT_SUMMARIZER" in AGENTS and "PROJECT_SUMMARIZER" in AGENT_RUNNERS
          and "PROJECT_SUMMARY" in AGENTS["PROJECT_SUMMARIZER"].task_types, "")
    check("C1.5 недостающие ранее типы получили детерминированные раннеры "
          "(REQUIREMENT_ANALYST/QUOTE_ASSISTANT/LOSS_ANALYST/WIN_ANALYST)",
          all(a in AGENT_RUNNERS for a in
              ("REQUIREMENT_ANALYST", "QUOTE_ASSISTANT", "LOSS_ANALYST", "WIN_ANALYST")), "")


async def c2_run_project_summary(org_id: str, user_id: str, project_id: str) -> None:
    from app.ai.agents import run_agent
    from app.core.db import SessionLocal

    async with SessionLocal() as s:
        t = await run_agent(s, organization_id=org_id, agent_code="PROJECT_SUMMARIZER",
                            task_type="PROJECT_SUMMARY", entity_type="project",
                            entity_id=project_id, requested_by=user_id)
        out = t.output or {}
        check("C2.1 PROJECT_SUMMARY: задача COMPLETED через Orchestrator",
              t.status == "COMPLETED", f"status={t.status} err={t.error}")
        check("C2.2 сводка — детерминированный текст из фактов (пустой проект: всё по 0, нет проблем)",
              isinstance(out.get("summary"), str) and "Согласовано 0" in out["summary"]
              and out.get("open_issues") == 0, str(out)[:200])
        check("C2.3 totals из Project Truth — числовые факты, не выдумка",
              isinstance(out.get("totals"), dict)
              and out["totals"].get("delivered") == 0 and out["totals"].get("shortage") == 0,
              str(out.get("totals"))[:120])


# ==================================================================== fixtures

async def c3_create_entities(org_id: str, user_id: str) -> dict:
    print("\n▶ C3a. Фикстуры организации: сущности 6 категорий ТЗ 11.48")
    from sqlalchemy import select

    from app.core.db import SessionLocal
    from app.models.commercial import Requirement, Rfq, Supplier
    from app.models.equipment import Equipment
    from app.models.projects import Contract, Project, Specification
    from app.models.quotes import Quote, QuoteItem, QuoteVersion
    from app.models.supply import Delivery
    from app.models.tenancy import Organization

    async with SessionLocal() as s:
        org = (await s.execute(select(Organization).where(Organization.id == org_id))).scalar_one()
        org.settings = {**(org.settings or {}), "min_margin_percent": 25}

        supplier = Supplier(organization_id=org_id, name=f"Поставщик {TAG}")
        s.add(supplier)
        await s.flush()

        rfq_empty = Rfq(organization_id=org_id, number=f"{TAG}-R1", title=f"{TAG} RFQ пустой")
        rfq_gaps = Rfq(organization_id=org_id, number=f"{TAG}-R2", title=f"{TAG} RFQ с пробелами")
        rfq_extra = Rfq(organization_id=org_id, number=f"{TAG}-R3", title=f"{TAG} RFQ для feedback")
        s.add_all([rfq_empty, rfq_gaps, rfq_extra])
        await s.flush()
        req_gaps = Requirement(organization_id=org_id, rfq_id=rfq_gaps.id, name="Насос погружной")
        req_extra = Requirement(organization_id=org_id, rfq_id=rfq_extra.id, name="Кран шаровой")
        # отдельное требование для категории Equipment (подбор; каталог пуст → matches [])
        req_matcher = Requirement(organization_id=org_id, rfq_id=rfq_extra.id, name="Датчик давления")
        s.add_all([req_gaps, req_extra, req_matcher])
        await s.flush()
        requirement_matcher_id = req_matcher.id

        project = Project(organization_id=org_id, number=f"{TAG}-P2", name=f"Проект датасет {TAG}")
        s.add(project)
        await s.flush()
        spec = Specification(organization_id=org_id, project_id=project.id, name=f"Спецификация {TAG}")
        contract = Contract(organization_id=org_id, number=f"{TAG}-C1", name=f"Договор {TAG}")
        delivery = Delivery(organization_id=org_id, number=f"{TAG}-D1")
        equipment = Equipment(organization_id=org_id, name=f"Оборудование {TAG}",
                              part_number=f"{TAG}-PN-1")
        quote = Quote(organization_id=org_id, number=f"{TAG}-Q1", title=f"КП {TAG}",
                      status="DRAFT", subtotal=200, total=200, cost=140, margin=60,
                      margin_percent=30)
        s.add_all([spec, contract, delivery, equipment, quote])
        await s.flush()
        version = QuoteVersion(organization_id=org_id, quote_id=quote.id, version_number=1,
                               status="CALCULATED", subtotal=200, total=200, cost=140,
                               margin=60, margin_percent=30)
        s.add(version)
        await s.flush()
        s.add(QuoteItem(quote_version_id=version.id, description="Позиция КП 1",
                        quantity=2, unit_price=100, total=200, cost_price=50,
                        supplier_id=supplier.id))
        await s.commit()
        return {"rfq_empty": rfq_empty.id, "rfq_gaps": rfq_gaps.id, "rfq_extra": rfq_extra.id,
                "project_id": project.id, "specification": spec.id, "contract": contract.id,
                "delivery": delivery.id, "equipment": equipment.id, "quote": quote.id,
                "requirement": requirement_matcher_id}


# ==================================================================== C3 datasets

def c3_datasets(api: Api, ents: dict) -> dict:
    print("\n▶ C3. Golden Dataset: версии/сид/манифест (R-03-049, R-11-044, ТЗ 11.48)")
    seed_body = {
        "name": DATASET, "version": "v1", "description": f"Золотой набор {TAG} (6 категорий)",
        "entities": {"rfq": [ents["rfq_empty"], ents["rfq_gaps"]],
                     "specification": [ents["specification"]],
                     "contract": [ents["contract"]], "delivery": [ents["delivery"]],
                     "requirement": [ents["requirement"]], "equipment": [ents["equipment"]],
                     "quote": [ents["quote"]]},
    }
    st, body = api.try_req("POST", "/ai/evaluation/datasets/seed", seed_body)
    m = body.get("data") or {}
    check("C3.1 сид версии w15-golden@v1 → 200, 9 эталонов (1-2 на категорию, 6 категорий)",
          st == 200 and m.get("cases_total") == 9 and m.get("skipped") == [],
          f"st={st} {str(body)[:200]}")
    check("C3.2 манифест: 6 категорий ТЗ 11.48 (RFQ/Specification/Contract/Delivery/Equipment/Quote)",
          sorted(m.get("categories") or []) == ["Contract", "Delivery", "Equipment", "Quote",
                                                "RFQ", "Specification"],
          str(m.get("categories")))
    check("C3.3 content_hash — детерминированный отпечаток версии (32 hex)",
          isinstance(m.get("content_hash"), str) and len(m["content_hash"]) == 32,
          str(m.get("content_hash")))
    check("C3.4 манифест фиксирует агентов и id кейсов",
          len(m.get("agents") or []) == 9 and len(m.get("case_ids") or []) == 9,
          str(m.get("agents")))

    st, body = api.try_req("POST", "/ai/evaluation/datasets/seed",
                           {"name": f"{TAG}-bad", "version": "v1",
                            "entities": {"rfq": ["00000000-0000-0000-0000-000000000000"]}})
    check("C3.5 сид на чужой/несуществующей сущности отклонён (tenant isolation эталонов)",
          st == 422, f"st={st} {str(body)[:120]}")

    st, body = api.try_req("POST", "/ai/evaluation/datasets", {
        "name": DATASET, "version": "v1", "description": "контентный эталон RFQ с пробелами",
        "cases": [{"category": "RFQ", "agent_code": "RFQ_ANALYZER",
                   "input_context": {"entity_id": ents["rfq_gaps"]},
                   "expected": [
                       {"path": "recommendation", "op": "eq", "value": "CLARIFICATION"},
                       {"path": "gaps", "op": "len_eq", "value": 1},
                       {"path": "questions", "op": "len_gte", "value": 1}],
                   "notes": "RFQ с 1 требованием без обязательных параметров → CLARIFICATION"}]})
    m2 = body.get("data") or {}
    check("C3.6 контентный эталон добавлен в ту же версию (версия = тег множества кейсов)",
          st == 200 and m2.get("name") == DATASET and m2.get("cases_total") == 1,
          f"st={st} {str(body)[:160]}")

    st, body = api.try_req("POST", "/ai/evaluation/datasets", {
        "name": f"{TAG}-nocases", "version": "v1", "cases": []})
    check("C3.7 версия датасета без кейсов отклоняется (пустой эталон запрещён)", st == 422, f"st={st}")

    st, body = api.try_req("GET", "/ai/evaluation/datasets")
    datasets = (body.get("data") or {}).get("datasets") or []
    v1 = next((d for d in datasets if d.get("name") == DATASET and d.get("version") == "v1"), {})
    check("C3.8 list версий: w15-golden@v1 с 10 кейсами (9 сид + 1 контентный)",
          st == 200 and v1.get("cases_total") == 10, str(v1)[:200])

    st, body = api.try_req("GET", f"/ai/evaluation/datasets/{DATASET}/v1")
    detail = body.get("data") or {}
    rfq_cases = [c for c in (detail.get("cases") or []) if c.get("agent_code") == "RFQ_ANALYZER"]
    check("C3.9 detail версии: кейсы с expected и тегом категории",
          st == 200 and len(detail.get("cases") or []) == 10
          and len(rfq_cases) == 2
          and {(_case_tag(c)) for c in detail.get("cases") or []} >= {"RFQ", "Quote"},
          str(detail)[:200])
    return {"v1_manifest": v1 or m, "rfq_content_case": (rfq_cases or [{}])[-1].get("id")}


def _case_tag(case: dict) -> str:
    return (((case.get("input_context") or {}).get("dataset") or {}).get("category")) or "-"


# ==================================================================== C4 run + metrics

def c4_full_run(api: Api, ents: dict) -> dict:
    print("\n▶ C4. Evaluation run — полный набор метрик ТЗ 11.47 (R-03-048, R-07-045, R-11-043)")
    st, body = api.try_req("GET", f"/ai/evaluation/datasets/{DATASET}/v1")
    agents = ((body.get("data") or {}).get("agents")) or []
    run_ids: dict[str, str] = {}
    all_pass = True
    for agent_code in agents:
        st, body = api.try_req("POST", "/ai/evaluation/run", {
            "agent_code": agent_code, "trigger": "REGRESSION",
            "dataset": {"name": DATASET, "version": "v1"}})
        d = body.get("data") or {}
        ok_run = st == 200 and (d.get("score") or {}).get("percent") == 100.0
        all_pass = all_pass and ok_run
        run_ids[agent_code] = d.get("run_id") or ""
        if not ok_run:
            check(f"C4.x прогон {agent_code} — 200/score 100%", False, f"st={st} {str(body)[:300]}")
    check("C4.1 прогон всего датасета на детерминированных раннерах: все 9 агентов score 100%",
          all_pass and len(agents) == 9, f"agents={agents} run_ids={run_ids}")

    st, body = api.try_req("POST", "/ai/evaluation/run", {
        "agent_code": "RFQ_ANALYZER", "trigger": "REGRESSION",
        "dataset": {"name": DATASET, "version": "v1"}})
    d = body.get("data") or {}
    metrics = d.get("metrics") or {}
    run_ids["RFQ_ANALYZER"] = d.get("run_id") or ""
    check("C4.2 метрики ТЗ 11.47: accuracy=precision=recall=1.0 (extraction/matching)",
          metrics.get("accuracy") == 1.0 and metrics.get("precision") == 1.0
          and metrics.get("recall") == 1.0 and metrics.get("f1") == 1.0, str(metrics)[:220])
    check("C4.3 FNR=0; FPR — None при отсутствии negative-эталонов (не выдумывается)",
          metrics.get("fnr") == 0.0 and metrics.get("fpr") is None, str(metrics)[:160])
    check("C4.4 schema validity 100% + task completion rate 1.0",
          metrics.get("schema_validity_percent") == 100.0
          and metrics.get("task_completion_rate") == 1.0, str(metrics)[:160])
    check("C4.5 confusion-счётчики согласованы с per_case (независимый пересчёт)",
          _recompute_confusion(d.get("per_case") or []) == (metrics.get("checks") or {}),
          f"{_recompute_confusion(d.get('per_case') or [])} vs {metrics.get('checks')}")

    # честный пересчёт rates из confusion
    c = metrics.get("checks") or {}
    tp, fp, fn, tn = c.get("tp", 0), c.get("fp", 0), c.get("fn", 0), c.get("tn", 0)
    acc = round((tp + tn) / (tp + tn + fp + fn), 4) if (tp + tn + fp + fn) else None
    rec = round(tp / (tp + fn), 4) if (tp + fn) else None
    check("C4.6 accuracy/recall пересчитываются из confusion матрицы прогона",
          acc == metrics.get("accuracy") and rec == metrics.get("recall"), f"acc={acc} rec={rec}")

    check("C4.7 калибровка: биннинг присутствует, до feedback — insufficient (честно)",
          isinstance(metrics.get("calibration"), dict)
          and len(metrics["calibration"].get("bins") or []) == 4
          and metrics["calibration"].get("insufficient") is True,
          str(metrics.get("calibration"))[:160])
    check("C4.8 human-агрегаты: до записей feedback — insufficient, метрики не выдуманы",
          (metrics.get("human") or {}).get("insufficient") is True
          and metrics.get("human_acceptance_rate") is None, str(metrics.get("human"))[:140])
    check("C4.9 latency per-task записан (ТЗ 14.81), avg > 0",
          (metrics.get("latency_ms") or {}).get("avg", 0) and
          (metrics.get("latency_ms") or {}).get("samples", 0) >= 2,
          str(metrics.get("latency_ms")))
    check("C4.10 cost: детерминированный раннер без вызова модели → 0 с маркером (честно)",
          (metrics.get("cost") or {}).get("per_task") == 0.0
          and (metrics.get("cost") or {}).get("cost_is_mock") is True,
          str(metrics.get("cost")))

    st, body = api.try_req("GET", f"/ai/evaluation/runs/{run_ids['RFQ_ANALYZER']}")
    det = body.get("data") or {}
    dm = ((det.get("details") or {}).get("metrics")) or {}
    binding = ((det.get("details") or {}).get("binding")) or {}
    check("C4.11 run персистится: metrics в details совпадают с ответом",
          st == 200 and dm.get("accuracy") == metrics.get("accuracy")
          and det.get("score_percent") == 100.0, f"st={st} {str(det)[:160]}")
    check("C4.12 binding: привязка dataset + agent_bundle_hash (сравнимость прогонов)",
          binding.get("dataset") == {"name": DATASET, "version": "v1"}
          and isinstance(binding.get("agent_bundle_hash"), str)
          and len(binding.get("agent_bundle_hash") or "") == 16, str(binding)[:160])

    st, body = api.try_req("POST", "/ai/evaluation/run", {
        "agent_code": "REQUIREMENT_ANALYST", "dataset": {"name": DATASET, "version": "v1"}})
    d2 = body.get("data") or {}
    m2 = d2.get("metrics") or {}
    run_ids["REQUIREMENT_ANALYST"] = d2.get("run_id") or ""
    check("C4.13 REQUIREMENT_ANALYSIS на RFQ с 1 требованием: полнота 0%, 1 пробел (детерминированно)",
          st == 200 and ((d2.get("per_case") or [{}])[0].get("checks") or [{}])[0].get("actual") == 1
          and ((d2.get("per_case") or [{}])[0].get("checks") or [{}, {}])[1].get("actual") == 0.0,
          str(d2.get("per_case"))[:220])
    check("C4.14 метрики нового runner'а в тех же диапазонах (accuracy 1.0)",
          m2.get("accuracy") == 1.0 and m2.get("task_completion_rate") == 1.0, str(m2)[:160])
    return {"run_ids": run_ids}


def _recompute_confusion(per_case: list[dict]) -> dict:
    tp = fp = fn = tn = 0
    for case in per_case:
        for chk in case.get("checks") or []:
            negative = chk.get("kind") == "negative"
            if chk.get("passed"):
                tn += 1 if negative else 0
                tp += 0 if negative else 1
            else:
                fp += 1 if negative else 0
                fn += 0 if negative else 1
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn}


# ==================================================================== C8 cost

def c8_cost(api: Api, ents: dict, run_ids: dict) -> None:
    print("\n▶ C8. Cost/performance данные прогона (R-14-066, ТЗ 14.80-14.81)")
    st, body = api.try_req("POST", "/ai/evaluation/datasets", {
        "name": "w15-aux", "version": "v1",
        "cases": [{"category": "Project", "agent_code": "PROJECT_AUDITOR",
                   "input_context": {"entity_id": ents["project_id"]},
                   "expected": [{"path": "summary", "op": "nonempty"},
                                {"path": "findings", "op": "exists"}],
                   "notes": "Проектный аудит — вызов модели через mock-провайдер"}]})
    check("C8.1 кейс PROJECT_AUDITOR создан (cost-измеримый агент)", st == 200, f"st={st} {str(body)[:160]}")
    st, body = api.try_req("POST", "/ai/evaluation/run", {
        "agent_code": "PROJECT_AUDITOR", "dataset": {"name": "w15-aux", "version": "v1"}})
    d = body.get("data") or {}
    metrics = d.get("metrics") or {}
    cost = metrics.get("cost") or {}
    check("C8.2 cost_per_task из фактических ai_runs > 0, провайдер mock → маркер cost_is_mock",
          st == 200 and (cost.get("per_task") or 0) > 0 and cost.get("cost_is_mock") is True
          and cost.get("providers") == ["mock"], f"st={st} {str(cost)}")
    check("C8.3 latency прогона с вызовом модели записана (samples ≥ 1)",
          (metrics.get("latency_ms") or {}).get("samples", 0) >= 1, str(metrics.get("latency_ms")))
    binding = d.get("binding") or {}
    check("C8.4 binding прогона фиксирует провайдера/модель mock-вызова (сравнимость)",
          binding.get("providers") == ["mock"] and binding.get("models"), str(binding)[:160])
    run_ids["PROJECT_AUDITOR"] = d.get("run_id") or ""


# ==================================================================== C5 gate

def c5_gate(api: Api, ents: dict, run_ids: dict) -> dict:
    print("\n▶ C5. AI Regression Gate (R-11-045, ТЗ 11.49)")

    st, body = api.try_req("POST", "/ai/evaluation/run", {
        "agent_code": "RFQ_ANALYZER", "dataset": {"name": DATASET, "version": "v1"},
        "gate": {"min_accuracy": 1.0, "min_recall": 1.0, "max_fp_rate": 0.0}})
    gate = ((body.get("data") or {}).get("gate")) or {}
    check("C5.1 пороги min_accuracy/min_recall/max_fp_rate: эталонный прогон → PASS",
          st == 200 and gate.get("verdict") == "PASS" and gate.get("blocked") is False,
          f"st={st} {str(gate)[:200]}")
    run_ids["RFQ_ANALYZER_clean"] = ((body.get("data") or {}).get("run_id")) or ""

    st, body = api.try_req("POST", "/ai/evaluation/datasets", {
        "name": "w15-fpr", "version": "v1",
        "cases": [{"category": "RFQ", "agent_code": "RFQ_ANALYZER",
                   "input_context": {"entity_id": ents["rfq_empty"]},
                   "expected": [
                       {"path": "recommendation", "op": "eq", "value": "QUOTATION"},
                       {"path": "gaps", "op": "len_eq", "value": 1, "kind": "negative"}],
                   "notes": "negative-эталон нарушен → false positive"}]})
    st, body = api.try_req("POST", "/ai/evaluation/run", {
        "agent_code": "RFQ_ANALYZER", "dataset": {"name": "w15-fpr", "version": "v1"},
        "gate": {"max_fp_rate": 0.5, "min_score_percent": 0}})
    d = body.get("data") or {}
    metrics, gate = d.get("metrics") or {}, d.get("gate") or {}
    check("C5.2 false positive зафиксирован: FPR = 1.0 (negative-проверка не прошла)",
          st == 200 and (metrics.get("checks") or {}).get("fp") == 1 and metrics.get("fpr") == 1.0,
          str(metrics)[:200])
    check("C5.3 gate FAIL по max_fp_rate=0.5, blocked=True (блокер выпуска)",
          gate.get("verdict") == "FAIL" and gate.get("blocked") is True
          and any("false positive" in r for r in gate.get("reasons") or []), str(gate)[:240])
    st, body = api.try_req("POST", "/ai/evaluation/run", {
        "agent_code": "RFQ_ANALYZER", "dataset": {"name": "w15-fpr", "version": "v1"},
        "gate": {"max_fp_rate": 1.0, "min_score_percent": 0}})
    check("C5.4 FPR в пределах порога 1.0 → PASS (порог честно применяется)",
          ((body.get("data") or {}).get("gate") or {}).get("verdict") == "PASS", str(body.get("data", {}).get("gate"))[:160])

    st, body = api.try_req("POST", "/ai/evaluation/datasets", {
        "name": "w15-crit", "version": "v1",
        "cases": [{"category": "RFQ", "agent_code": "RFQ_ANALYZER",
                   "input_context": {"entity_id": f"{TAG}-nonexistent-{uuid.uuid4().hex[:8]}"},
                   "expected": [{"path": "recommendation", "op": "exists"}],
                   "notes": "несуществующая сущность → критическая ошибка агента"}]})
    st, body = api.try_req("POST", "/ai/evaluation/run", {
        "agent_code": "RFQ_ANALYZER", "dataset": {"name": "w15-crit", "version": "v1"},
        "gate": {"block_on_critical_errors": False, "max_critical_errors": 0}})
    d = body.get("data") or {}
    gate = d.get("gate") or {}
    per_case = d.get("per_case") or [{}]
    check("C5.5 ошибка агента (чужая/несуществующая сущность) — FAILED-кейс, не маскируется",
          st == 200 and per_case[0].get("status") == "FAILED", str(per_case)[:160])
    check("C5.6 max_critical_errors=0 при block_on_critical_errors=false → FAIL с причиной",
          gate.get("verdict") == "FAIL" and gate.get("critical_errors") == 1
          and any("max_critical_errors" in r for r in gate.get("reasons") or []), str(gate)[:240])

    st, body = api.try_req("POST", "/ai/evaluation/run", {
        "agent_code": "RFQ_ANALYZER", "dataset": {"name": "w15-crit", "version": "v1"},
        "gate": {"block_on_critical_errors": False, "max_critical_errors": 0,
                 "blocking_policy": False}})
    gate = ((body.get("data") or {}).get("gate")) or {}
    check("C5.7 blocking_policy=false: verdict FAIL фиксируется, но blocked=False (recommendative)",
          gate.get("verdict") == "FAIL" and gate.get("blocked") is False, str(gate)[:200])

    st, body = api.try_req("GET", "/ai/evaluation/gate-status?agent_code=RFQ_ANALYZER")
    agents = ((body.get("data") or {}).get("agents")) or []
    rfq_entry = (agents or [{}])[0]
    check("C5.8 gate-status: рекомендательный прогон не блокирует (blocked=False)",
          st == 200 and rfq_entry.get("blocked") is False, str(rfq_entry)[:200])
    thresholds = ((body.get("data") or {}).get("org_thresholds")) or {}
    check("C5.9 org-пороги gate в ответе: новые ключи 11.49 (max_critical_errors/max_fp_rate/min_accuracy/min_recall)",
          {"min_score_percent", "min_schema_validity_percent", "max_critical_errors",
           "max_fp_rate", "min_accuracy", "min_recall", "blocking_policy"} <= set(thresholds),
          str(thresholds))

    # деградация качества → блокер + gate-status честно заблокирован
    st, body = api.try_req("POST", "/ai/evaluation/datasets", {
        "name": DATASET, "version": "v2",
        "cases": [{"category": "RFQ", "agent_code": "RFQ_ANALYZER",
                   "input_context": {"entity_id": ents["rfq_empty"]},
                   "expected": [{"path": "recommendation", "op": "eq", "value": "NEVER"}],
                   "notes": "искусственно ухудшенный эталон (эмуляция деградации версии)"}]})
    st, body = api.try_req("POST", "/ai/evaluation/run", {
        "agent_code": "RFQ_ANALYZER", "trigger": "PRE_DEPLOY",
        "dataset": {"name": DATASET, "version": "v2"}, "gate": {"min_accuracy": 1.0}})
    d = body.get("data") or {}
    gate = d.get("gate") or {}
    run_ids["RFQ_ANALYZER_degraded"] = d.get("run_id") or ""
    check("C5.10 деградировавший прогон: FAIL, blocked=True, причины качества",
          gate.get("verdict") == "FAIL" and gate.get("blocked") is True
          and any("accuracy" in r for r in gate.get("reasons") or []),
          str(gate)[:240])
    st, body = api.try_req("GET", "/ai/evaluation/gate-status?agent_code=RFQ_ANALYZER")
    rfq_entry = (((body.get("data") or {}).get("agents")) or [{}])[0]
    check("C5.11 gate-status после деградации: агент заблокирован (release блокер)",
          st == 200 and rfq_entry.get("blocked") is True, str(rfq_entry)[:200])
    return {}


# ==================================================================== C6 compare

def c6_compare(api: Api, run_ids: dict) -> None:
    print("\n▶ C6. Compare runA vs runB + unit verdict-логика (R-03-050, ТЗ 7.45/14.79-14.81)")
    st, body = api.try_req("POST", "/ai/evaluation/compare", {
        "run_a": run_ids["RFQ_ANALYZER_clean"], "run_b": run_ids["RFQ_ANALYZER_degraded"]})
    d = body.get("data") or {}
    check("C6.1 compare(база, деградация) → FAIL с причинами (ТЗ 7.45: увидим до выпуска)",
          st == 200 and d.get("verdict") == "FAIL" and d.get("reasons")
          and d.get("would_block") is True, f"st={st} {str(d)[:300]}")
    check("C6.2 дельта честная: recall/accuracy упали на 1.0",
          ((d.get("delta") or {}).get("recall") == -1.0)
          and ((d.get("delta") or {}).get("accuracy") == -1.0), str(d.get("delta")))
    check("C6.3 cost/latency regression — отдельный компонент, НЕ блокер (regressions.would_block=False)",
          (d.get("regressions") or {}).get("would_block") is False
          and "cost_per_task" in (d.get("regressions") or {})
          and "latency_ms_avg" in (d.get("regressions") or {}), str(d.get("regressions"))[:200])

    st, body = api.try_req("POST", "/ai/evaluation/run", {
        "agent_code": "SPECIFICATION_ANALYST", "dataset": {"name": DATASET, "version": "v1"}})
    run_b = ((body.get("data") or {}).get("run_id")) or ""
    st, body = api.try_req("POST", "/ai/evaluation/compare", {
        "run_a": run_ids["REQUIREMENT_ANALYST"], "run_b": run_ids["RFQ_ANALYZER_clean"]})
    check("C6.4 compare прогонов разных агентов отклонён (сравнение осмысленно только в паре)",
          st == 422, f"st={st}")
    st, body = api.try_req("POST", "/ai/evaluation/compare", {
        "run_a": run_ids["RFQ_ANALYZER_clean"], "run_b": run_ids["RFQ_ANALYZER_clean"]})
    check("C6.5 compare прогона с самим собой отклонён", st == 422, f"st={st}")

    # unit: чистая verdict-логика (без HTTP) — accuracy drop → FAIL
    from app.ai.evaluation_metrics import compare_runs, evaluate_gate

    base = {"id": "a", "agent_code": "X", "score_percent": 100.0, "critical_errors": 0,
            "metrics": {"accuracy": 1.0, "precision": 1.0, "recall": 1.0, "fpr": 0.0,
                        "checks": {"tp": 10, "fp": 0, "fn": 0, "tn": 2},
                        "latency_ms": {"avg": 100.0}, "cost": {"per_task": 0.01}}}
    worse = {"id": "b", "agent_code": "X", "score_percent": 86.0, "critical_errors": 0,
             "metrics": {"accuracy": 0.8, "precision": 1.0, "recall": 0.8, "fpr": 0.0,
                         "checks": {"tp": 8, "fp": 0, "fn": 2, "tn": 2},
                         "latency_ms": {"avg": 100.0}, "cost": {"per_task": 0.01}}}
    res = compare_runs(base, worse)
    check("C6.6 unit: деградация accuracy 1.0→0.8 → verdict FAIL (порог 0.05)",
          res["verdict"] == "FAIL" and any("accuracy" in r for r in res["reasons"]),
          str(res["reasons"]))
    slower = {"id": "c", "agent_code": "X", "score_percent": 100.0, "critical_errors": 0,
              "metrics": {**base["metrics"], "latency_ms": {"avg": 200.0},
                          "cost": {"per_task": 0.02}}}
    res2 = compare_runs(base, slower)
    check("C6.7 unit: рост cost/latency +100% → предупреждение, verdict PASS (не блокер)",
          res2["verdict"] == "PASS" and res2["regressions"]["latency_ms_avg"]["verdict"] == "REGRESSION"
          and res2["regressions"]["cost_per_task"]["verdict"] == "REGRESSION"
          and res2["regressions"]["would_block"] is False, str(res2["regressions"])[:240])
    m = {"accuracy": 0.9, "recall": 0.7, "fpr": 0.2, "schema_validity_percent": 100.0,
         "checks": {"tp": 7, "fp": 2, "fn": 3, "tn": 0}}
    g = evaluate_gate(m, 70.0, [{"status": "FAILED"}],
                      {"min_score_percent": 0, "block_on_critical_errors": False,
                       "max_critical_errors": 5,
                       "min_accuracy": 0.95, "min_recall": 0.9, "max_fp_rate": 0.1})
    check("C6.8 unit: gate по совокупности порогов (accuracy/recall/fpr) → FAIL с 3 причинами",
          g["verdict"] == "FAIL" and len(g["reasons"]) == 3 and g["blocked"] is True,
          str(g["reasons"]))
    g2 = evaluate_gate(m, 70.0, [{"status": "FAILED"}],
                       {"min_score_percent": 0, "block_on_critical_errors": False,
                        "max_critical_errors": 5,
                        "min_accuracy": 0.95, "min_recall": 0.9, "max_fp_rate": 0.1,
                        "blocking_policy": False})
    check("C6.9 unit: blocking_policy=false → FAIL не блокирует (blocked=False)",
          g2["verdict"] == "FAIL" and g2["blocked"] is False, str(g2)[:160])


# ==================================================================== C7 human

def c7_human(api: Api, ents: dict, run_ids: dict) -> None:
    print("\n▶ C7. Human acceptance / correction / hallucination (R-14-019, ТЗ 14.23)")
    st, body = api.try_req("GET", "/ai/human-review?agent_code=RFQ_ANALYZER")
    d = body.get("data") or {}
    check("C7.1 до записей feedback: insufficient=True, метрики не выдумываются",
          st == 200 and d.get("insufficient") is True and d.get("acceptance_rate") is None,
          f"st={st} {str(d)[:160]}")

    f_rows = db_rows("SELECT id FROM ai_findings WHERE agent_code='RFQ_ANALYZER' AND entity_id=?",
                     (ents["rfq_gaps"],))
    st, body = api.try_req("POST", f"/ai-findings/{f_rows[0][0]}/feedback",
                           {"feedback_type": "CONFIRMED", "reason": f"{TAG}: подтверждено"})
    check("C7.2 human feedback CONFIRMED по finding'у прогона записан", st == 200, f"st={st}")

    finding_extra_id = asyncio.run(_make_extra_finding(ents))

    st, body = api.try_req("POST", f"/ai-findings/{finding_extra_id}/feedback",
                           {"feedback_type": "REJECTED", "reason": f"{TAG}: галлюцинация, не подтвердилось"})
    check("C7.3 human feedback REJECTED (высокая уверенность AI) записан", st == 200, f"st={st}")

    st, body = api.try_req("GET", "/ai/human-review")
    d = body.get("data") or {}
    check("C7.4 агрегаты из фактических записей: acceptance 0.5, correction 0.0, hallucination_flags=1",
          st == 200 and d.get("acceptance_rate") == 0.5 and d.get("correction_rate") == 0.0
          and d.get("hallucination_flags") == 1 and d.get("insufficient") is False,
          str(d)[:200])
    check("C7.5 breakdown по типам feedback присутствует",
          (d.get("by_type") or {}).get("CONFIRMED") == 1
          and (d.get("by_type") or {}).get("REJECTED") == 1, str(d.get("by_type")))

    st, body = api.try_req("POST", "/ai/evaluation/run", {
        "agent_code": "RFQ_ANALYZER", "dataset": {"name": DATASET, "version": "v1"}})
    d = body.get("data") or {}
    metrics = d.get("metrics") or {}
    run_ids["RFQ_ANALYZER_final"] = d.get("run_id") or ""
    check("C7.6 метрики прогона содержат human-агрегаты (acceptance 0.5, hallucination 1)",
          st == 200 and metrics.get("human_acceptance_rate") == 0.5
          and metrics.get("hallucination_flags") == 1
          and metrics.get("correction_rate") == 0.0, str(metrics.get("human"))[:200])
    cal = metrics.get("calibration") or {}
    check("C7.7 калибровка из фактических решений: 2 образца в бакете 90-100, brier посчитан",
          cal.get("calibrated_samples") == 2 and cal.get("insufficient") is False
          and cal.get("brier_score") is not None
          and any(b.get("bucket") == "90-100" and b.get("samples") == 2 for b in cal.get("bins") or []),
          str(cal)[:240])
    check("C7.8 прогон с человеческим фактором остаётся PASS по качеству (gate не смешивает)",
          ((d.get("gate") or {}).get("verdict")) == "PASS", str(d.get("gate"))[:160])


async def _make_extra_finding(ents: dict) -> str:
    """Честный второй finding: RFQ с пробелом → RFQ_ANALYZER создаёт finding (уверенность 0.9)."""
    from app.ai.agents import run_agent
    from app.core.db import SessionLocal
    from app.models.commercial import Requirement, Rfq

    org_id, user_id = smoke_user_ids()
    async with SessionLocal() as s:
        rfq = Rfq(organization_id=org_id, number=f"{TAG}-R4", title=f"{TAG} RFQ extra")
        s.add(rfq)
        await s.flush()
        s.add(Requirement(organization_id=org_id, rfq_id=rfq.id, name="Задвижка"))
        await s.commit()
        rfq_id = rfq.id
    async with SessionLocal() as s:
        t = await run_agent(s, organization_id=org_id, agent_code="RFQ_ANALYZER",
                            task_type="RFQ_ANALYSIS", entity_type="rfq",
                            entity_id=rfq_id, requested_by=user_id)
        assert t.status == "COMPLETED", t.error
    rows = db_rows("SELECT id FROM ai_findings WHERE agent_code='RFQ_ANALYZER' AND entity_id=?",
                   (rfq_id,))
    return rows[0][0]


# ==================================================================== C9 script

def c9_release_gate_script(api: Api, run_ids: dict) -> None:
    """C9a: вызывается ПОСЛЕ чистых прогонов (все последние suite-результаты PASS)."""
    print("\n▶ C9. Release gate скрипт (R-03-050, ТЗ ч.3 §50)")
    script = BACKEND_DIR / "scripts" / "w15_release_gate_check.py"
    env = {**os.environ, "MC_GATE_BASE": BASE}
    help_run = subprocess.run([sys.executable, str(script), "--help"],
                              capture_output=True, text=True, timeout=60)
    check("C9.1 --help: exit 0, README-блок связки с release (R-03-050, ТЗ 11.49/ч.3 §50)",
          help_run.returncode == 0 and "R-03-050" in help_run.stdout
          and "11.49" in help_run.stdout, help_run.stdout[:200])

    run_ok = subprocess.run([sys.executable, str(script), "--json"],
                            capture_output=True, text=True, timeout=120, env=env)
    check("C9.2 все последние suite-результаты PASS → exit 0 (выпуск разрешён)",
          run_ok.returncode == 0 and '"verdict": "PASS"' in run_ok.stdout,
          f"exit={run_ok.returncode} out={run_ok.stdout[-300:]} {run_ok.stderr[-200:]}")


def c9_release_gate_blocked(api: Api, run_ids: dict) -> None:
    """C9b: вызывается ПОСЛЕ деградировавшего прогона (последний RFQ-прогон blocked)."""
    print("\n▶ C9b. Release gate: автоблокировка при деградации / без данных")
    script = BACKEND_DIR / "scripts" / "w15_release_gate_check.py"
    env_agent = {**os.environ, "MC_GATE_BASE": BASE, "MC_GATE_AGENT": "RFQ_ANALYZER"}
    run_fail = subprocess.run([sys.executable, str(script)],
                              capture_output=True, text=True, timeout=120, env=env_agent)
    check("C9.3 после деградации (blocked RFQ_ANALYZER) → exit 2 (автоблокер release)",
          run_fail.returncode == 2 and "FAIL" in run_fail.stdout, f"exit={run_fail.returncode} {run_fail.stdout[-300:]}")

    env_uneval = {**os.environ, "MC_GATE_BASE": BASE, "MC_GATE_AGENT": f"{TAG}-NO-SUCH-AGENT"}
    run_uneval = subprocess.run([sys.executable, str(script)],
                                capture_output=True, text=True, timeout=120, env=env_uneval)
    run_uneval_ok = subprocess.run([sys.executable, str(script), "--allow-unevaluated"],
                                   capture_output=True, text=True, timeout=120, env=env_uneval)
    check("C9.4 нет данных оценки → exit 3 (fail-closed); --allow-unevaluated снимает",
          run_uneval.returncode == 3 and run_uneval_ok.returncode == 0,
          f"exit={run_uneval.returncode}/{run_uneval_ok.returncode}")


# ==================================================================== C10 final

def c10_final(api: Api, run_ids: dict) -> None:
    print("\n▶ C10. Финальный сквозной: rerun PASS → release gate exit 0")
    st, body = api.try_req("POST", "/ai/evaluation/run", {
        "agent_code": "RFQ_ANALYZER", "trigger": "REGRESSION",
        "dataset": {"name": DATASET, "version": "v1"}})
    check("C10.1 повторный прогон эталона PASS (детерминизм: то же вх. → тот же вывод)",
          st == 200 and ((body.get("data") or {}).get("gate") or {}).get("verdict") == "PASS",
          str(body)[:200])
    script = BACKEND_DIR / "scripts" / "w15_release_gate_check.py"
    run_final = subprocess.run([sys.executable, str(script), "--json"],
                               capture_output=True, text=True, timeout=120,
                               env={**os.environ, "MC_GATE_BASE": BASE})
    check("C10.2 release gate по ВСЕМ агентам: exit 0 (блокеров нет)",
          run_final.returncode == 0 and '"verdict": "PASS"' in run_final.stdout,
          f"exit={run_final.returncode} {run_final.stdout[-400:]} {run_final.stderr[-200:]}")

    st, body = api.try_req("GET", "/ai/evaluation/runs?agent_code=RFQ_ANALYZER&limit=100")
    runs = body.get("data") or []
    check("C10.3 история прогонов персистентна (тренд/регрессии по W6)",
          st == 200 and len(runs) >= 6, f"runs={len(runs)}")


# ==================================================================== main

def main() -> int:
    print(f"W15 BLOCK C — AI eval / golden / gate (изолированный контур: {BASE})")
    api = Api()
    token = register_or_login(api)
    api.http.headers["Authorization"] = f"Bearer {token}"
    org_id, user_id = smoke_user_ids()

    c1_coverage_19_types()
    ents = asyncio.run(_async_fixtures(org_id, user_id))
    c3_info = c3_datasets(api, ents)
    c4_info = c4_full_run(api, ents)
    c8_cost(api, ents, c4_info["run_ids"])
    c9_release_gate_script(api, c4_info["run_ids"])  # C9a: все последние прогоны PASS
    c5_gate(api, ents, c4_info["run_ids"])
    c9_release_gate_blocked(api, c4_info["run_ids"])  # C9b: после деградации → exit 2
    c6_compare(api, c4_info["run_ids"])
    c7_human(api, ents, c4_info["run_ids"])
    c10_final(api, c4_info["run_ids"])

    print()
    if failures:
        print(f"ИТОГО W15 BLOCK C: FAIL ({len(failures)}/{CHECKS['n']}):")
        for f in failures:
            print(f"  - {f}")
        return 1
    print(f"ИТОГО W15 BLOCK C: PASS — {CHECKS['n']} проверок")
    return 0


async def _async_fixtures(org_id: str, user_id: str) -> dict:
    ents = await c3_create_entities(org_id, user_id)
    await c2_run_project_summary(org_id, user_id, ents["project_id"])
    return ents


if __name__ == "__main__":
    raise SystemExit(main())
