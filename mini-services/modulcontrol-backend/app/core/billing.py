"""Биллинг: пробный период, платные подписки, бесплатный тариф и лимиты (запрос 12).

Модель тарифов:
- TRIAL — пробный период 5 дней с момента регистрации, полный функционал PRO;
- PRO_MONTHLY / PRO_YEARLY — платные подписки (месячная / годовая со скидкой);
- FREE — бесплатный тариф с ограниченным функционалом (PLAN_LIMITS["FREE"]).

Эффективный тариф вычисляется по времени: истёкший TRIAL/PRO → FREE.
Все проверки лимитов идут через enforce_limit (запись) / billing_status (UI).
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import utcnow
from app.core.errors import BusinessRuleBlocked

# W1-4: роли/пользователи для адресации бюджетных уведомлений (ленивый импорт
# моделей внутри функций — как принято в этом модуле)

TRIAL_DAYS = 5
WARNING_HOURS = 24  # за сутки до конца периода — предложение перейти на платный тариф

PRO_PRICE_MONTHLY = 2990.0
PRO_PRICE_YEARLY = 23900.0  # ≈ 1 992 ₽/мес — экономия 33% против месячной
YEARLY_SAVINGS_PERCENT = 33

PLAN_LABELS: dict[str, str] = {
    "TRIAL": "Пробный период (все функции PRO)",
    "FREE": "Бесплатный",
    "PRO_MONTHLY": "PRO · месячная подписка",
    "PRO_YEARLY": "PRO · годовая подписка",
}

PLAN_LABELS_SHORT: dict[str, str] = {
    "TRIAL": "Пробный период",
    "FREE": "Бесплатный",
    "PRO_MONTHLY": "PRO · месяц",
    "PRO_YEARLY": "PRO · год",
}

# None/пустой dict = без ограничений; False = функция недоступна; число = максимум
PLAN_LIMITS: dict[str, dict] = {
    "TRIAL": {},
    "PRO_MONTHLY": {},
    "PRO_YEARLY": {},
    "FREE": {
        "users": 2,                # владелец + 1 сотрудник
        "custom_roles": 1,         # одна своя роль
        "projects": 3,
        "leads": 25,
        "rfqs": 10,
        "quotes": 10,
        "clients": 5,
        "suppliers": 5,
        "documents": 25,
        "ai_runs_month": 30,
        "integrations": False,     # интеграции / webhooks
        "api_keys": False,         # внешние API-ключи
        "import_export": False,    # импорт/экспорт данных
        "local_edition": False,    # локальная установка
    },
}

LIMIT_UNITS: dict[str, str] = {
    "users": "пользователей",
    "custom_roles": "собственных ролей",
    "projects": "проектов",
    "leads": "лидов",
    "rfqs": "RFQ",
    "quotes": "КП",
    "clients": "клиентов",
    "suppliers": "поставщиков",
    "documents": "документов",
    "ai_runs_month": "AI-запросов в месяц",
}

FEATURE_LABELS: dict[str, str] = {
    "integrations": "Интеграции и webhooks",
    "api_keys": "Внешние API-ключи",
    "import_export": "Импорт/экспорт данных",
    "local_edition": "Локальная версия",
}

LIMIT_FEATURE_LABELS: dict[str, str] = {**LIMIT_UNITS, **FEATURE_LABELS}

USAGE_KEYS = ["users", "projects", "leads", "rfqs", "quotes", "clients", "suppliers", "documents"]

_PAID_PLANS = ("PRO_MONTHLY", "PRO_YEARLY")


def effective_plan(org) -> str:
    """Фактически действующий тариф с учётом сроков: истёкший TRIAL/PRO → FREE."""
    if getattr(org, "is_demo", False):
        return "PRO_YEARLY"  # демо-организация — без ограничений, биллинг скрыт
    if org.plan == "FREE":
        return "FREE"  # бесплатный тариф выбран явно — окно пробного периода не действует
    now = utcnow()
    if org.plan in _PAID_PLANS:
        if org.plan_ends_at and org.plan_ends_at > now:
            return org.plan
        return "FREE"
    # TRIAL и legacy-планы (PROFESSIONAL и т.п.) живут в окне пробного периода
    if org.trial_ends_at and org.trial_ends_at > now:
        return "TRIAL"
    return "FREE"


def plan_limits(plan: str) -> dict:
    return PLAN_LIMITS.get(plan) or {}


def month_start() -> dt.datetime:
    now = utcnow()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


# ------------------------------------------------------------------ W1-4 / GAP-028 (DEF-030)
# Enforce денежного AI-бюджета: ai_monthly_budget_limit учитывается ДО вызова
# провайдера (gateway.generate), превышение → машинный отказ (fail-closed) либо
# деградация на mock — политика организации ai_budget_policy (по умолчанию
# degrade_mock, В10-дефолт). Уведомление при 80% — раз в месяц на организацию.

AI_BUDGET_WARN_RATIO = 0.8


async def ai_budget_status(session: AsyncSession, organization_id: str) -> dict:
    """Состояние денежного AI-бюджета организации за текущий месяц.

    limit — org.settings.ai_monthly_budget_limit (0/None = без лимита);
    spent — Σ ai_runs.cost с начала месяца; policy — ai_budget_policy:
    'degrade_mock' (по умолчанию) | 'reject'.
    """
    from app.models.ai import AiRun
    from app.models.tenancy import Organization

    org = (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()
    settings_map = dict(org.settings or {}) if org else {}
    limit = float(settings_map.get("ai_monthly_budget_limit") or 0)
    spent = float((await session.execute(
        select(func.coalesce(func.sum(AiRun.cost), 0.0)).where(
            AiRun.organization_id == organization_id,
            AiRun.started_at >= month_start())
    )).scalar() or 0.0)
    return {
        "limit": limit,
        "spent": spent,
        "ratio": (spent / limit) if limit > 0 else 0.0,
        "policy": str(settings_map.get("ai_budget_policy") or "degrade_mock"),
    }


async def _notify_budget(session: AsyncSession, organization_id: str, *,
                         severity: str, title: str, message: str, warn_kind: str) -> None:
    """IN_APP-уведомление владельцам/админам + событие в events/outbox.

    warn_kind ('WARN80'/'EXCEEDED') — дедуп: одно уведомление этого вида на
    организацию в текущем месяце (предупреждение не спамит на каждом вызове).

    Пишется в сессии ВЫЗЫВАЮЩЕГО: при reject-политике generate() коммитит
    отказ (событие+уведомление) ПЕРЕД ре-рейзом BusinessRuleBlocked, поэтому
    фиксация переживает отказ вызова; при ok/degrade фиксация уходит с обычным
    коммитом вызывающего потока (SQLite-безопасно, без вложенных сессий).
    """
    from app.core import audit as audit_service
    from app.core import events
    from app.models.integrations import Notification
    from app.models.tenancy import Role, User, UserRole

    month_open = month_start()
    existing = (await session.execute(
        select(Notification.id).where(
            Notification.organization_id == organization_id,
            Notification.entity_type == "ai_budget",
            Notification.entity_id == f"{organization_id}:{warn_kind}",
            Notification.created_at >= month_open).limit(1))).scalars().first()
    await events.emit_event(session,
                            event_type="AI_BUDGET_EXCEEDED" if warn_kind == "EXCEEDED" else "AI_BUDGET_WARN80",
                            entity_type="organization", entity_id=organization_id,
                            payload={"kind": warn_kind, "title": title, "message": message})
    if existing:
        return  # событие фиксируется, повторного IN_APP-уведомления нет
    admins = (await session.execute(
        select(User.id)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(UserRole.organization_id == organization_id,
               Role.name.in_(["ADMIN", "OWNER"])))).scalars().all()
    for uid in dict.fromkeys(admins):
        await audit_service.notify(
            session, user_id=uid, type="SYSTEM_ALERT", title=title, message=message,
            severity=severity, entity_type="ai_budget", entity_id=f"{organization_id}:{warn_kind}",
            organization_id=organization_id)


async def enforce_ai_budget(session: AsyncSession, organization_id: str) -> dict:
    """Проверка бюджета ДО вызова провайдера (GAP-028 критерий 1/2).

    Возвращает {'action': 'ok'|'degrade'|'reject', ...}:
    - 'ok'      — лимит не задан или израсходовано < 100%;
    - 'degrade' — превышение, политика degrade_mock: платный вызов запрещён,
                  вызывающий обязан использовать mock (fail-closed для провайдера);
    - 'reject'  — превышение, политика reject: BusinessRuleBlocked (ai_run не создаётся).
    При ratio >= 80% (но < 100%) — разовое WARN80-уведомление.
    """
    status = await ai_budget_status(session, organization_id)
    limit, spent = status["limit"], status["spent"]
    if limit <= 0:
        return {**status, "action": "ok"}
    if spent < limit:
        if status["ratio"] >= AI_BUDGET_WARN_RATIO:
            await _notify_budget(
                session, organization_id, severity="WARNING", warn_kind="WARN80",
                title=f"AI-бюджет израсходован на {status['ratio'] * 100:.0f}%",
                message=f"Потрачено {spent:.4f} из {limit:.4f} за текущий месяц.")
        return {**status, "action": "ok"}
    # превышение
    await _notify_budget(
        session, organization_id, severity="CRITICAL", warn_kind="EXCEEDED",
        title="AI-бюджет исчерпан",
        message=f"Потрачено {spent:.4f} при лимите {limit:.4f} за текущий месяц. "
                f"Политика: {status['policy']}.")
    if status["policy"] == "reject":
        raise BusinessRuleBlocked(
            f"Исчерпан месячный AI-бюджет организации: {spent:.4f} из {limit:.4f}. "
            "Вызов модели заблокирован (fail-closed, ТЗ 11.43).",
            details={"limit": limit, "spent": spent, "policy": status["policy"]},
            code="BUDGET_EXCEEDED")
    return {**status, "action": "degrade"}


async def _count(session: AsyncSession, model, org_id: str, *, since: dt.datetime | None = None) -> int:
    query = select(func.count()).select_from(model).where(model.organization_id == org_id)
    if hasattr(model, "deleted_at"):
        query = query.where(model.deleted_at.is_(None))
    if since is not None and hasattr(model, "created_at"):
        query = query.where(model.created_at >= since)
    return (await session.execute(query)).scalar() or 0


async def usage(session: AsyncSession, org_id: str) -> dict[str, int]:
    """Текущее потребление по лимитируемым сущностям (для UI)."""
    from app.models.commercial import Client, Lead, Rfq, Supplier
    from app.models.documents import Document
    from app.models.projects import Project
    from app.models.quotes import Quote
    from app.models.tenancy import OrganizationMember

    return {
        "users": await _count(session, OrganizationMember, org_id),
        "projects": await _count(session, Project, org_id),
        "leads": await _count(session, Lead, org_id),
        "rfqs": await _count(session, Rfq, org_id),
        "quotes": await _count(session, Quote, org_id),
        "clients": await _count(session, Client, org_id),
        "suppliers": await _count(session, Supplier, org_id),
        "documents": await _count(session, Document, org_id),
        "ai_runs_month": await _count(session, AiTaskModel(), org_id, since=month_start()),
    }


def AiTaskModel():
    from app.models.ai import AiTask

    return AiTask


def _model_for_key(key: str):
    """Модель по умолчанию для лимита (используется, когда не передана явно)."""
    if key == "custom_roles":
        from app.models.tenancy import Role

        return Role
    if key == "users":
        from app.models.tenancy import OrganizationMember

        return OrganizationMember
    if key == "ai_runs_month":
        from app.models.ai import AiTask

        return AiTask
    return None


async def enforce_limit(session: AsyncSession, org, key: str, *, model=None) -> None:
    """Жёсткая проверка лимита тарифа. Превышение → BusinessRuleBlocked (код LIMIT_REACHED)."""
    plan = effective_plan(org)
    limits = plan_limits(plan)
    if key not in limits:
        return  # тариф без ограничений по этому измерению
    limit = limits[key]
    if limit is False:
        raise BusinessRuleBlocked(
            f"«{FEATURE_LABELS.get(key, key)}» недоступно на бесплатном тарифе. "
            "Подключите платный тариф, чтобы открыть функцию.",
            details={"limit_key": key, "plan": plan, "kind": "feature"},
            code="LIMIT_REACHED",
        )
    if limit is True or not isinstance(limit, int):
        return
    since = month_start() if key == "ai_runs_month" else None
    target = model or _model_for_key(key)
    if target is None:
        return
    current = await _count(session, target, org.id, since=since)
    if current >= limit:
        raise BusinessRuleBlocked(
            f"Лимит бесплатного тарифа: не более {limit} {LIMIT_UNITS.get(key, key)} "
            f"(сейчас — {current}). Подключите платный тариф, чтобы снять ограничение.",
            details={"limit_key": key, "limit": limit, "current": current, "plan": plan, "kind": "count"},
            code="LIMIT_REACHED",
        )


async def enforce_limit_by_org_id(session: AsyncSession, org_id: str, key: str, *, model=None) -> None:
    """Удобная обёртка: подгружает организацию и проверяет лимит."""
    from app.models.tenancy import Organization

    org = (await session.execute(select(Organization).where(Organization.id == org_id))).scalars().first()
    if org:
        await enforce_limit(session, org, key, model=model)


def billing_summary(org) -> dict:
    """Краткое биллинг-состояние организации (кладётся в /auth/me и /billing/status)."""
    plan = effective_plan(org)
    now = utcnow()
    deadline = org.plan_ends_at if org.plan in _PAID_PLANS else org.trial_ends_at
    hours_left: float | None = None
    if deadline:
        hours_left = max(0.0, (deadline - now).total_seconds() / 3600.0)
    expires_soon = bool(
        plan != "FREE" and hours_left is not None and 0 < hours_left <= WARNING_HOURS
    )
    return {
        "plan": plan,
        "plan_label": PLAN_LABELS[plan],
        "plan_label_short": PLAN_LABELS_SHORT[plan],
        "raw_plan": org.plan,
        "billing_cycle": org.billing_cycle,
        "trial_ends_at": org.trial_ends_at.isoformat() if org.trial_ends_at else None,
        "plan_ends_at": org.plan_ends_at.isoformat() if org.plan_ends_at else None,
        "hours_left": round(hours_left, 1) if hours_left is not None else None,
        "expires_soon": expires_soon,
        "expired": plan == "FREE" and org.plan in ("TRIAL", *_PAID_PLANS),
        "is_demo": bool(org.is_demo),
        "limits": plan_limits(plan),
        "catalog": plan_catalog(),
    }


def plan_catalog() -> list[dict]:
    """Каталог предложений для UI: бесплатный + две платные подписки (запрос 12.1)."""
    monthly_equiv = round(PRO_PRICE_YEARLY / 12)
    return [
        {
            "code": "FREE",
            "name": "Бесплатный",
            "price": 0,
            "per": "навсегда",
            "monthly_equivalent": 0,
            "savings_percent": 0,
            "description": "Для небольших команд и знакомства с системой",
            "limits": PLAN_LIMITS["FREE"],
        },
        {
            "code": "PRO_MONTHLY",
            "name": "PRO · месяц",
            "price": PRO_PRICE_MONTHLY,
            "per": "₽ в месяц",
            "monthly_equivalent": PRO_PRICE_MONTHLY,
            "savings_percent": 0,
            "description": "Полный функционал без ограничений, оплата каждый месяц",
            "limits": {},
        },
        {
            "code": "PRO_YEARLY",
            "name": "PRO · год",
            "price": PRO_PRICE_YEARLY,
            "per": "₽ в год",
            "monthly_equivalent": monthly_equiv,
            "savings_percent": YEARLY_SAVINGS_PERCENT,
            "description": "Тот же полный функционал со скидкой при годовой оплате",
            "limits": {},
        },
    ]


# ------------------------------------------------------------------ W14 Block D (R-11-039)
# Дневной AI-бюджет + per-user/per-agent лимиты (ТЗ 11.43: daily AI budget,
# per-user limit, per-agent limit). Месячный денежный лимит — enforce_ai_budget
# выше (gateway, до вызова провайдера); эти лимиты проверяются Orchestrator'ом
# ДО создания AiTask (run_agent) — превышение WARNING/BLOCK по политике.

def _day_start() -> dt.datetime:
    return utcnow().replace(hour=0, minute=0, second=0, microsecond=0)


async def ai_usage_status(session: AsyncSession, organization_id: str,
                          agent_code: str | None = None, user_id: str | None = None) -> dict:
    """Состояние дневных AI-лимитов организации: spend/runs за сегодня."""
    from app.models.ai import AiRun, AiTask
    from app.models.tenancy import Organization

    org = (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()
    settings_map = dict(org.settings or {}) if org else {}
    day_open = _day_start()
    spent_q = select(func.coalesce(func.sum(AiRun.cost), 0.0)).where(
        AiRun.organization_id == organization_id, AiRun.started_at >= day_open)
    runs_agent = 0
    runs_user = 0
    if agent_code:
        runs_agent = int((await session.execute(
            select(func.count()).select_from(AiTask).where(
                AiTask.organization_id == organization_id,
                AiTask.agent_code == agent_code, AiTask.created_at >= day_open))).scalar() or 0)
    if user_id:
        runs_user = int((await session.execute(
            select(func.count()).select_from(AiTask).where(
                AiTask.organization_id == organization_id,
                AiTask.requested_by == user_id, AiTask.created_at >= day_open))).scalar() or 0)
    return {
        "daily_limit": float(settings_map.get("ai_daily_budget_limit") or 0),
        "daily_spent": float((await session.execute(spent_q)).scalar() or 0.0),
        "policy": str(settings_map.get("ai_budget_policy") or "degrade_mock"),
        "user_daily_limit": int(settings_map.get("ai_user_daily_limit") or 0),
        "user_runs_today": runs_user,
        "agent_daily_limit": int(settings_map.get("ai_agent_daily_limit") or 0),
        "agent_runs_today": runs_agent,
    }


async def enforce_ai_usage_limits(session: AsyncSession, organization_id: str,
                                  agent_code: str, user_id: str | None = None) -> dict:
    """Дневные лимиты (ТЗ 11.43): WARNING при ≥80%, BLOCK при превышении.

    - ai_daily_budget_limit — дневной денежный лимит org (политика ai_budget_policy:
      'reject' → BusinessRuleBlocked; 'degrade_mock' (дефолт) → допустим, но
      платные вызовы далее деградируют gateway'ем);
    - ai_user_daily_limit — AI-задач на пользователя в день (0 = без лимита);
    - ai_agent_daily_limit — AI-задач на агента в день (0 = без лимита).
    Проверка выполняется ДО создания AiTask (run_agent) и в gateway.generate:
    BLOCK (reject-политика/per-user/per-agent) не оставляет мусорных задач;
    превышение дневного бюджета при политике degrade_mock → action='degrade'
    (платные вызовы запрещаются, mock-контур продолжает работать).
    """
    status = await ai_usage_status(session, organization_id, agent_code=agent_code, user_id=user_id)
    status["action"] = "ok"
    day_open = _day_start()

    # 1) Дневной денежный бюджет
    from app.models.integrations import Notification

    limit, spent = status["daily_limit"], status["daily_spent"]
    if limit > 0:
        if spent < limit:
            if spent / limit >= AI_BUDGET_WARN_RATIO:
                existing = (await session.execute(
                    select(Notification.id).where(
                        Notification.organization_id == organization_id,
                        Notification.entity_type == "ai_budget",
                        Notification.entity_id == f"{organization_id}:WARN80_DAY",
                        Notification.created_at >= day_open).limit(1))).scalars().first()
                if not existing:
                    await _notify_budget(
                        session, organization_id, severity="WARNING", warn_kind="WARN80_DAY",
                        title=f"Дневной AI-бюджет израсходован на {spent / limit * 100:.0f}%",
                        message=f"Потрачено {spent:.4f} из дневного лимита {limit:.4f}.")
        elif status["policy"] == "reject":
            raise BusinessRuleBlocked(
                f"Исчерпан дневной AI-бюджет организации: {spent:.4f} из {limit:.4f} "
                "(fail-closed, ТЗ 11.43).",
                details={"limit": limit, "spent": spent, "scope": "daily"},
                code="AI_USAGE_LIMIT_EXCEEDED")
        else:
            # degrade_mock: платный вызов запрещён → вызывающий обязан уйти на mock
            status["action"] = "degrade"

    # 2) Per-user дневной лимит
    user_limit, user_runs = status["user_daily_limit"], status["user_runs_today"]
    if user_limit > 0 and user_id and user_runs >= user_limit:
        raise BusinessRuleBlocked(
            f"Достигнут дневной лимит AI-задач для пользователя: {user_runs} из {user_limit} "
            "(ТЗ 11.43 per-user limit).",
            details={"limit": user_limit, "runs": user_runs, "scope": "user"},
            code="AI_USAGE_LIMIT_EXCEEDED")

    # 3) Per-agent дневной лимит
    agent_limit, agent_runs = status["agent_daily_limit"], status["agent_runs_today"]
    if agent_limit > 0 and agent_runs >= agent_limit:
        raise BusinessRuleBlocked(
            f"Достигнут дневной лимит AI-задач для агента {agent_code}: "
            f"{agent_runs} из {agent_limit} (ТЗ 11.43 per-agent limit).",
            details={"limit": agent_limit, "runs": agent_runs, "scope": "agent"},
            code="AI_USAGE_LIMIT_EXCEEDED")
    return status
