"""Margin Guard — ЕДИНАЯ точка бизнес-защиты КП (P0-2).

Требование протокола P0-2: ни один endpoint или альтернативный путь изменения
статуса КП не должен позволять перевести КП в APPROVED при марже ниже
критического порога в обход Margin Guard.

Модуль — единственный источник оценки нарушения:
  evaluate_quote_guard()   — расчёт статуса порога по последней версии КП;
  active_override()        — легализованный override для конкретного КП;
  enforce_quote_margin_guard() — проверка «можно ли установить APPROVED».

Все пути изменения статуса КП обязаны проходить через enforce_quote_margin_guard:
  - POST /quotes/{id}/transition           (через quote_transition_service);
  - PATCH  /quotes/{id} {"status": ...}    (через lifecycle_service.enforce_patch_status);
  - POST  /approval-requests/{id}/approve  (_apply_decision_to_entity).

Override здесь НЕ создаётся — только проверяется. Создание — строго через
POST /quotes/{id}/margin-override (7-шаговая последовательность + аудит).
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BusinessRuleBlocked
from app.domain.finance import margin_guard_status
from app.models.quotes import Quote, QuoteVersion
from app.models.tenancy import Organization

# violation_type, под который выдаётся override (конкретное выявленное нарушение)
VIOLATION_MARGIN_BELOW_CRITICAL = "MARGIN_BELOW_CRITICAL"

# Валидный override: entity=quote + EXECUTED. Override относится к конкретному
# КП (и его версии) — глобальных настроек он не касается и «отключить Guard»
# не может: порог продолжает действовать для всех остальных КП.


async def load_org_thresholds(session: AsyncSession, organization_id: str) -> dict:
    """Пороги организации (single source: настройки org)."""
    org = (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()
    settings = (org.settings or {}) if org else {}
    return {
        "minimum_margin": float(settings.get("minimum_margin", 18.0)),
        "critical_margin": float(settings.get("critical_margin", 10.0)),
    }


async def latest_quote_version(session: AsyncSession, quote: Quote) -> QuoteVersion | None:
    return (await session.execute(select(QuoteVersion).where(QuoteVersion.quote_id == quote.id)
                                  .order_by(QuoteVersion.version_number.desc()).limit(1))).scalars().first()


async def evaluate_quote_guard(session: AsyncSession, organization_id: str, quote: Quote) -> dict:
    """Оценка Margin Guard для КП по последней версии (нарушение считается заново).

    Возвращает {status, message, margin_percent, minimum_margin, critical_margin,
    quote_version_id, violation}. Статус пересчитывается ВСЕГДА из данных версии —
    поэтому после override нарушение остаётся видимым (override его не «стирает»).
    """
    version = await latest_quote_version(session, quote)
    thresholds = await load_org_thresholds(session, organization_id)
    margin = float(version.margin_percent or 0) if version else 0.0
    guard = margin_guard_status(margin, thresholds["minimum_margin"], thresholds["critical_margin"])
    return {
        **guard,
        "margin_percent": margin,
        **thresholds,
        "quote_version_id": version.id if version else None,
        "quote_version_number": version.version_number if version else None,
        "violation": guard["status"] == "BLOCKED",
    }


async def active_override(session: AsyncSession, organization_id: str, quote_id: str):
    """Действующий override для конкретного КП (entity-scoped, не глобальный).

    Валиден только EXECUTED-override конкретного КП данной организации,
    относящийся к нарушению MARGIN_BELOW_CRITICAL.
    """
    from app.models.quotes import OverrideRecord

    return (await session.execute(select(OverrideRecord).where(
        OverrideRecord.organization_id == organization_id,
        OverrideRecord.entity == "quote",
        OverrideRecord.entity_id == quote_id,
        OverrideRecord.violation_type == VIOLATION_MARGIN_BELOW_CRITICAL,
        OverrideRecord.result == "EXECUTED",
    ).order_by(OverrideRecord.created_at.desc()).limit(1))).scalars().first()


async def enforce_quote_margin_guard(session: AsyncSession, auth, quote: Quote, to_status: str) -> dict | None:
    """Единая защита: можно ли перевести КП в to_status (сегодня — APPROVED).

    - to_status != APPROVED            → None (Guard ограничен переходом в APPROVED);
    - guard OK/WARNING                 → None (легальные пути: прямое утверждение /
                                         согласование с quote.approve);
    - guard BLOCKED + override есть    → {"override": record} (легальный override уже выдан);
    - guard BLOCKED + override нет     → BusinessRuleBlocked 409 с подсказкой.
    """
    if to_status != "APPROVED":
        return None
    guard = await evaluate_quote_guard(session, auth.organization_id, quote)
    if guard["status"] != "BLOCKED":
        return None
    override = await active_override(session, auth.organization_id, quote.id)
    if override:
        return {"override": override, "guard": guard}
    raise BusinessRuleBlocked(
        f"{guard['message']} Утверждение запрещено Margin Guard. Доступен управляемый override: "
        "POST /quotes/{id}/margin-override (право margin.override, причина, влияние, подтверждение, аудит).")
