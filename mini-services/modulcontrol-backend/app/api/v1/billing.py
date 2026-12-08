"""Billing API: статус тарифа, потребление лимитов, подключение подписки (запрос 12).

Оплата в локальной сборке эмулируется: POST /billing/subscribe активирует подписку
сразу (аудит пишется с source=WEB_UI, платёжный провайдер подключается в облаке).
"""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.billing import (
    PLAN_LABELS,
    billing_summary,
    effective_plan,
    enforce_limit,
    plan_catalog,
    usage,
)
from app.core.context import AuthContext, get_auth
from app.core.db import get_session, utcnow
from app.core.envelope import ok
from app.core.errors import NotFound, ValidationFailed
from app.models.tenancy import Organization

router = APIRouter()


async def _load_org(session: AsyncSession, org_id: str) -> Organization:
    org = (await session.execute(select(Organization).where(Organization.id == org_id))).scalars().first()
    if not org:
        raise NotFound("Организация не найдена")
    return org


@router.get("/billing/status")
async def billing_status(session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Состояние тарифа: план, счётчик остатка, лимиты и потребление (для ЛК и настройки)."""
    org = await _load_org(session, auth.organization_id)
    summary = billing_summary(org)
    summary["usage"] = await usage(session, org.id)
    summary["days_left"] = (
        round(summary["hours_left"] / 24, 1) if summary["hours_left"] is not None else None
    )
    return ok(summary)


class SubscribeIn(BaseModel):
    plan: str  # FREE | PRO_MONTHLY | PRO_YEARLY


@router.post("/billing/subscribe")
async def subscribe(body: SubscribeIn, session: AsyncSession = Depends(get_session),
                    auth: AuthContext = Depends(get_auth)):
    """Подключение тарифа. Демо-платёж: подписка активируется сразу."""
    auth.require("admin.settings")
    if body.plan not in ("FREE", "PRO_MONTHLY", "PRO_YEARLY"):
        raise ValidationFailed("Неизвестный тариф. Доступны: FREE, PRO_MONTHLY, PRO_YEARLY")
    org = await _load_org(session, auth.organization_id)
    if org.is_demo:
        raise ValidationFailed("Демо-организация работает на безлимитном стенде, тариф подключать не нужно")
    old_plan = org.plan
    now = utcnow()
    if body.plan == "FREE":
        org.plan = "FREE"
        org.subscription_status = "FREE"
        org.plan_ends_at = None
        org.billing_cycle = None
    elif body.plan == "PRO_MONTHLY":
        org.plan = "PRO_MONTHLY"
        org.subscription_status = "ACTIVE"
        org.plan_ends_at = now + dt.timedelta(days=30)
        org.billing_cycle = "MONTHLY"
    else:
        org.plan = "PRO_YEARLY"
        org.subscription_status = "ACTIVE"
        org.plan_ends_at = now + dt.timedelta(days=365)
        org.billing_cycle = "YEARLY"
    await audit_service.audit(
        session, entity_type="organization", entity_id=org.id, action="SUBSCRIBE",
        old_value={"plan": old_plan}, new_value={"plan": org.plan, "cycle": org.billing_cycle},
        organization_id=org.id, source="WEB_UI")
    await session.commit()
    summary = billing_summary(org)
    summary["usage"] = await usage(session, org.id)
    summary["days_left"] = (
        round(summary["hours_left"] / 24, 1) if summary["hours_left"] is not None else None
    )
    return ok(summary)


@router.get("/billing/plans")
async def plans(auth: AuthContext = Depends(get_auth)):
    """Каталог тарифов для страниц оплаты."""
    return ok(plan_catalog())
