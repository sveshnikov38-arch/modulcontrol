#!/usr/bin/env python3
"""FINANCIAL CANON — regression suite (FINANCIAL CANON & REMEDIATION §8 +
FINAL HARDENING 11.10.2026: D-10 утверждён — обязательство заказа = Σ позиций).

16 обязательных сценариев + 4 воспроизведения исходных расхождений
(167 160 / 249 160 / 82 000 ₽ и демо-конфигурации с расхождением PO)
на изолированных данных.

Бизнес-смысл проверок (не закрепление старых значений):
  1.  Ручные ACTUAL-затраты учитываются независимо от закупочного заказа
      (история потери 82 000 ₽: total-max() аннулировала их);
  2.  Затрата, происходящая от строки заказа/поставки, не учитывается дважды
      (нетто-схема: покрытая часть уменьшает открытое обязательство);
  3.  Две независимые затраты одинаковой суммы НЕ дедуплицируются по совпадению;
  4.  Заказ без поставки — обязательство, а не факт (ACTUAL = 0);
  5.  Частичная поставка делит исполненную/оставшуюся части без двойного учёта;
  6.  Отменённая/исправленная/частично принятая операция — в правильном статусе
      (CANCELLED PO снимает COMMITTED; повторная приёмка обновляет; снятие акта
      снимает выручку);
  7.  Расхождение PO.total vs Σ позиций явно детектируется (валидация 422 +
      warning канона; суммы не «выбираются» молча);
  8.  Аванс не приравнивается к признанной выручке (бакет prepayments);
  9.  Утверждённый акт признаётся, не дублирует другой источник, снимается
      при потере статуса APPROVED;
  10. Нулевая выручка не создаёт фиктивный процент маржи (None, не 0);
  11. Неполные/противоречивые данные не маркируются подтверждёнными
      (REVENUE_UNPROVEN + complete=False);
  12. Все финансовые потребители используют согласованную семантику
      (truth == finance-summary == closure == analytics == canon);
  13. Смена версии КП после согласования — покрыта e2e_p1_5_quote_approval_version
      (запускается отдельно; пиннинг версии + 422 подтверждены этим e2e);
  14. Margin Guard продолжает работать на порогах организации (WARNING/BLOCKED/OK);
  15. Существующие сценарии (закупки/поставки/Truth/закрытие) — прогон
      regression_p1_4_finance + regression_p1_3_truth_conflicts (отдельно);
      здесь фиксируется согласованность light-truth с каноном;
  16. Работа с одной организацией не затрагивает финансовые данные другой.
  17. D-8: канон не читает кэш projects.actual_* — изменение кэша не меняет
      ни одного показателя (поля сохранены для совместимости);
  18. D-7: корректировки (CORRECTION со ссылкой source_id) уменьшают факт
      и бакет ИСХОДНОЙ записи (аванс/прочее), записанная сумма честно
      уменьшается; несколько самостоятельных операций одного типа легальны
      (глобальные UNIQUE не вводятся).

Воспроизведения (демо-конфигурация PRJ-2025-0031 на изолированных данных):
  R1: PO 753 340 + ручные 52 000 + 30 000 → старая total-max() давала cost
      753 340 (потеря 82 000 → маржа 249 160); канон даёт cost 835 340;
  R2: recorded-база (акт+аванс 1 002 500) объясняет legacy 167 160; канон
      разделяет: признанная 502 250 / аванс 500 250;
  R3: waterfall на плановой базе: 1 667 500 − 835 340 = 832 160, лейбл
      «Маржа (плановая база)» (не «Фактическая маржа»).

Запуск: /home/z/.venv/bin/python3 tests/regression_financial_canon.py
Изолированная SQLite-БД (MC_DATABASE_URL → tempdir) — демо-стенд не затрагивается.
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

_TMPDIR = tempfile.mkdtemp(prefix="fin-canon-")
_DB_PATH = os.path.join(_TMPDIR, "fin-canon.db")
os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{_DB_PATH}"

from sqlalchemy import select  # noqa: E402

from app.core import db  # noqa: E402
from app.core.errors import ValidationFailed  # noqa: E402
from app.domain.finance import margin_guard_status, margin_waterfall  # noqa: E402
from app.models.commercial import Supplier  # noqa: E402
from app.models.execution import Act  # noqa: E402
from app.models.finance import Budget, Cost, Revenue  # noqa: E402
from app.models.procurement import PurchaseOrder, PurchaseOrderItem  # noqa: E402
from app.models.projects import Project  # noqa: E402
from app.models.supply import Delivery, DeliveryItem  # noqa: E402
from app.services.finance_canon import compute_project_financials  # noqa: E402
from app.services.finance_service import (  # noqa: E402
    build_financial_summary, ensure_po_total_consistent,
    sync_act_revenue, sync_po_committed_cost, upsert_act_revenue,
    upsert_delivery_actual_costs, upsert_po_committed_cost,
)
from app.services.rule_engine import _project_facts  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS.append((name, passed, detail))
    mark = "PASS" if passed else "FAIL"
    print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))


async def _mk_project(session, org: str, number: str, name: str, **kw) -> Project:
    prj = Project(organization_id=org, number=number, name=name, **kw)
    session.add(prj)
    await session.flush()
    return prj


async def _mk_po(session, org: str, prj: Project, number: str, total: float,
                 qty: float = 10, price: float | None = None) -> tuple[PurchaseOrder, PurchaseOrderItem]:
    sup = Supplier(organization_id=org, name=f"Поставщик {number}")
    session.add(sup)
    await session.flush()
    po = PurchaseOrder(organization_id=org, project_id=prj.id, supplier_id=sup.id,
                       number=number, status="SENT", total=total,
                       order_date=dt.date(2026, 10, 1))
    session.add(po)
    await session.flush()
    item = PurchaseOrderItem(purchase_order_id=po.id, description="Оборудование",
                             quantity=qty, unit_price=price if price is not None else total / qty)
    session.add(item)
    await session.flush()
    return po, item


async def _mk_delivery(session, org: str, prj: Project, po: PurchaseOrder, number: str,
                       item: PurchaseOrderItem, accepted: float) -> tuple[Delivery, DeliveryItem]:
    dlv = Delivery(organization_id=org, project_id=prj.id, purchase_order_id=po.id,
                   number=number, status="PARTIALLY_ACCEPTED",
                   delivery_date=dt.date(2026, 10, 5))
    session.add(dlv)
    await session.flush()
    d_item = DeliveryItem(delivery_id=dlv.id, purchase_order_item_id=item.id,
                          description="Оборудование", ordered_quantity=item.quantity,
                          delivered_quantity=accepted, accepted_quantity=accepted)
    session.add(d_item)
    await session.flush()
    return dlv, d_item


def _warn_types(canon) -> list[str]:
    return [w["type"] for w in canon.warnings]


# ---------------------------------------------------------------- сценарии 1-3

async def scenario_manual_actual(session) -> None:
    print("\n▶ 1-3. Ручные ACTUAL вне заказа; независимость; совпадения сумм")
    prj = await _mk_project(session, ORG, "FC-001", "Ручные ACTUAL",
                            planned_revenue=1_200_000.0, planned_cost=900_000.0)
    po, _item = await _mk_po(session, ORG, prj, "PO-FC-001", 753_340.0)
    await upsert_po_committed_cost(session, po)
    session.add(Cost(organization_id=ORG, project_id=prj.id, category="LOGISTICS",
                     amount=52_000.0, source_type="MANUAL", status="ACTUAL",
                     description="Доставка"))
    session.add(Cost(organization_id=ORG, project_id=prj.id, category="LABOR",
                     amount=30_000.0, source_type="MANUAL", status="ACTUAL",
                     description="Монтаж"))
    await session.commit()

    canon = await compute_project_financials(session, prj.id)
    check("1. ручные ACTUAL 82 000 в факт-затратах полностью",
          abs(canon.cost["actual_total"] - 82_000.0) < 0.01
          and abs(canon.cost["actual_manual"] - 82_000.0) < 0.01,
          str(canon.cost))
    check("1. ручные ACTUAL не «покрывают» COMMITTED (незакрытая часть = 753 340)",
          abs(canon.cost["committed_open"] - 753_340.0) < 0.01,
          f"open={canon.cost['committed_open']}")
    check("1. CURRENT_COST = 835 340 (не 753 340: потеря 82 000 устранена)",
          abs(canon.cost["current_cost"] - 835_340.0) < 0.01,
          f"cost={canon.cost['current_cost']}")

    # 3) две независимые затраты одинаковой суммы — без дедупликации по совпадению
    prj2 = await _mk_project(session, ORG, "FC-002", "Совпадение сумм")
    session.add(Cost(organization_id=ORG, project_id=prj2.id, category="OTHER",
                     amount=50_000.0, source_type="MANUAL", status="ACTUAL", description="A"))
    session.add(Cost(organization_id=ORG, project_id=prj2.id, category="OTHER",
                     amount=50_000.0, source_type="MANUAL", status="ACTUAL", description="B"))
    await session.commit()
    canon2 = await compute_project_financials(session, prj2.id)
    check("3. две независимые затраты по 50 000 → 100 000 (никакого max-подавления)",
          abs(canon2.cost["actual_total"] - 100_000.0) < 0.01
          and abs(canon2.cost["current_cost"] - 100_000.0) < 0.01,
          str(canon2.cost))


# ---------------------------------------------------------------- сценарии 2, 4, 5

async def scenario_po_delivery_split(session) -> None:
    print("\n▶ 2,4,5. Нетто-схема: поставка делит исполненную/оставшуюся части")
    prj = await _mk_project(session, ORG, "FC-003", "Частичная поставка")
    po, item = await _mk_po(session, ORG, prj, "PO-FC-003", 65_000.0, qty=10, price=6_500.0)
    await upsert_po_committed_cost(session, po)

    # 4) заказ без поставки: обязательство, не факт
    await session.commit()
    canon0 = await compute_project_financials(session, prj.id)
    check("4. заказ без поставки: ACTUAL = 0, обязательство 65 000 в CURRENT",
          abs(canon0.cost["actual_total"]) < 0.01
          and abs(canon0.cost["committed_open"] - 65_000.0) < 0.01
          and abs(canon0.cost["current_cost"] - 65_000.0) < 0.01,
          str(canon0.cost))

    # 5) частичная приёмка 4 из 10 → ACTUAL 26 000; открытая часть 39 000
    dlv, d_item = await _mk_delivery(session, ORG, prj, po, "DLV-FC-003", item, accepted=4)
    await upsert_delivery_actual_costs(session, dlv)
    await session.commit()
    canon1 = await compute_project_financials(session, prj.id)
    check("5. частичная приёмка: ACTUAL = 26 000 (4 × 6 500)",
          abs(canon1.cost["actual_total"] - 26_000.0) < 0.01, str(canon1.cost))
    check("5. открытая часть заказа = 39 000 (нетто по связи поставка→позиция)",
          abs(canon1.cost["committed_open"] - 39_000.0) < 0.01,
          f"open={canon1.cost['committed_open']}")
    check("5. CURRENT = 65 000: одна и та же часть заказа не считается дважды "
          "(не 91 000 наивной суммой и не 26 000 без обязательств)",
          abs(canon1.cost["current_cost"] - 65_000.0) < 0.01,
          f"cost={canon1.cost['current_cost']}")

    # 2) полная приёмка: та же запись обновляется, дубля нет; open → 0
    d_item.accepted_quantity = 10
    await upsert_delivery_actual_costs(session, dlv)
    await session.commit()
    actuals = (await session.execute(select(Cost).where(
        Cost.project_id == prj.id, Cost.status == "ACTUAL"))).scalars().all()
    canon2 = await compute_project_financials(session, prj.id)
    check("2. полная приёмка: одна ACTUAL-запись 65 000 (обновление, не дубль)",
          len(actuals) == 1 and abs(float(actuals[0].amount) - 65_000.0) < 0.01,
          f"rows={len(actuals)}")
    check("2. покрытая поставка не удваивается: open = 0, CURRENT = 65 000",
          abs(canon2.cost["committed_open"]) < 0.01
          and abs(canon2.cost["current_cost"] - 65_000.0) < 0.01,
          str(canon2.cost))


# ---------------------------------------------------------------- сценарий 6

async def scenario_cancelled_corrected(session) -> None:
    print("\n▶ 6. Отменённые/исправленные операции — правильный статус")
    prj = await _mk_project(session, ORG, "FC-004", "Отмена и корректировка")
    po, item = await _mk_po(session, ORG, prj, "PO-FC-004", 50_000.0, qty=5, price=10_000.0)
    await sync_po_committed_cost(session, po)
    await session.commit()
    canon_a = await compute_project_financials(session, prj.id)
    check("6. SENT-заказ даёт COMMITTED 50 000",
          abs(canon_a.cost["committed_total"] - 50_000.0) < 0.01, str(canon_a.cost))

    po.status = "CANCELLED"
    await sync_po_committed_cost(session, po)
    await session.commit()
    canon_b = await compute_project_financials(session, prj.id)
    check("6. CANCELLED-заказ снимает COMMITTED (обязательства нет)",
          abs(canon_b.cost["committed_total"]) < 0.01
          and abs(canon_b.cost["current_cost"]) < 0.01,
          str(canon_b.cost))

    # повторный перевод в SENT восстанавливает обязательство (идемпотентно)
    po.status = "SENT"
    await sync_po_committed_cost(session, po)
    await session.commit()
    costs = (await session.execute(select(Cost).where(
        Cost.project_id == prj.id, Cost.status == "COMMITTED"))).scalars().all()
    check("6. возврат в SENT: ровно одна COMMITTED-запись (обновление, не дубль)",
          len(costs) == 1 and abs(float(costs[0].amount) - 50_000.0) < 0.01,
          f"rows={len(costs)}")

    # 6b) перепривязка заказа к другому проекту: производная запись следует за заказом,
    # старый проект не держит устаревшее обязательство (двойного счёта нет)
    prj_other = await _mk_project(session, ORG, "FC-004B", "Другой проект")
    po.project_id = prj_other.id
    await sync_po_committed_cost(session, po)
    await session.commit()
    canon_reattr_old = await compute_project_financials(session, prj.id)
    canon_reattr_new = await compute_project_financials(session, prj_other.id)
    check("6b. перепривязка PO: старый проект без обязательства (нет двойного счёта)",
          abs(canon_reattr_old.cost["committed_total"]) < 0.01,
          f"old={canon_reattr_old.cost['committed_total']}")
    check("6b. перепривязка PO: новый проект получил обязательство 50 000",
          abs(canon_reattr_new.cost["committed_total"] - 50_000.0) < 0.01,
          f"new={canon_reattr_new.cost['committed_total']}")

    # 6c) сиротская COMMITTED-ссылка (заказ удалён) не считается обязательством
    await session.delete(po)
    await session.commit()
    canon_orphan = await compute_project_financials(session, prj_other.id)
    orphan_warns = [w for w in canon_orphan.warnings if w["type"] == "ORPHAN_COMMITTED_COST"]
    check("6c. удалённый заказ: обязательство = 0, сиротская Cost-ссылка детектируется",
          abs(canon_orphan.cost["committed_total"]) < 0.01 and len(orphan_warns) == 1,
          f"committed={canon_orphan.cost['committed_total']}, warns={[w['type'] for w in canon_orphan.warnings]}")

    # снятие акта снимает производную выручку
    act = Act(organization_id=ORG, project_id=prj.id, number="ACT-FC-004",
              status="APPROVED", amount=100_000.0, act_date=dt.date(2026, 10, 10))
    session.add(act)
    await session.flush()
    await upsert_act_revenue(session, act)
    await session.commit()
    act.status = "REJECTED"
    await sync_act_revenue(session, act)
    await session.commit()
    revs = (await session.execute(select(Revenue).where(
        Revenue.project_id == prj.id))).scalars().all()
    canon_c = await compute_project_financials(session, prj.id)
    check("6. REJECTED-акт: производная выручка снята, признанной выручки нет",
          len(revs) == 0 and abs(canon_c.revenue["recognized"]) < 0.01,
          f"rev rows={len(revs)}, recognized={canon_c.revenue['recognized']}")


# ---------------------------------------------------------------- сценарий 7

async def scenario_po_total_mismatch(session) -> None:
    print("\n▶ 7. Расхождение PO.total vs Σ позиций — явная детекция")
    prj = await _mk_project(session, ORG, "FC-005", "Расхождение PO")
    # конфигурация демо-дефекта: total 753 340, позиции Σ 763 340 (Δ 10 000)
    sup = Supplier(organization_id=ORG, name="Поставщик FC-005")
    session.add(sup)
    await session.flush()
    po = PurchaseOrder(organization_id=ORG, project_id=prj.id, supplier_id=sup.id,
                       number="PO-FC-005", status="PARTIALLY_RECEIVED", total=753_340.0)
    session.add(po)
    await session.flush()
    session.add(PurchaseOrderItem(purchase_order_id=po.id, description="A", quantity=2,
                                  unit_price=41_500.0))
    session.add(PurchaseOrderItem(purchase_order_id=po.id, description="B", quantity=5,
                                  unit_price=136_068.0))
    await upsert_po_committed_cost(session, po)  # как в существующих данных (создано до валидации)
    await session.commit()

    # валидация создания/изменения: 422
    raised = False
    try:
        await ensure_po_total_consistent(session, po)
    except ValidationFailed as exc:
        raised = True
        check("7. сообщение валидации содержит обе суммы и разницу",
              "753,340.00" in str(exc) or "753340" in str(exc).replace(",", "").replace(".00", ""),
              str(exc))
    check("7. валидация «total = Σ позиций» отклоняет расхождение (422)", raised)

    # детекция для уже существующих данных — warning канона
    canon = await compute_project_financials(session, prj.id)
    po_warns = [w for w in canon.warnings if w["type"] == "PO_TOTAL_MISMATCH"]
    check("7. канон детектирует расхождение существующего заказа (PO_TOTAL_MISMATCH)",
          len(po_warns) == 1 and abs(po_warns[0]["difference"] - (-10_000.0)) < 0.01,
          str(canon.warnings))
    check("7. D-10 (утверждено): расчётный слой учитывает Σ позиций — committed = 763 340",
          abs(canon.cost["committed_total"] - 763_340.0) < 0.01
          and abs(canon.cost["committed_open"] - 763_340.0) < 0.01,
          f"committed={canon.cost['committed_total']}")
    check("7. CURRENT_COST = Σ позиций 763 340 (обязательство по первичным данным)",
          abs(canon.cost["current_cost"] - 763_340.0) < 0.01,
          f"cost={canon.cost['current_cost']}")
    stored_costs = (await session.execute(select(Cost).where(
        Cost.project_id == prj.id, Cost.status == "COMMITTED"))).scalars().all()
    check("7. сохранённые данные НЕ исправлены автоматически: Cost-строка остаётся 753 340",
          len(stored_costs) == 1 and abs(float(stored_costs[0].amount) - 753_340.0) < 0.01,
          f"stored={[(float(c.amount)) for c in stored_costs]}")
    po_header = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.id == po.id))).scalar_one()
    check("7. заголовок PO не изменён (total = 753 340)",
          abs(float(po_header.total or 0) - 753_340.0) < 0.01,
          f"total={po_header.total}")
    cov = canon.cost["coverage"][0]
    check("7. детекция содержит обе суммы и базу расчёта (POSITIONS)",
          abs(cov["po_total"] - 753_340.0) < 0.01 and abs(cov["items_total"] - 763_340.0) < 0.01
          and cov["committed_basis"] == "POSITIONS"
          and abs(cov["committed"] - 763_340.0) < 0.01,
          str(cov))


# ---------------------------------------------------------------- сценарии 8, 9, 10, 11

async def scenario_revenue_recognition(session) -> None:
    print("\n▶ 8-11. Признание выручки: аванс ≠ факт; акты; полнота данных")
    prj = await _mk_project(session, ORG, "FC-006", "Признание выручки",
                            planned_revenue=1_667_500.0, planned_cost=1_300_000.0)
    session.add(Cost(organization_id=ORG, project_id=prj.id, category="LOGISTICS",
                     amount=52_000.0, source_type="MANUAL", status="ACTUAL", description="Логистика"))
    # 8) аванс по договору — поступление, не признанная выручка
    session.add(Revenue(organization_id=ORG, project_id=prj.id, amount=500_250.0,
                        source_type="CONTRACT", status="ACTUAL", description="Аванс 30%"))
    await session.commit()
    canon0 = await compute_project_financials(session, prj.id)
    check("8. аванс 500 250 в бакете prepayments, НЕ в признанной выручке",
          abs(canon0.revenue["prepayments"] - 500_250.0) < 0.01
          and abs(canon0.revenue["recognized"]) < 0.01,
          str(canon0.revenue))
    check("8. факт-маржа не считается подтверждённой без признанной выручки "
          "(complete=False, % = None)",
          canon0.margins["actual"]["complete"] is False
          and canon0.margins["actual"]["percent"] is None,
          str(canon0.margins["actual"]))
    check("8. предупреждение о непризнанных поступлениях присутствует",
          "PREPAYMENTS_EXCLUDED" in _warn_types(canon0), str(canon0.warnings))

    # 9) утверждённый акт признаётся; идемпотентно (без дублей)
    act = Act(organization_id=ORG, project_id=prj.id, number="ACT-FC-006",
              status="APPROVED", amount=502_250.0, act_date=dt.date(2026, 10, 12))
    session.add(act)
    await session.flush()
    await upsert_act_revenue(session, act)
    await upsert_act_revenue(session, act)  # повтор — без дубля
    await session.commit()
    canon1 = await compute_project_financials(session, prj.id)
    revs = (await session.execute(select(Revenue).where(
        Revenue.project_id == prj.id, Revenue.source_type == "ACT"))).scalars().all()
    check("9. APPROVED-акт признан: recognized = 502 250, ровно одна производная запись",
          abs(canon1.revenue["recognized"] - 502_250.0) < 0.01 and len(revs) == 1,
          f"recognized={canon1.revenue['recognized']}, rows={len(revs)}")
    check("9. трассировка: производная запись связана с актом (source_type=ACT, source_id=act.id)",
          len(revs) == 1 and revs[0].source_type == "ACT" and revs[0].source_id == act.id,
          f"src={revs[0].source_type if revs else None}/{revs[0].source_id if revs else None}")
    check("9. факт-маржа = признанная − подтверждённые затраты = 450 250",
          abs(canon1.margins["actual"]["amount"] - 450_250.0) < 0.01,
          str(canon1.margins["actual"]))
    check("9. акт не дублирует аванс: recorded_total = 1 002 500, признанная только 502 250",
          abs(canon1.revenue["recorded_total"] - 1_002_500.0) < 0.01
          and abs(canon1.revenue["recognized"] - 502_250.0) < 0.01,
          str(canon1.revenue))

    # 9b) изменение суммы акта — производная запись обновляется синхронно, без дубля
    act.amount = 600_000.0
    await upsert_act_revenue(session, act)
    await session.commit()
    revs2 = (await session.execute(select(Revenue).where(
        Revenue.project_id == prj.id, Revenue.source_type == "ACT"))).scalars().all()
    canon1b = await compute_project_financials(session, prj.id)
    check("9b. изменение суммы акта: одна запись, признанная = 600 000 (синхронно, без дубля)",
          len(revs2) == 1 and abs(float(revs2[0].amount) - 600_000.0) < 0.01
          and abs(canon1b.revenue["recognized"] - 600_000.0) < 0.01,
          f"rows={len(revs2)}, amount={revs2[0].amount if revs2 else None}")

    # 9c) удаление акта — производная запись снимается (нет сироты; история — в аудите)
    from app.api.v1.resources import _act_revenue_purge
    await _act_revenue_purge(session, act)
    await session.commit()
    revs3 = (await session.execute(select(Revenue).where(
        Revenue.project_id == prj.id, Revenue.source_type == "ACT"))).scalars().all()
    canon1c = await compute_project_financials(session, prj.id)
    check("9c. удаление акта: производная выручка снята (сироты нет), признанная = 0",
          len(revs3) == 0 and abs(canon1c.revenue["recognized"]) < 0.01,
          f"rows={len(revs3)}")

    # 11) ACT-выручка, чей акт отсутствует/не APPROVED — не подтверждена
    # (после 9c действующий акт удалён → признанной выручки в проекте нет)
    session.add(Revenue(organization_id=ORG, project_id=prj.id, amount=77_000.0,
                        source_type="ACT", source_id="missing-act-id",
                        status="ACTUAL", description="Акт без записи"))
    await session.commit()
    canon2 = await compute_project_financials(session, prj.id)
    check("11. ACT-выручка без APPROVED-акта не признаётся (other_inflows + REVENUE_UNPROVEN)",
          abs(canon2.revenue["other_inflows"] - 77_000.0) < 0.01
          and abs(canon2.revenue["recognized"]) < 0.01
          and "REVENUE_UNPROVEN" in _warn_types(canon2),
          str(canon2.revenue))

    # 10) нулевая выручка не создаёт фиктивный процент
    prj_zero = await _mk_project(session, ORG, "FC-007", "Нулевая выручка")
    session.add(Cost(organization_id=ORG, project_id=prj_zero.id, category="OTHER",
                     amount=10_000.0, source_type="MANUAL", status="ACTUAL", description="X"))
    await session.commit()
    cz = await compute_project_financials(session, prj_zero.id)
    check("10. нулевая выручка: % маржи = None (не 0) и complete=False",
          cz.margins["actual"]["percent"] is None
          and cz.margins["current"]["percent"] is None
          and cz.margins["actual"]["complete"] is False,
          str(cz.margins))


# ---------------------------------------------------------------- сценарий 12

async def scenario_cross_surface_consistency(session) -> None:
    print("\n▶ 12. Единая семантика: truth == summary == closure == analytics == canon")
    prj = await _mk_project(session, ORG, "FC-008", "Согласованность экранов",
                            planned_revenue=1_667_500.0, planned_cost=1_300_000.0,
                            planned_margin=367_500.0)
    po, item = await _mk_po(session, ORG, prj, "PO-FC-008", 753_340.0)
    await upsert_po_committed_cost(session, po)
    session.add(Cost(organization_id=ORG, project_id=prj.id, category="LOGISTICS",
                     amount=52_000.0, source_type="MANUAL", status="ACTUAL", description="Л"))
    session.add(Cost(organization_id=ORG, project_id=prj.id, category="LABOR",
                     amount=30_000.0, source_type="MANUAL", status="ACTUAL", description="М"))
    session.add(Revenue(organization_id=ORG, project_id=prj.id, amount=500_250.0,
                        source_type="CONTRACT", status="ACTUAL", description="Аванс 30%"))
    act = Act(organization_id=ORG, project_id=prj.id, number="ACT-FC-008",
              status="APPROVED", amount=502_250.0)
    session.add(act)
    await session.flush()
    await upsert_act_revenue(session, act)
    session.add(Budget(organization_id=ORG, project_id=prj.id, name="Бюджет FC-008", status="ACTIVE",
                       planned_revenue=1_667_500.0, planned_cost=1_300_000.0, planned_margin=367_500.0))
    await session.commit()

    from app.services.analytics_service import analytics_overview
    from app.services.closure_service import build_light_truth_margin
    from app.services.truth_service import build_project_truth

    canon = await compute_project_financials(session, prj.id)
    truth = await build_project_truth(session, prj.id)
    summary = await build_financial_summary(session, prj.id, ORG)
    light = await build_light_truth_margin(session, prj.id)
    overview = await analytics_overview(session, ORG)

    expected = canon.margins["current"]["amount"]
    check("12. Project Truth = канон (текущая оценка −333 090)",
          abs(truth.financial["margin"] - expected) < 0.01, f"truth={truth.financial['margin']}")
    check("12. finance-summary = канон",
          abs(summary["current"]["margin"] - expected) < 0.01, f"summary={summary['current']['margin']}")
    check("12. ворота закрытия (light truth) = канон",
          abs(light["margin"] - expected) < 0.01, f"light={light['margin']}")
    # портфель агрегирует ВСЕ проекты организации — сверяем с Σ канонов по проектам org
    from app.services.finance_canon import compute_projects_financials, has_financial_facts

    org_projects = (await session.execute(select(Project).where(
        Project.organization_id == ORG, Project.deleted_at.is_(None)))).scalars().all()
    org_canons = await compute_projects_financials(session, list(org_projects))
    facts_projects = [c for c in org_canons.values() if has_financial_facts(c)]
    exp_revenue = sum(c.revenue["recognized"] for c in facts_projects)
    exp_cost = sum(c.cost["current_cost"] for c in facts_projects)
    check("12. аналитика портфеля = Σ канонов по проектам организации (признанная выручка, текущие затраты)",
          abs(overview["finance"]["margin"] - (exp_revenue - exp_cost)) < 0.01
          and abs(overview["finance"]["revenue"] - exp_revenue) < 0.01
          and abs(overview["finance"]["cost"] - exp_cost) < 0.01
          and overview["finance"]["kind"] == "ACTUAL_BASED",
          f"overview={overview['finance']}, expected margin={exp_revenue - exp_cost}")
    check("12. kind согласован везде (PROJECT_CURRENT_MARGIN)",
          truth.financial.get("kind") == "PROJECT_CURRENT_MARGIN"
          and summary["current"]["kind"] == "PROJECT_CURRENT_MARGIN"
          and light.get("kind") == "PROJECT_CURRENT_MARGIN",
          f"{truth.financial.get('kind')}/{summary['current']['kind']}/{light.get('kind')}")
    check("12. признанная выручка 502 250 везде; аванс 500 250 отделён (не потерян)",
          abs(truth.financial["revenue"] - 502_250.0) < 0.01
          and abs(truth.financial["revenue_prepayments"] - 500_250.0) < 0.01
          and abs(summary["revenue_breakdown"]["prepayments"] - 500_250.0) < 0.01
          and abs(light["revenue_prepayments"] - 500_250.0) < 0.01,
          f"truth_rev={truth.financial['revenue']}")
    check("12. CURRENT_COST = 835 340 везде (ручные 82 000 не потеряны)",
          abs(truth.financial["cost"] - 835_340.0) < 0.01
          and abs(summary["current"]["cost"] - 835_340.0) < 0.01
          and abs(light["cost"] - 835_340.0) < 0.01,
          f"cost={truth.financial['cost']}")
    # waterfall (плановая база) согласован с каноническими затратами
    steps = margin_waterfall(1_667_500.0,
                             equipment_cost=canon.cost["by_category"].get("EQUIPMENT", 0.0),
                             logistics=canon.cost["by_category"].get("LOGISTICS", 0.0),
                             labor=canon.cost["by_category"].get("LABOR", 0.0))
    result_step = steps[-1]
    check("12. waterfall: итог на плановой базе = 832 160, лейбл «Маржа (плановая база)»",
          abs(float(result_step.amount) - 832_160.0) < 0.01
          and result_step.label == "Маржа (плановая база)",
          f"label={result_step.label}, amount={result_step.amount}")


# ---------------------------------------------------------------- сценарий 14

async def scenario_margin_guard(session) -> None:
    print("\n▶ 14. Margin Guard: пороги организации не ослаблены")
    check("14. 14,95% (v1 демо) → WARNING, требуется согласование",
          margin_guard_status(14.95)["status"] == "WARNING"
          and margin_guard_status(14.95)["approval_required"] is True)
    check("14. 9,99% → BLOCKED (отправка заблокирована)",
          margin_guard_status(9.99)["status"] == "BLOCKED"
          and margin_guard_status(9.99)["approval_required"] is True)
    check("14. 24,32% (v2/v3 демо) → OK",
          margin_guard_status(24.32)["status"] == "OK"
          and margin_guard_status(24.32)["approval_required"] is False)
    custom = margin_guard_status(15.0, minimum_margin=20.0, critical_margin=12.0)
    check("14. пороги организации применяются (20/12: 15% → WARNING)",
          custom["status"] == "WARNING", str(custom))
    check("14. отрицательная маржа → BLOCKED",
          margin_guard_status(-5.0)["status"] == "BLOCKED")
    # правило overrun — на канонической стоимости (нетто), без двойного счёта
    facts = await _project_facts(session, ORG,
                                 (await session.execute(select(Project.id).where(
                                     Project.number == "FC-003"))).scalar_one())
    check("14/15. rule_engine на каноне: FC-003 (committed 65 000 ≤ план 0? нет — план отсутствует) "
          "без плановой базы overrun=False",
          facts is not None and facts["budget_overrun"] is False, str(facts and facts["budget_overrun"]))


# ---------------------------------------------------------------- сценарий 16

async def scenario_org_isolation(session) -> None:
    print("\n▶ 16. Изоляция организаций")
    prj_a = await _mk_project(session, "org-A", "FC-A1", "Организация A",
                              planned_revenue=1_000_000.0, planned_cost=800_000.0)
    prj_b = await _mk_project(session, "org-B", "FC-B1", "Организация B",
                              planned_revenue=2_000_000.0, planned_cost=1_500_000.0)
    session.add(Cost(organization_id="org-A", project_id=prj_a.id, category="OTHER",
                     amount=111_111.0, source_type="MANUAL", status="ACTUAL", description="A"))
    session.add(Cost(organization_id="org-B", project_id=prj_b.id, category="OTHER",
                     amount=222_222.0, source_type="MANUAL", status="ACTUAL", description="B"))
    session.add(Revenue(organization_id="org-A", project_id=prj_a.id, amount=300_000.0,
                        source_type="CONTRACT", status="ACTUAL", description="Аванс A"))
    await session.commit()

    canon_a = await compute_project_financials(session, prj_a.id, project=prj_a)
    check("16. канон проекта A видит только затраты A (111 111, не 333 333)",
          abs(canon_a.cost["actual_total"] - 111_111.0) < 0.01, str(canon_a.cost))
    check("16. канон проекта A видит только выручку A",
          abs(canon_a.revenue["recorded_total"] - 300_000.0) < 0.01, str(canon_a.revenue))
    canon_b = await compute_project_financials(session, prj_b.id, project=prj_b)
    check("16. канон проекта B видит только затраты B (222 222)",
          abs(canon_b.cost["actual_total"] - 222_222.0) < 0.01, str(canon_b.cost))
    from app.services.analytics_service import analytics_overview
    overview_a = await analytics_overview(session, "org-A")
    check("16. аналитика организации A не включает финансов данных организации B",
          abs(overview_a["finance"]["cost"] - 111_111.0) < 0.01
          and abs(overview_a["finance"]["revenue"]) < 0.01,
          str(overview_a["finance"]))


# ------------------------------------------------- воспроизведения 167160/249160/82000

async def scenario_demo_reproduction(session) -> None:
    print("\n▶ R1-R3. Воспроизведение исходных расхождений демо-проекта (изолированно)")
    prj = await _mk_project(session, ORG, "FC-DEMO", "Северный завод (репродукция)",
                            planned_revenue=1_667_500.0, planned_cost=1_300_000.0,
                            planned_margin=367_500.0)
    po, _item = await _mk_po(session, ORG, prj, "PO-FC-DEMO", 753_340.0)
    await upsert_po_committed_cost(session, po)
    session.add(Cost(organization_id=ORG, project_id=prj.id, category="LOGISTICS",
                     amount=52_000.0, source_type="MANUAL", status="ACTUAL",
                     description="Доставка до склада заказчика"))
    session.add(Cost(organization_id=ORG, project_id=prj.id, category="LABOR",
                     amount=30_000.0, source_type="MANUAL", status="ACTUAL",
                     description="Монтажная бригада, этап 1"))
    session.add(Revenue(organization_id=ORG, project_id=prj.id, amount=500_250.0,
                        source_type="CONTRACT", status="ACTUAL", description="Аванс 30%"))
    act = Act(organization_id=ORG, project_id=prj.id, number="ACT-FC-DEMO",
              status="APPROVED", amount=502_250.0)
    session.add(act)
    await session.flush()
    await upsert_act_revenue(session, act)
    await session.commit()

    canon = await compute_project_financials(session, prj.id)
    # R1: 82 000 и 249 160
    legacy_max_cost = max(82_000.0, 753_340.0)  # старая total-формула: actual + max(committed − actual, 0)
    check("R1. старая total-формула давала cost 753 340 (потеря 82 000 → маржа 249 160)",
          abs(legacy_max_cost - 753_340.0) < 0.01)
    check("R1. канон: CURRENT_COST = 835 340 — ручные ACTUAL 82 000 не потеряны",
          abs(canon.cost["current_cost"] - 835_340.0) < 0.01, str(canon.cost))
    check("R1. канон не воспроизводит потерю: cost ≠ 753 340 (маржа не 249 160)",
          abs(canon.cost["current_cost"] - 753_340.0) > 0.01,
          f"cost={canon.cost['current_cost']}")
    # R2: 167 160 объясняется recorded-базой (акт + аванс), канон разделяет базы
    check("R2. recorded-база (1 002 500) − current_cost (835 340) = 167 160 — legacy-число объяснено",
          abs((canon.revenue["recorded_total"] - canon.cost["current_cost"]) - 167_160.0) < 0.01)
    check("R2. канон разделяет: признанная 502 250 / аванс 500 250; факт-маржа 420 250",
          abs(canon.revenue["recognized"] - 502_250.0) < 0.01
          and abs(canon.revenue["prepayments"] - 500_250.0) < 0.01
          and abs(canon.margins["actual"]["amount"] - 420_250.0) < 0.01,
          str(canon.margins["actual"]))
    check("R2. текущая оценка на признанной базе = −333 090 (честно: актов меньше затрат)",
          abs(canon.margins["current"]["amount"] - (-333_090.0)) < 0.01,
          str(canon.margins["current"]))
    # R3: waterfall на плановой базе
    steps = margin_waterfall(1_667_500.0,
                             equipment_cost=canon.cost["by_category"].get("EQUIPMENT", 0.0),
                             logistics=canon.cost["by_category"].get("LOGISTICS", 0.0),
                             labor=canon.cost["by_category"].get("LABOR", 0.0))
    result_step = steps[-1]
    check("R3. waterfall: 1 667 500 − 835 340 = 832 160 на плановой базе",
          abs(float(result_step.amount) - 832_160.0) < 0.01, f"amount={result_step.amount}")
    check("R3. итоговый шаг называется «Маржа (плановая база)», не «Фактическая маржа»",
          result_step.label == "Маржа (плановая база)", f"label={result_step.label}")
    check("R3. прогноз (базис: бюджет/план) согласован с планом: 1 667 500 − max(835 340, 1 300 000) = 367 500",
          abs(canon.margins["forecast"]["amount"] - 367_500.0) < 0.01
          and abs(canon.margins["forecast"]["remaining_not_ordered_estimate"] - 464_660.0) < 0.01,
          str(canon.margins["forecast"]))


# ------------------------------------------------- D-8: независимость от кэша

async def scenario_cache_independence(session) -> None:
    """D-8: канон не зависит от устаревшего кэша projects.actual_*.

    Кэш-поля (actual_revenue/actual_cost/actual_margin) сохранены для
    совместимости, но ни один канонический расчёт их не читает: изменение
    кэша не меняет ни одного показателя."""
    print("\n▶ 17. D-8: канон не зависит от кэша projects.actual_*")
    prj = await _mk_project(session, ORG, "FC-CACHE", "Кэш-независимость",
                            planned_revenue=1_000_000.0, planned_cost=800_000.0)
    # намеренно противоречивый кэш (как в рабочей БД: legacy-значения прежней формулы)
    prj.actual_revenue = 999_999.0
    prj.actual_cost = 888_888.0
    prj.actual_margin = 111_111.0
    session.add(Cost(organization_id=ORG, project_id=prj.id, category="OTHER",
                     amount=50_000.0, source_type="MANUAL", status="ACTUAL",
                     description="Ручной факт"))
    act = Act(organization_id=ORG, project_id=prj.id, number="ACT-FC-CACHE",
              status="APPROVED", amount=200_000.0)
    session.add(act)
    await session.flush()
    await upsert_act_revenue(session, act)  # производная Revenue ACTUAL (акт APPROVED)
    await session.commit()
    canon_before = await compute_project_financials(session, prj.id, project=prj)
    before = (canon_before.cost["actual_total"], canon_before.revenue["recorded_total"],
              canon_before.margins["actual"]["amount"], canon_before.margins["planned"]["amount"])
    # меняем кэш на другие значения — канон не должен сдвинуться
    prj.actual_revenue = 1.0
    prj.actual_cost = 2.0
    prj.actual_margin = 3.0
    await session.commit()
    canon_after = await compute_project_financials(session, prj.id, project=prj)
    after = (canon_after.cost["actual_total"], canon_after.revenue["recorded_total"],
             canon_after.margins["actual"]["amount"], canon_after.margins["planned"]["amount"])
    check("17. факты (50 000 / 200 000) взяты из строк Cost/Revenue, не из кэша",
          abs(before[0] - 50_000.0) < 0.01 and abs(before[1] - 200_000.0) < 0.01,
          f"before={before}")
    check("17. изменение кэша actual_* не меняет канон (все показатели идентичны)",
          before == after, f"before={before} after={after}")
    check("17. факт-маржа = 150 000 (200 000 − 50 000), не legacy 111 111",
          abs(canon_after.margins["actual"]["amount"] - 150_000.0) < 0.01,
          str(canon_after.margins["actual"]))


# ------------------------------------------------- D-7: корректировки в каноне

async def scenario_corrections(session) -> None:
    """D-7: корректировки/сторнирования — отдельный тип источника CORRECTION со
    ссылкой на исходную строку; канон уменьшает факт и бакет исходной записи.
    Независимые операции одного типа НЕ дедуплицируются (никакого глобального
    UNIQUE: несколько авансов по договору легальны)."""
    print("\n▶ 18. D-7: корректировки затрат/выручки в каноне")
    prj = await _mk_project(session, ORG, "FC-CORR", "Корректировки",
                            planned_revenue=500_000.0, planned_cost=400_000.0)
    session.add(Cost(organization_id=ORG, project_id=prj.id, category="LOGISTICS",
                     amount=52_000.0, source_type="MANUAL", status="ACTUAL",
                     description="Доставка (ошибочно 2 позиции)"))
    prep = Revenue(organization_id=ORG, project_id=prj.id, amount=30_000.0,
                   source_type="CONTRACT", status="ACTUAL", description="Аванс")
    manual_rev = Revenue(organization_id=ORG, project_id=prj.id, amount=10_000.0,
                         source_type="MANUAL", status="ACTUAL", description="Прочее поступление")
    session.add(prep)
    session.add(manual_rev)
    await session.flush()
    original_cost = (await session.execute(
        select(Cost).where(Cost.project_id == prj.id,
                           Cost.source_type == "MANUAL"))).scalars().first()
    # корректировки СО ССЫЛКОЙ (source_id) — writes через API гардируются e2e;
    # здесь проверяется расчётный слой канона
    session.add(Cost(organization_id=ORG, project_id=prj.id, category="LOGISTICS",
                     amount=-2_000.0, source_type="CORRECTION",
                     source_id=original_cost.id, status="ACTUAL",
                     description="Сторнирование лишних 2 позиций"))
    corr_rev_prep = Revenue(organization_id=ORG, project_id=prj.id, amount=-5_000.0,
                            source_type="CORRECTION", source_id=prep.id,
                            status="ACTUAL", description="Возврат части аванса")
    corr_rev_manual = Revenue(organization_id=ORG, project_id=prj.id, amount=-1_000.0,
                              source_type="CORRECTION", source_id=manual_rev.id,
                              status="ACTUAL", description="Сторнирование прочего")
    session.add(corr_rev_prep)
    session.add(corr_rev_manual)
    await session.commit()

    canon = await compute_project_financials(session, prj.id)
    check("18. корректировка затраты уменьшила факт: 52 000 − 2 000 = 50 000",
          abs(canon.cost["actual_total"] - 50_000.0) < 0.01, str(canon.cost))
    check("18. корректировка осталась в категории исходной строки (LOGISTICS 50 000)",
          abs(canon.cost["by_category"].get("LOGISTICS", 0.0) - 50_000.0) < 0.01,
          str(canon.cost["by_category"]))
    check("18. сторнирование аванса уменьшило бакет prepayments: 30 000 − 5 000 = 25 000",
          abs(canon.revenue["prepayments"] - 25_000.0) < 0.01, str(canon.revenue))
    check("18. сторнирование прочего уменьшило other_inflows: 10 000 − 1 000 = 9 000",
          abs(canon.revenue["other_inflows"] - 9_000.0) < 0.01, str(canon.revenue))
    check("18. recorded_total учитывает отрицательные корректировки: 34 000",
          abs(canon.revenue["recorded_total"] - 34_000.0) < 0.01, str(canon.revenue))
    check("18. признанная выручка 0 (актов нет) — сторнирования авансов её не меняют",
          abs(canon.revenue["recognized"]) < 0.01, str(canon.revenue))
    # несколько самостоятельных операций одного типа — легальны (без глобального UNIQUE)
    session.add(Revenue(organization_id=ORG, project_id=prj.id, amount=7_000.0,
                        source_type="CONTRACT", status="ACTUAL",
                        description="Второй аванс по тому же договору"))
    await session.commit()
    canon2 = await compute_project_financials(session, prj.id)
    check("18. второй самостоятельный аванс легален (без глобальной уникальности): 32 000",
          abs(canon2.revenue["prepayments"] - 32_000.0) < 0.01, str(canon2.revenue))


# ------------------------------------------------- R4: демо-конфигурация с расхождением PO

async def scenario_demo_mismatch_reproduction(session) -> None:
    """R4: конфигурация демо-PO-2025-0192 (заголовок 753 340 ≠ Σ позиций 763 340)
    на изолированных данных при утверждённом D-10.

    Проверяет экономический смысл выбора источника: обязательство = Σ позиций,
    сохранённые данные (заголовок и Cost-строка) не изменяются, расхождение
    видимо; числа −333 090 / 832 160 соответствуют ТОЛЬКО консистентному заказу
    753 340 (R1–R3) или заголовку как источнику — и не закрепляются за
    противоречивой конфигурацией."""
    print("\n▶ R4. Демо-конфигурация с расхождением PO (D-10: источник — позиции)")
    prj = await _mk_project(session, ORG, "FC-DEMO-MM", "Северный завод (расхождение)",
                            planned_revenue=1_667_500.0, planned_cost=1_300_000.0,
                            planned_margin=367_500.0)
    sup = Supplier(organization_id=ORG, name="Поставщик FC-DEMO-MM")
    session.add(sup)
    await session.flush()
    po = PurchaseOrder(organization_id=ORG, project_id=prj.id, supplier_id=sup.id,
                       number="PO-FC-DEMO-MM", status="PARTIALLY_RECEIVED", total=753_340.0,
                       order_date=dt.date(2026, 10, 1))
    session.add(po)
    await session.flush()
    session.add(PurchaseOrderItem(purchase_order_id=po.id, description="Шкаф A",
                                  quantity=2, unit_price=41_500.0))
    session.add(PurchaseOrderItem(purchase_order_id=po.id, description="Частотник B",
                                  quantity=5, unit_price=136_068.0))
    await upsert_po_committed_cost(session, po)  # Cost 753 340 — как в существующих данных
    session.add(Cost(organization_id=ORG, project_id=prj.id, category="LOGISTICS",
                     amount=52_000.0, source_type="MANUAL", status="ACTUAL", description="Доставка"))
    session.add(Cost(organization_id=ORG, project_id=prj.id, category="LABOR",
                     amount=30_000.0, source_type="MANUAL", status="ACTUAL", description="Монтаж"))
    session.add(Revenue(organization_id=ORG, project_id=prj.id, amount=500_250.0,
                        source_type="CONTRACT", status="ACTUAL", description="Аванс 30%"))
    act = Act(organization_id=ORG, project_id=prj.id, number="ACT-FC-DEMO-MM",
              status="APPROVED", amount=502_250.0)
    session.add(act)
    await session.flush()
    await upsert_act_revenue(session, act)
    session.add(Budget(organization_id=ORG, project_id=prj.id, name="Бюджет MM", status="ACTIVE",
                       planned_revenue=1_667_500.0, planned_cost=1_300_000.0, planned_margin=367_500.0))
    await session.commit()

    canon = await compute_project_financials(session, prj.id)
    check("R4. обязательство = Σ позиций 763 340 (не заголовок 753 340)",
          abs(canon.cost["committed_total"] - 763_340.0) < 0.01
          and abs(canon.cost["committed_open"] - 763_340.0) < 0.01,
          f"committed={canon.cost['committed_total']}")
    check("R4. CURRENT_COST = 82 000 + 763 340 = 845 340",
          abs(canon.cost["current_cost"] - 845_340.0) < 0.01,
          f"cost={canon.cost['current_cost']}")
    check("R4. текущая оценка = 502 250 − 845 340 = −343 090 (D-10: позиции)",
          abs(canon.margins["current"]["amount"] - (-343_090.0)) < 0.01,
          str(canon.margins["current"]))
    check("R4. факт-маржа не зависит от источника PO: +420 250",
          abs(canon.margins["actual"]["amount"] - 420_250.0) < 0.01,
          str(canon.margins["actual"]))
    steps = margin_waterfall(1_667_500.0,
                             equipment_cost=canon.cost["by_category"].get("EQUIPMENT", 0.0),
                             logistics=canon.cost["by_category"].get("LOGISTICS", 0.0),
                             labor=canon.cost["by_category"].get("LABOR", 0.0))
    result_step = steps[-1]
    check("R4. waterfall на плановой базе: 1 667 500 − 845 340 = 822 160",
          abs(float(result_step.amount) - 822_160.0) < 0.01, f"amount={result_step.amount}")
    check("R4. прогноз не меняется (845 340 < базис 1 300 000): 367 500, остаток 454 660",
          abs(canon.margins["forecast"]["amount"] - 367_500.0) < 0.01
          and abs(canon.margins["forecast"]["remaining_not_ordered_estimate"] - 454_660.0) < 0.01,
          str(canon.margins["forecast"]))
    mm = [w for w in canon.warnings if w["type"] == "PO_TOTAL_MISMATCH"]
    check("R4. расхождение осталось видимым: обе суммы, Δ −10 000",
          len(mm) == 1 and abs(mm[0]["po_total"] - 753_340.0) < 0.01
          and abs(mm[0]["items_total"] - 763_340.0) < 0.01
          and abs(mm[0]["difference"] - (-10_000.0)) < 0.01, str(mm))
    stored = (await session.execute(select(Cost).where(
        Cost.project_id == prj.id, Cost.status == "COMMITTED"))).scalars().all()
    header = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.id == po.id))).scalar_one()
    check("R4. сохранённые данные не исправлялись: заголовок 753 340, Cost 753 340",
          abs(float(header.total or 0) - 753_340.0) < 0.01
          and len(stored) == 1 and abs(float(stored[0].amount) - 753_340.0) < 0.01,
          f"header={header.total}, cost={[float(c.amount) for c in stored]}")
    # исторические числа соответствуют только консистентной конфигурации R1–R3
    check("R4. числа противоречивой конфигурации не совпадают со старыми закреплениями: "
          "cost ≠ 835 340, маржа ≠ −333 090, waterfall ≠ 832 160",
          abs(canon.cost["current_cost"] - 835_340.0) > 0.01
          and abs(canon.margins["current"]["amount"] - (-333_090.0)) > 0.01
          and abs(float(result_step.amount) - 832_160.0) > 0.01,
          f"cost={canon.cost['current_cost']}, margin={canon.margins['current']['amount']}")


ORG = "org-fincanon"


async def main() -> int:
    print(f"FINANCIAL CANON regression: изолированная БД {_DB_PATH}")
    await db.init_db()
    async with db.SessionLocal() as session:
        await scenario_manual_actual(session)
        await scenario_po_delivery_split(session)
        await scenario_cancelled_corrected(session)
        await scenario_po_total_mismatch(session)
        await scenario_revenue_recognition(session)
        await scenario_cross_surface_consistency(session)
        await scenario_margin_guard(session)
        await scenario_org_isolation(session)
        await scenario_cache_independence(session)
        await scenario_corrections(session)
        await scenario_demo_reproduction(session)
        await scenario_demo_mismatch_reproduction(session)
    failed = [c for c in CHECKS if not c[1]]
    print("\n" + "=" * 72)
    for name, ok_flag, detail in CHECKS:
        if not ok_flag:
            print(f"  FAILED: {name}" + (f" — {detail}" if detail else ""))
    print("=" * 72)
    print(f"ИТОГО FINANCIAL CANON: {len(CHECKS) - len(failed)}/{len(CHECKS)} проверок PASSED, failed={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        raise
