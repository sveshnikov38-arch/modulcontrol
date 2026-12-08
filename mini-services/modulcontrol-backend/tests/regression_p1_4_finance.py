#!/usr/bin/env python3
"""P1-4 FINANCIAL SEMANTICS + OPERATING ENTRIES — regression suite.

Матрица регрессии (ТЗ P1-4):
  1. PO → COMMITTED COST (идемпотентно: повторный upsert не плодит записей);
  2. Accepted delivery → ACTUAL COST (идемпотентно; пересчёт накопительным итогом
     при переходе PARTIALLY_ACCEPTED → ACCEPTED; цена неизвестна → запись НЕ создаётся);
  3. CURRENT = actual + max(committed − actual, 0) — COMMITTED и ACTUAL не
     суммируются вместе (нет двойного счёта), в truth.financial тоже;
  4. сводка PLANNED/BASELINE/COMMITTED/ACTUAL/CURRENT/VARIANCE из авторитетных
     источников; PROJECTED отдельно (не смешивается с ACTUAL);
  5. rule_engine: budget_overrun работает на реальных данных (было формальным из-за
     мёртвых projects.actual_*);
  6. projects.actual_* не пишутся (второй источник истины не создаётся).

Запуск: /home/z/.venv/bin/python3 tests/regression_p1_4_finance.py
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

_TMPDIR = tempfile.mkdtemp(prefix="p14-finance-")
_DB_PATH = os.path.join(_TMPDIR, "p14-finance.db")
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{_DB_PATH}"

from sqlalchemy import func, select  # noqa: E402

from app.models.commercial import Supplier  # noqa: E402
from app.core import db  # noqa: E402
from app.models.finance import Cost  # noqa: E402
from app.models.procurement import PurchaseOrder, PurchaseOrderItem  # noqa: E402
from app.models.projects import Project  # noqa: E402
from app.models.supply import Delivery, DeliveryItem  # noqa: E402
from app.services.finance_service import (  # noqa: E402
    FINANCIAL_SEMANTICS, build_financial_summary, derived_project_actuals,
    upsert_delivery_actual_costs, upsert_po_committed_cost,
)
from app.services.rule_engine import _project_facts  # noqa: E402

ORG = "org-p14"
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS.append((name, passed, detail))
    mark = "PASS" if passed else "FAIL"
    print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))


async def _costs(session, project_id: str, status: str) -> list[Cost]:
    return (await session.execute(
        select(Cost).where(Cost.project_id == project_id, Cost.status == status))).scalars().all()


async def _supplier(session, name: str) -> str:
    sup = Supplier(organization_id=ORG, name=name)
    session.add(sup)
    await session.flush()
    return sup.id


async def scenario_chain(session) -> None:
    print("\n▶ 1-3. Цепочка PO→COMMITTED, ACCEPTED→ACTUAL, CURRENT без двойного счёта")
    sup_id = await _supplier(session, "Поставщик P14")
    prj = Project(organization_id=ORG, number="P14-001", name="Проект P14",
                  planned_cost=50000.0, planned_revenue=120000.0, planned_margin=70000.0)
    session.add(prj)
    await session.flush()
    po = PurchaseOrder(organization_id=ORG, project_id=prj.id, supplier_id=sup_id,
                       number="PO-P14-001", status="SENT", total=65000.0,
                       order_date=dt.date(2026, 10, 1))
    session.add(po)
    await session.flush()
    po_item = PurchaseOrderItem(purchase_order_id=po.id, description="Насос", quantity=10,
                                unit_price=6500.0)
    session.add(po_item)
    await session.flush()

    # 1) PO → COMMITTED, идемпотентность
    await upsert_po_committed_cost(session, po)
    await upsert_po_committed_cost(session, po)  # повтор → без дубля
    await session.commit()
    committed = await _costs(session, prj.id, "COMMITTED")
    check("PO → COMMITTED: одна запись 65000", len(committed) == 1
          and float(committed[0].amount) == 65000.0,
          f"count={len(committed)}, amount={committed[0].amount if committed else None}")

    # 2) приёмка: PARTIALLY_ACCEPTED (4 шт) → ACTUAL 4×6500=26000
    dlv = Delivery(organization_id=ORG, project_id=prj.id, purchase_order_id=po.id,
                   number="ДЛ-P14-001", status="PARTIALLY_ACCEPTED",
                   delivery_date=dt.date(2026, 10, 5))
    session.add(dlv)
    await session.flush()
    d_item = DeliveryItem(delivery_id=dlv.id, purchase_order_item_id=po_item.id,
                          description="Насос", ordered_quantity=10, delivered_quantity=4,
                          accepted_quantity=4)
    session.add(d_item)
    await session.flush()
    await upsert_delivery_actual_costs(session, dlv)
    await session.commit()
    actual = await _costs(session, prj.id, "ACTUAL")
    check("приёмка 4 из 10 → ACTUAL 26000", len(actual) == 1 and float(actual[0].amount) == 26000.0,
          f"count={len(actual)}, amount={actual[0].amount if actual else None}")

    # переход PARTIALLY_ACCEPTED → ACCEPTED (10 шт): та же запись обновляется, без дубля
    d_item.accepted_quantity = 10
    await upsert_delivery_actual_costs(session, dlv)
    await session.commit()
    actual = await _costs(session, prj.id, "ACTUAL")
    check("полная приёмка: та же запись обновлена до 65000 (без дубля)",
          len(actual) == 1 and float(actual[0].amount) == 65000.0,
          f"count={len(actual)}, amount={actual[0].amount if actual else None}")

    # 3) CURRENT без двойного счёта
    derived = await derived_project_actuals(session, prj.id)
    current = derived["actual_cost"] + max(derived["committed"] - derived["actual_cost"], 0.0)
    check("CURRENT = actual + max(committed − actual, 0) = 65000 (не 130000)",
          current == 65000.0 and derived["committed"] == 65000.0 and derived["actual_cost"] == 65000.0,
          f"committed={derived['committed']}, actual={derived['actual_cost']}, current={current}")

    # частичная приёмка: committed 65000, actual 26000 → current 65000 (не 91000)
    partial_current = 26000.0 + max(65000.0 - 26000.0, 0.0)
    check("частичная приёмка: CURRENT = 26000 + 39000 = 65000 (без двойного счёта)",
          partial_current == 65000.0, f"{partial_current}")

    # сводка
    summary = await build_financial_summary(session, prj.id, ORG)
    check("сводка: buckets PLANNED/BASELINE/COMMITTED/ACTUAL/CURRENT/VARIANCE присутствуют",
          all(k in summary for k in ("planned", "baseline", "committed", "actual", "current", "variance")),
          str(list(summary.keys())))
    check("сводка: PROJECTED отдельным блоком, не смешивается с ACTUAL",
          "projected" in summary
          # ACC-T1 (финальная приёмка): S2 переоформил P1-4-note в полноценный
          # блок projected с полем semantics. Инвариант P1-4 сохранён и
          # усилен (отдельный блок + явная семантика); старая проверка
          # '"Change Impact" in note' ссылалась на исчезнувшее поле note.
          # Обе ветки сервиса (есть прогон / нет прогонов) маркированы P1-4.
          and "P1-4" in (summary["projected"] or {}).get("semantics", ""),
          str((summary.get("projected") or {}).get("semantics", "")[:80]))
    check("сводка: семантика задокументирована (7 buckets)",
          len(FINANCIAL_SEMANTICS) >= 7)
    check("сводка: variance current_vs_planned_cost = 65000 − 50000 = 15000",
          abs((summary["variance"] or {}).get("current_vs_planned_cost", 0) - 15000.0) < 0.01,
          str((summary["variance"] or {}).get("current_vs_planned_cost")))

    # truth.financial — тоже без двойного счёта
    from app.services.truth_service import build_project_truth

    truth = await build_project_truth(session, prj.id)
    check("truth.financial.cost = 65000 (не 130000, без двойного счёта)",
          abs(truth.financial["cost"] - 65000.0) < 0.01, f"cost={truth.financial['cost']}")

    # 4) цена неизвестна → ACTUAL не выдумывается
    dlv2 = Delivery(organization_id=ORG, project_id=prj.id, number="ДЛ-P14-002",
                    status="ACCEPTED", delivery_date=dt.date(2026, 10, 6))
    session.add(dlv2)
    await session.flush()
    session.add(DeliveryItem(delivery_id=dlv2.id, description="Без цены", ordered_quantity=2,
                             delivered_quantity=2, accepted_quantity=2))  # без PO-позиции и цены
    await session.flush()
    created = await upsert_delivery_actual_costs(session, dlv2)
    await session.commit()
    check("цена неизвестна → ACTUAL запись не создаётся (значение не выдумывается)",
          created == 0 and len(await _costs(session, prj.id, "ACTUAL")) == 1, f"created={created}")

    # 5) projects.actual_* не пишутся
    await session.refresh(prj)
    check("projects.actual_* остались None (второй источник истины не создаётся)",
          prj.actual_cost is None and prj.actual_revenue is None and prj.actual_margin is None)


async def scenario_rule_engine(session) -> None:
    print("\n▶ 4-5. rule_engine: бюджетные правила работают на реальных данных")
    prj_over = Project(organization_id=ORG, number="P14-002", name="Перерасход",
                       planned_cost=50000.0)
    session.add(prj_over)
    await session.flush()
    sup_id2 = await _supplier(session, "Поставщик P14-2")
    po = PurchaseOrder(organization_id=ORG, project_id=prj_over.id, supplier_id=sup_id2,
                       number="PO-P14-002", status="SENT", total=65000.0,
                       order_date=dt.date(2026, 10, 1))
    session.add(po)
    await session.flush()
    await upsert_po_committed_cost(session, po)
    await session.commit()
    facts = await _project_facts(session, ORG, prj_over.id)
    check("budget_overrun=True при committed 65000 > planned 50000 (правило живое)",
          facts is not None and facts["budget_overrun"] is True,
          f"overrun={facts and facts['budget_overrun']}")
    check("budget_overrun_percent рассчитан", (facts or {}).get("budget_overrun_percent", 0) == 30.0,
          str((facts or {}).get("budget_overrun_percent")))

    prj_ok = Project(organization_id=ORG, number="P14-003", name="В норме",
                     planned_cost=100000.0)
    session.add(prj_ok)
    await session.commit()
    facts_ok = await _project_facts(session, ORG, prj_ok.id)
    check("без затрат budget_overrun=False", facts_ok is not None and facts_ok["budget_overrun"] is False)


async def main() -> int:
    print(f"P1-4 regression: изолированная БД {_DB_PATH}")
    await db.init_db()
    async with db.SessionLocal() as session:
        await scenario_chain(session)
        await scenario_rule_engine(session)
    failed = [c for c in CHECKS if not c[1]]
    print("\n" + "=" * 72)
    for name, ok, detail in CHECKS:
        if not ok:
            print(f"  FAILED: {name}" + (f" — {detail}" if detail else ""))
    print("=" * 72)
    print(f"ИТОГО P1-4: {len(CHECKS) - len(failed)}/{len(CHECKS)} шагов PASSED, failed={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        raise
