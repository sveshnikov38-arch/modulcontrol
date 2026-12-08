"""Finance API: бюджет, расходы, выручка, маржа, waterfall (ТЗ 5.33, 44-45 ч.2).

С Task 32: затраты/поступления возвращают источник (source_label — «Договор 07-ПО/2026»,
«Заказ PO-…», «Акт ACT-…») и есть GET /projects/{id}/deal-link — привязка проекта
к сделке (КП → договор) прямо из раздела «Финансы» (гэп E2E-прогона Task 31:
логи в UI были без привязки к КП/договору).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok
from app.core.errors import NotFound
from app.domain.finance import margin_waterfall
from app.models.execution import Act
from app.models.finance import Budget, Cost, Revenue
from app.models.procurement import PurchaseOrder
from app.models.projects import Contract, Project
from app.models.quotes import Quote
from app.models.supply import Delivery

router = APIRouter()


async def _project_or_404(session: AsyncSession, auth: AuthContext, project_id: str) -> Project:
    p = (await session.execute(select(Project).where(
        Project.id == project_id, Project.organization_id == auth.organization_id))).scalars().first()
    if not p:
        raise NotFound("Проект не найден")
    return p


async def _resolve_source_labels(session: AsyncSession, org_id: str,
                                 refs: list[tuple[str, str]]) -> dict[str, str]:
    """(source_type, source_id)* → {"{type}:{id}": "Заказ PO-…"} — батчами по типу.

    Неизвестные/удалённые источники не ломают ответ — просто остаются без label.
    """
    out: dict[str, str] = {}
    by_type: dict[str, list[str]] = {}
    for stype, sid in refs:
        if stype and sid:
            by_type.setdefault(stype, []).append(sid)
    # W3/W17-FINAL: Cost(source_type=DELIVERY) канонически привязан к ПОЗИЦИИ
    # поставки (delivery_items.id — идемпотентность per-item в
    # finance_service.sync_actual_costs). Подпись резолвится через
    # item→delivery: «Поставка <номер>» по-прежнему ссылается на первичную
    # запись поставки. Прямые DELIVERY-id тоже резолвятся (совместимость).
    from app.models.supply import DeliveryItem
    delivery_refs = set(by_type.get("DELIVERY", []))
    if delivery_refs:
        item_map = dict((await session.execute(
            select(DeliveryItem.id, DeliveryItem.delivery_id).where(
                DeliveryItem.id.in_(delivery_refs)))).all())
        delivery_ids = set(item_map.values())
        if delivery_ids:
            drows = (await session.execute(
                select(Delivery.id, Delivery.number).where(
                    Delivery.id.in_(delivery_ids),
                    Delivery.organization_id == org_id))).all()
            dnum = {did: num for did, num in drows if num}
            for _item_id, _dlv_id in item_map.items():
                num = dnum.get(_dlv_id)
                if num:
                    out[f"DELIVERY:{_item_id}"] = f"Поставка {num}"
        direct_ids = delivery_refs - set(item_map)
        if direct_ids:
            drows = (await session.execute(
                select(Delivery.id, Delivery.number).where(
                    Delivery.id.in_(direct_ids),
                    Delivery.organization_id == org_id))).all()
            for _id, number in drows:
                if number:
                    out[f"DELIVERY:{_id}"] = f"Поставка {number}"

    loaders = [
        ("PURCHASE_ORDER", PurchaseOrder, "Заказ"),
        ("ACT", Act, "Акт"),
        ("CONTRACT", Contract, "Договор"),
        ("QUOTE", Quote, "КП"),
    ]
    for stype, model, prefix in loaders:
        ids = set(by_type.get(stype, []))
        if not ids or not hasattr(model, "id"):
            continue
        # P0 INTEGRITY HARDENING: подписи источников только СВОЕЙ организации —
        # числа чужих заказов/актов/договоров не раскрываются (ТЗ 13.50)
        rows = (await session.execute(select(model.id, model.number).where(
            model.id.in_(ids),
            getattr(model, "organization_id") == org_id))).all()
        for _id, number in rows:
            if number:
                out[f"{stype}:{_id}"] = f"{prefix} {number}"
    return out


def _wf(step) -> dict:
    return {"label": step.label, "amount": float(step.amount), "kind": step.kind}


def _wf_step_category(label: str) -> str | None:
    """Лейбл шага waterfall → каноническая категория затрат (для источников)."""
    return {
        "Закупка оборудования": "EQUIPMENT",
        "Логистика": "LOGISTICS",
        "Работы и персонал": "LABOR",
        "Доп. расходы": "OTHER",
        "Неустойки": "PENALTY",
    }.get(label)


async def _actual_cost_sources(session: AsyncSession, org_id: str, project_id: str) -> list[dict]:
    """Источники слагаемых затрат проекта с честной подписью (C-8, ТЗ 15/10.84).

    ACTUAL-строки: DELIVERY — производная строка приёмки (source_id =
    delivery_item.id → номер поставки); остальные — сами строки (description)
    (канон: любой ACTUAL вне DELIVERY = ручной). COMMITTED вне заказов
    (source_type ≠ PURCHASE_ORDER) — legacy-обязательства, тоже показываются.
    Подписи только СВОЕЙ организации (ТЗ 13.50); источник без подписи не ломает
    ответ. Совпадает с бакетами канона: Σ ACTUAL-строк = actual_total.
    """
    rows = (await session.execute(select(Cost).where(
        Cost.project_id == project_id,
        Cost.status.in_(["ACTUAL", "COMMITTED"])))).scalars().all()
    # Номера поставок для DELIVERY-строк (source_id = delivery_item.id)
    item_ids = [c.source_id for c in rows if c.status == "ACTUAL"
                and c.source_type == "DELIVERY" and c.source_id]
    delivery_numbers: dict[str, str] = {}
    if item_ids:
        from app.models.supply import Delivery, DeliveryItem

        pairs = (await session.execute(
            select(DeliveryItem.id, Delivery.number)
            .join(Delivery, Delivery.id == DeliveryItem.delivery_id)
            .where(DeliveryItem.id.in_(item_ids),
                   Delivery.organization_id == org_id))).all()
        delivery_numbers = {i: n for i, n in pairs if n}
    out: list[dict] = []
    for c in rows:
        if c.status == "COMMITTED":
            if c.source_type == "PURCHASE_ORDER":
                continue  # обязательства заказов приходят из canon.coverage (первичные данные)
            label = (c.description or "").strip() or None
        elif c.source_type == "DELIVERY":
            label = f"Поставка {delivery_numbers.get(c.source_id or '')}" if (
                c.source_id and c.source_id in delivery_numbers) else None
        else:
            label = (c.description or "").strip() or None
        out.append({
            "source_type": c.source_type, "source_id": c.source_id or c.id,
            "category": c.category or "OTHER", "amount": float(c.amount or 0),
            "status": c.status, "label": label,
        })
    return out


@router.get("/finance/portfolio")
async def finance_portfolio(session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Wave-3 направление A (кр.1-кр.5): портфельная финансовая сводка организации.

    Каждая строка — канонический расчёт одного проекта (finance_canon.
    compute_project_financials — ЕДИНСТВЕННАЯ точка расчёта, как в
    /projects/{id}/finance-summary): четыре состояния РАЗДЕЛЬНО
    (planned/committed/actual/forecast + current), без смешивания.
    has_facts — честная пометка наличия фактических данных (ACTUAL-затраты или
    признанная выручка); projects.actual_* deprecated-cache источником НЕ является.
    Tenant isolation: только проекты своей организации. RBAC: finance.read.
    """
    auth.require("finance.read")
    from app.services.finance_canon import compute_project_financials

    projects = (await session.execute(
        select(Project).where(Project.organization_id == auth.organization_id)
        .order_by(Project.created_at))).scalars().all()
    rows: list[dict] = []
    without_facts: list[str] = []
    for project in projects:
        canon = await compute_project_financials(session, project.id, project=project)
        if canon is None:
            rows.append({
                "project": {"id": project.id, "number": project.number,
                            "name": project.name, "status": project.status},
                "planned": {"revenue": 0.0, "cost": 0.0, "margin": 0.0, "percent": 0.0},
                "baseline": None, "committed": {"total": 0.0, "open": 0.0},
                "actual": {"cost": 0.0, "revenue": 0.0, "margin": 0.0, "percent": 0.0},
                "current": {"cost": 0.0, "revenue": 0.0, "margin": 0.0, "percent": 0.0},
                "forecast": {"amount": 0.0, "percent": 0.0, "complete": False,
                             "revenue_basis": "PLANNED"},
                "has_facts": False,
            })
            without_facts.append(project.number or project.id)
            continue
        rev, cost, mg = canon.revenue, canon.cost, canon.margins
        actual_cost = float(cost.get("actual_total") or 0)
        recognized = float(rev.get("recognized") or 0)
        has_facts = actual_cost > 0 or recognized > 0
        baseline = dict(canon.baseline) if canon.baseline else None
        if baseline is not None:
            baseline = {"revenue": baseline.get("revenue"), "cost": baseline.get("cost"),
                        "margin": baseline.get("margin"), "source": "BASELINE"}
        row = {
            "project": {"id": project.id, "number": project.number,
                        "name": project.name, "status": project.status},
            "planned": {"revenue": canon.planned.get("revenue"),
                        "cost": canon.planned.get("cost"),
                        "margin": canon.planned.get("margin"),
                        "percent": canon.planned.get("percent")},
            "baseline": baseline,
            "committed": {"total": cost.get("committed_total"),
                          "open": cost.get("committed_open")},
            "actual": {"cost": cost.get("actual_total"), "revenue": recognized,
                       "margin": mg["actual"].get("amount"),
                       "percent": mg["actual"].get("percent")},
            "current": {"cost": cost.get("current_cost"), "revenue": recognized,
                        "margin": mg["current"].get("amount"),
                        "percent": mg["current"].get("percent")},
            "forecast": {"amount": mg["forecast"].get("amount"),
                         "percent": mg["forecast"].get("percent"),
                         "complete": mg["forecast"].get("complete"),
                         "revenue_basis": mg["forecast"].get("revenue_basis")},
            "has_facts": has_facts,
            "warnings": list(canon.warnings or []),
        }
        if not has_facts:
            without_facts.append(project.number or project.id)
        rows.append(row)
    with_facts = len(rows) - len(without_facts)
    totals = {"projects_total": len(rows), "projects_with_facts": with_facts,
              "projects_without_facts": len(without_facts)}
    note = ""
    if without_facts:
        note = ("Проекты без фактических данных (has_facts=false): "
                + ", ".join(without_facts[:20])
                + (" …" if len(without_facts) > 20 else ""))
    methodology = {
        "planned": "План сделки (PROJECT_PLANNED_MARGIN): бюджет/сделка до исполнения",
        "committed": "Обязательства: заказы поставщикам; open — незакрытая часть "
                     "(нетто по принятым поставкам)",
        "actual": "Факты: ACTUAL-затраты + признанная выручка (акты APPROVED); "
                  "обязательства и авансы в факты не смешиваются",
        "current": "Текущая каноническая оценка (PROJECT_CURRENT_MARGIN): "
                   "факт + незакрытые обязательства",
        "forecast": "Прогноз поверх базиса (BASELINE при ACTIVE-бюджете, иначе "
                    "PLANNED): незаказанный остаток — оценка, never ACTUAL",
    }
    return ok({"rows": rows, "totals": totals,
               "methodology": methodology, "note": note})


