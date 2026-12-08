#!/usr/bin/env python3
"""P1-3 PROJECT TRUTH CONFLICT + SOURCE PRIORITY — regression suite.

Матрица регрессии (ТЗ P1-3):
  1. механизм Source Priority: RESOLVED при согласии источников, CONFLICT при
     расхождении — с source A/value A, source B/value B, priority,
     resolution_status=UNRESOLVED, impact, action_required;
  2. авторитет по рангу: APPROVED_SPECIFICATION (ранг 10) > CONTRACT (ранг 30) >
     USER > EXTERNAL > AI_EXTRACTION (60) > AI_INFERENCE (70) — AI не решает конфликт;
  3. интеграция в Truth: CONTRACT (SIGNED) vs APPROVED_SPECIFICATION (текущая
     версия, деньги) — расхождение видно в build_project_truth().conflicts;
  4. нет ложных конфликтов: совпадающие значения; неподписанный договор;
     спецификация без цен; явная суперсессия версии (current_version_id);
  5. детерминированность: повторный вызов даёт тот же результат (без AI).

Запуск: /home/z/.venv/bin/python3 tests/regression_p1_3_truth_conflicts.py
Изолированная SQLite-БД (MC_DATABASE_URL) — демо-стенд не затрагивается.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import sys
import tempfile
import traceback
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

_TMPDIR = tempfile.mkdtemp(prefix="p13-truth-")
_DB_PATH = os.path.join(_TMPDIR, "p13-truth.db")
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{_DB_PATH}"

from sqlalchemy import select  # noqa: E402

from app.core import db  # noqa: E402
from app.domain.source_priority import SOURCE_PRIORITY, TruthFact, resolve_facts  # noqa: E402
from app.models.projects import Contract, Project, Specification, SpecificationItem, SpecificationVersion  # noqa: E402
from app.services.truth_service import build_project_truth  # noqa: E402

ORG = "org-p13"
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS.append((name, passed, detail))
    mark = "PASS" if passed else "FAIL"
    print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))


def fact(source_type: str, value: float, ref: str = "ref") -> TruthFact:
    return TruthFact(source_type=source_type, source_ref=ref, value=value,
                     recorded_at=dt.datetime(2026, 10, 7, 12, 0, 0))


def scenario_mechanism() -> None:
    print("\n▶ 1-2. Механизм Source Priority (resolve_facts)")
    r = resolve_facts([])
    check("пустой набор → NO_DATA", r["status"] == "NO_DATA" and r["value"] is None, str(r["status"]))

    r = resolve_facts([fact("APPROVED_SPECIFICATION", 140000, "Spec v2"),
                       fact("CONTRACT", 140000, "ДОГ-01")])
    check("источники согласованы → RESOLVED", r["status"] == "RESOLVED" and r["value"] == 140000,
          f"{r['status']}/{r['value']}")
    check("RESOLVED без конфликта", r["conflict"] is None)

    r = resolve_facts([fact("APPROVED_SPECIFICATION", 140000, "Spec v2"),
                       fact("CONTRACT", 100000, "ДОГ-01")])
    check("расхождение → CONFLICT", r["status"] == "CONFLICT" and r["conflict"] is not None)
    c = r["conflict"] or {}
    check("CONFLICT: source A (авторитет) = APPROVED_SPECIFICATION 140000",
          (c.get("source_a") or {}).get("source_type") == "APPROVED_SPECIFICATION"
          and (c.get("source_a") or {}).get("value") == 140000, str((c.get("source_a") or {}).get("source_type")))
    check("CONFLICT: source B = CONTRACT 100000",
          (c.get("source_b") or {}).get("source_type") == "CONTRACT"
          and (c.get("source_b") or {}).get("value") == 100000)
    check("CONFLICT: priority с рангами обоих источников",
          "ранг 10" in (c.get("priority") or "") and "ранг 30" in (c.get("priority") or ""),
          str(c.get("priority")))
    check("CONFLICT: resolution_status = UNRESOLVED", c.get("resolution_status") == "UNRESOLVED")
    check("CONFLICT: impact с расхождением", "40000" in (c.get("impact") or ""), str(c.get("impact")))
    check("CONFLICT: action_required присутствует, AI конфликт не решает",
          bool(c.get("action_required")) and "AI" in (c.get("action_required") or ""))

    # AI-источники не перебивают системные/договорные; при расхождении — CONFLICT виден
    r = resolve_facts([fact("CONTRACT", 100000, "ДОГ-01"), fact("AI_EXTRACTION", 999, "doc.pdf")])
    check("ранги: авторитет CONTRACT, AI_EXTRACTION не решает",
          r["status"] == "CONFLICT" and (r["conflict"] or {}).get("source_a", {}).get("source_type") == "CONTRACT"
          and r["value"] == 100000, f"{r['status']}/{r['value']}")
    r2 = resolve_facts([fact("CONTRACT", 100000, "ДОГ-01"), fact("AI_INFERENCE", 100000, "ai")])
    check("AI согласен с договором → RESOLVED (ранг не влияет на согласие)",
          r2["status"] == "RESOLVED" and r2["value"] == 100000)

    # Детерминированность: повторный вызов идентичен
    facts = [fact("APPROVED_SPECIFICATION", 140000, "Spec v2"), fact("CONTRACT", 100000, "ДОГ-01")]
    check("детерминированность: повторный resolve идентичен (без AI)",
          resolve_facts(facts) == resolve_facts(facts))
    check("реестр содержит 7 уровней приоритета",
          len(SOURCE_PRIORITY) >= 7 and SOURCE_PRIORITY["APPROVED_SPECIFICATION"]["rank"]
          < SOURCE_PRIORITY["CONTRACT"]["rank"] < SOURCE_PRIORITY["AI_INFERENCE"]["rank"])


async def _make_project(session, *, contract_status: str | None, contract_value: float | None,
                        spec_total_price: float | None, qty: float = 10.0,
                        supersede: bool = False) -> str:
    contract_id = None
    if contract_status:
        contract = Contract(organization_id=ORG, number=f"ДОГ-{contract_status}", name="Договор P13",
                            status=contract_status, contract_value=contract_value,
                            contract_date=dt.date(2026, 9, 1))
        session.add(contract)
        await session.flush()
        contract_id = contract.id
    prj = Project(organization_id=ORG, number="P13-001", name="Проект P13", contract_id=contract_id)
    session.add(prj)
    await session.flush()
    spec = Specification(organization_id=ORG, project_id=prj.id, name="Спецификация P13",
                         status="APPROVED")
    session.add(spec)
    await session.flush()
    v1 = SpecificationVersion(specification_id=spec.id, version_number=1, status="APPROVED",
                              approved_at=dt.datetime(2026, 9, 10, 10, 0, 0))
    session.add(v1)
    await session.flush()
    session.add(SpecificationItem(organization_id=ORG, specification_version_id=v1.id, name="Насос",
                                  quantity=qty, unit_price=spec_total_price))
    if supersede:
        # v2 утверждена и назначена текущей: явная суперсессия v1 (CR-поток) — не конфликт
        v2 = SpecificationVersion(specification_id=spec.id, version_number=2, status="APPROVED",
                                  approved_at=dt.datetime(2026, 10, 1, 10, 0, 0))
        session.add(v2)
        await session.flush()
        session.add(SpecificationItem(organization_id=ORG, specification_version_id=v2.id,
                                      name="Насос", quantity=qty + 4, unit_price=spec_total_price))
        spec.current_version_id = v2.id
    else:
        spec.current_version_id = v1.id
    await session.flush()
    return prj.id


async def scenario_integration(session) -> None:
    print("\n▶ 3-5. Интеграция: CONTRACT vs APPROVED_SPECIFICATION в build_project_truth")

    # (a) расхождение: договор 100000 vs спецификация 10×14000=140000 → CONFLICT
    prj = await _make_project(session, contract_status="SIGNED", contract_value=100000.0,
                              spec_total_price=14000.0)
    truth = await build_project_truth(session, prj)
    check("расхождение: conflicts_count = 1", len(truth.conflicts) == 1,
          f"{len(truth.conflicts)}")
    c = (truth.conflicts or [{}])[0]
    check("расхождение: source_a=спецификация 140000 (авторитет), source_b=договор 100000",
          (c.get("source_a") or {}).get("value") == 140000
          and (c.get("source_b") or {}).get("value") == 100000,
          f"a={(c.get('source_a') or {}).get('value')}, b={(c.get('source_b') or {}).get('value')}")
    check("расхождение: resolution_status UNRESOLVED + impact + action_required",
          c.get("resolution_status") == "UNRESOLVED" and bool(c.get("impact"))
          and bool(c.get("action_required")))
    await session.rollback()

    # (b) совпадение → нет конфликта
    prj = await _make_project(session, contract_status="ACTIVE", contract_value=140000.0,
                              spec_total_price=14000.0)
    truth = await build_project_truth(session, prj)
    check("совпадение значений → конфликтов нет", len(truth.conflicts) == 0,
          f"{len(truth.conflicts)}")
    await session.rollback()

    # (c) неподписанный договор → не источник, конфликта нет
    prj = await _make_project(session, contract_status="DRAFT", contract_value=1.0,
                              spec_total_price=14000.0)
    truth = await build_project_truth(session, prj)
    check("неподписанный договор (DRAFT) → конфликта нет", len(truth.conflicts) == 0,
          f"{len(truth.conflicts)}")
    await session.rollback()

    # (d) спецификация без цен → сверка невозможна → конфликта нет (NO_DATA)
    prj = await _make_project(session, contract_status="SIGNED", contract_value=100000.0,
                              spec_total_price=None)
    truth = await build_project_truth(session, prj)
    check("спецификация без цен → конфликта нет (нет сопоставимого факта)",
          len(truth.conflicts) == 0, f"{len(truth.conflicts)}")
    await session.rollback()

    # (e) явная суперсессия: v1 заменена v2 (current_version_id) → согласуется по v2, без конфликта
    prj = await _make_project(session, contract_status=None, contract_value=None,
                              spec_total_price=10000.0, qty=10.0, supersede=True)
    truth = await build_project_truth(session, prj)
    agreed = next((ln.agreed for ln in truth.lines if ln.name == "Насос"), None)
    check("суперсессия: agreed по текущей версии v2 (14), старая v1 не учитывается",
          agreed == 14.0, f"agreed={agreed}")
    check("суперсессия: без договора конфликта нет", len(truth.conflicts) == 0)
    await session.rollback()


async def main() -> int:
    print(f"P1-3 regression: изолированная БД {_DB_PATH}")
    await db.init_db()
    scenario_mechanism()
    async with db.SessionLocal() as session:
        await scenario_integration(session)
    failed = [c for c in CHECKS if not c[1]]
    print("\n" + "=" * 72)
    for name, ok, detail in CHECKS:
        if not ok:
            print(f"  FAILED: {name}" + (f" — {detail}" if detail else ""))
    print("=" * 72)
    print(f"ИТОГО P1-3: {len(CHECKS) - len(failed)}/{len(CHECKS)} шагов PASSED, failed={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        raise
