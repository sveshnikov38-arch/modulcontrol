#!/usr/bin/env python3
"""DEMO SEED ↔ FINANCIAL CANON — regression (FINAL HARDENING, D-9).

Пересоздание демо-набора на изолированной БД и проверка согласованности
сгенерированных данных с финансовым каноном:

  D-9 (11,36%/11,4%): жёстко заданные значения удалены из генератора — маржа v1
  КП вычисляется из его позиций (14,95%) и используется в MarginCheck,
  ApprovalRequest.payload и Notification. Сценарий «маржа ниже 18%» сохранён.
  D-8: кэш projects.actual_* записывается канон-согласованным на момент seed
  (502 250 / 82 000 / 420 250); канон его не читает (сценарий 17 canon-suite).
  F-07: Σ позиций PO-2025-0192 = total = 753 340 (без расхождения на новом наборе).

Запуск: /home/z/.venv/bin/python3 tests/regression_demo_seed_canon.py
Изолированная SQLite-БД (tempdir) — рабочая БД и демо-стенд не затрагиваются.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import traceback
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

_TMPDIR = tempfile.mkdtemp(prefix="demo-seed-")
_DB_PATH = os.path.join(_TMPDIR, "demo-seed.db")
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{_DB_PATH}"
os.environ["MC_SEED_DEMO_ON_START"] = "false"  # seed запускаем явным вызовом ниже

from sqlalchemy import select  # noqa: E402

from app.core import db  # noqa: E402
from app.models.finance import ApprovalRequest, Cost, Revenue  # noqa: E402
from app.models.procurement import PurchaseOrder, PurchaseOrderItem  # noqa: E402
from app.models.projects import Project  # noqa: E402
from app.models.quotes import MarginCheck, QuoteItem, QuoteVersion  # noqa: E402
from app.models.integrations import Notification  # noqa: E402
from app.seed.bootstrap import seed_if_empty  # noqa: E402
from app.services.finance_canon import compute_project_financials  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS.append((name, passed, detail))
    mark = "PASS" if passed else "FAIL"
    print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))


async def main() -> int:
    print(f"DEMO SEED regression: изолированная БД {_DB_PATH}")
    await db.init_db()
    async with db.SessionLocal() as session:
        await seed_if_empty(session)  # полное пересоздание демо-набора

        org_prj = (await session.execute(
            select(Project).where(Project.number == "PRJ-2025-0031"))).scalars().first()
        check("демо-проект создан seed'ом", org_prj is not None)

        # ---------- D-9: маржа v1 вычислена из позиций, согласована во всех местах
        v1 = (await session.execute(
            select(QuoteVersion).where(QuoteVersion.version_number == 1))).scalars().first()
        items = (await session.execute(
            select(QuoteItem).where(QuoteItem.quote_version_id == v1.id))).scalars().all()
        subtotal = sum(float(i.total or 0) for i in items)
        cost_sum = sum(float(i.cost_price or 0) * float(i.quantity or 0)
                       + float(i.logistics_cost or 0) for i in items)
        expected_margin_percent = round((subtotal - cost_sum) / subtotal * 100, 2)
        check(f"маржа v1 из позиций = {expected_margin_percent}% (не жёсткие 11,36/11,4)",
              abs(float(v1.margin_percent) - expected_margin_percent) < 0.01
              and expected_margin_percent != 11.36,
              f"v1.margin_percent={v1.margin_percent}, items={len(items)}")
        check("сценарий «маржа ниже 18%» сохранён (v1 < 18)",
              float(v1.margin_percent) < 18.0, f"v1={v1.margin_percent}")

        approval = (await session.execute(
            select(ApprovalRequest).where(ApprovalRequest.approval_type == "LOW_MARGIN"))).scalars().first()
        payload_margin = float((approval.payload or {}).get("margin_percent") or 0)
        check("ApprovalRequest.payload согласован с вычисленной маржой v1",
              abs(payload_margin - float(v1.margin_percent)) < 0.01,
              f"payload={payload_margin}, v1={v1.margin_percent}")

        mc = (await session.execute(
            select(MarginCheck).where(MarginCheck.status == "WARNING"))).scalars().first()
        check("MarginCheck WARNING согласован с маржой v1",
              abs(float(mc.calculated_margin) - float(v1.margin_percent)) < 0.01,
              f"margin_check={mc.calculated_margin}")

        note = (await session.execute(
            select(Notification).where(Notification.type == "MARGIN"))).scalars().first()
        ru_margin = str(round(float(v1.margin_percent), 2)).replace(".", ",")
        check("Notification использует вычисленную маржу v1 (не 11,4)",
              ru_margin in (note.message or "") and "11,4" not in (note.message or ""),
              f"message={note.message!r}")

        # ---------- D-8: кэш actual_* канон-согласован
        check("кэш actual_revenue = 502 250 (признанная выручка акта)",
              abs(float(org_prj.actual_revenue or 0) - 502_250.0) < 0.01,
              f"actual_revenue={org_prj.actual_revenue}")
        check("кэш actual_cost = 82 000 (факт-затраты)",
              abs(float(org_prj.actual_cost or 0) - 82_000.0) < 0.01,
              f"actual_cost={org_prj.actual_cost}")
        check("кэш actual_margin = 420 250 (факт-маржа)",
              abs(float(org_prj.actual_margin or 0) - 420_250.0) < 0.01,
              f"actual_margin={org_prj.actual_margin}")

        # ---------- F-07/D-10: PO согласован, канон свежего демо сходится
        po = (await session.execute(
            select(PurchaseOrder).where(PurchaseOrder.number == "PO-2025-0192"))).scalars().first()
        items_total = sum(float(i.unit_price or 0) * float(i.quantity or 0)
                          for i in (await session.execute(
                              select(PurchaseOrderItem).where(
                                  PurchaseOrderItem.purchase_order_id == po.id))).scalars().all())
        check("Σ позиций PO = total = 753 340 (свежий seed без расхождения)",
              abs(items_total - 753_340.0) < 0.01 and abs(float(po.total) - 753_340.0) < 0.01,
              f"items_total={items_total}, total={po.total}")

        canon = await compute_project_financials(session, org_prj.id)
        check("канон: обязательство = 753 340 (POSITIONS, без PO_TOTAL_MISMATCH)",
              abs(canon.cost["committed_total"] - 753_340.0) < 0.01
              and not any(w["type"] == "PO_TOTAL_MISMATCH" for w in canon.warnings),
              str([w.get("type") for w in canon.warnings]))
        check("канон: признанная выручка 502 250 / аванс 500 250 (разделены)",
              abs(canon.revenue["recognized"] - 502_250.0) < 0.01
              and abs(canon.revenue["prepayments"] - 500_250.0) < 0.01,
              str(canon.revenue))
        check("канон: факт-затраты 82 000, текущая оценка 835 340, маржа −333 090",
              abs(canon.cost["actual_total"] - 82_000.0) < 0.01
              and abs(canon.cost["current_cost"] - 835_340.0) < 0.01
              and abs(canon.margins["current"]["amount"] - (-333_090.0)) < 0.01,
              str(canon.cost))
        check("канон: факт-маржа +420 250 равна кэшу actual_margin (согласованность D-8)",
              abs(canon.margins["actual"]["amount"] - float(org_prj.actual_margin or 0)) < 0.01,
              f"canon={canon.margins['actual']['amount']}, cache={org_prj.actual_margin}")
        check("финансовые строки демо: costs 3 / revenues 2 (сценарий сохранён)",
              len((await session.execute(
                  select(Cost).where(Cost.project_id == org_prj.id))).scalars().all()) == 3
              and len((await session.execute(
                  select(Revenue).where(Revenue.project_id == org_prj.id))).scalars().all()) == 2)

    failed = [c for c in CHECKS if not c[1]]
    print("\n" + "=" * 72)
    for name, ok_flag, detail in CHECKS:
        if not ok_flag:
            print(f"  FAILED: {name}" + (f" — {detail}" if detail else ""))
    print("=" * 72)
    print(f"ИТОГО DEMO SEED: {len(CHECKS) - len(failed)}/{len(CHECKS)} проверок PASSED, failed={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        raise
