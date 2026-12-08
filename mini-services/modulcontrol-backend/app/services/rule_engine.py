"""Rule Engine runtime: факты, бизнес-календарь, прогон правил и исполнение действий.

Закрывает гэпы ТЗ PART 10 (10.57-10.58, 10.67-10.68, 10.74-10.76, 10.82-10.86):
- build_facts() — факты по сущности для Condition Engine (10.7);
- next_working_day()/working_days_between() — бизнес-календарь (10.76):
  пн-пт рабочие, записи BusinessCalendarDay переопределяют день;
- run_rules_for_entity() — прогон org-правил (BusinessRule, ACTIVE/DRY_RUN) +
  builtin-системных правил с записью RuleExecution (10.85) и исполнением
  действий CREATE_ISSUE/CREATE_APPROVAL/CREATE_TASK/CREATE_RISK/ESCALATE/
  SEND_NOTIFICATION/BLOCK_ACTION/CHANGE_STATUS/ASSIGN_USER/
  REQUEST_CLARIFICATION/RECALCULATE (10.10);
- дедупликация повторных действий (issues — fingerprint issue_service,
  согласования — активный PENDING, задачи/риски — открытая запись по
  (rule_id, entity_id), эскалации — дедуп уведомлений 24ч).

Модуль не коммитит сессию — транзакцию контролирует вызывающая сторона
(process_outbox / scheduler / API endpoint).
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import notify
from app.domain import workflows
from app.events.subscribers import _notify_many, _users_with_role
from app.models.commercial import ClarificationRequest, Client, Requirement, Rfq
from app.models.equipment import Equipment
from app.models.finance import ApprovalRequest, ApprovalStep, Issue, Risk
from app.models.execution import Task, WorkPackage
from app.models.integrations import Notification
from app.models.projects import ChangeRequest, Contract, Project, Specification
from app.models.procurement import ProcurementRequest, ProcurementRequestItem, SupplierQuote
from app.models.quotes import Quote
from app.models.supply import Delivery, DeliveryItem
from app.models.system import AuditLog, BusinessCalendarDay, BusinessRule, RuleExecution

logger = logging.getLogger("modulcontrol.rule_engine")

# Дедуп эскалаций/уведомлений: планировщик и события не должны спамить (ТЗ 10.75)
ESCALATION_DEDUP_HOURS = 24
RULE_ENTITY_TYPES = ("quote", "project", "rfq", "contract", "delivery", "supplier_quote")
_WEEKEND = {5, 6}  # сб/вс — рабочие, если календарь не говорит иное


def _f(v: Any) -> float | None:
    """Decimal/число → float (JSON-безопасно)."""
    if v is None:
        return None
    if isinstance(v, Decimal):
        return float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _iso(v: Any) -> str | None:
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v if isinstance(v, str) else None


def _days_between(a: date | datetime | None, b: date | datetime | None) -> int | None:
    """(a - b) в днях; None, если не хватает даты."""
    if a is None or b is None:
        return None
    da = a.date() if isinstance(a, datetime) else a
    db_ = b.date() if isinstance(b, datetime) else b
    return (da - db_).days


async def _client_name(session: AsyncSession, organization_id: str, client_id: str | None) -> str | None:
    if not client_id:
        return None
    return (await session.execute(
        select(Client.name).where(Client.id == client_id, Client.organization_id == organization_id)
    )).scalar_one_or_none()


# ---------------------------------------------------------------- Business calendar (ТЗ 10.76)

async def _calendar_overrides(session: AsyncSession, organization_id: str,
                              start: date, end: date) -> dict[date, bool]:
    rows = (await session.execute(select(BusinessCalendarDay).where(
        BusinessCalendarDay.organization_id == organization_id,
        BusinessCalendarDay.date >= start,
        BusinessCalendarDay.date <= end))).scalars().all()
    return {r.date: bool(r.is_working_day) for r in rows}


async def is_working_day(session: AsyncSession, organization_id: str, d: date) -> bool:
    """Рабочий день: запись календаря главнее; иначе пн-пт (ТЗ 10.76)."""
    override = await _calendar_overrides(session, organization_id, d, d)
    if d in override:
        return override[d]
    return d.weekday() not in _WEEKEND


async def next_working_day(session: AsyncSession, organization_id: str, d: date,
                           max_lookahead_days: int = 366) -> date | None:
    """Первый рабочий день начиная с d (используется для due_date авто-задач)."""
    if not d:
        return None
    end = d + timedelta(days=max_lookahead_days)
    overrides = await _calendar_overrides(session, organization_id, d, end)
    cur = d
    for _ in range(max_lookahead_days + 1):
        if cur in overrides:
            if overrides[cur]:
                return cur
        elif cur.weekday() not in _WEEKEND:
            return cur
        cur += timedelta(days=1)
    return None


async def working_days_between(session: AsyncSession, organization_id: str,
                               a: date, b: date) -> int:
    """Число рабочих дней в диапазоне включительно (a > b — диапазон разворачивается)."""
    if a is None or b is None:
        return 0
    if a > b:
        a, b = b, a
    overrides = await _calendar_overrides(session, organization_id, a, b)
    count, cur = 0, a
    while cur <= b:
        if cur in overrides:
            count += 1 if overrides[cur] else 0
        elif cur.weekday() not in _WEEKEND:
            count += 1
        cur += timedelta(days=1)
    return count


# ---------------------------------------------------------------- Facts (ТЗ 10.7, 10.83-10.84)

async def _quote_facts(session: AsyncSession, organization_id: str, entity_id: str) -> dict | None:
    q = (await session.execute(select(Quote).where(
        Quote.id == entity_id, Quote.organization_id == organization_id))).scalars().first()
    if not q:
        return None
    today = datetime.now(timezone.utc).date()
    return {
        "id": q.id, "number": q.number, "title": q.title, "status": q.status,
        "currency": q.currency, "client_id": q.client_id,
        "client_name": await _client_name(session, organization_id, q.client_id),
        "rfq_id": q.rfq_id, "owner_user_id": q.owner_user_id,
        "subtotal": _f(q.subtotal), "discount": _f(q.discount), "cost": _f(q.cost),
        "margin": _f(q.margin), "margin_percent": _f(q.margin_percent),
        "total": _f(q.total), "amount": _f(q.total),
        "valid_until": _iso(q.valid_until),
        "days_to_valid_until": _days_between(q.valid_until, today),
        "expired": bool(q.valid_until and q.valid_until < today),
        "created_at": _iso(q.created_at),
    }


async def _project_facts(session: AsyncSession, organization_id: str, entity_id: str) -> dict | None:
    p = (await session.execute(select(Project).where(
        Project.id == entity_id, Project.organization_id == organization_id))).scalars().first()
    if not p:
        return None
    today = datetime.now(timezone.utc).date()
    # ФИНАНСОВЫЙ КАНОН: факты и перерасход — из единого слоя (finance_canon).
    # overrun = незакрытая часть обязательств + факт против базиса затрат
    # (бюджет ACTIVE, иначе план сделки); наивная сумма COMMITTED+ACTUAL
    # давала ложный overrun после приёмок (двойной счёт) — устранено нетто-схемой.
    from app.services.finance_canon import compute_project_financials

    canon = await compute_project_financials(session, p.id, project=p)
    canon_cost, canon_rev = canon.cost, canon.revenue
    actual_cost = canon_cost["actual_total"]
    actual_revenue = canon_rev["recognized"]
    current_cost = canon_cost["current_cost"]
    planned_cost = _f(p.planned_cost) or 0.0
    overrun_basis = canon.baseline["cost"] if canon.baseline else planned_cost
    overrun = bool(overrun_basis > 0 and current_cost > overrun_basis)
    avg_progress = (await session.execute(
        select(func.avg(WorkPackage.progress_percent)).where(WorkPackage.project_id == p.id)
    )).scalar()
    completion: float | None = _f(avg_progress)
    if completion is None:
        planned_revenue = _f(p.planned_revenue) or 0.0
        completion = min(100.0, actual_revenue / planned_revenue * 100) if planned_revenue > 0 else 0.0
    # W15-A1 (R-10-034, ТЗ 10.34): факты непокрытой потребности (net_need) — тот же
    # слой, что Demand Coverage; флаг активации net_need-правила — из конфигурации org.
    # W15-A2 (R-10-051): строки coverage собираются ОДИН раз — net_need и критичные
    # поставки (critical_equipment_not_delivered) считают одни и те же строки.
    from app.services import procurement_rules_service as _proc_rules
    from app.services.demand_service import build_demand_coverage

    demand_rows = await build_demand_coverage(session, project_id=p.id,
                                              organization_id=organization_id)
    net_need_facts = await _proc_rules.compute_project_net_need_facts(
        session, organization_id, p, rows=demand_rows)
    days_to_deadline = _days_between(p.planned_end_date, today)
    critical_facts = await _critical_delivery_facts(
        session, organization_id, p, demand_rows, days_to_deadline)
    return {
        "id": p.id, "number": p.number, "name": p.name, "status": p.status,
        "health_status": p.health_status, "currency": p.currency,
        "client_id": p.client_id,
        "client_name": await _client_name(session, organization_id, p.client_id),
        "project_manager_id": p.project_manager_id,
        "planned_revenue": _f(p.planned_revenue), "planned_cost": _f(p.planned_cost),
        "planned_margin": _f(p.planned_margin),
        # КАНОН: фактические значения из finance_canon (признанная выручка,
        # подтверждённые затраты); margin — текущая оценка (факт + незакрытые обязательства)
        "actual_revenue": actual_revenue, "actual_cost": actual_cost,
        "actual_margin": canon.margins["actual"]["amount"],
        "current_cost": current_cost,
        "budget_overrun": overrun,
        # база процента = каноническая текущая стоимость (факт + незакрытая часть заказов)
        "budget_overrun_percent": round((current_cost - overrun_basis) / overrun_basis * 100, 2) if overrun else 0.0,
        "completion_percent": round(completion or 0.0, 1),
        "planned_start_date": _iso(p.planned_start_date), "planned_end_date": _iso(p.planned_end_date),
        "days_to_deadline": days_to_deadline,
        "overdue": bool(p.planned_end_date and p.planned_end_date < today),
        # W15-A2 (R-10-071, ТЗ 10.71): прогнозная маржа проекта =
        # (planned_revenue − current_cost) / planned_revenue · 100; оба слагаемых —
        # существующие агрегаты (план сделки и каноническая текущая стоимость).
        # planned_revenue <= 0 / отсутствует → факт None (правило молчит, не выдумываем).
        "forecast_margin_percent": (
            round((planned_revenue_val - current_cost) / planned_revenue_val * 100, 2)
            if (planned_revenue_val := _f(p.planned_revenue) or 0.0) > 0 else None),
        "created_at": _iso(p.created_at),
        **net_need_facts,
        **critical_facts,
    }


async def _rfq_facts(session: AsyncSession, organization_id: str, entity_id: str) -> dict | None:
    r = (await session.execute(select(Rfq).where(
        Rfq.id == entity_id, Rfq.organization_id == organization_id))).scalars().first()
    if not r:
        return None
    today = datetime.now(timezone.utc).date()
    req_count = (await session.execute(
        select(func.count(Requirement.id)).where(Requirement.rfq_id == r.id))).scalar() or 0
    facts = {
        "id": r.id, "number": r.number, "title": r.title, "status": r.status,
        "priority": r.priority, "currency": r.currency,
        "client_id": r.client_id,
        "client_name": await _client_name(session, organization_id, r.client_id),
        "owner_user_id": r.owner_user_id,
        "requirements_count": int(req_count),
        "deadline": _iso(r.deadline),
        "days_to_deadline": _days_between(r.deadline, today),
        "overdue": bool(r.deadline and (r.deadline.date() if isinstance(r.deadline, datetime) else r.deadline) < today),
        "created_at": _iso(r.created_at),
    }
    # GAP-001 (ТЗ 10.22): факты Qualification RFQ — конфигурация org + правила
    # активны только при явной настройке (безопасный дефолт — см. сервис).
    from app.services import rfq_qualification_service as _rfq_qual

    facts.update(await _rfq_qual.compute_facts(session, organization_id, r))
    # W15-A2 (R-10-073, ТЗ 10.73): факты риска клиента — только реальные данные
    # (платежи/цикл переговоров/changes/claims); нет данных по метрике → None,
    # метрик нет вовсе → verdict insufficient_data (см. client_risk_service).
    if r.client_id:
        from app.services import client_risk_service as _client_risk

        facts.update(await _client_risk.rfq_client_risk_facts(
            session, organization_id, r.client_id))
    return facts


async def _contract_facts(session: AsyncSession, organization_id: str, entity_id: str) -> dict | None:
    c = (await session.execute(select(Contract).where(
        Contract.id == entity_id, Contract.organization_id == organization_id))).scalars().first()
    if not c:
        return None
    today = datetime.now(timezone.utc).date()
    return {
        "id": c.id, "number": c.number, "name": c.name, "status": c.status,
        "contract_type": c.contract_type, "currency": c.currency,
        "client_id": c.client_id,
        "client_name": await _client_name(session, organization_id, c.client_id),
        "project_id": c.project_id, "quote_id": c.quote_id,
        "contract_value": _f(c.contract_value), "amount": _f(c.contract_value),
        "contract_date": _iso(c.contract_date), "start_date": _iso(c.start_date),
        "end_date": _iso(c.end_date), "days_to_end": _days_between(c.end_date, today),
        "overdue": bool(c.end_date and c.end_date < today and c.status not in ("COMPLETED", "CANCELLED")),
        "created_at": _iso(c.created_at),
    }


async def _supplier_delivery_history(session: AsyncSession, organization_id: str,
                                     supplier_id: str | None) -> dict:
    """История поставок поставщика по ФАКТИЧЕСКИМ приёмкам (W15-A2, R-10-072).

    supplier_deliveries_total — число приёмок (received_at IS NOT NULL);
    supplier_delay_rate = late/total, где late — приёмка позже обещанной
    delivery_date. Нет поставщика / нет приёмок → rate None; приёмок < 3 →
    rate None (статистика не выдумывается на малой выборке).
    """
    empty = {"supplier_deliveries_total": None, "supplier_delay_rate": None}
    if not supplier_id:
        return empty
    rows = (await session.execute(
        select(Delivery.delivery_date, Delivery.received_at).where(
            Delivery.organization_id == organization_id,
            Delivery.supplier_id == supplier_id,
            Delivery.received_at.is_not(None)))).all()
    total = len(rows)
    if total == 0:
        return {"supplier_deliveries_total": 0, "supplier_delay_rate": None}
    late = 0
    for ddate, received_at in rows:
        if ddate is None:
            continue  # обещанной даты нет — опоздание не утверждается
        rdate = received_at.date() if isinstance(received_at, datetime) else received_at
        if rdate > ddate:
            late += 1
    rate = round(late / total, 4) if total >= 3 else None
    return {"supplier_deliveries_total": total, "supplier_delay_rate": rate}


async def _org_supplier_delay_threshold(session: AsyncSession, organization_id: str) -> float:
    return (await _org_risk_escalation_settings(session, organization_id))["supplier_delay_rate"]


async def _delivery_facts(session: AsyncSession, organization_id: str, entity_id: str) -> dict | None:
    d = (await session.execute(select(Delivery).where(
        Delivery.id == entity_id, Delivery.organization_id == organization_id))).scalars().first()
    if not d:
        return None
    today = datetime.now(timezone.utc).date()
    ref = d.received_at.date() if d.received_at else today
    days_late = max(0, (ref - d.delivery_date).days) if d.delivery_date else None
    # W15-A2 (R-10-072, ТЗ 10.72): история поставок поставщика + критичность позиций
    history = await _supplier_delivery_history(session, organization_id, d.supplier_id)
    item_eq_ids = [i for i in (await session.execute(
        select(DeliveryItem.equipment_id).where(
            DeliveryItem.delivery_id == d.id,
            DeliveryItem.equipment_id.is_not(None)))).scalars().all()]
    critical_eq: set[str] = set()
    if item_eq_ids:
        eq_rows = (await session.execute(select(Equipment).where(
            Equipment.id.in_(item_eq_ids)))).scalars().all()
        critical_eq = {e.id for e in eq_rows if (e.technical_attributes or {}).get("critical")}
    is_critical = bool(critical_eq)  # нет позиций/разметки → не выдумываем критичность
    threshold = await _org_supplier_delay_threshold(session, organization_id)
    delay_rate = history["supplier_delay_rate"]
    return {
        "id": d.id, "number": d.number, "status": d.status,
        "project_id": d.project_id, "supplier_id": d.supplier_id,
        "delivery_date": _iso(d.delivery_date), "received_at": _iso(d.received_at),
        "days_late": days_late,
        "overdue": bool(d.delivery_date and d.delivery_date < today and d.status not in ("RECEIVED", "ACCEPTED")),
        "supplier_deliveries_total": history["supplier_deliveries_total"],
        "supplier_delay_rate": delay_rate,
        # порог (org settings risk_escalation.supplier_delay_rate, дефолт 0.3) живёт
        # в ФАКТЕ — смена настройки не требует перезасева бизнес-правил
        "supplier_delay_breach": bool(delay_rate is not None and delay_rate > threshold),
        "is_critical": is_critical,
        "created_at": _iso(d.created_at),
    }


async def _supplier_quote_facts(session: AsyncSession, organization_id: str, entity_id: str) -> dict | None:
    """Факты КП поставщика (roadmap C-5): статус/срок/итог + закупочные правила."""
    q = (await session.execute(select(SupplierQuote).where(
        SupplierQuote.id == entity_id,
        SupplierQuote.organization_id == organization_id))).scalars().first()
    if not q:
        return None
    facts = {
        "id": q.id, "number": q.number, "status": q.status,
        "supplier_id": q.supplier_id, "procurement_request_id": q.procurement_request_id,
        "valid_until": _iso(q.valid_until), "currency": q.currency, "total": _f(q.total),
        "delivery_days": q.delivery_days, "created_at": _iso(q.created_at),
    }
    # C-5 (REQ-061/062): факты закупочных правил — конфигурация org; правила
    # активны только при явной настройке (безопасный дефолт — см. сервис).
    from app.services import procurement_rules_service as _proc_rules

    facts.update(await _proc_rules.compute_quote_rule_facts(session, organization_id, q))
    return facts


_BUILDERS = {"quote": _quote_facts, "project": _project_facts, "rfq": _rfq_facts,
             "contract": _contract_facts, "delivery": _delivery_facts,
             "supplier_quote": _supplier_quote_facts}

# Resource-CRUD (app/api/v1/crud.py) эмитит события с entity_type = ключу ресурса
# ("projects"/"quotes"/...), сервисные эмиты — с единственным ("project"/...).
_AGGREGATE_ALIASES = {
    "projects": "project", "quotes": "quote", "rfqs": "rfq",
    "contracts": "contract", "deliveries": "delivery",
    "specifications": "specification", "change_requests": "change_request",
    "supplier-quotes": "supplier_quote",
}


async def build_facts(session: AsyncSession, organization_id: str, entity_type: str,
                      entity_id: str, old: dict | None = None) -> dict | None:
    """Факты сущности для Condition Engine: {"quote": {...}} / {"project": {...}} / ...

    old — снимок фактов той же формы ({"quote": {...}}) для операторов
    changed/increased/decreased (ТЗ 10.8). Если old передан, в факты добавляются
    секции old/new. Вернёт None, если сущность не найдена или тип не поддерживается.
    """
    key = (entity_type or "").lower()
    builder = _BUILDERS.get(key)
    if builder is None:
        return None
    entity_facts = await builder(session, organization_id, entity_id)
    if entity_facts is None:
        return None
    facts: dict[str, Any] = {key: entity_facts}
    if old:
        old_entity = old.get(key) if isinstance(old, dict) and key in old else None
        if isinstance(old_entity, dict):
            facts["old"] = {key: old_entity}
            facts["new"] = {key: entity_facts}
    return facts


# ------------------------------------------------------------- Правила и их прогон

async def _org_margin_settings(session: AsyncSession, organization_id: str) -> tuple[float, float]:
    from app.models.tenancy import Organization

    org = (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()
    settings = (org.settings or {}) if org else {}
    return (float(settings.get("minimum_margin", 18.0)),
            float(settings.get("critical_margin", 10.0)))


# --- W15-A2 (R-10-051/072, ТЗ 10.51/10.72): пороги Risk Escalation из настроек org ---

RISK_ESCALATION_DEFAULTS = {
    "deadline_days": 3,          # ТЗ 10.51: «Deadline risk < 3 days» — пример ТЗ
    "supplier_delay_rate": 0.3,  # ТЗ 10.72: «supplier_delay_rate > threshold»
}


async def _org_risk_escalation_settings(session: AsyncSession, organization_id: str) -> dict:
    """Пороги Risk Escalation из Organization.settings['risk_escalation'] (ТЗ 10.89:
    org customization). Неверные значения → безопасные дефолты (честные примеры ТЗ)."""
    from app.models.tenancy import Organization

    org = (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()
    raw = ((org.settings or {}).get("risk_escalation") or {}) if org else {}
    out: dict[str, float] = {}
    for key, default in RISK_ESCALATION_DEFAULTS.items():
        try:
            value = float(raw.get(key)) if raw.get(key) is not None else default
        except (TypeError, ValueError):
            value = default
        out[key] = value
    return out


async def _critical_delivery_facts(session: AsyncSession, organization_id: str, project,
                                   demand_rows: list[dict], days_to_deadline: int | None) -> dict:
    """Факты критичных поставок проекта (W15-A2, R-10-051, ТЗ 10.51).

    - critical_equipment_not_delivered: список критичного оборудования
      (equipment.technical_attributes['critical'] — единственная существующая
      разметка критичности каталога) с delivered < required по demand-coverage
      (тот же слой, что Demand Coverage/net_need). Нет критичных позиций в
      потребности / всё доставлено → факт None → правило молчит (честно);
    - critical_delivery_risk: порог дедлайна берётся из org settings
      risk_escalation.deadline_days (дефолт 3, пример ТЗ 10.51) — порог живёт
      в ФАКТЕ (пересчитывается на каждом прогоне), а не в засеянном условии
      правила: смена настройки не требует перезасева business_rules.
    """
    eq_ids = [r.get("equipment_id") for r in demand_rows if r.get("equipment_id")]
    empty = {"critical_equipment_not_delivered": None, "critical_delivery_risk": False}
    if not eq_ids:
        return empty
    eq_rows = (await session.execute(select(Equipment).where(
        Equipment.id.in_(eq_ids)))).scalars().all()
    critical_ids = {e.id for e in eq_rows if (e.technical_attributes or {}).get("critical")}
    if not critical_ids:
        return empty
    not_delivered: list[dict] = []
    for r in demand_rows:
        if r.get("equipment_id") not in critical_ids:
            continue
        required = _f(r.get("required")) or 0.0
        delivered = _f(r.get("received")) or 0.0
        if delivered < required:
            not_delivered.append({
                "equipment_id": r.get("equipment_id"), "name": r.get("name"),
                "required": required, "delivered": delivered,
                "shortage": round(required - delivered, 3)})
    fact = not_delivered or None  # пусто → факт None → правило молчит (ТЗ 10.51)
    risk_cfg = await _org_risk_escalation_settings(session, organization_id)
    breach = bool(
        fact is not None
        and days_to_deadline is not None
        and days_to_deadline < risk_cfg["deadline_days"])
    return {"critical_equipment_not_delivered": fact,
            "critical_delivery_risk": breach}


# --- W15-A1 (R-10-005/R-10-006): scope-применимость и tier-приоритет правил (ТЗ 10.3, 10.6) ---

# Tier правила: SYSTEM < ORGANIZATION < PROJECT < ENTITY-SPECIFIC (метадата пишется
# в RuleExecution.context_snapshot; при ALL_EXECUTE порядок исполнения прежний —
# все правила исполняются).
RULE_TIER_SYSTEM = 0
RULE_TIER_ORGANIZATION = 1
RULE_TIER_PROJECT = 2
RULE_TIER_ENTITY = 3

# Домены entity-specific scope (business_rules.scope: GLOBAL|ORGANIZATION|PROJECT|
# QUOTE|DELIVERY|... — app/models/system.py). Scope сужает применимость правила
# до сущностей своего домена; домены, для которых в движке нет фактов-сборщиков
# (EXECUTION/FINANCE/HANDOVER), пусты — правило не применяется (честно).
_SCOPE_ENTITY_DOMAINS: dict[str, set[str]] = {
    "RFQ": {"rfq"},
    "QUOTE": {"quote"},
    "DELIVERY": {"delivery"},
    "PROCUREMENT": {"supplier_quote"},
    "EXECUTION": set(),
    "FINANCE": set(),
    "HANDOVER": set(),
}

_ORG_SCOPES = ("GLOBAL", "ORGANIZATION", "SYSTEM", "")


def rule_tier(rule: dict) -> int:
    """Tier правила (R-10-006): SYSTEM=0 < ORGANIZATION=1 < PROJECT=2 < ENTITY=3."""
    if rule.get("is_system"):
        return RULE_TIER_SYSTEM
    scope = str(rule.get("scope") or "ORGANIZATION").strip().upper()
    if scope in _ORG_SCOPES:
        return RULE_TIER_ORGANIZATION
    if scope == "PROJECT":
        return RULE_TIER_PROJECT
    return RULE_TIER_ENTITY


def rule_scope_applies(rule: dict, entity_type: str, facts: dict | None) -> bool:
    """Пост-фильтр применимости по scope (R-10-005).

    - GLOBAL/ORGANIZATION — все сущности организации (прежнее поведение);
    - PROJECT — только если project_id из фактов совпадает с business_rules.project_id
      (для entity_type=project — прямое сравнение; для delivery/contract — их project_id;
      привязку вывести нельзя → правило НЕ применяется, fail-closed);
    - entity-specific (QUOTE/DELIVERY/...) — сущность принадлежит домену scope;
    - неизвестный scope не сужает применимость (обратно-совместимо с существующими правилами).
    """
    scope = str(rule.get("scope") or "ORGANIZATION").strip().upper()
    if scope in _ORG_SCOPES:
        return True
    et = (entity_type or "").lower()
    if scope == "PROJECT":
        rule_project = rule.get("project_id")
        if not rule_project or not facts:
            return False
        # для entity_type=project — прямое сравнение; иначе project_id из фактов сущности
        if et == "project":
            e = facts.get("project") or {}
            return bool(isinstance(e, dict) and e.get("id") == rule_project)
        return rule_project == _project_id_from_facts(facts)
    domain = _SCOPE_ENTITY_DOMAINS.get(scope)
    if domain is None:
        return True
    return et in domain


async def _org_conflict_policy(session: AsyncSession, organization_id: str) -> str:
    """Конфликт-политика org (R-10-006): Organization.settings['rules_conflict_policy'];
    дефолт ALL_EXECUTE (текущее поведение: все matched-правила исполняются)."""
    from app.models.tenancy import Organization

    org = (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()
    policy = str(((org.settings or {}).get("rules_conflict_policy")) or "").strip().upper()
    return policy or "ALL_EXECUTE"


def rule_conflict_policy(rule: dict, org_policy: str) -> str:
    """Политика правила: JSON action правила приоритетнее настройки org (R-10-006)."""
    action = rule.get("action") or {}
    for candidate in (action.get("conflict_policy"),
                      (action.get("params") or {}).get("conflict_policy") if isinstance(action.get("params"), dict) else None):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip().upper()
    return (org_policy or "ALL_EXECUTE").upper()


async def _rules_for_entity(session: AsyncSession, organization_id: str, entity_type: str,
                            facts: dict | None = None) -> list[dict]:
    """org-правила (ACTIVE/DRY_RUN) + builtin-системные; SYSTEM приоритетнее (ТЗ 10.6).

    W15-A1 (R-10-005/R-10-006): правила проходят пост-фильтр применимости по scope
    (rule_scope_applies) и сортируются по (tier, priority, name) — метадата tier
    попадает в RuleExecution.context_snapshot. Для активного прогона (facts переданы)
    не-применимые по scope правила исключаются; без facts (служебные вызовы) —
    возвращаются все, фильтр не применяется.

    P1.5 (контракт источников / FK-целостность P1-8): ЕДИНСТВЕННЫМ источником
    определения правила является таблица business_rules. Builtin-системные правила
    (ids 'sys-*') лениво засеиваются в business_rules организации при первом
    обращении (идемпотентно по PK) — раньше они жили только в коде, и их
    RuleExecution нарушал FK rule_executions.rule_id → business_rules.id
    (до P1-8 FK не проверялся — росли orphan'ы; после P1-8 события уходили
    в dead letter с FOREIGN KEY constraint failed). Засеянное правило видно
    в /rules (is_system=true) и управляемо (статус), дублей нет: builtin
    добавляется только если id ещё не в БД.
    """
    from app.domain.rules import builtin_rules

    et = entity_type.upper()
    # GAP-001: системные правила Qualification RFQ синхронизируются с
    # конфигурацией организации (VALID → ACTIVE в business_rules; иначе
    # INACTIVE) — интерфейс/движок не показывают активную квалификацию,
    # которой нет. Подробности — rfq_qualification_service.sync_rules.
    if et == "RFQ":
        from app.services import rfq_qualification_service as _rfq_qual

        await _rfq_qual.sync_rules(session, organization_id)
    # W2-3 (roadmap C-5): системные правила закупок синхронизируются с
    # конфигурацией организации — интерфейс/движок не показывают активные
    # правила закупок, которых нет. Подробности — procurement_rules_service.
    elif et == "SUPPLIER_QUOTE":
        from app.services import procurement_rules_service as _proc_rules

        await _proc_rules.sync_rules(session, organization_id)
    # W15-A1 (R-10-034): net_need-правило закупок (PROJECT, ТЗ 10.34) синхронизируется
    # с конфигурацией org тем же сервисом (безопасный дефолт: неактивно без явного флага).
    elif et == "PROJECT":
        from app.services import procurement_rules_service as _proc_rules

        await _proc_rules.sync_rules(session, organization_id)
    rows = (await session.execute(select(BusinessRule).where(
        BusinessRule.organization_id == organization_id,
        BusinessRule.entity_type == et,
        BusinessRule.status.in_(["ACTIVE", "DRY_RUN"])))).scalars().all()
    org_rules = [{"id": r.id, "name": r.name, "entity_type": et, "condition": r.condition,
                  "action": r.action, "priority": r.priority, "status": r.status,
                  "scope": r.scope, "project_id": r.project_id,
                  "is_system": r.is_system, "dry_run": r.status == "DRY_RUN"} for r in rows]
    minimum, critical = await _org_margin_settings(session, organization_id)
    # P1.6: PK business_rules глобальный (id, без org) — builtin-шаблоны с
    # фиксированным id ('sys-*') сталкивались между организациями (UNIQUE
    # constraint failed при засеивании второй org, сессия травилась →
    # disk_check/rule_control падали). Идемпотентность сечения — по
    # (organization_id, name), PK генерируется per-org.
    existing_names = {r.name for r in rows}
    missing = [b for b in builtin_rules(minimum, critical)
               if b["entity_type"] == et and b["name"] not in existing_names]
    if missing:
        for b in missing:
            session.add(BusinessRule(
                id=f"{b['id']}-{organization_id[:8]}", organization_id=organization_id,
                name=b["name"],
                description="Встроенное системное правило (P1.5: единый источник — business_rules)",
                rule_type="GUARD", scope="ORGANIZATION", entity_type=et,
                condition=b["condition"], action=b["action"], priority=0,
                status="ACTIVE", is_system=True))
        await session.flush()
        logger.info("builtin_rules_seeded", extra={"props": {
            "organization_id": organization_id, "entity_type": et,
            "rules": [b["id"] for b in missing]}})
        # DB — единый источник: засеянные правила возвращаются как org-строки ниже
        rows = (await session.execute(select(BusinessRule).where(
            BusinessRule.organization_id == organization_id,
            BusinessRule.entity_type == et,
            BusinessRule.status.in_(["ACTIVE", "DRY_RUN"])))).scalars().all()
        org_rules = [{"id": r.id, "name": r.name, "entity_type": et, "condition": r.condition,
                      "action": r.action, "priority": r.priority, "status": r.status,
                      "scope": r.scope, "project_id": r.project_id,
                      "is_system": r.is_system, "dry_run": r.status == "DRY_RUN"} for r in rows]
        sys_rules = []
    else:
        # P1.6-PREFLIGHT FIX: builtin-правила уже засеяны в business_rules (per-org id)
        # и входят в org_rules выше. Раньше эта ветка ДОБАВЛЯЛА шаблоны с глобальными
        # id ('sys-*') поверх org-строк: дубли правил на каждый прогон + RuleExecution
        # с несуществующим rule_id → FOREIGN KEY constraint failed → откат всего
        # прогона (Margin Guard по расписанию ломался на каждой уже засеянной org).
        # Контракт P1-8: ЕДИНСТВЕННЫЙ источник правил — таблица business_rules.
        sys_rules = []
    # R-10-005: пост-фильтр применимости по scope (активный прогон знает факты);
    # без facts (служебные вызовы) фильтр не применяется.
    rules = sys_rules + org_rules
    if facts is not None:
        rules = [r for r in rules if rule_scope_applies(r, entity_type, facts)]
    # R-10-006: tier-приоритет — SYSTEM < ORGANIZATION < PROJECT < ENTITY-SPECIFIC,
    # внутри tier прежний порядок (priority, name). ALL_EXECUTE поведение не меняется:
    # исполняются все правила, tier влияет на порядок и метадату (и на OVERRIDE).
    return sorted(rules, key=lambda r: (rule_tier(r), r["priority"], r["name"]))


def _entity_label(facts: dict, entity_type: str) -> str:
    e = facts.get(entity_type, {})
    return e.get("number") or e.get("title") or e.get("name") or entity_id_of(facts, entity_type) or entity_type


def entity_id_of(facts: dict, entity_type: str) -> str | None:
    e = facts.get(entity_type, {})
    return e.get("id") if isinstance(e, dict) else None


def _project_id_from_facts(facts: dict) -> str | None:
    for et in ("project", "delivery", "contract"):
        e = facts.get(et)
        if isinstance(e, dict) and e.get("id") and (et == "project" or e.get("project_id")):
            return e.get("project_id") if et != "project" else e["id"]
    return None


async def _recent_notification_exists(session: AsyncSession, organization_id: str,
                                      user_id: str, ntype: str, entity_id: str,
                                      hours: int = ESCALATION_DEDUP_HOURS) -> bool:
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=hours)
    row = (await session.execute(select(Notification.id).where(
        Notification.organization_id == organization_id,
        Notification.user_id == user_id,
        Notification.type == ntype,
        Notification.entity_id == entity_id,
        Notification.created_at >= cutoff,
    ).limit(1))).scalars().first()
    return row is not None


# ------------------------------------------------------------- Исполнение действий (ТЗ 10.10)

async def _action_create_issue(session, *, organization_id, rule, entity_type, entity_id,
                               facts, params) -> dict:
    from app.services.issue_service import create_issue

    label = _entity_label(facts, entity_type)
    issue, created = await create_issue(
        session,
        organization_id=organization_id,
        title=params.get("title") or f"{rule['name']}: {label}",
        issue_type=params.get("type") or params.get("issue_type") or "RULE_VIOLATION",
        description=params.get("description"),
        severity=(params.get("severity") or "MEDIUM").upper(),
        project_id=params.get("project_id") or _project_id_from_facts(facts),
        source_type="RULE", source_id=rule["id"],
        entity_type=entity_type, entity_id=entity_id,
    )
    return {"type": "CREATE_ISSUE", "issue_id": issue.id, "issue_number": issue.number,
            "created": created, "deduplicated": not created}


async def _action_create_approval(session, *, organization_id, rule, entity_type, entity_id,
                                  facts, params) -> dict:
    """CREATE_APPROVAL — переиспользует контур approvals.py (ApprovalRequest+Steps, ТЗ 10.52)."""
    label = _entity_label(facts, entity_type)
    approval_type = params.get("approval_type") or "OTHER"
    pending = (await session.execute(select(ApprovalRequest.id).where(
        ApprovalRequest.organization_id == organization_id,
        ApprovalRequest.entity_type == entity_type.lower(),
        ApprovalRequest.entity_id == entity_id,
        ApprovalRequest.approval_type == approval_type,
        ApprovalRequest.status == "PENDING",
    ).limit(1))).scalars().first()
    if pending:
        return {"type": "CREATE_APPROVAL", "approval_id": pending, "created": False,
                "deduplicated": True}
    approval = ApprovalRequest(
        organization_id=organization_id,
        entity_type=entity_type.lower(), entity_id=entity_id,
        approval_type=approval_type,
        title=params.get("title") or f"Согласование ({rule['name']}): {label}",
        mode=params.get("mode") or "SEQUENTIAL",
        request_reason=params.get("reason") or rule.get("name"),
        payload={"rule_id": rule["id"], "rule_name": rule["name"],
                 "entity_type": entity_type, "entity_id": entity_id,
                 "margin_percent": (facts.get(entity_type, {}) or {}).get("margin_percent"),
                 "amount": (facts.get(entity_type, {}) or {}).get("amount")},
    )
    session.add(approval)
    await session.flush()
    roles = tuple(params.get("role")) if isinstance(params.get("role"), (list, tuple)) \
        else (params.get("role"),) if params.get("role") else ("ADMIN", "OWNER")
    approvers = (await _users_with_role(session, organization_id, *roles))[:3]
    for i, uid in enumerate(approvers, start=1):
        session.add(ApprovalStep(approval_request_id=approval.id, step_order=i,
                                 approver_user_id=uid,
                                 status="CURRENT" if i == 1 else "WAITING"))
    from app.core import events

    await events.emit_event(session, event_type="APPROVAL_REQUESTED",
                            entity_type=entity_type.lower(), entity_id=entity_id,
                            payload={"title": approval.title, "approval_id": approval.id,
                                     "approver_ids": approvers, "reason": approval.request_reason},
                            organization_id=organization_id)
    return {"type": "CREATE_APPROVAL", "approval_id": approval.id, "created": True,
            "approvers": len(approvers)}


async def _open_rule_task_exists(session, organization_id: str, dedup_key: str) -> bool:
    row = (await session.execute(select(Task.id).where(
        Task.organization_id == organization_id,
        Task.source_type == "RULE",
        Task.source_id == dedup_key,
        Task.status.notin_(["DONE", "CANCELLED"]),
    ).limit(1))).scalars().first()
    return row is not None


async def _create_rule_task(session, *, organization_id, rule, entity_type, entity_id,
                            facts, title, description, params) -> dict:
    """Авто-задача правила (ТЗ 10.74); дубль по (rule_id, entity_id) не создаётся."""
    dedup_key = f"{rule['id']}:{entity_id}"
    if await _open_rule_task_exists(session, organization_id, dedup_key):
        return {"type": "CREATE_TASK", "created": False, "deduplicated": True,
                "dedup_key": dedup_key}
    today = datetime.now(timezone.utc).date()
    due_d = await next_working_day(session, organization_id,
                                   today + timedelta(days=int(params.get("days", 3))))
    assignee_id = params.get("assignee_id")
    if not assignee_id:
        role = params.get("role") or "PM"
        users = await _users_with_role(session, organization_id, role) if role else []
        assignee_id = users[0] if users else None
    task = Task(
        organization_id=organization_id,
        project_id=params.get("project_id") or _project_id_from_facts(facts),
        title=title, description=description,
        assignee_id=assignee_id,
        status="NEW", priority=(params.get("priority") or "NORMAL").upper(),
        source_type="RULE", source_id=dedup_key,
        due_date=datetime.combine(due_d, datetime.min.time()).replace(hour=18) if due_d else None,
    )
    session.add(task)
    await session.flush()
    return {"type": "CREATE_TASK", "task_id": task.id, "created": True,
            "assignee_id": assignee_id, "due_date": _iso(due_d)}


async def _action_create_task(session, *, organization_id, rule, entity_type, entity_id,
                              facts, params) -> dict:
    label = _entity_label(facts, entity_type)
    return await _create_rule_task(
        session, organization_id=organization_id, rule=rule, entity_type=entity_type,
        entity_id=entity_id, facts=facts,
        title=params.get("title") or f"{rule['name']}: {label}",
        description=params.get("description"), params=params)


async def _action_create_risk(session, *, organization_id, rule, entity_type, entity_id,
                              facts, params) -> dict:
    """CREATE_RISK — модель Risk (app/models/finance.py), дедуп открытого риска правила."""
    dedup_key = f"{rule['id']}:{entity_id}"
    existing = (await session.execute(select(Risk.id).where(
        Risk.organization_id == organization_id,
        Risk.source_type == "RULE", Risk.source_id == dedup_key,
        Risk.status.notin_(["CLOSED"]),
    ).limit(1))).scalars().first()
    if existing:
        return {"type": "CREATE_RISK", "risk_id": existing, "created": False,
                "deduplicated": True}
    label = _entity_label(facts, entity_type)
    probability = _f(params.get("probability")) or 3.0
    impact = _f(params.get("impact")) or 3.0
    score = probability * impact
    level = params.get("risk_level") or ("CRITICAL" if score >= 15 else "HIGH" if score >= 9
                                         else "MEDIUM" if score >= 5 else "LOW")
    risk = Risk(
        organization_id=organization_id,
        project_id=params.get("project_id") or _project_id_from_facts(facts),
        title=params.get("title") or f"{rule['name']}: {label}",
        description=params.get("description"),
        category=params.get("category") or "SUPPLY",
        probability=probability, impact=impact, risk_score=score, risk_level=level,
        status="DETECTED", source_type="RULE", source_id=dedup_key,
    )
    session.add(risk)
    await session.flush()
    return {"type": "CREATE_RISK", "risk_id": risk.id, "created": True, "risk_level": level}


async def _action_escalate(session, *, organization_id, rule, entity_type, entity_id,
                           facts, params) -> dict:
    """ESCALATE (ТЗ 10.75): уведомление роли (дедуп 24ч) + опциональная авто-задача
    (тоже дедуплицируется по (rule_id, entity_id) — эскалации не плодятся)."""
    label = _entity_label(facts, entity_type)
    role = params.get("role") or "PM"
    ntype = params.get("notification_type") or "ESCALATION"
    severity = (params.get("severity") or "WARNING").upper()
    title = params.get("title") or f"Эскалация ({rule['name']}): {label}"
    message = params.get("message") or "; ".join(rule.get("explain") or []) or rule["name"]
    recipients = await _users_with_role(session, organization_id, role)
    notified = 0
    for uid in recipients:
        if await _recent_notification_exists(session, organization_id, uid, ntype, entity_id):
            continue
        await notify(session, user_id=uid, type=ntype, title=title, message=message,
                     severity=severity, entity_type=entity_type, entity_id=entity_id,
                     organization_id=organization_id)
        notified += 1
    result: dict = {"type": "ESCALATE", "role": role, "notified": notified,
                    "recipients": len(recipients), "deduplicated": notified == 0}
    if params.get("create_task"):
        task_res = await _create_rule_task(
            session, organization_id=organization_id, rule=rule, entity_type=entity_type,
            entity_id=entity_id, facts=facts,
            title=params.get("task_title") or title, description=message, params=params)
        result["task"] = task_res
    return result


async def _action_send_notification(session, *, organization_id, rule, entity_type, entity_id,
                                    facts, params) -> dict:
    label = _entity_label(facts, entity_type)
    explicit = [u for u in (params.get("user_ids") or []) if u]
    if params.get("include_owner"):
        # GAP-001: владелец сущности — естественный получатель находки по ней
        # (уведомление о СВОЕМ RFQ; владелец из фактов сущности). Пустой owner
        # и дубликаты отфильтровываются ниже (_notify-цикл по dict.fromkeys).
        owner = ((facts.get(entity_type) or {}) if isinstance(facts, dict) else {}).get("owner_user_id")
        if owner:
            explicit.append(owner)
    recipients = explicit or await _users_with_role(session, organization_id, params.get("role") or "PM")
    recipients = list(dict.fromkeys(u for u in recipients if u))  # владелец может совпадать с ролью
    ntype = params.get("notification_type") or "RULE"
    dedup_hours = params.get("dedup_hours")
    sent = 0
    for uid in recipients:
        # Opt-in дедуп (params.dedup_hours, GAP-001): повторные прогоны правила
        # (события/контрольный прогон) не штормят одинаковыми уведомлениями.
        # Без флага — прежнее поведение существующих правил не меняется.
        if dedup_hours and await _recent_notification_exists(
                session, organization_id, uid, ntype, entity_id, hours=int(dedup_hours)):
            continue
        try:
            await notify(session, user_id=uid,
                         type=ntype,
                         severity=(params.get("severity") or "INFO").upper(),
                         title=params.get("title") or f"Правило «{rule['name']}» сработало: {label}",
                         message=params.get("message") or "; ".join(rule.get("explain") or []) or None,
                         entity_type=entity_type, entity_id=entity_id, organization_id=organization_id)
            sent += 1
        except Exception:  # сбой одного получателя не мешает остальным (контракт _notify_many)
            logger.exception("notify_failed",
                             extra={"props": {"user_id": uid, "type": ntype, "rule_id": rule["id"]}})
    return {"type": "SEND_NOTIFICATION", "notified": sent,
            **({"deduplicated": sent < len(recipients)} if dedup_hours else {})}


async def _action_block(session, *, organization_id, rule, entity_type, entity_id,
                        facts, params) -> dict:
    """BLOCK_ACTION задним числом невозможен: событие уже произошло и транзакция
    сущности зафиксирована. Фиксируем в actions_executed с "retroactive": true
    (ТЗ 10.86: BLOCK старше прочих действий; ТЗ 10.82: объяснение обязательно)
    и шлём CRITICAL-уведомление ответственной роли — ручная корректировка."""
    note = ("Событие уже обработано — блокировка задним числом невозможна; "
            "требуется ручная корректировка сущности")
    reason = params.get("reason") or "; ".join(rule.get("explain") or []) or rule["name"]
    role = params.get("role") or "ADMIN"
    ntype = "RULE_BLOCK"
    recipients = await _users_with_role(session, organization_id, role)
    notified = 0
    for uid in recipients:
        if await _recent_notification_exists(session, organization_id, uid, ntype, entity_id):
            continue
        await notify(session, user_id=uid, type=ntype,
                     title=f"BLOCK правилом «{rule['name']}»: {_entity_label(facts, entity_type)}",
                     message=f"{reason}. {note}",
                     severity="CRITICAL", entity_type=entity_type, entity_id=entity_id,
                     organization_id=organization_id)
        notified += 1
    return {"type": "BLOCK_ACTION", "retroactive": True, "reason": reason, "note": note,
            "notified": notified}


# task_type по умолчанию для известных агентов (существующие значения AgentSpec;
# параметр params.task_type позволяет переопределить)
_AI_TASK_TYPE_BY_AGENT = {
    "SUBSTITUTION_ANALYST": "SUBSTITUTION_REVIEW",
    "RFQ_ANALYZER": "RFQ_ANALYSIS",
}


async def _active_ai_job_exists(session: AsyncSession, organization_id: str,
                                agent: str, entity_type: str, entity_id: str) -> bool:
    """Есть ли свежая AI-задача этого агента по этой сущности (дедуп).

    Паттерн W2-2 (rfq_qualification: дедуп активных AI-задач) + защита от шторма
    повторных прогонов правила: дедуп по (а) активным задачам (QUEUED/RUNNING/
    RETRYING) и (б) задачам, созданным за последние 24ч в любом статусе —
    повторный аудит/событие не ставит вторую задачу анализа того же агента по
    той же сущности в течение суток (анализ — дорогой ресурс, бюджет AI
    ограничен; детерминированный результат Finding уже зафиксирован).
    """
    from app.models.system import Job

    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=24)
    rows = (await session.execute(select(Job.id).where(
        Job.organization_id == organization_id,
        Job.job_type == "AI_ANALYSIS",
        Job.created_at >= cutoff,
    ).limit(100))).scalars().all()
    for job_id in rows:
        job = (await session.execute(select(Job).where(Job.id == job_id))).scalars().first()
        payload = (job.payload or {}) if job else {}
        if (payload.get("agent_code") == agent
                and payload.get("entity_type") == entity_type
                and payload.get("entity_id") == entity_id):
            return True
    return False


async def trigger_ai_analysis(session: AsyncSession, *, organization_id: str, agent: str,
                              entity_type: str, entity_id: str,
                              rule_id: str | None = None,
                              trigger: str = "RULE") -> dict:
    """Постановка AI-задачи анализа (дорожная карта C-5, критерий 3).

    НЕ автодействие: единственный эффект — дедуплицированная AI-задача; результат
    анализа — Finding с evidence существующего раннера агента (save_finding).
    Агент и сущность резолвятся к целевому контуру анализа: DELIVERY_ITEM →
    связанное оборудование (SUBSTITUTION_ANALYST работает с equipment).
    """
    from app.models.system import Job

    agent_code = (agent or "").strip()
    if not agent_code:
        return {"type": "TRIGGER_AI_ANALYSIS",
                "error": "Агент анализа не указан (params.agent)"}
    target_type, target_id = entity_type, entity_id
    if (entity_type or "").lower() in ("delivery_item", "deliveryitem"):
        # эскалация замены: анализ проводится по ОБОРУДОВАНИЮ позиции поставки
        row = (await session.execute(
            select(DeliveryItem.equipment_id)
            .join(Delivery, Delivery.id == DeliveryItem.delivery_id)
            .where(DeliveryItem.id == entity_id,
                   Delivery.organization_id == organization_id))).first()
        if row is None:
            return {"type": "TRIGGER_AI_ANALYSIS",
                    "skipped": "позиция поставки не найдена в организации"}
        if not row.equipment_id:
            return {"type": "TRIGGER_AI_ANALYSIS",
                    "skipped": "у позиции поставки нет связанного оборудования — анализ замены не определён"}
        target_type, target_id = "equipment", row.equipment_id
    if await _active_ai_job_exists(session, organization_id, agent_code, target_type, target_id):
        return {"type": "TRIGGER_AI_ANALYSIS", "deduplicated": True,
                "agent": agent_code, "entity_type": target_type, "entity_id": target_id}
    session.add(Job(
        organization_id=organization_id,
        job_type="AI_ANALYSIS",
        payload={"agent_code": agent_code,
                 "task_type": _AI_TASK_TYPE_BY_AGENT.get(agent_code, "ANALYSIS"),
                 "entity_type": target_type, "entity_id": target_id,
                 "requested_by": None, "trigger": trigger, **({"rule_id": rule_id} if rule_id else {})},
        queue="ai", priority=60, max_attempts=3))
    await session.flush()
    return {"type": "TRIGGER_AI_ANALYSIS", "enqueued": True, "agent": agent_code,
            "entity_type": target_type, "entity_id": target_id}


async def _action_trigger_ai_analysis(session, *, organization_id, rule, entity_type,
                                      entity_id, facts, params) -> dict:
    """TRIGGER_AI_ANALYSIS (ТЗ 10.87): эскалация к AI-аналитику по правилу.

    Раньше действие отсутствовало в _ACTION_EXECUTORS — авто-эскалация замены
    к SUBSTITUTION_ANALYST (sys-wrong-item, ТЗ 15 ч.2/4.14) была мёртвой
    («Неизвестный тип действия»). Результат анализа — Finding с evidence;
    никаких бизнес-действий агент не выполняет (не автодействие).
    """
    return await trigger_ai_analysis(
        session, organization_id=organization_id,
        agent=params.get("agent") or "", entity_type=entity_type, entity_id=entity_id,
        rule_id=rule.get("id"), trigger="RULE")


# Модели статучных сущностей для CHANGE_STATUS (ключи — entity_type правил, ТЗ 16 ч.1)
_STATUS_ENTITY_MODELS = {
    "RFQ": Rfq, "PROJECT": Project, "CONTRACT": Contract,
    "QUOTE": Quote, "DELIVERY": Delivery, "SUPPLIER_QUOTE": SupplierQuote,
}


async def _action_change_status(session, *, organization_id, rule, entity_type, entity_id,
                                facts, params) -> dict:
    """CHANGE_STATUS (ТЗ 10.10; реестр W14 R-10-010): переход сущности по её
    статус-машине из app/domain/workflows.py (ТЗ 16 ч.1).

    Fail-closed и честный: результат без исключения, ничего не мутируется при отказе.
    - нелегальный переход → {"applied": false, reason, allowed_transitions};
    - ENDPOINT_ONLY-сущности (DELIVERY и др.) → честный отказ с легальным путём
      (та же политика, что enforce_patch_status в lifecycle_service — переход несёт
      бизнес-логику спец-эндпоинтов, которую правило не воспроизводит);
    - QUOTE → честный отказ: смена статуса КП проходит ЕДИНУЮ бизнес-логику
      (apply_quote_status_change: Margin Guard, pre-send checklist, права) —
      правило не обходит её (P0-2);
    - переход с permission-требованием → отказ: правило исполняется от SYSTEM и
      не поднимает права человека (согласование — решение человека, ТЗ 10.63).
    Легальный переход даёт тот же след, что transition-эндпоинты: аудит
    TRANSITION (source=RULE) + событие <ENTITY>_STATUS_CHANGED (подписчики —
    например demand recalc — работают как при ручной смене статуса).
    """
    et = (entity_type or "").upper()
    target = str(params.get("target_status") or "").strip().upper()
    result: dict = {"type": "CHANGE_STATUS", "target_status": target}
    if not target:
        return {**result, "applied": False, "reason": "params.target_status не задан"}
    model = _STATUS_ENTITY_MODELS.get(et)
    if model is None:
        return {**result, "applied": False,
                "reason": f"not_supported: для {et} нет статус-машины/модели (ТЗ 16 ч.1)"}
    from app.services.lifecycle_service import ENDPOINT_ONLY_TRANSITIONS

    if et in ENDPOINT_ONLY_TRANSITIONS:
        policy = ENDPOINT_ONLY_TRANSITIONS[et]
        return {**result, "applied": False,
                "reason": f"ENDPOINT_ONLY: {policy['reason']}",
                "required_action": policy["required_action"]}
    if et == "QUOTE":
        return {**result, "applied": False,
                "reason": "QUOTE проходит единую смену статуса "
                          "(POST /quotes/{id}/transition: Margin Guard, чеклист, права) — "
                          "правило не выполняет переход напрямую",
                "required_action": "POST /quotes/{id}/transition"}
    instance = (await session.execute(select(model).where(
        model.id == entity_id, model.organization_id == organization_id))).scalars().first()
    if instance is None:
        return {**result, "applied": False,
                "reason": "entity_not_found: сущность не найдена в организации"}
    old = getattr(instance, "status", None)
    if old == target:
        return {**result, "applied": False, "from": old,
                "reason": f"noop: сущность уже в статусе {target}"}
    if not workflows.can_transition(et, old, target):
        return {**result, "applied": False, "from": old,
                "reason": f"нелегальный переход {et}: {old} → {target} (статус-машина ТЗ 16 ч.1)",
                "allowed_transitions": workflows.allowed_targets(et, old)}
    requirements = workflows.transition_requirements(et, old, target)
    if requirements.get("permission"):
        return {**result, "applied": False, "from": old,
                "reason": f"переход требует права «{requirements['permission']}»: правило "
                          f"исполняется от SYSTEM и не поднимает права человека",
                "required_permission": requirements["permission"]}
    instance.status = target
    from app.core import audit as audit_service, events

    await audit_service.audit(session, entity_type=et.lower(), entity_id=entity_id,
                              action="TRANSITION", old_value={"status": old},
                              new_value={"status": target, "via": "RULE",
                                         "rule_id": rule["id"]},
                              organization_id=organization_id, source="RULE")
    await events.emit_event(session, event_type=f"{et}_STATUS_CHANGED",
                            entity_type=et.lower(), entity_id=entity_id,
                            payload={"from": old, "to": target, "via": "RULE",
                                     "rule_id": rule["id"]},
                            organization_id=organization_id)
    return {**result, "applied": True, "from": old, "to": target}


async def _action_assign_user(session, *, organization_id, rule, entity_type, entity_id,
                              facts, params) -> dict:
    """ASSIGN_USER (ТЗ 10.10; реестр W14 R-10-010): назначение исполнителя с
    аудиторским следом.

    Поле назначения — честно по модели (поля assignee_id/assigned_to есть не у
    всех сущностей): TASK.assignee_id; ISSUE.owner_user_id (у Issue поля
    исполнителя нет — owner и есть ответственный). Пользователь обязан состоять
    в организации (fail-closed FK, tenant guard). Прочие сущности — честный
    not_supported без мутации.
    """
    et = (entity_type or "").upper()
    user_id = str(params.get("user_id") or params.get("assignee_id") or "").strip()
    result: dict = {"type": "ASSIGN_USER", "user_id": user_id or None}
    if not user_id:
        return {**result, "applied": False, "reason": "params.user_id не задан"}
    field = {"TASK": "assignee_id", "ISSUE": "owner_user_id"}.get(et)
    if field is None:
        return {**result, "applied": False,
                "reason": f"not_supported: {et} не имеет поля исполнителя "
                          f"(assignee_id/owner_user_id)"}
    model = Task if et == "TASK" else Issue
    instance = (await session.execute(select(model).where(
        model.id == entity_id, model.organization_id == organization_id))).scalars().first()
    if instance is None:
        return {**result, "applied": False,
                "reason": "entity_not_found: сущность не найдена в организации"}
    from app.models.tenancy import OrganizationMember

    member = (await session.execute(select(OrganizationMember.id).where(
        OrganizationMember.organization_id == organization_id,
        OrganizationMember.user_id == user_id,
        OrganizationMember.status == "ACTIVE").limit(1))).scalars().first()
    if member is None:
        return {**result, "applied": False,
                "reason": "user_not_found: пользователь не состоит в организации"}
    old = getattr(instance, field)
    setattr(instance, field, user_id)
    from app.core import audit as audit_service

    await audit_service.audit(session, entity_type=et.lower(), entity_id=entity_id,
                              action="UPDATE", old_value={field: old},
                              new_value={field: user_id, "via": "RULE",
                                         "rule_id": rule["id"]},
                              organization_id=organization_id, source="RULE")
    return {**result, "applied": True, "field": field, "from": old}


async def _action_request_clarification(session, *, organization_id, rule, entity_type,
                                        entity_id, facts, params) -> dict:
    """REQUEST_CLARIFICATION (ТЗ 10.10, 11 ч.2; реестр W14 R-10-010): уточнение
    клиенту через СУЩЕСТВУЮЩИЙ механизм ClarificationRequest — тот же путь, что
    POST /rfqs/{id}/clarifications: дедуп открытого вопроса (равный текст среди
    DRAFT/APPROVED/SENT), DRAFT-статус (менеджер формулирует и отправляет), аудит
    CREATE. Определено только для RFQ — прочие сущности честный not_supported.
    """
    et = (entity_type or "").upper()
    question = str(params.get("question") or "").strip()
    result: dict = {"type": "REQUEST_CLARIFICATION"}
    if et != "RFQ":
        return {**result, "applied": False,
                "reason": f"not_supported: уточнение клиенту определено для RFQ "
                          f"(ТЗ 11 ч.2), получен {et}"}
    if not question:
        return {**result, "applied": False, "reason": "params.question не задан"}
    rfq = (await session.execute(select(Rfq).where(
        Rfq.id == entity_id, Rfq.organization_id == organization_id))).scalars().first()
    if rfq is None:
        return {**result, "applied": False,
                "reason": "entity_not_found: RFQ не найден в организации"}
    from app.services.requirement_coverage_service import OPEN_CLARIFICATION_STATUSES

    duplicate = (await session.execute(select(ClarificationRequest.id).where(
        ClarificationRequest.rfq_id == rfq.id,
        ClarificationRequest.question == question,
        ClarificationRequest.status.in_(OPEN_CLARIFICATION_STATUSES)).limit(1))).scalars().first()
    if duplicate:
        return {**result, "applied": True, "created": False, "deduplicated": True,
                "clarification_id": duplicate}
    clarification = ClarificationRequest(
        organization_id=organization_id, rfq_id=rfq.id, question=question,
        reason=params.get("reason") or f"Правило «{rule['name']}»",
        draft_text=question)
    session.add(clarification)
    await session.flush()
    from app.core import audit as audit_service

    await audit_service.audit(session, entity_type="clarification",
                              entity_id=clarification.id, action="CREATE",
                              new_value={"question": question[:500], "rfq_id": rfq.id,
                                         "via": "RULE", "rule_id": rule["id"]},
                              organization_id=organization_id, source="RULE")
    return {**result, "applied": True, "created": True,
            "clarification_id": clarification.id, "status": clarification.status}


async def _action_recalculate(session, *, organization_id, rule, entity_type, entity_id,
                              facts, params) -> dict:
    """RECALCULATE (ТЗ 10.10; реестр W14 R-10-010): пересчёт потребности проекта —
    те же функции, что дергают подписчики событий через job DEMAND_RECALC и
    ручной POST /projects/{{id}}/demand/recalculate: build_demand_coverage +
    sync_demand_issues + sync_shortage_lifecycle (идемпотентны: дедуп авто-Issues
    по fingerprint, ручные решения shortage не перезаписываются).
    Определено для PROJECT при params.scope=DEMAND; прочее — честный not_supported.
    """
    scope = str(params.get("scope") or "DEMAND").strip().upper()
    et = (entity_type or "").upper()
    result: dict = {"type": "RECALCULATE", "scope": scope}
    if scope != "DEMAND":
        return {**result, "applied": False,
                "reason": f"not_supported: scope={scope or 'не задан'} (поддержан DEMAND)"}
    if et != "PROJECT":
        return {**result, "applied": False,
                "reason": f"not_supported: пересчёт потребности определён для PROJECT, "
                          f"получен {et}"}
    project = (await session.execute(select(Project).where(
        Project.id == entity_id, Project.organization_id == organization_id))).scalars().first()
    if project is None:
        return {**result, "applied": False,
                "reason": "entity_not_found: проект не найден в организации"}
    from app.services.demand_service import (build_demand_coverage,
                                             sync_demand_issues,
                                             sync_shortage_lifecycle)

    rows = await build_demand_coverage(session, project_id=project.id,
                                       organization_id=organization_id)
    issues_sync = await sync_demand_issues(session, organization_id=organization_id,
                                           project_id=project.id, rows=rows)
    shortages_sync = await sync_shortage_lifecycle(session, project_id=project.id, rows=rows)
    return {**result, "applied": True, "project_id": project.id, "rows": len(rows),
            "issues_created": len(issues_sync.get("created") or []),
            "issues_updated": len(issues_sync.get("updated") or []),
            "issues_resolved": len(issues_sync.get("resolved") or []),
            "shortages_closed": len(shortages_sync.get("closed") or []),
            "shortages_partially_closed": len(shortages_sync.get("partially_closed") or [])}


async def _open_rule_pr_exists(session: AsyncSession, organization_id: str,
                               dedup_key: str) -> str | None:
    """Дедуп CREATE_PURCHASE_REQUEST (R-10-034): открытый PR, созданный этим правилом
    для этого проекта (rule, source).

    У ProcurementRequest нет полей source (расширять модели/миграции нельзя),
    поэтому след правила — неизменяемый audit_logs (source=RULE, action=CREATE,
    entity_type=procurement_request, new_value.dedup_key = f"{rule_id}:{project_id}").
    Открытые статусы PR — DRAFT/IN_REVIEW/APPROVED/ORDERED (CLOSED/CANCELLED —
    завершены, новый цикл легален).
    """
    rows = (await session.execute(select(AuditLog).where(
        AuditLog.organization_id == organization_id,
        AuditLog.entity_type == "procurement_request",
        AuditLog.action == "CREATE",
        AuditLog.source == "RULE",
    ).order_by(AuditLog.created_at.desc()).limit(200))).scalars().all()
    for a in rows:
        nv = a.new_value if isinstance(a.new_value, dict) else {}
        if nv.get("dedup_key") != dedup_key:
            continue
        pr = (await session.execute(select(ProcurementRequest).where(
            ProcurementRequest.id == a.entity_id,
            ProcurementRequest.organization_id == organization_id))).scalars().first()
        if pr is not None and (pr.status or "") in ("DRAFT", "IN_REVIEW", "APPROVED", "ORDERED"):
            return pr.id
    return None


async def _next_pr_number(session: AsyncSession, organization_id: str) -> str:
    """Автономер заявки PR-##### — тот же алгоритм, что у человеческого контура
    (app/api/v1/crud.py _next_number: MAX числового хвоста + 1, %05d), число не
    выдумывается и не конфликтует с существующими номерами организации."""
    rows = (await session.execute(select(ProcurementRequest.number).where(
        ProcurementRequest.organization_id == organization_id))).scalars().all()
    max_seq = 0
    for num in rows:
        tail = num[3:] if num and num.startswith("PR-") else ""
        if tail.isdigit():
            max_seq = max(max_seq, int(tail))
    return f"PR-{max_seq + 1:05d}"


async def _action_create_purchase_request(session, *, organization_id, rule, entity_type,
                                          entity_id, facts, params) -> dict:
    """CREATE_PURCHASE_REQUEST (ТЗ 10.34; реестр W15 R-10-034):
    «IF net_need > 0 THEN create_purchase_request».

    Заявка создаётся через СУЩЕСТВУЮЩИЙ контур (как человек: generic-CRUD
    procurement-requests + позиции): DRAFT (initial машины PROCUREMENT_REQUEST),
    автономер PR-##### по алгоритму crud._next_number, событие
    PURCHASE_REQUEST_CREATED (подписчик уведомляет закупку), аудит CREATE.
    Позиции — из build_demand_coverage (тот же слой, что Demand Coverage):
    quantity = net_need, planned_price/supplier_id НЕ заполняются (цена и
    поставщик — решение закупки, не выдумываются движком).
    Дедуп: открытый PR этого правила по (rule, source) не дублируется.
    Определено для PROJECT (факты net_need живут на проекте); прочее — честный отказ.
    """
    et = (entity_type or "").upper()
    result: dict = {"type": "CREATE_PURCHASE_REQUEST"}
    if et != "PROJECT":
        return {**result, "applied": False,
                "reason": f"not_supported: net_need определён для PROJECT (ТЗ 10.34), получен {et}"}
    project = (await session.execute(select(Project).where(
        Project.id == entity_id, Project.organization_id == organization_id))).scalars().first()
    if project is None:
        return {**result, "applied": False,
                "reason": "entity_not_found: проект не найден в организации"}
    dedup_key = f"{rule['id']}:{project.id}"
    existing = await _open_rule_pr_exists(session, organization_id, dedup_key)
    if existing:
        return {**result, "applied": True, "created": False, "deduplicated": True,
                "purchase_request_id": existing, "dedup_key": dedup_key}
    from app.services.demand_service import build_demand_coverage

    rows = await build_demand_coverage(session, project_id=project.id,
                                       organization_id=organization_id)
    net_rows = [r for r in rows if float(r.get("net_need") or 0) > 0 and r.get("equipment_id")]
    if not net_rows:
        return {**result, "applied": False,
                "reason": "нет позиций с net_need > 0 — потребность покрыта (факт пересчитан на момент исполнения)"}
    number = await _next_pr_number(session, organization_id)
    pr = ProcurementRequest(
        organization_id=organization_id, project_id=project.id, number=number,
        status="DRAFT", requested_by=None, required_date=None,
        priority=(params.get("priority") or "NORMAL").upper())
    session.add(pr)
    await session.flush()
    items_created = 0
    for r in net_rows:
        spec_item_id = next((s.get("specification_item_id")
                             for s in ((r.get("sources") or {}).get("demand") or [])
                             if isinstance(s, dict) and s.get("specification_item_id")), None)
        session.add(ProcurementRequestItem(
            procurement_request_id=pr.id, equipment_id=r["equipment_id"],
            specification_item_id=spec_item_id,
            quantity=round(float(r.get("net_need") or 0), 3),
            planned_price=None, supplier_id=None, required_date=None,
            status="OPEN"))
        items_created += 1
    await session.flush()
    from app.core import audit as audit_service, events

    await events.emit_event(session, event_type="PURCHASE_REQUEST_CREATED",
                            entity_type="procurement_request", entity_id=pr.id,
                            payload={"number": pr.number, "project_id": project.id,
                                     "via": "RULE", "rule_id": rule["id"], "items": items_created},
                            organization_id=organization_id)
    await audit_service.audit(session, entity_type="procurement_request", entity_id=pr.id,
                              action="CREATE",
                              new_value={"number": pr.number, "project_id": project.id,
                                         "via": "RULE", "rule_id": rule["id"],
                                         "dedup_key": dedup_key, "items": items_created},
                              organization_id=organization_id, source="RULE")
    return {**result, "applied": True, "created": True,
            "purchase_request_id": pr.id, "number": pr.number,
            "items": items_created, "dedup_key": dedup_key}


_ACTION_EXECUTORS = {
    "CREATE_ISSUE": _action_create_issue,
    "CREATE_APPROVAL": _action_create_approval,
    "REQUIRE_APPROVAL": _action_create_approval,
    "CREATE_TASK": _action_create_task,
    "CREATE_RISK": _action_create_risk,
    "ESCALATE": _action_escalate,
    "SEND_NOTIFICATION": _action_send_notification,
    "NOTIFY": _action_send_notification,
    "BLOCK_ACTION": _action_block,
    "BLOCK": _action_block,
    "TRIGGER_AI_ANALYSIS": _action_trigger_ai_analysis,
    # ТЗ 10.10 ч.10 (реестр W14 R-10-010): раньше отсутствовали — «Неизвестный тип действия»
    "CHANGE_STATUS": _action_change_status,
    "ASSIGN_USER": _action_assign_user,
    "REQUEST_CLARIFICATION": _action_request_clarification,
    "RECALCULATE": _action_recalculate,
    # ТЗ 10.34 (реестр W15 R-10-034): net_need > 0 → заявка на закупку
    "CREATE_PURCHASE_REQUEST": _action_create_purchase_request,
}


async def execute_actions(session, *, organization_id, rule, entity_type, entity_id,
                          facts, dry_run) -> list[dict]:
    """Исполнить action правила (включая цепочку action.then); DRY_RUN — только план."""
    actions: list[dict] = []
    chain = [rule.get("action") or {}]
    node = rule.get("action") or {}
    while isinstance(node, dict) and isinstance(node.get("then"), dict):
        node = node["then"]
        chain.append(node)
    for action in chain:
        atype = (action.get("type") or "").upper()
        params = action.get("params") or {}
        if not atype:
            continue
        if dry_run:
            actions.append({"type": atype, "skipped": "dry_run", "params": params})
            continue
        executor = _ACTION_EXECUTORS.get(atype)
        if executor is None:
            actions.append({"type": atype, "error": "Неизвестный тип действия (ТЗ 10.87)"})
            continue
        try:
            result = await executor(session, organization_id=organization_id, rule=rule,
                                    entity_type=entity_type, entity_id=entity_id,
                                    facts=facts, params=params)
            actions.append(result)
        except Exception as exc:  # сбой одного действия не валит прогон (ТЗ 10.65)
            logger.exception("rule_action_failed",
                             extra={"props": {"rule_id": rule["id"], "entity_id": entity_id,
                                              "action": atype, "error": str(exc)[:200]}})
            actions.append({"type": atype, "error": str(exc)[:300]})
    return actions


# ------------------------------------------------------------------- Главный прогон

async def run_rules_for_entity(session: AsyncSession, organization_id: str, entity_type: str,
                               entity_id: str, *, trigger: str = "EVENT",
                               event_type: str | None = None,
                               old: dict | None = None) -> list[dict]:
    """Прогнать все правила сущности: RuleExecution (ТЗ 10.85) + исполнение действий.

    - org-правила со статусом ACTIVE исполняются; DRY_RUN — только лог (ТЗ 10.81);
    - builtin-системные правила (Margin Guard и др.) — всегда ACTIVE;
    - RuleExecution пишется на каждый прогон правила (matched и нет) с
      компактным context_snapshot (только плоские факты, ТЗ 10.83-10.84);
    - W15-A1 (R-10-005/R-10-006): правила фильтруются по scope-применимости;
      RuleExecution.context_snapshot несёт метадату rule_tier/rule_scope/
      conflict_policy; конфликт-политика OVERRIDE подавляет совпадающее более
      общее правило (строго меньший tier) с записью причины — при ALL_EXECUTE
      (дефолт) поведение прежнее: исполняются все matched-правила;
    - возвращает список {rule_id, rule_name, is_system, matched, dry_run, explain, actions}.
    """
    et = (entity_type or "").lower()
    facts = await build_facts(session, organization_id, et, entity_id, old=old)
    if facts is None:
        return []
    rules = await _rules_for_entity(session, organization_id, et, facts=facts)
    if not rules:
        return []
    from app.domain.rules import run_rule

    org_policy = await _org_conflict_policy(session, organization_id)
    snapshot = {et: facts.get(et), "trigger": trigger, "event_type": event_type}

    # Проход 1: оценка условий всех правил (исполнение — после разрешения конфликтов)
    evaluated: list[dict] = []
    for rule in rules:
        outcome = run_rule({**rule, "explain": []}, facts)
        outcome.explain = outcome.explain or []
        evaluated.append({"rule": rule, "outcome": outcome,
                          "tier": rule_tier(rule),
                          "policy": rule_conflict_policy(rule, org_policy)})

    # R-10-006: OVERRIDE подавляет совпадающее более общее правило (строго меньший
    # tier) с записью причины. Подавитель — matched-правило с политикой OVERRIDE
    # (из JSON action правила либо org settings). Внутри одного tier подавления нет.
    suppressed_by: dict[str, dict] = {}
    for cand in evaluated:
        if not (cand["outcome"].matched and cand["policy"] == "OVERRIDE"):
            continue
        for other in evaluated:
            if other is cand or not other["outcome"].matched:
                continue
            if other["tier"] < cand["tier"] and other["rule"]["id"] not in suppressed_by:
                suppressed_by[other["rule"]["id"]] = {
                    "rule_id": cand["rule"]["id"], "rule_name": cand["rule"]["name"],
                    "tier_suppressor": cand["tier"], "tier_suppressed": other["tier"],
                    "reason": (f"подавлено политикой OVERRIDE правилом "
                               f"«{cand['rule']['name']}» (tier {cand['tier']} > {other['tier']})")}

    results: list[dict] = []
    for item in evaluated:
        rule, outcome = item["rule"], item["outcome"]
        dry_run = bool(rule.get("dry_run"))
        suppression = suppressed_by.get(rule["id"])
        executed: list[dict] = []
        if outcome.matched and suppression is not None:
            # условие совпало, исполнение подавлено более специфичным правилом (R-10-006)
            executed = [{"type": ((rule.get("action") or {}).get("type") or ""),
                         "skipped": "suppressed_by_override",
                         "reason": suppression["reason"],
                         "suppressed_by": suppression["rule_id"]}]
        elif outcome.matched:
            rule_full = {**rule, "explain": outcome.explain}
            executed = await execute_actions(
                session, organization_id=organization_id, rule=rule_full, entity_type=et,
                entity_id=entity_id, facts=facts, dry_run=dry_run)
        # R-10-006: метадата tier/scope/политики — в RuleExecution.context_snapshot
        # (JSON-аддитивно: миграции не требуются, прежние ключи снимка сохранены)
        rule_meta = {"rule_tier": item["tier"], "rule_scope": str(rule.get("scope") or "ORGANIZATION").upper(),
                     "conflict_policy": item["policy"]}
        if suppression is not None:
            rule_meta["suppressed_by"] = suppression["rule_id"]
            rule_meta["suppression_reason"] = suppression["reason"]
        session.add(RuleExecution(
            organization_id=organization_id,
            rule_id=rule["id"], entity_type=et.upper(), entity_id=entity_id,
            condition_result=bool(outcome.matched),
            actions_executed=executed or None,
            context_snapshot={**rule_meta, **snapshot},
            dry_run=dry_run,
        ))
        result = {"rule_id": rule["id"], "rule_name": rule["name"],
                  "is_system": rule["is_system"], "matched": bool(outcome.matched),
                  "dry_run": dry_run, "explain": outcome.explain, "actions": executed,
                  "tier": item["tier"], "scope": str(rule.get("scope") or "ORGANIZATION").upper(),
                  "conflict_policy": item["policy"]}
        if suppression is not None:
            result["suppressed_by"] = suppression["rule_id"]
            result["suppression_reason"] = suppression["reason"]
        results.append(result)
    if any(r["matched"] for r in results):
        logger.info("rules_executed", extra={"props": {
            "entity_type": et, "entity_id": entity_id, "trigger": trigger,
            "matched": sum(1 for r in results if r["matched"]), "rules": len(results)}})
    return results


async def resolve_event_entity(session: AsyncSession, organization_id: str,
                               aggregate_type: str, entity_id: str) -> tuple[str, str] | None:
    """aggregate_type события → (entity_type правил, entity_id).

    Resource-CRUD события (crud.py) несут множественное имя ресурса ("projects"),
    сервисные — единственное ("project"); specification/change_request
    транслируются в их проект (правила PROJECT — Change Impact, ТЗ 10.16-10.17).
    """
    at = (aggregate_type or "").lower()
    at = _AGGREGATE_ALIASES.get(at, at)
    if at in _BUILDERS:
        return at, entity_id
    if at == "specification":
        spec = (await session.execute(select(Specification.project_id).where(
            Specification.id == entity_id, Specification.organization_id == organization_id))).scalar()
        return ("project", spec) if spec else None
    if at == "change_request":
        cr = (await session.execute(select(ChangeRequest.project_id).where(
            ChangeRequest.id == entity_id, ChangeRequest.organization_id == organization_id))).scalar()
        return ("project", cr) if cr else None
    return None