@router.get("/projects/{project_id}/budget")
async def project_budget(project_id: str, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    auth.require("finance.read")
    await _project_or_404(session, auth, project_id)
    budgets = (await session.execute(select(Budget).where(
        Budget.project_id == project_id).order_by(Budget.created_at.desc()))).scalars().all()
    return ok([{"id": b.id, "name": b.name, "planned_revenue": b.planned_revenue,
                "planned_cost": b.planned_cost, "planned_margin": b.planned_margin,
                "currency": b.currency, "status": b.status} for b in budgets])


@router.get("/projects/{project_id}/costs")
async def project_costs(project_id: str, session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    auth.require("finance.read")
    await _project_or_404(session, auth, project_id)
    rows = (await session.execute(select(Cost).where(Cost.project_id == project_id)
                                  .order_by(Cost.date.desc()))).scalars().all()
    labels = await _resolve_source_labels(
        session, auth.organization_id,
        [(c.source_type, c.source_id) for c in rows])
    return ok([{ "id": c.id, "category": c.category, "amount": c.amount, "currency": c.currency,
                "status": c.status, "date": c.date, "source_type": c.source_type,
                "source_id": c.source_id,
                "source_label": labels.get(f"{c.source_type}:{c.source_id}"),
                "description": c.description} for c in rows])


@router.get("/projects/{project_id}/revenues")
async def project_revenues(project_id: str, session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    auth.require("finance.read")
    await _project_or_404(session, auth, project_id)
    rows = (await session.execute(select(Revenue).where(Revenue.project_id == project_id)
                                  .order_by(Revenue.date.desc()))).scalars().all()
    labels = await _resolve_source_labels(
        session, auth.organization_id,
        [(r.source_type, r.source_id) for r in rows])
    return ok([{ "id": r.id, "amount": r.amount, "currency": r.currency, "status": r.status,
                "date": r.date, "description": r.description,
                "source_type": r.source_type, "source_id": r.source_id,
                "source_label": labels.get(f"{r.source_type}:{r.source_id}")} for r in rows])


@router.get("/projects/{project_id}/finance-summary")
async def project_finance_summary(project_id: str, session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """P1-4: финансовая сводка с разделённой семантикой PLANNED/BASELINE/COMMITTED/
    ACTUAL/CURRENT/VARIANCE из авторитетных источников (Cost/Revenue/Budget/Project).

    PROJECTED живёт в Change Impact и никогда не смешивается с ACTUAL.
    projects.actual_* источником истины не является (deprecated cache).
    """
    auth.require("finance.read")
    await _project_or_404(session, auth, project_id)
    from app.services.finance_service import build_financial_summary

    return ok(await build_financial_summary(session, project_id, auth.organization_id))


@router.get("/projects/{project_id}/deal-link")
async def project_deal_link(project_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Привязка проекта к сделке: КП → договор (для раздела «Финансы», ТЗ 4.20)."""
    auth.require("finance.read")
    project = await _project_or_404(session, auth, project_id)
    quote = contract = None
    if project.quote_id:
        q = (await session.execute(select(Quote).where(Quote.id == project.quote_id))).scalars().first()
        if q:
            quote = {"id": q.id, "number": q.number, "status": q.status,
                     "total": float(q.total or 0), "currency": q.currency}
    if project.contract_id:
        c = (await session.execute(select(Contract).where(
            Contract.id == project.contract_id))).scalars().first()
        if c:
            contract = {"id": c.id, "number": c.number, "name": c.name, "status": c.status,
                        "value": float(c.contract_value or 0), "currency": c.currency}
    return ok({"project": {"id": project.id, "number": project.number, "status": project.status},
               "quote": quote, "contract": contract})


@router.get("/projects/{project_id}/margin")
async def project_margin(project_id: str, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Margin + расчёт trace: пользователь видит не только результат (ТЗ 10.84).

    ФИНАНСОВЫЙ КАНОН (единая точка — finance_canon.compute_project_financials):
    revenue = признанная выручка (акты APPROVED; авансы НЕ признаются выручкой —
    они в бакете prepayments); cost = факт-затраты + незакрытая часть заказов
    (НЕТТО по связи поставка→позиция заказа); ручные ACTUAL-затраты вне заказов
    не теряются и не «покрывают» COMMITTED (аудит 82 000 ₽).
    """
    auth.require("finance.read")
    await _project_or_404(session, auth, project_id)
    from app.services.finance_canon import compute_project_financials

    canon = await compute_project_financials(session, project_id)
    rev, cost, mg = canon.revenue, canon.cost, canon.margins
    margin = mg["current"]["amount"]
    return ok({
        "revenue": rev["recognized"], "cost": cost["current_cost"], "margin": margin,
        "margin_percent": mg["current"]["percent"],
        "costs_by_category": cost["by_category"],
        "committed": cost["committed_total"],
        "actual_cost": cost["actual_total"],
        "committed_open": cost["committed_open"],
        "kind": "PROJECT_CURRENT_MARGIN",
        "semantics": "канон: выручка=признанная (акты APPROVED); авансы — не выручка; "
                     "затраты=факт + незакрытая часть заказов (нетто по поставкам); "
                     "ручные ACTUAL не теряются (см. FINANCIAL_TRUTH_AUDIT §5)",
        "revenue_breakdown": {"recognized": rev["recognized"], "prepayments": rev["prepayments"],
                              "other_inflows": rev["other_inflows"],
                              "recorded_total": rev["recorded_total"]},
        "actual_margin": {"amount": mg["actual"]["amount"], "percent": mg["actual"]["percent"],
                          "kind": "PROJECT_ACTUAL_MARGIN"},
        "forecast_margin": {"amount": mg["forecast"]["amount"], "percent": mg["forecast"]["percent"],
                            "complete": mg["forecast"]["complete"],
                            "revenue_basis": mg["forecast"]["revenue_basis"],
                            "kind": "PROJECT_FORECAST_MARGIN"},
        "warnings": canon.warnings,
    })


@router.get("/projects/{project_id}/margin-waterfall")
async def project_waterfall(project_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Margin Waterfall: где исчезла прибыль (ТЗ 45 ч.2, 6.31).

    ФИНАНСОВЫЙ КАНОН: затраты — канонические (факт + незакрытая часть заказов,
    нетто по поставкам: принятая часть заказа не удваивается); базис — плановая
    выручка, итог честно назван «Маржа (плановая база)», а не «Фактическая маржа»
    (устранена подмена факта планом — аудит F-04).

    C-8 (GAP-015, REQ-068/212): каждый шаг несёт источники слагаемых
    (sources[]: source_type/source_id/label/amount/status ACTUAL|COMMITTED),
    маркировку состава (composition) и на итоговом шаге — контроль сходимости
    Σ шагов = current_cost (кр.2/кр.3/кр.4). Форма ответа — список, поля
    добавлены аддитивно (существующие потребители не ломаются).
    """
    auth.require("finance.read")
    project = await _project_or_404(session, auth, project_id)
    from app.services.finance_canon import compute_project_financials

    canon = await compute_project_financials(session, project_id, project=project)
    by_cat = canon.cost["by_category"]
    contract_value = float(project.planned_revenue or 0)
    # Канонические категории шагов; прочие категории канона честно попадают
    # в «Доп. расходы» — иначе Σ шагов ≠ current_cost (кр.3 сходимости)
    canonical = {"EQUIPMENT", "LOGISTICS", "LABOR", "OTHER", "SUBCONTRACT", "PENALTY"}
    extra_other = sum(v for k, v in by_cat.items() if k not in canonical)
    steps = margin_waterfall(
        contract_value,
        equipment_cost=by_cat.get("EQUIPMENT", 0),
        logistics=by_cat.get("LOGISTICS", 0),
        labor=by_cat.get("LABOR", 0),
        other=by_cat.get("OTHER", 0) + by_cat.get("SUBCONTRACT", 0) + extra_other,
        penalties=by_cat.get("PENALTY", 0),
    )
    out = [_wf(s) for s in steps]

    # ---- Источники слагаемых (C-8): ACTUAL-строки + открытые обязательства PO
    actual_sources = await _actual_cost_sources(session, auth.organization_id, project.id)
    def _map_cat(cat: str) -> str:
        return cat if cat in canonical else "OTHER"

    sources_by_cat: dict[str, list[dict]] = {}
    for s in actual_sources:
        sources_by_cat.setdefault(_map_cat(s["category"]), []).append(s)
    for cov in canon.cost.get("coverage", []):
        open_amt = float(cov.get("open") or 0)
        if abs(open_amt) < 1e-9:
            continue
        sources_by_cat.setdefault(_map_cat(cov.get("category") or "EQUIPMENT"), []).append({
            "source_type": "PURCHASE_ORDER", "source_id": cov.get("po_id"),
            "category": cov.get("category") or "EQUIPMENT", "amount": open_amt,
            "status": "COMMITTED", "label": (f"Заказ {cov['po_number']}" if cov.get("po_number") else None),
            "committed_basis": cov.get("committed_basis"),
        })

    steps_sum = 0.0
    for step in out:
        if step["kind"] == "cost":
            steps_sum += float(step["amount"])
            cat = _wf_step_category(step["label"])
            srcs = sorted(sources_by_cat.get(cat, []), key=lambda x: -x["amount"]) if cat else []
            for s in srcs:
                s.pop("category", None)  # категория шага уже контекст
            step["sources"] = srcs
            actual_sum = round(sum(s["amount"] for s in srcs if s["status"] == "ACTUAL"), 2)
            committed_sum = round(sum(s["amount"] for s in srcs if s["status"] == "COMMITTED"), 2)
            step["composition"] = {"ACTUAL": actual_sum, "COMMITTED": committed_sum}
            step["value_kind"] = ("FACT" if committed_sum < 0.01 and actual_sum > 0.01
                                  else ("COMMITTED" if actual_sum < 0.01 and committed_sum > 0.01
                                        else "MIXED"))
    # аддитивно: явный базис и kind итогового шага + контроль сходимости (кр.2/кр.3)
    current_cost = float(canon.cost["current_cost"])
    for step in out:
        if step["kind"] == "result":
            step["basis"] = "PLANNED_REVENUE"
            step["kind"] = "PROJECT_FORECAST_MARGIN"
            step["current_cost"] = current_cost
            step["steps_sum"] = round(steps_sum, 2)
            step["converges"] = abs(steps_sum - current_cost) < 0.01 and (
                abs(contract_value - steps_sum - float(step["amount"])) < 0.01)
            if not step["converges"]:
                step["convergence_note"] = (
                    "Σ шагов не сходится с каноническими затратами — "
                    "сообщите администратору; исходные данные не изменены")
    return ok(out)
