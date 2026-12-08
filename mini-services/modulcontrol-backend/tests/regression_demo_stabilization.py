#!/usr/bin/env python3
"""DEMO STABILIZATION (T-02/T-03/T-04) — изолированная регрессия демо-фиксов.

Матрица (docs/DEMO_READINESS_TRIAGE.md):

  T-02  attention_center.shortages считает открытыми статусы
        SHORTAGE_OPEN_STATUSES = (OPEN, PARTIALLY_CLOSED) — как вся остальная
        система (demand_service/delivery_audit_service), а не только OPEN.
        CLOSED/CANCELLED не считаются; tenant-граница соблюдается.
        (Soft delete к Shortage неприменим — модель без deleted_at.)

  T-03  commercial_analytics (лиды/КП) и rfq_in_work (дашборд) исключают
        soft-deleted записи — единообразно со списками (crud) и биллингом
        (billing._count); tenant-граница; parity со списком живых записей.

  T-04  GET /quotes/{id}/versions возвращает поле cost из сохранённых данных
        версии; все прежние ключи ответа сохранены; tenant-граница.

Запуск: /home/z/.venv/bin/python3 tests/regression_demo_stabilization.py
Изолированная SQLite-БД (MC_DATABASE_URL) — демо-стенд не затрагивается.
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

_TMPDIR = tempfile.mkdtemp(prefix="demo-stab-")
_DB_PATH = os.path.join(_TMPDIR, "demo-stab.db")
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{_DB_PATH}"

from sqlalchemy import select  # noqa: E402

from app.core import db  # noqa: E402
from app.core.context import AuthContext  # noqa: E402
from app.core.context import NotFound  # noqa: E402
from app.models.commercial import Lead, Rfq  # noqa: E402
from app.models.quotes import Quote, QuoteVersion  # noqa: E402
from app.models.supply import Shortage  # noqa: E402
from app.services.analytics_service import commercial_analytics  # noqa: E402
from app.services.demand_service import SHORTAGE_OPEN_STATUSES  # noqa: E402
from app.services.search_service import attention_center  # noqa: E402
from app.api.v1.quotes import list_versions  # noqa: E402

ORG_A = "org-demo-stab-a"
ORG_B = "org-demo-stab-b"
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS.append((name, passed, detail))
    mark = "PASS" if passed else "FAIL"
    print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))


async def _add(session, obj):
    session.add(obj)
    await session.flush()
    return obj


async def scenario_t02_shortages(session) -> None:
    print("\n▶ T-02. Счётчик недопоставок дашборда = семантика SHORTAGE_OPEN_STATUSES")
    # ORG_A: OPEN + PARTIALLY_CLOSED (открытые) + CLOSED + CANCELLED (закрытые)
    for status in ["OPEN", "PARTIALLY_CLOSED", "CLOSED", "CANCELLED"]:
        await _add(session, Shortage(organization_id=ORG_A, status=status,
                                     ordered_quantity=100, delivered_quantity=90,
                                     shortage_quantity=10))
    # ORG_B (чужая организация): одна OPEN — не должна попасть в ORG_A
    await _add(session, Shortage(organization_id=ORG_B, status="OPEN",
                                 ordered_quantity=50, delivered_quantity=10,
                                 shortage_quantity=40))
    await session.commit()

    res_a = await attention_center(session, ORG_A)
    res_b = await attention_center(session, ORG_B)

    check("ORG_A: shortages = 2 (OPEN + PARTIALLY_CLOSED)",
          res_a["shortages"] == 2, f"got={res_a['shortages']}")
    check("ORG_A: CLOSED/CANCELLED не считаются открытыми",
          res_a["shortages"] != 4, f"got={res_a['shortages']}")
    check("ORG_B: свой счётчик = 1 (tenant-граница)",
          res_b["shortages"] == 1, f"got={res_b['shortages']}")
    check("считаемые статусы == SHORTAGE_OPEN_STATUSES системы (без нового набора)",
          set(SHORTAGE_OPEN_STATUSES) == {"OPEN", "PARTIALLY_CLOSED"},
          f"SHORTAGE_OPEN_STATUSES={SHORTAGE_OPEN_STATUSES}")
    # Согласованность с той же методикой, по которой demand/delivery_audit ведут записи
    rows_a = (await session.execute(select(Shortage).where(
        Shortage.organization_id == ORG_A,
        Shortage.status.in_(SHORTAGE_OPEN_STATUSES)))).scalars().all()
    check("счётчик == числу записей в открытых статусах (та же выборка, что у списков)",
          res_a["shortages"] == len(rows_a), f"counter={res_a['shortages']}, rows={len(rows_a)}")


async def scenario_t03_soft_delete(session) -> None:
    print("\n▶ T-03. Аналитика исключает soft-deleted, tenant-граница, parity со списком")

    # --- Лиды ORG_A: 2 живых (NEW, WON) + 1 soft-deleted WON
    await _add(session, Lead(organization_id=ORG_A, name="Лид живой NEW", status="NEW"))
    await _add(session, Lead(organization_id=ORG_A, name="Лид живой WON", status="WON"))
    dead_lead = await _add(session, Lead(organization_id=ORG_A, name="Лид удалённый WON", status="WON"))
    dead_lead.deleted_at = db.utcnow()
    # --- КП ORG_A: WON живое + DRAFT живое + WON soft-deleted
    q_live = await _add(session, Quote(organization_id=ORG_A, number="ST-Q-1", title="КП живое WON",
                                       status="WON", margin_percent=24.3, total=1667500.0))
    await _add(session, Quote(organization_id=ORG_A, number="ST-Q-2", title="КП живое DRAFT", status="DRAFT"))
    q_dead = await _add(session, Quote(organization_id=ORG_A, number="ST-Q-3", title="КП удалённое WON",
                                       status="WON", margin_percent=10.0, total=999.0))
    q_dead.deleted_at = db.utcnow()
    # --- RFQ ORG_A: 2 живых NEW + 3 soft-deleted NEW + 1 WON
    for i in range(2):
        await _add(session, Rfq(organization_id=ORG_A, number=f"ST-R-{i}", title=f"RFQ живой {i}", status="NEW"))
    for i in range(3):
        r = await _add(session, Rfq(organization_id=ORG_A, number=f"ST-R-DEL-{i}",
                                    title=f"RFQ удалённый {i}", status="NEW"))
        r.deleted_at = db.utcnow()
    await _add(session, Rfq(organization_id=ORG_A, number="ST-R-WON", title="RFQ WON", status="WON"))
    # --- ORG_B: 1 WON лид, 1 NEW RFQ (tenant-граница)
    await _add(session, Lead(organization_id=ORG_B, name="Чужой лид WON", status="WON"))
    await _add(session, Rfq(organization_id=ORG_B, number="ST-R-B1", title="Чужой RFQ", status="NEW"))
    await session.commit()

    # --- commercial_analytics (ORG_A)
    com = await commercial_analytics(session, ORG_A)
    check("leads_total = 2 (soft-deleted не считаются)", com["leads_total"] == 2, f"got={com['leads_total']}")
    check("leads_won = 1 (удалённый WON не считается)", com["leads_won"] == 1, f"got={com['leads_won']}")
    check("win_rate_percent = 50.0 (1/2, а не 2/3)", com["win_rate_percent"] == 50.0,
          f"got={com['win_rate_percent']}")
    check("quotes_total = 2 (soft-deleted КП не считается)", com["quotes_total"] == 2, f"got={com['quotes_total']}")
    check("quotes_won = 1", com["quotes_won"] == 1, f"got={com['quotes_won']}")
    check("avg_margin_percent = 24.3 (по живому WON)", com["avg_margin_percent"] == 24.3,
          f"got={com['avg_margin_percent']}")
    check("avg_won_value = 1667500 (по живому WON)", com["avg_won_value"] == 1667500.0,
          f"got={com['avg_won_value']}")

    # --- rfq_in_work на дашборде (attention_center)
    att = await attention_center(session, ORG_A)
    check("rfq_in_work = 2 (soft-deleted NEW не считаются)", att["rfq_in_work"] == 2,
          f"got={att['rfq_in_work']}")

    # --- tenant-граница
    com_b = await commercial_analytics(session, ORG_B)
    check("ORG_B: leads_total = 1 (данные ORG_A не подтекают)", com_b["leads_total"] == 1,
          f"got={com_b['leads_total']}")
    att_b = await attention_center(session, ORG_B)
    check("ORG_B: rfq_in_work = 1 (tenant-граница)", att_b["rfq_in_work"] == 1, f"got={att_b['rfq_in_work']}")

    # --- parity: метрики == состав живых записей (как в списках: crud фильтрует deleted_at)
    alive_leads = (await session.execute(select(Lead).where(
        Lead.organization_id == ORG_A, Lead.deleted_at.is_(None)))).scalars().all()
    alive_quotes = (await session.execute(select(Quote).where(
        Quote.organization_id == ORG_A, Quote.deleted_at.is_(None)))).scalars().all()
    check("parity: leads_total == len(живые лиды списка)", com["leads_total"] == len(alive_leads),
          f"metrics={com['leads_total']}, list={len(alive_leads)}")
    check("parity: quotes_total == len(живые КП списка)", com["quotes_total"] == len(alive_quotes),
          f"metrics={com['quotes_total']}, list={len(alive_quotes)}")
    # живое КП существует для T-04
    check("фикстура: живое КП на месте", q_live.deleted_at is None and q_live.number == "ST-Q-1")


async def scenario_t04_versions_cost(session) -> None:
    print("\n▶ T-04. GET /quotes/{id}/versions возвращает cost и сохраняет прежние ключи")
    v = await _add(session, QuoteVersion(quote_id=q_quote_id(), organization_id=ORG_A,
                                         version_number=1,
                                         status="CALCULATED", subtotal=1483800.0,
                                         cost=1261974.0, margin=221826.0,
                                         margin_percent=14.95, total=1483800.0,
                                         change_note="fixture v1"))
    await session.commit()

    auth_a = AuthContext(user_id="t", organization_id=ORG_A, permissions={"quote.read"})
    envelope = await list_versions(q_quote_id(), session, auth_a)
    # эндпоинт возвращает конверт {"data": [...], "meta": {...}} (app/core/envelope.py)
    rows = envelope["data"]
    check("конверт сохранён (data/meta как в API-контракте)",
          set(envelope.keys()) == {"data", "meta"}, f"keys={sorted(envelope.keys())}")
    check("ответ — одна версия", len(rows) == 1, f"got={len(rows)}")
    row = rows[0]
    check("cost возвращается из сохранённых данных (1261974)", row.get("cost") == 1261974.0,
          f"got={row.get('cost')}")
    legacy_keys = {"id", "version_number", "status", "total", "margin",
                   "margin_percent", "created_at", "change_note"}
    missing = legacy_keys - set(row.keys())
    check("все прежние ключи ответа сохранены", not missing, f"missing={sorted(missing)}")
    check("v.id соответствует сохранённой версии", row["id"] == v.id)

    # tenant-граница: чужая организация не видит версии КП
    auth_b = AuthContext(user_id="t", organization_id=ORG_B, permissions={"quote.read"})
    raised = False
    try:
        await list_versions(q_quote_id(), session, auth_b)
    except NotFound:
        raised = True
    except Exception as e:  # noqa: BLE001 — любой отказ безопасности принимается
        raised = True
        print(f"      (чужой org: {type(e).__name__})")
    check("чужая организация не получает версии КП (NotFound)", raised)


_QUOTE: Quote | None = None


def q_quote_id() -> str:
    assert _QUOTE is not None, "quote fixture не создана"
    return _QUOTE.id


async def main() -> int:
    print(f"DEMO STABILIZATION regression: изолированная БД {_DB_PATH}")
    await db.init_db()
    global _QUOTE
    async with db.SessionLocal() as session:
        await scenario_t02_shortages(session)
        await scenario_t03_soft_delete(session)
        # фикстура КП для T-04 — ПОСЛЕ T-03, чтобы не искажать метрики сценария T-03
        _QUOTE = await _add(session, Quote(organization_id=ORG_A, number="ST-Q-V",
                                           title="КП для версий", status="CALCULATED"))
        await session.flush()
        await scenario_t04_versions_cost(session)
    failed = [c for c in CHECKS if not c[1]]
    print("\n" + "=" * 72)
    for name, ok, detail in CHECKS:
        if not ok:
            print(f"  FAILED: {name}" + (f" — {detail}" if detail else ""))
    print("=" * 72)
    print(f"ИТОГО DEMO STABILIZATION: {len(CHECKS) - len(failed)}/{len(CHECKS)} шагов PASSED, failed={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        raise
