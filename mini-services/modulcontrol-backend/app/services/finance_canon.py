"""ЕДИНЫЙ ФИНАНСОВЫЙ КАНОН MODULCONTROL (FINANCIAL CANON IMPLEMENTATION).

Один слой расчёта для ВСЕХ потребителей (Project Truth, closure, analytics,
finance_api /margin и /margin-waterfall, finance-summary, rule_engine,
клиентская аналитика, AI-раннеры/инструменты). Формулы не копируются между
сервисами — каждый показатель имеет ровно одну точку расчёта и явный kind.

Показатели (kinds):
  QUOTE_VERSION_MARGIN    — плановая маржа версии КП (domain/finance.calculate_quote,
                            версия иммутабельна; база Margin Guard). Здесь НЕ считается.
  PROJECT_PLANNED_MARGIN  — плановая маржа проекта: Project.planned_revenue − planned_cost
                            (сделка); отдельно BASELINE = Budget(status=ACTIVE).
                            Не подменяется авансами/актами/договорной суммой.
  PROJECT_ACTUAL_MARGIN   — ФАКТ: признанная выручка (акты APPROVED) − подтверждённые
                            фактические затраты (Cost ACTUAL: принятые поставки + ручные
                            ACTUAL). Авансы (Revenue source_type=CONTRACT) — ПОСТУПЛЕНИЯ,
                            не признанная выручка; в факт-маржу не входят.
  PROJECT_CURRENT_MARGIN  — текущая оценка: признанная выручка − (факт-затраты +
                            НЕЗАКРЫТАЯ часть обязательств заказов). Незакрытая часть
                            считается НЕТТО по связи поставка→позиция заказа
                            (delivery_items.purchase_order_item_id → purchase_order):
                            open_PO = max(committed_PO − покрытая_поставками_этого_PO, 0).
                            Ручные ACTUAL-затраты вне заказов входят в факт полностью и
                            НИКОГДА не «покрывают» COMMITTED (устраняет потерю 82 000 ₽,
                            см. docs/FINANCIAL_TRUTH_AUDIT.md §5). Двойной счёт
                            исключён без max(): исполненная часть заказа считается
                            фактом, неисполненная — обязательством.
  PROJECT_FORECAST_MARGIN — прогноз до завершения: базис плановой выручки (Budget ACTIVE,
                            иначе Project.planned_revenue) − прогнозные затраты
                            (факт + незакрытые обязательства + оценка незаказанного
                            остатка). Прогноз помечен FORECAST ≠ FACT; при невозможности
                            надёжно определить остаток — метка неполноты.

Правила (утверждены владельцем: FINANCIAL CANON & REMEDIATION §4 + FINANCIAL CANON
FINAL HARDENING §1, 11.10.2026):
  - Аванс ≠ признанная выручка: разделяются бакетами без потери данных. Утверждённый
    акт APPROVED формирует признанную выручку (производная Revenue синхронна источнику:
    finance_service.sync_act_revenue); поступления (CONTRACT/прочие) — не выручка.
  - Ручные ACTUAL-затраты учитываются независимо от наличия заказа.
  - Одна часть заказа не может быть одновременно фактом и открытым обязательством.
  - Дубли исключаются только по доказанной связи с первичным событием
    (source_type+source_id upsert-механикой), не по совпадению сумм.
  - **D-10 (утверждено)**: сумма заказа определяется ПОЗИЦИЯМИ. Расчётный слой берёт
    обязательство заказа из первичных данных (Σ позиций; заказ без позиций — total
    как обязательство по документу), перечисляя заказы по PO.project_id. Для новых
    записей/изменений сервер считает/проверяет сумму по позициям (422 при расхождении).
    СОХРАНЁННЫЕ данные не исправляются автоматически: заголовок PO-2025-0192 и его
    производная Cost-запись остаются как есть, расхождение остаётся видимым
    (PO_TOTAL_MISMATCH с обеими суммами) до контролируемого исправления данных.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.execution import Act
from app.models.finance import Budget, Cost, Revenue
from app.models.procurement import PurchaseOrder, PurchaseOrderItem
from app.models.projects import Project
from app.models.supply import DeliveryItem

PO_ACTIVE_STATUSES = ("SENT", "CONFIRMED", "PARTIALLY_RECEIVED", "RECEIVED", "CLOSED")

FINANCIAL_KINDS: dict[str, dict] = {
    "QUOTE_VERSION_MARGIN": {
        "formula": "margin = total − cost; margin_percent = margin / total × 100",
        "source": "quote_versions (расчёт backend при создании версии)",
        "note": "плановая маржа версии КП; база Margin Guard; не зависит от проекта",
    },
    "PROJECT_PLANNED_MARGIN": {
        "formula": "planned_revenue − planned_cost",
        "source": "Project.planned_* (сделка); BASELINE — Budget(status=ACTIVE)",
        "note": "план сделки; не подменяется авансами/поступлениями/актами",
    },
    "PROJECT_ACTUAL_MARGIN": {
        "formula": "признанная выручка (акты APPROVED) − подтверждённые факт-затраты",
        "source": "Revenue(ACTUAL, source_type=ACT, акт APPROVED) − Cost(ACTUAL)",
        "note": "факт; авансы (CONTRACT) и непризнанные поступления НЕ входят",
    },
    "PROJECT_CURRENT_MARGIN": {
        "formula": "признанная выручка − (факт-затраты + незакрытая часть заказов, нетто по поставкам)",
        "source": "finance_canon.compute_project_financials",
        "note": "текущая оценка, не факт: включает неисполненные обязательства",
    },
    "PROJECT_FORECAST_MARGIN": {
        "formula": "базис плановой выручки − (факт + незакрытые обязательства + незаказанный остаток)",
        "source": "finance_canon.compute_project_financials",
        "note": "FORECAST ≠ FACT; базис: Budget ACTIVE, иначе Project.planned_revenue",
    },
}


@dataclass
class _POCostLink:
    """Связь обязательства заказа и покрытой поставками части."""
    committed: float = 0.0      # legacy-сумма из Cost-строки (только для заказов вне первичной связи)
    covered: float = 0.0
    category: str = "EQUIPMENT"
    po_number: str | None = None
    po_total: float | None = None
    items_total: float | None = None


@dataclass
class CanonResult:
    """Канонический финансовый расчёт проекта (одна точка истины)."""
    project_id: str
    revenue: dict = field(default_factory=dict)
    cost: dict = field(default_factory=dict)
    margins: dict = field(default_factory=dict)
    planned: dict = field(default_factory=dict)
    baseline: dict | None = None
    warnings: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "project_id": self.project_id,
            "kinds": FINANCIAL_KINDS,
            "planned": self.planned,
            "baseline": self.baseline,
            "revenue": self.revenue,
            "cost": self.cost,
            "margins": self.margins,
            "warnings": self.warnings,
        }


def _percent(amount: float, base: float) -> float | None:
    if not base or base <= 0:
        return None
    return round(amount / base * 100, 2)


async def _delivery_item_po_map(session: AsyncSession, delivery_item_ids: list[str]) -> dict[str, str | None]:
    """delivery_item.id → purchase_order.id (по связи purchase_order_item_id)."""
    if not delivery_item_ids:
        return {}
    rows = (await session.execute(
        select(DeliveryItem.id, PurchaseOrderItem.purchase_order_id)
        .join(PurchaseOrderItem, PurchaseOrderItem.id == DeliveryItem.purchase_order_item_id,
              isouter=True)
        .where(DeliveryItem.id.in_(delivery_item_ids)))).all()
    return {di_id: po_id for di_id, po_id in rows}


async def _po_totals_map(session: AsyncSession, po_ids: list[str]) -> dict[str, dict]:
    """purchase_order.id → {number, total, status, items_total} — первичные данные заказа.

    items_total (Σ unit_price × quantity) — источник обязательства по утверждённому
    D-10; total — документное значение заголовка (для детекции расхождения и для
    заказов без позиций)."""
    out: dict[str, dict] = {}
    if not po_ids:
        return out
    pos = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.id.in_(po_ids)))).scalars().all()
    for po in pos:
        out[po.id] = {"number": po.number, "total": float(po.total or 0),
                      "status": po.status, "project_id": po.project_id, "items_total": None}
    item_rows = (await session.execute(
        select(PurchaseOrderItem.purchase_order_id, PurchaseOrderItem.unit_price,
               PurchaseOrderItem.quantity)
        .where(PurchaseOrderItem.purchase_order_id.in_(po_ids)))).all()
    for po_id, unit_price, qty in item_rows:
        agg = out.setdefault(po_id, {"number": None, "total": 0.0, "items_total": 0.0})
        agg["items_total"] = float(agg.get("items_total") or 0.0) + float(unit_price or 0) * float(qty or 0)
    return out


async def _act_status_map(session: AsyncSession, act_ids: list[str]) -> dict[str, str | None]:
    if not act_ids:
        return {}
    rows = (await session.execute(select(Act.id, Act.status).where(Act.id.in_(act_ids)))).all()
    return {act_id: status for act_id, status in rows}


def _empty_result(project_id: str) -> CanonResult:
    return CanonResult(project_id=project_id)


async def compute_project_financials(session: AsyncSession, project_id: str, *,
                                     project: Project | None = None) -> CanonResult | None:
    """Единственная точка канонического расчёта финансов проекта.

    Возвращает CanonResult (None — проект не найден). Все потребители обязаны
    использовать этот слой; локальные пере-агрегации формул запрещены.
    """
    if project is None:
        project = (await session.execute(select(Project).where(
            Project.id == project_id))).scalars().first()
    if not project:
        return None
    result = _empty_result(project.id)
    planned_revenue = float(project.planned_revenue or 0)
    planned_cost = float(project.planned_cost or 0)

    # ---- Плановая маржа (PROJECT_PLANNED_MARGIN): сделка; BASELINE — бюджет
    planned_margin_amount = planned_revenue - planned_cost
    result.planned = {
        "revenue": planned_revenue, "cost": planned_cost,
        "margin": planned_margin_amount,
        "percent": _percent(planned_margin_amount, planned_revenue),
        "stored_margin": float(project.planned_margin or 0),
        "basis": "PROJECT", "kind": "PROJECT_PLANNED_MARGIN",
    }
    budget = (await session.execute(select(Budget).where(
        Budget.project_id == project.id, Budget.status == "ACTIVE"))).scalars().first()
    if budget is not None:
        b_rev, b_cost = float(budget.planned_revenue or 0), float(budget.planned_cost or 0)
        result.baseline = {
            "revenue": b_rev, "cost": b_cost, "margin": b_rev - b_cost,
            "percent": _percent(b_rev - b_cost, b_rev),
            "name": budget.name, "basis": "BASELINE",
            "kind": "PROJECT_PLANNED_MARGIN",
        }

    # ---- Затраты и выручка: строки проекта (план отдельно, в факт не входит)
    costs = (await session.execute(select(Cost).where(
        Cost.project_id == project.id))).scalars().all()
    revenues = (await session.execute(select(Revenue).where(
        Revenue.project_id == project.id))).scalars().all()

    po_links: dict[str, _POCostLink] = {}
    committed_other = 0.0          # COMMITTED без привязки к заказу (редкий legacy)
    actual_total = 0.0             # Σ всех подтверждённых ACTUAL-затрат
    actual_delivery_linked = 0.0   # из них: принятые поставки, привязанные к заказам
    actual_unlinked_delivery = 0.0 # принятые поставки без привязки к заказу (реальный факт)
    actual_manual = 0.0            # ручные/AI ACTUAL вне заказов (никогда не «покрывают» COMMITTED)
    manual_by_category: dict[str, float] = {}
    linked_by_category: dict[str, float] = {}    # C-8 (GAP-015 кр.3): принятые поставки
    #                                                 с доказанной связью к заказу — тоже
    #                                                 затраты проекта (категория строки)
    committed_other_by_category: dict[str, float] = {}
    planned_cost_rows = 0.0        # PLANNED-строки затрат — только информация

    delivery_cost_rows: list[Cost] = []
    for c in costs:
        amount = float(c.amount or 0)
        if c.status == "PLANNED":
            planned_cost_rows += amount
        elif c.status == "COMMITTED":
            if c.source_type == "PURCHASE_ORDER" and c.source_id:
                link = po_links.setdefault(c.source_id, _POCostLink(category=c.category))
                link.committed += amount
                link.category = c.category or link.category
            else:
                committed_other += amount
                cat = c.category or "OTHER"
                committed_other_by_category[cat] = committed_other_by_category.get(cat, 0.0) + amount
        elif c.status == "ACTUAL":
            actual_total += amount
            if c.source_type == "DELIVERY":
                delivery_cost_rows.append(c)
            else:
                actual_manual += amount
                cat = c.category or "OTHER"
                manual_by_category[cat] = manual_by_category.get(cat, 0.0) + amount

    # ---- Связь поставок с заказами (доказанное происхождение: purchase_order_item_id)
    po_map = await _delivery_item_po_map(
        session, [c.source_id for c in delivery_cost_rows if c.source_id])
    for c in delivery_cost_rows:
        po_id = po_map.get(c.source_id) if c.source_id else None
        if po_id:
            actual_delivery_linked += float(c.amount or 0)
            po_links.setdefault(po_id, _POCostLink()).covered += float(c.amount or 0)
            # C-8 (GAP-015 кр.3): покрытая часть — тоже факт-затрата проекта,
            # иначе Σ категорий не сходится с current_cost (живой кейс: проект
            # с PO-00914 RECEIVED 2000 и поставкой 2400 давал Σ 400 ≠ 2400)
            cat = c.category or "EQUIPMENT"
            linked_by_category[cat] = linked_by_category.get(cat, 0.0) + float(c.amount or 0)
        else:
            actual_unlinked_delivery += float(c.amount or 0)
            cat = c.category or "EQUIPMENT"
            manual_by_category[cat] = manual_by_category.get(cat, 0.0) + float(c.amount or 0)

    # ---- Обязательства: первичные данные заказов проекта (D-10 утверждён владельцем).
    # Перечисление по PO.project_id (первичная связь), сумма — Σ позиций (POSITIONS);
    # заказ без позиций — total как обязательство по документу (DOCUMENT).
    # Заголовок PO и производная Cost-запись НЕ исправляются: расхождение остаётся
    # видимым (PO_TOTAL_MISMATCH с обеими суммами) до контролируемого исправления.
    po_ids = set(po_links.keys())
    primary_pos = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.project_id == project.id))).scalars().all()
    primary_by_id = {po.id: po for po in primary_pos}
    po_ids.update(primary_by_id.keys())
    po_info = await _po_totals_map(session, list(po_ids))

    committed_total = 0.0
    committed_open = 0.0
    open_by_category: dict[str, float] = {}
    coverage: list[dict] = []
    excess_covered = 0.0

    def _resolve_po(po_id: str, category: str, covered: float,
                    cost_row_amount: float | None) -> tuple[float, float, str, dict | None]:
        """Обязательство одного заказа: (committed, open, basis, info).

        basis: POSITIONS (Σ позиций — первичный источник по D-10) | DOCUMENT
        (заказ без позиций) | COST_ROW (legacy: заказ вне первичной связи проекта
        и без позиций, атрибуция только через Cost-строку) | INACTIVE (статус без
        обязательства) | REATTRIBUTED (заказ перепривязан к другому проекту) |
        ORPHAN (заказ удалён, Cost-ссылка осталась).
        """
        info = po_info.get(po_id)
        if info is None:
            return 0.0, 0.0, "ORPHAN", None
        if info.get("status") not in PO_ACTIVE_STATUSES:
            return 0.0, 0.0, "INACTIVE", info
        if po_id not in primary_by_id and info.get("project_id") not in (None, project.id):
            # Заказ перепривязан к другому проекту — Cost-строка этого проекта устарела:
            # обязательство принадлежит новому проекту (двойного счёта нет).
            return 0.0, 0.0, "REATTRIBUTED", info
        items_total = info.get("items_total")
        if items_total is not None:
            return float(items_total), 0.0, "POSITIONS", info
        if cost_row_amount is not None and po_id not in primary_by_id:
            # Заказ вне первичной связи (project_id снят/другой проект), позиций нет:
            # атрибуция обязательства — только документная Cost-строка этого проекта.
            return float(cost_row_amount), 0.0, "COST_ROW", info
        return float(info.get("total") or 0.0), 0.0, "DOCUMENT", info

    async def _emit(po_id: str, category: str, covered: float,
                    committed_amt: float, basis: str, info: dict | None) -> None:
        nonlocal committed_total, committed_open, excess_covered
        open_po = max(committed_amt - covered, 0.0)
        committed_total += committed_amt
        committed_open += open_po
        open_by_category[category] = open_by_category.get(category, 0.0) + open_po
        if covered > committed_amt:
            # C-8: излишек покрытия больше не добавляется в категории вручную —
            # покрытая часть учтена в linked_by_category (Σ = V + max(C−V,0) =
            # max(V,C) — ровно вклад этого заказа в current_cost); прежний хак
            # удваивал излишек и не сходился при ACTIVE-заказе с перекрытием
            excess_covered += covered - committed_amt
        coverage.append({
            "po_id": po_id, "po_number": (info or {}).get("number"), "category": category,
            "committed": round(committed_amt, 2), "covered_by_deliveries": round(covered, 2),
            "open": round(open_po, 2), "committed_basis": basis,
            "po_status": (info or {}).get("status"),
            "po_total": (info or {}).get("total"), "items_total": (info or {}).get("items_total"),
        })

    def _warn_mismatch(info: dict) -> None:
        result.warnings.append({
            "type": "PO_TOTAL_MISMATCH", "po_id": info.get("po_id"),
            "po_number": info.get("number"),
            "po_total": info.get("total"), "items_total": round(info["items_total"], 2),
            "difference": round(info["total"] - info["items_total"], 2),
            "note": "расчётный слой учитывает Σ позиций (D-10 утверждён владельцем); "
                    "сохранённые заголовок и производная Cost-запись не изменяются — "
                    "расхождение видимо до контролируемого исправления данных",
        })

    def _warn_stale(po_id: str, info: dict, cost_row_amount: float,
                    reason: str | None = None) -> None:
        result.warnings.append({
            "type": "STALE_COMMITTED_COST", "po_id": po_id,
            "po_number": info.get("number"), "po_status": info.get("status"),
            "cost_row_amount": round(cost_row_amount, 2),
            "note": (reason or "COMMITTED Cost-строка существует при статусе заказа без "
                    "обязательства") + " — рассинхрон производной записи, канон её не учитывает",
        })

    # a) заказы проекта — первичная связь project_id
    for po in primary_pos:
        link = po_links.get(po.id)
        category = (link.category if link else "EQUIPMENT") or "EQUIPMENT"
        covered = link.covered if link else 0.0
        committed_amt, _open, basis, info = _resolve_po(
            po.id, category, covered, None if link is None else link.committed)
        if basis == "POSITIONS" and abs(info["total"] - info["items_total"]) > 0.01:
            info = dict(info, po_id=po.id)
            _warn_mismatch(info)
        if basis == "INACTIVE" and link is not None and link.committed:
            _warn_stale(po.id, info, link.committed)
        await _emit(po.id, category, covered, committed_amt, basis, info)

    # b) Cost-ссылки на заказы вне первичной связи проекта (legacy/сироты)
    for po_id, link in po_links.items():
        if po_id in primary_by_id:
            continue  # уже учтён по первичным данным
        info = po_info.get(po_id)
        if info is None:
            result.warnings.append({
                "type": "ORPHAN_COMMITTED_COST", "po_id": po_id,
                "cost_row_amount": round(link.committed, 2),
                "note": "COMMITTED Cost-строка без записи заказа (заказ удалён) — "
                        "обязательством не считается, канон её не учитывает",
            })
            await _emit(po_id, link.category, link.covered, 0.0, "ORPHAN", None)
            continue
        committed_amt, _open, basis, info = _resolve_po(
            po_id, link.category, link.covered, link.committed)
        if basis == "POSITIONS" and abs(info["total"] - info["items_total"]) > 0.01:
            info = dict(info, po_id=po_id)
            _warn_mismatch(info)
        if basis in ("INACTIVE", "REATTRIBUTED") and link.committed:
            _warn_stale(po_id, info, link.committed,
                        "заказ перепривязан к другому проекту — Cost-строка "
                        "этого проекта устарела" if basis == "REATTRIBUTED" else None)
        await _emit(po_id, link.category, link.covered, committed_amt, basis, info)

    committed_total += committed_other

    current_cost = actual_total + committed_open + committed_other
    # C-8 (GAP-015 кр.3): Σ категорий СХОДИТСЯ с current_cost по построению —
    # ручные/непривязанные ACTUAL + принятые поставки (covered) + открытые
    # обязательства + legacy COMMITTED вне заказов. Для каждого заказа вклад
    # равен max(covered, committed): covered + max(committed−covered, 0).
    by_category = dict(manual_by_category)
    for cat, amt in linked_by_category.items():
        by_category[cat] = by_category.get(cat, 0.0) + amt
    for cat, open_amt in open_by_category.items():
        by_category[cat] = by_category.get(cat, 0.0) + open_amt
    for cat, amt in committed_other_by_category.items():
        by_category[cat] = by_category.get(cat, 0.0) + amt
    by_category = {cat: round(v, 2) for cat, v in by_category.items() if abs(v) > 1e-9}

    result.cost = {
        "actual_total": round(actual_total, 2),
        "actual_delivery_linked": round(actual_delivery_linked, 2),
        "actual_unlinked_delivery": round(actual_unlinked_delivery, 2),
        "actual_manual": round(actual_manual, 2),
        "committed_total": round(committed_total, 2),
        "committed_open": round(committed_open, 2),
        "committed_other": round(committed_other, 2),
        "current_cost": round(current_cost, 2),
        "planned_cost_rows": round(planned_cost_rows, 2),
        "by_category": by_category,
        "coverage": coverage,
        "kind": "COST_BUCKETS",
        "rule": "CURRENT_COST = ACTUAL(поставки+ручные) + Σmax(committed_PO − покрыто_поставками_PO, 0); "
                "обязательство заказа = Σ позиций (D-10 утверждён; заказ без позиций — total документа); "
                "ручные ACTUAL не покрывают COMMITTED; двойной счёт исключён нетто-схемой; "
                "by_category сходится с current_cost: covered-поставки и legacy COMMITTED "
                "включены в категории (C-8, GAP-015 кр.3)",
    }

    # ---- Выручка: признанная (акты APPROVED) / авансы / прочие поступления
    act_status = await _act_status_map(
        session, [r.source_id for r in revenues if r.source_type == "ACT" and r.source_id])
    revenue_by_id = {r.id: r for r in revenues}
    recognized = prepayments = other_inflows = 0.0
    recorded_total = 0.0
    planned_revenue_rows = 0.0
    for r in revenues:
        amount = float(r.amount or 0)
        if r.status == "PLANNED":
            planned_revenue_rows += amount
        elif r.status == "ACTUAL":
            recorded_total += amount
            if r.source_type == "CORRECTION":
                # D-7: сторнирование уменьшает бакет ИСХОДНОЙ записи (ссылка source_id),
                # а не «прочие поступления» — иначе корректировка аванса изменила бы
                # чужой бакет. Пишется только со ссылкой (гарды generic API).
                original = revenue_by_id.get(r.source_id) if r.source_id else None
                if original is None:
                    other_inflows += amount
                    result.warnings.append({
                        "type": "REVENUE_CORRECTION_ORPHAN", "revenue_id": r.id,
                        "original_id": r.source_id, "amount": amount,
                        "note": "сторнирование без исходной строки выручки — учтено в "
                                "прочих поступлениях; проверьте первичные данные",
                    })
                elif original.source_type == "CONTRACT":
                    prepayments += amount
                else:
                    other_inflows += amount
            elif r.source_type == "ACT":
                if act_status.get(r.source_id) == "APPROVED":
                    recognized += amount
                else:
                    # акт отсутствует/не APPROVED — признание недоказано, значение не
                    # маркируется подтверждённым (данные не теряются — бакет other)
                    other_inflows += amount
                    result.warnings.append({
                        "type": "REVENUE_UNPROVEN", "revenue_id": r.id,
                        "act_id": r.source_id, "amount": amount,
                        "note": "ACT-выручка без APPROVED-акта не признаётся (канон §4.4)",
                    })
            elif r.source_type == "CONTRACT":
                prepayments += amount  # поступления по договору (авансы) — НЕ выручка
            else:
                other_inflows += amount

    result.revenue = {
        "recognized": round(recognized, 2),
        "prepayments": round(prepayments, 2),
        "other_inflows": round(other_inflows, 2),
        "recorded_total": round(recorded_total, 2),
        "planned_revenue_rows": round(planned_revenue_rows, 2),
        "kind": "REVENUE_BUCKETS",
        "recognition_rule": "Revenue(source_type=ACT, акт status=APPROVED); "
                            "CONTRACT-поступления = авансы, не признанная выручка; "
                            "CORRECTION-сторнирование уменьшает бакет исходной записи (D-7)",
    }

    # ---- Маржи: план / факт / текущая / прогноз — каждая со своим kind
    actual_margin = recognized - actual_total
    current_margin = recognized - current_cost
    complete_actual = recognized > 0
    if prepayments > 0:
        result.warnings.append({
            "type": "PREPAYMENTS_EXCLUDED", "amount": round(prepayments, 2),
            "note": "поступления по договору (авансы) не включены в признанную выручку "
                    "(канон §4.4); учтены отдельным бакетом",
        })

    # Прогноз: базис — бюджет (ACTIVE), иначе план сделки; остаток «незаказанного» —
    # оценка (не факт), при превышении базиса остаток = 0 (прогноз по факту+обязательствам)
    basis = result.baseline if result.baseline else result.planned
    basis_label = "BASELINE" if result.baseline else "PLANNED"
    basis_revenue = float(basis["revenue"])
    basis_cost = float(basis["cost"])
    forecast_remaining = max(basis_cost - current_cost, 0.0)
    forecast_cost = current_cost + forecast_remaining
    forecast_margin = basis_revenue - forecast_cost
    forecast_complete = basis_revenue > 0
    if current_cost > basis_cost:
        result.warnings.append({
            "type": "FORECAST_OVER_BASIS",
            "current_cost": round(current_cost, 2), "basis_cost": round(basis_cost, 2),
            "note": "факт + незакрытые обязательства превышают базис затрат прогноза; "
                    "незаказанный остаток не оценивался (данных нет)",
        })
        forecast_complete = False

    result.margins = {
        "planned": {"amount": round(planned_margin_amount, 2),
                    "percent": _percent(planned_margin_amount, planned_revenue),
                    "kind": "PROJECT_PLANNED_MARGIN"},
        "actual": {"amount": round(actual_margin, 2),
                   "percent": _percent(actual_margin, recognized),
                   "complete": complete_actual,
                   "kind": "PROJECT_ACTUAL_MARGIN"},
        "current": {"amount": round(current_margin, 2),
                    "percent": _percent(current_margin, recognized),
                    "kind": "PROJECT_CURRENT_MARGIN"},
        "forecast": {"amount": round(forecast_margin, 2),
                     "percent": _percent(forecast_margin, basis_revenue),
                     "complete": forecast_complete,
                     "revenue_basis": basis_label,
                     "forecast_cost": round(forecast_cost, 2),
                     "remaining_not_ordered_estimate": round(forecast_remaining, 2),
                     "kind": "PROJECT_FORECAST_MARGIN"},
    }
    return result


async def compute_projects_financials(session: AsyncSession, projects: list[Project]) -> dict[str, CanonResult]:
    """Канонический расчёт для списка проектов (портфельные экраны).

    Пилотный масштаб: по циклу на проект (запросы точечные). Batch-оптимизация —
    только при доказанной необходимости (не смешивать с текущей задачей).
    """
    out: dict[str, CanonResult] = {}
    for project in projects:
        canon = await compute_project_financials(session, project.id, project=project)
        if canon is not None:
            out[project.id] = canon
    return out


def has_financial_facts(canon: CanonResult) -> bool:
    """Есть ли вообще факты (Cost/Revenue-записи) — для честного PLANNED-режима."""
    c, r = canon.cost, canon.revenue
    return bool(c.get("actual_total") or c.get("committed_total")
                or r.get("recorded_total"))
