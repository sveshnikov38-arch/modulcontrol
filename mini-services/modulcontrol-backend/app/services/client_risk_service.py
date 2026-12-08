"""Client Risk (W15-A2, R-10-073, ТЗ 10.73) — риск клиента по ФАКТИЧЕСКИМ данным.

Первисточник — ТЗ §10.73 «Client Risk Rules»:

    payment history | negotiation cycle | change frequency | claim history

    «Но все выводы должны быть основаны на фактических данных.»

Канон данных (честность превыше полноты):
- КАЖДАЯ метрика считается запросом к СУЩЕСТВУЮЩИМ моделям (Revenue, Quote/Contract,
  ChangeRequest, Issue, Project) в рамках организации; нет данных по метрике → None
  (никаких нулей вместо «неизвестно» и никаких выдуманных средних);
- payment просрочки: отдельной модели платежей в контуре нет (финансовый канон —
  Revenue/Cost/Acts). Честный прокси по существующей finance-модели: Revenue со
  статусом PLANNED и датой в прошлом по проектам клиента = запланированный платёж,
  не признанный в срок (просроченный ожидаемый платёж). Прокси явно помечен в
  methodology; модель платежей появится — прокси заменяется без смены контракта;
- negotiation cycle: среднее дней RFQ → КП / договор (цепочка Contract →
  Quote.rfq_id → Rfq), только по реальным парам;
- change frequency: число ChangeRequest по проектам клиента (история изменений);
- claims: число Issues по проектам клиента (история претензий/проблем);
- вердикт (low/medium/high) — пороги из Organization.settings['client_risk']
  (безопасные дефолты ниже); нет НИ ОДНОЙ метрики → verdict insufficient_data.

Модуль read-only: ничего не создаёт и не меняет (факты для Rules Engine
rule_engine._rfq_facts + тонкий GET /clients/{id}/risk).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.commercial import Client, Rfq
from app.models.finance import Issue, Revenue
from app.models.projects import ChangeRequest, Contract, Project
from app.models.quotes import Quote

logger = logging.getLogger("modulcontrol.client_risk")

SETTING_KEY = "client_risk"

# Безопасные дефолты порогов (ТЗ 10.89: org customization; дефолт консервативный —
# «горячих» ложных эскалаций на пустых данных нет).
DEFAULT_THRESHOLDS: dict[str, float] = {
    "payment_overdue_medium": 1,     # ≥1 просроченного ожидаемого платежа — attention
    "payment_overdue_high": 3,
    "negotiation_days_medium": 45,   # затянутый цикл переговоров
    "negotiation_days_high": 90,
    "changes_medium": 3,             # частые изменения (за историю клиента)
    "changes_high": 6,
    "claims_medium": 2,              # претензии/проблемы по проектам клиента
    "claims_high": 5,
}

# Терминальные статусы Issues, не считающиеся живой претензией (для open-среза;
# total-история претензий считается без статусного фильтра).
_CLAIM_CLOSED_STATUSES = ("CLOSED", "REJECTED", "ACCEPTED_RISK")


def _client_risk_settings(org_settings: dict | None) -> dict[str, float]:
    """Пороги из Organization.settings['client_risk'] (неверное значение → дефолт)."""
    raw = (org_settings or {}).get(SETTING_KEY) or {}
    out: dict[str, float] = {}
    for key, default in DEFAULT_THRESHOLDS.items():
        try:
            value = float(raw.get(key)) if raw.get(key) is not None else default
        except (TypeError, ValueError):
            value = default
        out[key] = value
    return out


async def _org_settings(session: AsyncSession, organization_id: str) -> dict:
    from app.models.tenancy import Organization

    row = (await session.execute(select(Organization.settings).where(
        Organization.id == organization_id))).scalar()
    return row or {}


async def _project_ids(session: AsyncSession, organization_id: str, client_id: str) -> list[str]:
    return list((await session.execute(select(Project.id).where(
        Project.organization_id == organization_id,
        Project.client_id == client_id))).scalars().all())


async def _payment_metrics(session: AsyncSession, organization_id: str,
                           project_ids: list[str]) -> dict | None:
    """Просроченные ожидаемые платежи: Revenue PLANNED с датой в прошлом.

    Нет проектов / нет ни одной Revenue-строки клиента → None (данных о платежах
    нет — честно); иначе count/amount (0 — реальный факт «просрочек нет»).
    """
    if not project_ids:
        return None
    rows = (await session.execute(
        select(Revenue.date, Revenue.amount).where(
            Revenue.organization_id == organization_id,
            Revenue.project_id.in_(project_ids),
            Revenue.status == "PLANNED"))).all()
    if not rows:
        return None
    today = datetime.now(timezone.utc).date()
    count, amount = 0, 0.0
    for rdate, amt in rows:
        if rdate is None:
            continue
        d = rdate.date() if isinstance(rdate, datetime) else rdate
        if d < today:
            count += 1
            amount += float(amt or 0)
    return {"count": count, "amount": round(amount, 2)}


async def _negotiation_cycle_days(session: AsyncSession, organization_id: str,
                                  client_id: str) -> float | None:
    """Средняя длительность переговоров: RFQ → КП/договор (дни, по реальным парам)."""
    rfq_rows = (await session.execute(select(Rfq.id, Rfq.created_at).where(
        Rfq.organization_id == organization_id,
        Rfq.client_id == client_id))).all()
    rfq_created = {rid: rc for rid, rc in rfq_rows if rc is not None}
    if not rfq_created:
        return None
    durations: list[float] = []
    quotes = (await session.execute(select(Quote.rfq_id, Quote.created_at).where(
        Quote.organization_id == organization_id,
        Quote.client_id == client_id,
        Quote.rfq_id.is_not(None)))).all()
    for rfq_id, q_created in quotes:
        start = rfq_created.get(rfq_id)
        if start is None or q_created is None:
            continue
        durations.append(max(0.0, (q_created - start).total_seconds() / 86400.0))
    contracts = (await session.execute(select(Contract.quote_id, Contract.created_at).where(
        Contract.organization_id == organization_id,
        Contract.client_id == client_id,
        Contract.quote_id.is_not(None)))).all()
    if contracts:
        quote_rows = (await session.execute(select(Quote.id, Quote.rfq_id).where(
            Quote.id.in_([qid for qid, _ in contracts])))).all()
        rfq_of_quote = {qid: rid for qid, rid in quote_rows}
        for qid, c_created in contracts:
            start = rfq_created.get(rfq_of_quote.get(qid))
            if start is None or c_created is None:
                continue
            durations.append(max(0.0, (c_created - start).total_seconds() / 86400.0))
    if not durations:
        return None
    return round(sum(durations) / len(durations), 1)


async def _change_frequency(session: AsyncSession, organization_id: str,
                            project_ids: list[str]) -> int | None:
    """История изменений по проектам клиента (ChangeRequest); нет проектов → None."""
    if not project_ids:
        return None
    count = (await session.execute(
        select(func.count(ChangeRequest.id)).where(
            ChangeRequest.organization_id == organization_id,
            ChangeRequest.project_id.in_(project_ids)))).scalar() or 0
    return int(count)


async def _claims_count(session: AsyncSession, organization_id: str,
                        project_ids: list[str]) -> dict | None:
    """История претензий: Issues по проектам клиента (total + открытые)."""
    if not project_ids:
        return None
    rows = (await session.execute(select(Issue.status).where(
        Issue.organization_id == organization_id,
        Issue.project_id.in_(project_ids)))).all()
    return {"total": len(rows),
            "open": sum(1 for (st,) in rows if st not in _CLAIM_CLOSED_STATUSES)}


def _level(value: float | None, medium: float, high: float) -> str | None:
    if value is None:
        return None
    if value >= high:
        return "high"
    if value >= medium:
        return "medium"
    return "low"


async def compute_client_risk(session: AsyncSession, organization_id: str,
                              client_id: str) -> dict:
    """Полный расчёт риска клиента (read-only). Контракт — см. докстринг модуля.

    Возвращает метрики (None = нет данных), вердикт low/medium/high (или
    insufficient_data) и methodology (основание каждой метрики — ТЗ 10.73).
    """
    client = (await session.execute(select(Client.id).where(
        Client.id == client_id, Client.organization_id == organization_id))).scalar()
    if client is None:
        return {"verdict": "insufficient_data", "data_state": "CLIENT_NOT_FOUND",
                "metrics": {}, "levels": {}, "thresholds": {},
                "methodology": {"error": "клиент не найден в организации"}}
    thresholds = _client_risk_settings(await _org_settings(session, organization_id))
    project_ids = await _project_ids(session, organization_id, client_id)
    payments = await _payment_metrics(session, organization_id, project_ids)
    cycle_days = await _negotiation_cycle_days(session, organization_id, client_id)
    changes = await _change_frequency(session, organization_id, project_ids)
    claims = await _claims_count(session, organization_id, project_ids)

    levels = {
        "payment": _level(payments["count"] if payments else None,
                          thresholds["payment_overdue_medium"],
                          thresholds["payment_overdue_high"]),
        "negotiation": _level(cycle_days, thresholds["negotiation_days_medium"],
                              thresholds["negotiation_days_high"]),
        "changes": _level(changes, thresholds["changes_medium"], thresholds["changes_high"]),
        "claims": _level(claims["total"] if claims else None,
                         thresholds["claims_medium"], thresholds["claims_high"]),
    }
    present = [v for v in levels.values() if v is not None]
    if not present:
        verdict = "insufficient_data"
    elif "high" in present:
        verdict = "high"
    elif "medium" in present:
        verdict = "medium"
    else:
        verdict = "low"
    return {
        "verdict": verdict,
        "data_state": "OK" if present else "INSUFFICIENT_DATA",
        "metrics": {
            "payment_overdue": payments,
            "negotiation_cycle_days": cycle_days,
            "change_frequency": changes,
            "claims": claims,
        },
        "levels": levels,
        "thresholds": thresholds,
        "methodology": {
            "payment_overdue": "Revenue PLANNED с датой в прошлом по проектам клиента "
                               "(прокси просрочки платежа по finance-модели; отдельной "
                               "модели платежей в контуре нет — прокси помечен явно)",
            "negotiation_cycle_days": "среднее дней RFQ → КП/договор по реальным парам",
            "change_frequency": "число ChangeRequest по проектам клиента",
            "claims": "число Issues по проектам клиента (total/open)",
            "verdict": "low/medium/high по порогам org settings client_risk; "
                       "нет метрик вовсе → insufficient_data",
        },
    }


async def rfq_client_risk_facts(session: AsyncSession, organization_id: str,
                                client_id: str) -> dict[str, Any]:
    """Плоские факты client_risk_* для Rules Engine (ТЗ 10.83-10.84).

    Ключи (None = нет данных по метрике — правило с exists-оператором молчит):
    client_risk_verdict, client_risk_data_state, client_risk_payment_overdue_count,
    client_risk_payment_overdue_amount, client_risk_negotiation_cycle_days,
    client_risk_change_frequency, client_risk_claims, client_risk_claims_open.
    """
    result = await compute_client_risk(session, organization_id, client_id)
    metrics = result.get("metrics") or {}
    payments = metrics.get("payment_overdue") or {}
    claims = metrics.get("claims") or {}
    return {
        "client_risk_verdict": result.get("verdict"),
        "client_risk_data_state": result.get("data_state"),
        "client_risk_payment_overdue_count": payments.get("count"),
        "client_risk_payment_overdue_amount": payments.get("amount"),
        "client_risk_negotiation_cycle_days": metrics.get("negotiation_cycle_days"),
        "client_risk_change_frequency": metrics.get("change_frequency"),
        "client_risk_claims": claims.get("total"),
        "client_risk_claims_open": claims.get("open"),
    }
