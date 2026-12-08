"""Admin API: правила (симулятор, rule-тест, лог исполнений), бизнес-календарь,
workflows, флаги, пользователи/роли, тарифы, локальная версия (ТЗ 58-61 ч.2, 5.43,
10.76, 10.79-10.86; запрос 12)."""
from __future__ import annotations

import datetime as dt
import re

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.billing import enforce_limit, effective_plan
from app.core.context import AuthContext, get_auth
from app.core.config import settings
from app.core.db import get_session
from app.core.envelope import ok, paginated
from app.core.errors import BusinessRuleBlocked, ConflictError, NotFound, ValidationFailed
from app.core.security import hash_password
from app.domain import workflows as wf_domain
from app.domain.rules import builtin_rules, evaluate_condition, run_rule
from app.services.security_service import (apply_audit_retention, assert_recent_auth,
                                           get_security_settings, scan_security_alerts,
                                           validate_password_policy, validate_settings_patch)
from app.models.integrations import TariffPlan
from app.models.system import BusinessCalendarDay, FeatureFlag, OutboxEvent, RuleExecution
from app.models.tenancy import Organization, OrganizationMember, Role, RolePermission, User, UserRole
from app.models.tenancy import Permission as T_Permission

router = APIRouter()


# --- Правила (ТЗ 5.43, 58 ч.2) ---
@router.get("/rules")
async def list_rules(session: AsyncSession = Depends(get_session), auth: AuthContext = Depends(get_auth)):
    auth.require("rules.read")
    from app.models.system import BusinessRule

    rows = (await session.execute(select(BusinessRule).where(
        BusinessRule.organization_id == auth.organization_id))).scalars().all()
    return ok([{"id": r.id, "name": r.name, "entity_type": r.entity_type, "scope": r.scope,
                "condition": r.condition, "action": r.action, "status": r.status,
                "priority": r.priority, "is_system": r.is_system, "version_number": r.version_number}
               for r in rows] + [
        {"id": r["id"], "name": r["name"], "entity_type": r["entity_type"], "scope": "SYSTEM",
         "condition": r["condition"], "action": r["action"], "status": r["status"],
         "priority": 0, "is_system": True, "version_number": 1}
        for r in builtin_rules()
    ])


class RuleIn(BaseModel):
    name: str
    entity_type: str
    condition: dict
    action: dict
    scope: str = "ORGANIZATION"
    priority: int = 100
    status: str = "ACTIVE"  # DRAFT|TESTING|ACTIVE|DRY_RUN|PAUSED (ТЗ 10.4)


@router.post("/rules")
async def create_rule(body: RuleIn, session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Компания задаёт правила без изменения кода (ТЗ 58 ч.2).

    entity_type нормализуется к ВЕРХНЕМУ регистру — канон business_rules
    (engine прогоняет по BusinessRule.entity_type == ET.upper(),
    см. rule_engine._rules_for_entity; builtin-правила засеиваются в верхнем
    регистре): правило с «rfq»/«Rfq» никогда бы не исполнилось.
    """
    auth.require("rules.manage")
    if body.status not in ("DRAFT", "TESTING", "ACTIVE", "DRY_RUN"):
        raise ValidationFailed("Недопустимый статус правила")
    from app.models.system import BusinessRule

    rule = BusinessRule(organization_id=auth.organization_id, name=body.name,
                        entity_type=(body.entity_type or "").strip().upper(),
                        scope=body.scope, condition=body.condition,
                        action=body.action, priority=body.priority, status=body.status)
    session.add(rule)
    await session.flush()
    await audit_service.audit(session, entity_type="business_rule", entity_id=rule.id, action="CREATE",
                              new_value={"name": rule.name}, organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": rule.id, "status": rule.status})


class RuleSimulateIn(BaseModel):
    entity_type: str
    facts: dict


@router.post("/rules/simulate")
async def simulate_rules(body: RuleSimulateIn, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Rule Simulator: показывает, какие правила сработают, без исполнения (ТЗ 10.80-10.81)."""
    auth.require("rules.read")
    from app.models.system import BusinessRule
    from app.domain.rules import run_rule

    rows = (await session.execute(select(BusinessRule).where(
        BusinessRule.organization_id == auth.organization_id,
        BusinessRule.entity_type == (body.entity_type or "").strip().upper(),
        BusinessRule.status.in_(["ACTIVE", "DRY_RUN"])))).scalars().all()
    outcomes = []
    for r in rows:
        outcome = run_rule({"id": r.id, "name": r.name, "condition": r.condition, "action": r.action}, body.facts)
        if outcome.matched:
            outcomes.append({"rule": r.name, "action": r.action, "explain": outcome.explain,
                             "dry_run_only": r.status == "DRY_RUN"})
    return ok({"matched": outcomes, "note": "Симуляция без изменения данных"})


# --- Rule Test и лог исполнений (ТЗ 10.79, 10.83-10.85) ---

def _rule_as_dict(rule) -> dict | None:
    """Правило из БД или builtin («sys-*») в форме run_rule (для rule-теста)."""
    if isinstance(rule, dict):
        return rule
    return {"id": rule.id, "name": rule.name, "condition": rule.condition,
            "action": rule.action, "priority": rule.priority, "status": rule.status}


async def _rule_or_builtin(session: AsyncSession, organization_id: str, rule_id: str):
    from app.models.system import BusinessRule

    row = (await session.execute(select(BusinessRule).where(
        BusinessRule.organization_id == organization_id,
        BusinessRule.id == rule_id))).scalars().first()
    if row:
        return _rule_as_dict(row)
    for b in builtin_rules():
        if b["id"] == rule_id:
            return dict(b)
    return None


class RuleTestIn(BaseModel):
    entity_type: str
    entity_id: str


@router.post("/rules/{rule_id}/test")
async def test_rule(rule_id: str, body: RuleTestIn,
                    session: AsyncSession = Depends(get_session),
                    auth: AuthContext = Depends(get_auth)):
    """Rule Test: реальные факты сущности + dry-run прогона одного правила (ТЗ 10.79, 10.83-10.84).

    Возвращает matched/explain/facts без изменения данных и без записи RuleExecution.
    """
    auth.require("rules.read")
    from app.services.rule_engine import build_facts

    rule = await _rule_or_builtin(session, auth.organization_id, rule_id)
    if not rule:
        raise NotFound("Правило не найдено")
    facts = await build_facts(session, auth.organization_id, body.entity_type, body.entity_id)
    if facts is None:
        raise NotFound("Сущность не найдена или для её типа нет сборщика фактов")
    outcome = run_rule(rule, facts)
    return ok({
        "rule": {"id": rule["id"], "name": rule["name"],
                 "entity_type": rule.get("entity_type"), "condition": rule.get("condition"),
                 "action": rule.get("action")},
        "matched": outcome.matched,
        "explain": outcome.explain,
        "facts": facts,
        "dry_run": True,
    })


@router.get("/rules/executions")
async def list_rule_executions(session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth),
                               rule_id: str | None = None,
                               entity_type: str | None = None,
                               entity_id: str | None = None,
                               matched: bool | None = None,
                               page: int = 1,
                               page_size: int = Query(25, ge=1, le=100)):
    """Лог исполнений правил — последние сначала (ТЗ 10.85: rule/entity/input/result)."""
    auth.require("rules.read")

    query = select(RuleExecution).where(RuleExecution.organization_id == auth.organization_id)
    if rule_id:
        query = query.where(RuleExecution.rule_id == rule_id)
    if entity_type:
        query = query.where(RuleExecution.entity_type == entity_type.upper())
    if entity_id:
        query = query.where(RuleExecution.entity_id == entity_id)
    if matched is not None:
        query = query.where(RuleExecution.condition_result == matched)
    total = (await session.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    rows = (await session.execute(
        query.order_by(RuleExecution.executed_at.desc())
        .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return paginated([{
        "id": r.id, "rule_id": r.rule_id, "entity_type": r.entity_type, "entity_id": r.entity_id,
        "condition_result": r.condition_result, "actions_executed": r.actions_executed,
        "context_snapshot": r.context_snapshot, "dry_run": r.dry_run,
        "executed_at": r.executed_at.isoformat() if r.executed_at else None,
    } for r in rows], page, page_size, total)


# --- Жизненный цикл правил (ТЗ 10.4-10.6; реестр W14 R-10-004/R-05-043):
# GET/PATCH/DELETE /rules/{id} и управляемые переходы статусов. Мягкое удаление
# и переходы — осознанные аудируемые операции (ТЗ 10.36); ARCHIVED — терминальный.

RULE_STATUS_TRANSITIONS: dict[str, set[str]] = {
    # Легальные переходы статусов правила (ТЗ 10.4: DRAFT|TESTING|ACTIVE|DRY_RUN|PAUSED|ARCHIVED)
    "DRAFT": {"TESTING", "ACTIVE", "ARCHIVED"},
    "TESTING": {"ACTIVE", "DRAFT", "ARCHIVED"},
    "ACTIVE": {"PAUSED", "ARCHIVED", "DRY_RUN"},
    "DRY_RUN": {"ACTIVE", "PAUSED", "ARCHIVED"},
    "PAUSED": {"ACTIVE", "ARCHIVED"},
    "ARCHIVED": set(),  # терминальный: возврат из архива только созданием новой версии
}

# Content-поля определения правила: их изменение → новая версия (ТЗ 10.5-10.6).
# name/description — презентационные метаданные, версию не поднимают.
RULE_CONTENT_FIELDS = ("condition", "action", "priority", "scope", "project_id",
                       "entity_type", "rule_type")


async def _org_rule_or_404(session: AsyncSession, organization_id: str, rule_id: str):
    """Правило организации по id; чужая организация → честный 404 (tenant guard)."""
    from app.models.system import BusinessRule

    row = (await session.execute(select(BusinessRule).where(
        BusinessRule.organization_id == organization_id,
        BusinessRule.id == rule_id))).scalars().first()
    if not row:
        raise NotFound("Правило не найдено")
    return row


@router.get("/rules/{rule_id}")
async def get_rule(rule_id: str, session: AsyncSession = Depends(get_session),
                   auth: AuthContext = Depends(get_auth)):
    """Деталь правила (ТЗ 10.4-10.5): определение, статус, версия, системность."""
    auth.require("rules.read")
    r = await _org_rule_or_404(session, auth.organization_id, rule_id)
    return ok({"id": r.id, "name": r.name, "description": r.description,
               "rule_type": r.rule_type, "scope": r.scope, "project_id": r.project_id,
               "entity_type": r.entity_type, "condition": r.condition, "action": r.action,
               "priority": r.priority, "status": r.status,
               "version_number": r.version_number, "is_system": r.is_system,
               "created_at": str(r.created_at or ""), "updated_at": str(r.updated_at or "")})


class RulePatchIn(BaseModel):
    name: str | None = None
    description: str | None = None
    condition: dict | None = None
    action: dict | None = None
    priority: int | None = None
    scope: str | None = None
    project_id: str | None = None
    entity_type: str | None = None
    rule_type: str | None = None


@router.patch("/rules/{rule_id}")
async def patch_rule(rule_id: str, body: RulePatchIn,
                     session: AsyncSession = Depends(get_session),
                     auth: AuthContext = Depends(get_auth)):
    """Редактирование правила (ТЗ 10.5-10.6; R-10-004).

    Изменение content-полей (condition/action/priority/scope/project_id/
    entity_type/rule_type) инкрементирует version_number — исполняемое
    определение правила версионируется; name/description версию не меняют.
    Системные правила неизменяемы → 409 SYSTEM_RULE_IMMUTABLE (ТЗ 10.36).
    """
    auth.require("rules.manage")
    rule = await _org_rule_or_404(session, auth.organization_id, rule_id)
    if rule.is_system:
        raise BusinessRuleBlocked(
            "Системное правило изменять нельзя (ТЗ 10.36): встроенные GUARD-правила "
            "редактируются только обновлением кода", code="SYSTEM_RULE_IMMUTABLE")
    updates = body.model_dump(exclude_unset=True)
    if isinstance(updates.get("entity_type"), str):
        # та же нормализация, что при создании (канон engine — верхний регистр)
        updates["entity_type"] = updates["entity_type"].strip().upper()
    old = {"name": rule.name, "condition": rule.condition, "action": rule.action,
           "priority": rule.priority, "status": rule.status}
    content_changed = False
    for field, value in updates.items():
        if value == getattr(rule, field):
            continue
        setattr(rule, field, value)
        if field in RULE_CONTENT_FIELDS:
            content_changed = True
    if content_changed:
        rule.version_number = (rule.version_number or 1) + 1
    await session.flush()
    await audit_service.audit(session, entity_type="business_rule", entity_id=rule.id,
                              action="UPDATE", old_value=old,
                              new_value={"fields": sorted(updates.keys()),
                                         "version_number": rule.version_number,
                                         "content_changed": content_changed},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": rule.id, "name": rule.name, "condition": rule.condition,
               "action": rule.action, "priority": rule.priority, "scope": rule.scope,
               "entity_type": rule.entity_type, "rule_type": rule.rule_type,
               "project_id": rule.project_id, "description": rule.description,
               "status": rule.status, "version_number": rule.version_number,
               "content_changed": content_changed})


class RuleStatusIn(BaseModel):
    status: str


@router.post("/rules/{rule_id}/status")
async def change_rule_status(rule_id: str, body: RuleStatusIn,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Управляемый переход статуса правила (ТЗ 10.4; R-05-043: PAUSED/ARCHIVED достижимы).

    Нелегальный переход → 409 с перечнем допустимых целей; неизвестный статус
    → 422. Каждый переход аудируется (осознанная операция, ТЗ 10.36).
    """
    auth.require("rules.manage")
    rule = await _org_rule_or_404(session, auth.organization_id, rule_id)
    target = (body.status or "").strip().upper()
    if target not in RULE_STATUS_TRANSITIONS:
        raise ValidationFailed("Неизвестный статус правила",
                               details={"allowed": sorted(RULE_STATUS_TRANSITIONS)})
    allowed = RULE_STATUS_TRANSITIONS[rule.status]
    if target not in allowed:
        raise ConflictError(
            f"Недопустимый переход статуса правила: {rule.status} → {target}",
            details={"current": rule.status, "allowed": sorted(allowed),
                     "note": "ARCHIVED — терминальный статус (ТЗ 10.4)"})
    old_status = rule.status
    rule.status = target
    await session.flush()
    await audit_service.audit(session, entity_type="business_rule", entity_id=rule.id,
                              action="STATUS_CHANGE", old_value={"status": old_status},
                              new_value={"status": target},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": rule.id, "status": rule.status, "previous_status": old_status})


@router.delete("/rules/{rule_id}")
async def delete_rule(rule_id: str, session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Мягкое удаление правила (ТЗ 10.4, честная семантика): статус → ARCHIVED.

    Физического удаления нет: история RuleExecution (ТЗ 10.85) сохраняется,
    правило перестаёт исполняться (ACTIVE/DRY_RUN-фильтры прогона). Системные
    правила не архивируются → 409 SYSTEM_RULE_IMMUTABLE.
    """
    auth.require("rules.manage")
    rule = await _org_rule_or_404(session, auth.organization_id, rule_id)
    if rule.is_system:
        raise BusinessRuleBlocked(
            "Системное правило нельзя удалить/архивировать через API (ТЗ 10.36)",
            code="SYSTEM_RULE_IMMUTABLE")
    old_status = rule.status
    rule.status = "ARCHIVED"
    await session.flush()
    await audit_service.audit(session, entity_type="business_rule", entity_id=rule.id,
                              action="ARCHIVE", old_value={"status": old_status},
                              new_value={"status": "ARCHIVED", "soft_delete": True},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": rule.id, "status": rule.status, "soft_deleted": True})


# --- Бизнес-календарь (ТЗ 10.76): праздники/рабочие выходные организации ---

@router.get("/calendar/days")
async def list_calendar_days(session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth),
                             year: int | None = None):
    """Дни бизнес-календаря организации за год (по умолчанию — все)."""
    auth.require("rules.read")
    query = select(BusinessCalendarDay).where(
        BusinessCalendarDay.organization_id == auth.organization_id)
    if year:
        query = query.where(BusinessCalendarDay.date >= dt.date(year, 1, 1),
                            BusinessCalendarDay.date <= dt.date(year, 12, 31))
    rows = (await session.execute(query.order_by(BusinessCalendarDay.date))).scalars().all()
    return ok([{"id": d.id, "date": d.date.isoformat(), "is_working_day": d.is_working_day,
                "name": d.name} for d in rows])


class CalendarDayIn(BaseModel):
    date: dt.date
    is_working_day: bool
    name: str | None = Field(default=None, max_length=255)


@router.post("/calendar/days")
async def upsert_calendar_day(body: CalendarDayIn,
                              session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Задать/обновить день календаря (праздник или рабочая суббота) — upsert по (org, date)."""
    auth.require("rules.manage")
    day = (await session.execute(select(BusinessCalendarDay).where(
        BusinessCalendarDay.organization_id == auth.organization_id,
        BusinessCalendarDay.date == body.date))).scalars().first()
    is_new = day is None
    if day:
        day.is_working_day = body.is_working_day
        day.name = body.name
    else:
        day = BusinessCalendarDay(organization_id=auth.organization_id, date=body.date,
                                  is_working_day=body.is_working_day, name=body.name)
        session.add(day)
    await session.flush()
    await audit_service.audit(session, entity_type="business_calendar_day", entity_id=day.id,
                              action="CREATE" if is_new else "UPDATE",
                              new_value={"date": body.date.isoformat(),
                                         "is_working_day": body.is_working_day, "name": body.name},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": day.id, "date": day.date.isoformat(), "is_working_day": day.is_working_day,
               "name": day.name})


@router.delete("/calendar/days/{day_id}")
async def delete_calendar_day(day_id: str, session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Удалить запись календаря — день снова считается по обычному пн-пт (ТЗ 10.76)."""
    auth.require("rules.manage")
    day = (await session.execute(select(BusinessCalendarDay).where(
        BusinessCalendarDay.organization_id == auth.organization_id,
        BusinessCalendarDay.id == day_id))).scalars().first()
    if not day:
        raise NotFound("День календаря не найден")
    await session.delete(day)
    await audit_service.audit(session, entity_type="business_calendar_day", entity_id=day_id,
                              action="DELETE", old_value={"date": day.date.isoformat()},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"status": "DELETED"})


# --- Workflows (ТЗ 16 ч.1: настраиваемые) ---
@router.get("/workflows")
async def list_workflows(auth: AuthContext = Depends(get_auth)):
    auth.require("rules.read")
    return ok([{"entity_type": et, "initial": d["initial"],
                "transitions": {k: list(v.keys()) for k, v in d["transitions"].items()}}
               for et, d in wf_domain.WORKFLOW_DEFINITIONS.items()])


# --- W15-A2 (R-10-088, ТЗ 10.88): версии workflow + активация (NEW_ONLY) ---
@router.get("/workflows/versions")
async def list_workflow_versions(entity_type: str | None = None,
                                 session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    """Версии workflow организации (WorkflowDefinition) + активная политика.

    Чтение (rules.read): список версий по типам сущностей с указателем активной
    версии (settings.workflow_versions) и previous (миграционная политика
    NEW_ONLY — см. workflow_versioning_service).
    """
    auth.require("rules.read")
    from app.models.system import WorkflowDefinition
    from app.services import workflow_versioning_service as wv

    org = (await session.execute(select(Organization).where(
        Organization.id == auth.organization_id))).scalars().first()
    cfg = wv.versioning_config(org.settings if org else None)
    q = select(WorkflowDefinition).where(
        WorkflowDefinition.organization_id == auth.organization_id)
    if entity_type:
        q = q.where(WorkflowDefinition.entity_type == entity_type.strip().upper())
    rows = (await session.execute(q.order_by(WorkflowDefinition.entity_type,
                                             WorkflowDefinition.version_number))).scalars().all()
    out = []
    for d in rows:
        policy = cfg.get(d.entity_type) if isinstance(cfg.get(d.entity_type), dict) else {}
        out.append({
            "id": d.id, "entity_type": d.entity_type, "name": d.name,
            "version_number": d.version_number, "status": d.status,
            "is_active_version": policy.get("active_workflow_id") == d.id,
            "was_previous_version": policy.get("previous_workflow_id") == d.id,
            "policy": policy or None,
        })
    return ok(out)


class WorkflowActivateIn(BaseModel):
    entity_type: str
    workflow_id: str
    mode: str = "NEW_ONLY"


@router.post("/workflows/activate")
async def activate_workflow_version(body: WorkflowActivateIn,
                                    session: AsyncSession = Depends(get_session),
                                    auth: AuthContext = Depends(get_auth)):
    """Активация версии workflow (W15-A2, R-10-088, ТЗ 10.88).

    mode=NEW_ONLY (единственный поддержанный): активная версия применяется
    ТОЛЬКО к новым сущностям; существующие остаются на previous-версии
    (пиннинг при создании — WorkflowInstance). Настройка — org settings
    workflow_versions (право admin.settings, как прочая org-конфигурация);
    аудит ACTIVATE через app.core.audit. Рантайм-машина статусов не меняется.
    """
    auth.require("admin.settings")
    from app.services import workflow_versioning_service as wv

    try:
        result = await wv.activate_version(
            session, auth.organization_id, body.entity_type, body.workflow_id,
            mode=body.mode, actor_user_id=auth.user_id)
    except LookupError as exc:
        raise NotFound(str(exc))
    except ValueError as exc:
        raise ValidationFailed(str(exc))
    await session.commit()
    return ok(result)


# --- Feature flags (ТЗ 3.57) ---
@router.get("/feature-flags")
async def feature_flags(session: AsyncSession = Depends(get_session), auth: AuthContext = Depends(get_auth)):
    flags = dict(settings.feature_flags)
    rows = (await session.execute(select(FeatureFlag).where(
        FeatureFlag.organization_id == auth.organization_id))).scalars().all()
    for f in rows:
        flags[f.code] = f.enabled
    return ok(flags)


class FlagIn(BaseModel):
    code: str
    enabled: bool


@router.post("/feature-flags")
async def set_flag(body: FlagIn, session: AsyncSession = Depends(get_session),
                   auth: AuthContext = Depends(get_auth)):
    auth.require("admin.settings")
    row = (await session.execute(select(FeatureFlag).where(
        FeatureFlag.organization_id == auth.organization_id, FeatureFlag.code == body.code))).scalars().first()
    if row:
        row.enabled = body.enabled
    else:
        session.add(FeatureFlag(organization_id=auth.organization_id, code=body.code, enabled=body.enabled))
    await session.commit()
    return ok({"code": body.code, "enabled": body.enabled})


# --- Пользователи и роли (ТЗ 5.8-5.9; запрос 12.2: гибкие роли + сотрудники) ---

async def _load_org(session: AsyncSession, org_id: str) -> Organization:
    org = (await session.execute(select(Organization).where(Organization.id == org_id))).scalars().first()
    if not org:
        raise NotFound("Организация не найдена")
    return org


async def _role_permission_map(session: AsyncSession, role_ids: list[str]) -> dict[str, list[str]]:
    if not role_ids:
        return {}
    rows = await session.execute(
        select(RolePermission.role_id, T_Permission.code)
        .join(T_Permission, T_Permission.id == RolePermission.permission_id)
        .where(RolePermission.role_id.in_(role_ids)))
    mapping: dict[str, list[str]] = {}
    for role_id, code in rows:
        mapping.setdefault(role_id, []).append(code)
    return {k: sorted(v) for k, v in mapping.items()}


@router.get("/permissions")
async def list_permissions(auth: AuthContext = Depends(get_auth)):
    """Каталог гранулярных прав для конструктора ролей (запрос 12.2)."""
    auth.require("admin.users")
    from app.core.permissions import ALL_PERMISSIONS

    return ok([{"code": code, "name": name, "group": code.split(".", 1)[0]}
               for code, name in ALL_PERMISSIONS])


@router.get("/users")
async def list_users(session: AsyncSession = Depends(get_session), auth: AuthContext = Depends(get_auth)):
    """Сотрудники организации: логин, статус, роль, последний вход (запрос 12.2)."""
    auth.require("admin.users")
    rows = (await session.execute(
        select(User, OrganizationMember)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(OrganizationMember.organization_id == auth.organization_id)
        .order_by(User.created_at)
    )).all()
    role_rows = (await session.execute(
        select(UserRole.user_id, Role.id, Role.name)
        .join(Role, Role.id == UserRole.role_id)
        .where(UserRole.organization_id == auth.organization_id))).all()
    roles_by_user: dict[str, list[dict]] = {}
    for user_id, role_id, role_name in role_rows:
        roles_by_user.setdefault(user_id, []).append({"id": role_id, "name": role_name})
    return ok([{
        "id": user.id,
        "email": user.email,
        "username": user.username,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "status": user.status,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        "roles": roles_by_user.get(user.id, []),
    } for user, _member in rows])


class UserCreateIn(BaseModel):
    first_name: str = ""
    last_name: str = ""
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    email: str | None = None
    role_id: str | None = None


_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")


@router.post("/users")
async def create_user(body: UserCreateIn, session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Добавление сотрудника: прямой доступ к организации, логин выдаёт владелец (запрос 12.2)."""
    auth.require("admin.users")
    org = await _load_org(session, auth.organization_id)
    await enforce_limit(session, org, "users")
    username = body.username.strip().lower()
    if not _USERNAME_RE.match(username):
        raise ValidationFailed(
            "Логин: 3-64 символа, латиница/цифры/._- , начинается с буквы или цифры")
    # W14 Block G (R-13-061): политика паролей организации применяется при создании сотрудника
    validate_password_policy(body.password, get_security_settings(org)["password_policy"])
    exists = (await session.execute(
        select(User.id)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(OrganizationMember.organization_id == org.id,
               or_(func.lower(User.username) == username,
                   func.lower(User.email) == username))
    )).scalars().first()
    if exists:
        raise ConflictError("Такой логин уже используется в организации")
    role = None
    if body.role_id:
        role = (await session.execute(select(Role).where(
            Role.id == body.role_id,
            or_(Role.organization_id.is_(None), Role.organization_id == org.id)))).scalars().first()
        if not role:
            raise NotFound("Роль не найдена")
    user = User(
        email=(body.email or f"{username}@{ (org.org_code or 'MC').lower() }.local").lower(),
        username=username,
        password_hash=hash_password(body.password),
        first_name=body.first_name.strip(), last_name=body.last_name.strip(),
    )
    session.add(user)
    await session.flush()
    session.add(OrganizationMember(organization_id=org.id, user_id=user.id))
    if role:
        session.add(UserRole(user_id=user.id, role_id=role.id, organization_id=org.id))
    await audit_service.audit(session, entity_type="user", entity_id=user.id, action="CREATE",
                              new_value={"username": username, "role": role.name if role else None,
                                         "first_name": user.first_name, "last_name": user.last_name},
                              organization_id=org.id)
    await session.commit()
    return ok({"id": user.id, "username": username, "email": user.email,
               "first_name": user.first_name, "last_name": user.last_name,
               "status": user.status,
               "roles": [{"id": role.id, "name": role.name}] if role else [],
               "company_code": org.org_code})


class UserPatchIn(BaseModel):
    status: str | None = None  # ACTIVE | INACTIVE — отключение доступа без удаления
    role_id: str | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)
    first_name: str | None = None
    last_name: str | None = None


async def _org_user_or_404(session: AsyncSession, org_id: str, user_id: str) -> User:
    row = (await session.execute(
        select(User)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(User.id == user_id, OrganizationMember.organization_id == org_id)
    )).scalars().first()
    if not row:
        raise NotFound("Сотрудник не найден в организации")
    return row


@router.patch("/users/{user_id}")
async def patch_user(user_id: str, body: UserPatchIn,
                     session: AsyncSession = Depends(get_session),
                     auth: AuthContext = Depends(get_auth)):
    """Изменение сотрудника: статус доступа, роль, пароль (запрос 12.2)."""
    auth.require("admin.users")
    user = await _org_user_or_404(session, auth.organization_id, user_id)
    old = {"status": user.status}
    if body.status is not None:
        if body.status not in ("ACTIVE", "INACTIVE"):
            raise ValidationFailed("Статус: ACTIVE или INACTIVE")
        if user.id == auth.user_id and body.status == "INACTIVE":
            raise BusinessRuleBlocked("Нельзя отключить собственный доступ",
                                      code="SELF_LOCKOUT")
        user.status = body.status
    if body.role_id is not None:
        if body.role_id == "":
            await session.execute(UserRole.__table__.delete().where(
                UserRole.user_id == user.id, UserRole.organization_id == auth.organization_id))
        else:
            role = (await session.execute(select(Role).where(
                Role.id == body.role_id,
                or_(Role.organization_id.is_(None),
                    Role.organization_id == auth.organization_id)))).scalars().first()
            if not role:
                raise NotFound("Роль не найдена")
            if user.id == auth.user_id and role.name != "OWNER" and auth.roles == ["OWNER"]:
                raise BusinessRuleBlocked(
                    "Нельзя снять с себя единственную роль OWNER", code="SELF_LOCKOUT")
            await session.execute(UserRole.__table__.delete().where(
                UserRole.user_id == user.id, UserRole.organization_id == auth.organization_id))
            session.add(UserRole(user_id=user.id, role_id=role.id,
                                 organization_id=auth.organization_id))
    if body.password:
        # W14 Block G (R-13-061): смена пароля — по org-политике паролей
        org_pw = await _load_org(session, auth.organization_id)
        validate_password_policy(body.password, get_security_settings(org_pw)["password_policy"])
        user.password_hash = hash_password(body.password)
    if body.first_name is not None:
        user.first_name = body.first_name.strip()
    if body.last_name is not None:
        user.last_name = body.last_name.strip()
    await audit_service.audit(session, entity_type="user", entity_id=user.id, action="UPDATE",
                              old_value=old, new_value={"status": user.status,
                                                        "password_changed": bool(body.password),
                                                        "role_id": body.role_id},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": user.id, "status": user.status})


@router.delete("/users/{user_id}")
async def delete_user(user_id: str, session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Отзыв доступа сотрудника: удаление из организации (запрос 12.2: «если сотрудник увольняется»)."""
    auth.require("admin.users")
    if user_id == auth.user_id:
        raise BusinessRuleBlocked("Нельзя удалить собственный доступ", code="SELF_LOCKOUT")
    user = await _org_user_or_404(session, auth.organization_id, user_id)
    await session.execute(UserRole.__table__.delete().where(
        UserRole.user_id == user.id, UserRole.organization_id == auth.organization_id))
    await session.execute(OrganizationMember.__table__.delete().where(
        OrganizationMember.user_id == user.id, OrganizationMember.organization_id == auth.organization_id))
    # Если пользователь больше не состоит ни в одной организации — блокируем вход полностью
    left = (await session.execute(select(func.count()).select_from(OrganizationMember)
                                  .where(OrganizationMember.user_id == user.id))).scalar() or 0
    if not left:
        user.status = "INACTIVE"
    await audit_service.audit(session, entity_type="user", entity_id=user.id, action="REVOKE_ACCESS",
                              old_value={"username": user.username, "email": user.email},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"status": "REVOKED"})


@router.get("/roles")
async def list_roles(session: AsyncSession = Depends(get_session), auth: AuthContext = Depends(get_auth)):
    """Роли организации: системные + собственные (гибкие, с матрицей прав) — запрос 12.2."""
    auth.require("admin.users")
    rows = (await session.execute(select(Role).where(
        or_(Role.organization_id.is_(None), Role.organization_id == auth.organization_id))
        .order_by(Role.organization_id.is_(None).desc(), Role.created_at))).scalars().all()
    perm_map = await _role_permission_map(session, [r.id for r in rows])
    counts = dict((await session.execute(
        select(UserRole.role_id, func.count())
        .where(UserRole.organization_id == auth.organization_id)
        .group_by(UserRole.role_id))).all())
    return ok([{
        "id": r.id,
        "name": r.name,
        "description": r.description or "",
        "is_system": r.is_system,
        "organization_id": r.organization_id,
        "permissions": perm_map.get(r.id, []),
        "users_count": int(counts.get(r.id, 0)),
    } for r in rows])


class RoleIn(BaseModel):
    name: str = Field(min_length=2, max_length=64)
    description: str = Field(default="", max_length=512)
    permissions: list[str] = Field(default_factory=list)


def _validate_role_permissions(perm_codes: list[str], catalog: dict[str, T_Permission]) -> None:
    for code in perm_codes:
        if code not in catalog:
            raise ValidationFailed(f"Неизвестное право: {code}")


@router.post("/roles")
async def create_role(body: RoleIn, session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Создание собственной роли с любой матрицей прав (запрос 12.2)."""
    auth.require("admin.users")
    org = await _load_org(session, auth.organization_id)
    await enforce_limit(session, org, "custom_roles")
    name = body.name.strip()
    if not name:
        raise ValidationFailed("Укажите название роли")
    exists = (await session.execute(select(Role.id).where(
        Role.organization_id == auth.organization_id, Role.name == name))).scalars().first()
    if exists:
        raise ConflictError("Роль с таким названием уже существует")
    catalog = {p.code: p for p in (await session.execute(select(T_Permission))).scalars()}
    _validate_role_permissions(body.permissions, catalog)
    role = Role(organization_id=auth.organization_id, name=name,
                description=body.description.strip(), is_system=False)
    session.add(role)
    await session.flush()
    for code in body.permissions:
        session.add(RolePermission(role_id=role.id, permission_id=catalog[code].id))
    await audit_service.audit(session, entity_type="role", entity_id=role.id, action="CREATE",
                              new_value={"name": name, "permissions": sorted(body.permissions)},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": role.id, "name": role.name, "description": role.description,
               "is_system": False, "permissions": sorted(body.permissions), "users_count": 0})


@router.patch("/roles/{role_id}")
async def patch_role(role_id: str, body: RoleIn,
                     session: AsyncSession = Depends(get_session),
                     auth: AuthContext = Depends(get_auth)):
    """Изменение собственной роли: название/описание/матрица прав (запрос 12.2)."""
    auth.require("admin.users")
    role = (await session.execute(select(Role).where(
        Role.id == role_id, Role.organization_id == auth.organization_id))).scalars().first()
    if not role:
        raise NotFound("Собственная роль не найдена")
    if role.is_system:
        raise BusinessRuleBlocked("Системные роли изменять нельзя — создайте свою роль", code="SYSTEM_ROLE")
    catalog = {p.code: p for p in (await session.execute(select(T_Permission))).scalars()}
    _validate_role_permissions(body.permissions, catalog)
    name = body.name.strip()
    if name != role.name:
        exists = (await session.execute(select(Role.id).where(
            Role.organization_id == auth.organization_id, Role.name == name))).scalars().first()
        if exists:
            raise ConflictError("Роль с таким названием уже существует")
    role.name = name
    role.description = body.description.strip()
    await session.execute(RolePermission.__table__.delete().where(RolePermission.role_id == role.id))
    for code in body.permissions:
        session.add(RolePermission(role_id=role.id, permission_id=catalog[code].id))
    await audit_service.audit(session, entity_type="role", entity_id=role.id, action="UPDATE",
                              new_value={"name": name, "permissions": sorted(body.permissions)},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": role.id, "name": role.name, "description": role.description,
               "is_system": False, "permissions": sorted(body.permissions)})


@router.delete("/roles/{role_id}")
async def delete_role(role_id: str, session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    auth.require("admin.users")
    role = (await session.execute(select(Role).where(
        Role.id == role_id, Role.organization_id == auth.organization_id))).scalars().first()
    if not role:
        raise NotFound("Собственная роль не найдена")
    if role.is_system:
        raise BusinessRuleBlocked("Системные роли удалить нельзя", code="SYSTEM_ROLE")
    await session.execute(UserRole.__table__.delete().where(UserRole.role_id == role.id))
    await session.execute(RolePermission.__table__.delete().where(RolePermission.role_id == role.id))
    await session.delete(role)
    await audit_service.audit(session, entity_type="role", entity_id=role_id, action="DELETE",
                              old_value={"name": role.name}, organization_id=auth.organization_id)
    await session.commit()
    return ok({"status": "DELETED"})


# --- Организация и тариф (ТЗ 5.7, 3.72-3.74) ---
# --- W16-C (R-13-031, ТЗ 13.40-13.41): реестр ключей + sweep целостности ---
@router.get("/security/keys")
async def security_keys_inventory(session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """Реестр криптографических доменов (БЕЗ секретного материала):
    назначение, источник, отпечаток (fingerprint), покрываемые данные."""
    auth.require("admin.infrastructure")
    import hashlib as _hl

    def _fp(source: str) -> str:
        return _hl.sha256(source.encode()).hexdigest()[:16]

    fernet_src = settings.fernet_key or settings.jwt_secret
    domains = [
        {"domain": "FERNET_SECRETS", "purpose": "шифрование секретов: интеграционные credentials, MFA-секреты, webhook secrets, OAuth-токены",
         "source": "MC_FERNET_KEY" if settings.fernet_key else "derived(jwt_secret)",
         "fingerprint": _fp(fernet_src), "covers": ["integrations.credentials_encrypted", "users.mfa_secret", "webhook_endpoints.secret_encrypted", "connector_credentials.*_token_encrypted"]},
        {"domain": "JWT_SESSION", "purpose": "подпись access/refresh токенов (HS256)",
         "source": "MC_JWT_SECRET", "fingerprint": _fp(settings.jwt_secret),
         "covers": ["access_token", "refresh_token"]},
        {"domain": "DOCUMENT_LINKS", "purpose": "HMAC подписей ссылок на файлы (download/upload), домен-разделён (DEF-015)",
         "source": "MC_DOCUMENT_LINK_SECRET" if settings.document_link_secret else "derived(jwt_secret)",
         "fingerprint": _fp(settings.document_link_key), "covers": ["documents/files/*", "documents/upload-file/*"]},
        {"domain": "BACKUP_ENCRYPTION", "purpose": "Fernet-шифрование полных бэкапов (R-13-056)",
         "source": "MC_BACKUP_ENCRYPTION_KEY", "fingerprint": _fp(_backup_key_probe()),
         "covers": ["data/backups/full/*"]},
    ]
    await audit_service.audit(session, entity_type="security", entity_id="keys",
                              action="KEYS_INVENTORY_VIEWED", organization_id=auth.organization_id)
    await session.commit()
    return ok({"domains": domains,
               "rotation": {"procedure": "scripts/security/key_migration_tool.py (inventory|migrate|reverse), запуск по явной команде владельца",
                            "post_rotation": "restart + verify-sweep (POST /admin/security/keys/verify-sweep)"}})


def _backup_key_probe() -> str:
    try:
        from app.services.maintenance_service import _resolve_backup_encryption_key

        return _resolve_backup_encryption_key() or ""
    except Exception:  # noqa: BLE001
        return ""


@router.post("/security/keys/verify-sweep")
async def security_keys_verify_sweep(session: AsyncSession = Depends(get_session),
                                     auth: AuthContext = Depends(get_auth)):
    """Проверка целостности шифросекрета: все шифро-блобы читаются текущим
    ключом Fernet (pre-rotation precheck / post-rotation verify). Отчёт по
    таблицам; UNREADABLE блокирует ротацию (stop-criterion мигратора)."""
    auth.require("admin.infrastructure")
    from app.services.connectors import decrypt_credentials
    from app.models.integrations import Integration, WebhookEndpoint
    from app.models.tenancy import User

    report: dict = {}
    unreadable = 0
    integrations = (await session.execute(select(Integration))).scalars().all()
    ok_int = sum(1 for i in integrations if not i.credentials_encrypted or _readable(
        lambda: decrypt_credentials(i.credentials_encrypted)))
    unreadable += len(integrations) - ok_int
    report["integrations.credentials_encrypted"] = {"total": len(integrations), "readable": ok_int}
    users = (await session.execute(select(User).where(User.mfa_secret.is_not(None)))).scalars().all()
    ok_mfa = sum(1 for u in users if _readable(lambda: _decrypt_mfa(u.mfa_secret)))
    unreadable += len(users) - ok_mfa
    report["users.mfa_secret"] = {"total": len(users), "readable": ok_mfa}
    hooks = (await session.execute(select(WebhookEndpoint).where(
        WebhookEndpoint.secret_encrypted.is_not(None)))).scalars().all()
    ok_hooks = sum(1 for w in hooks if _readable(
        lambda: decrypt_credentials(w.secret_encrypted)))
    unreadable += len(hooks) - ok_hooks
    report["webhook_endpoints.secret_encrypted"] = {"total": len(hooks), "readable": ok_hooks}
    await audit_service.audit(session, entity_type="security", entity_id="keys",
                              action="KEYS_VERIFY_SWEEP",
                              new_value={"unreadable": unreadable, "tables": report},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"ok": unreadable == 0, "unreadable": unreadable, "tables": report,
               "conclusion": "все шифро-блобы читаются текущим ключом — ротация безопасна"
               if unreadable == 0 else "есть нечитаемые блобы — ротация ЗАПРЕЩЕНА до разбора"})


def _readable(fn) -> bool:
    try:
        fn()
        return True
    except Exception:  # noqa: BLE001
        return False


def _decrypt_mfa(blob: str):
    from app.services.connectors import decrypt_credentials

    return decrypt_credentials(blob)


@router.get("/organization")
async def get_organization(session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    org = (await session.execute(select(Organization).where(
        Organization.id == auth.organization_id))).scalars().first()
    if not org:
        raise NotFound("Организация не найдена")
    return ok({"id": org.id, "name": org.name, "legal_name": org.legal_name, "inn": org.inn,
               "plan": org.plan, "subscription_status": org.subscription_status,
               "currency": org.currency, "settings": org.settings, "is_demo": org.is_demo})


class OrgPatchIn(BaseModel):
    name: str | None = None
    legal_name: str | None = None
    inn: str | None = None
    settings: dict | None = None


@router.patch("/organization")
async def patch_organization(body: OrgPatchIn, session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    auth.require("admin.settings")
    org = (await session.execute(select(Organization).where(
        Organization.id == auth.organization_id))).scalars().first()
    if not org:
        raise NotFound("Организация не найдена")
    old = {"name": org.name, "settings": org.settings}
    if body.name:
        org.name = body.name
    if body.legal_name is not None:
        org.legal_name = body.legal_name
    if body.inn is not None:
        org.inn = body.inn
    if body.settings is not None:
        if "retention" in (body.settings or {}):
            # W16-C (R-13-067): валидация retention-политики ДО применения (fail-closed)
            from app.services.retention_service import normalize_retention_settings

            try:
                normalize_retention_settings(body.settings["retention"])
            except ValueError as exc:
                raise ValidationFailed(f"retention: {exc}")
        org.settings = {**(org.settings or {}), **body.settings}
    await audit_service.audit(session, entity_type="organization", entity_id=org.id, action="UPDATE",
                              old_value=old, new_value={"name": org.name, "settings": org.settings},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": org.id, "name": org.name, "settings": org.settings})


@router.get("/tariffs")
async def tariffs(session: AsyncSession = Depends(get_session), auth: AuthContext = Depends(get_auth)):
    rows = (await session.execute(select(TariffPlan).where(TariffPlan.is_active.is_(True)))).scalars().all()
    return ok([{"code": t.code, "name": t.name, "monthly_price": t.monthly_price,
                "currency": t.currency, "limits": t.limits, "features": t.features,
                "description": t.description} for t in rows])


# --- Локальная версия (запрос пользователя: скачать и установить) ---
@router.get("/local-edition")
async def local_edition_info(session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    auth.require("admin.local_edition")
    from app.core.billing import enforce_limit

    org = (await session.execute(select(Organization).where(
        Organization.id == auth.organization_id))).scalars().first()
    if org:
        await enforce_limit(session, org, "local_edition")
    return ok({
        "available": True,
        "version": settings.app_version,
        "download_note": "Дистрибутив: modulcontrol-local.zip (backend + интерфейс + SQLite). "
                         "Распакуйте и запустите start.bat — работает без Docker и интернета.",
        "requirements": "Windows 10/11, 4 ГБ ОЗУ, 1 ГБ на диске",
        "license": f"Лицензия организации {auth.organization_id}",
        "ai_provider": settings.ai_provider,
        "currently_running_local": settings.local_edition,
    })


# ============================================================ W14 Block G: org security (ч.13)

class SecuritySettingsIn(BaseModel):
    """PATCH /admin/security/settings — namespace organizations.settings["security"].

    R-13-061 (mfa_required/password_policy/session_timeout/ip_restrictions),
    R-13-067 (retention), R-13-069/071 (AI policy), R-13-060 (alert thresholds),
    R-13-010 (reauth window)."""
    security: dict


@router.get("/admin/security/settings")
async def get_security_settings_ep(session: AsyncSession = Depends(get_session),
                                   auth: AuthContext = Depends(get_auth)):
    """Эффективные security-настройки организации (дефолты + org overrides) + источники."""
    auth.require("admin.settings")
    org = await _load_org(session, auth.organization_id)
    effective = get_security_settings(org)
    overrides = dict(org.settings or {}).get("security") or {}
    return ok({"settings": effective, "overrides": overrides,
               "defaults": {k: v for k, v in effective.items() if k not in overrides}})


@router.patch("/admin/security/settings")
async def patch_security_settings(body: SecuritySettingsIn,
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """Изменить security-настройки: admin.settings + RECENT AUTH (R-13-010).

    Смена security-настроек — критическая операция: если токен старше окна
    reauth_max_age_minutes → 403 REAUTH_REQUIRED (клиент: POST /auth/reauth).
    """
    auth.require("admin.settings")
    org = await _load_org(session, auth.organization_id)
    assert_recent_auth(auth, get_security_settings(org))
    validated = validate_settings_patch(body.security)
    old_settings = dict(org.settings or {})
    merged_security = {**(old_settings.get("security") or {}), **validated}
    org.settings = {**old_settings, "security": merged_security}
    await audit_service.audit(session, entity_type="organization", entity_id=org.id,
                              action="UPDATE", old_value={"security": old_settings.get("security")},
                              new_value={"security": merged_security},
                              organization_id=org.id)
    await audit_service.security_event(session, event_type="SECURITY_SETTINGS_CHANGED",
                                       user_id=auth.user_id, organization_id=org.id,
                                       details={"keys": sorted(validated.keys())})
    await session.commit()
    return ok({"settings": get_security_settings(org), "overrides": merged_security})


@router.get("/admin/security/alerts")
async def list_security_alerts(page: int = 1, page_size: int = 50,
                               session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    """Лента security-алертов (R-13-060) — SECURITY_ALERT записи security_logs."""
    auth.require("admin.monitoring")
    from app.models.system import SecurityLog

    stmt = select(SecurityLog).where(
        SecurityLog.organization_id == auth.organization_id,
        SecurityLog.event_type == "SECURITY_ALERT").order_by(SecurityLog.created_at.desc())
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar() or 0
    rows = (await session.execute(stmt.offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return paginated([{"id": r.id, "created_at": r.created_at, "details": r.details,
                       "ip_address": r.ip_address} for r in rows], page, page_size, total)


@router.post("/admin/security/alerts/scan")
async def scan_alerts(session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Запустить детектор security-событий сейчас (R-13-060) + список алертов."""
    auth.require("admin.monitoring")
    org = await _load_org(session, auth.organization_id)
    raised = await scan_security_alerts(session, auth.organization_id, get_security_settings(org))
    await session.commit()
    return ok({"raised": raised,
               "thresholds": get_security_settings(org)["alert_thresholds"]})


class RetentionApplyIn(BaseModel):
    dry_run: bool = True


@router.post("/admin/security/retention/apply")
async def apply_retention(body: RetentionApplyIn | None = None,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """R-13-035: применить retention-политику аудита (dry_run по умолчанию).

    Критические записи (CREATE/APPROVE/REVOKE/EXPORT/…; security-класс) НЕ
    удаляются никогда, пока audit_critical_keep_days=0 — org policy + legal.
    """
    auth.require("admin.settings")
    org = await _load_org(session, auth.organization_id)
    settings_eff = get_security_settings(org)
    result = await apply_audit_retention(session, auth.organization_id, settings_eff,
                                         dry_run=bool(body.dry_run) if body else True)
    await audit_service.audit(session, entity_type="organization", entity_id=org.id,
                              action="UPDATE", new_value={"retention_apply": result},
                              organization_id=org.id)
    await session.commit()
    return ok(result)


# ============================================================ MASTER SPEC S6 (группа H)
# Операционная работа с dead-letter outbox (ТЗ 10.36, новый промпт §12):
# раньше FAILED-события были видны только в БД — повторная обработка возможна
# лишь вручную. Теперь: список (фильтр по статусу) + явный requeue.

# --- Job DLQ (MASTER SPEC W9; ТЗ 16-17 ч.2, 14.44): мёртвые задания в повтор ---
@router.get("/admin/jobs")
async def admin_jobs(status: str = "FAILED", job_type: str | None = None,
                     page: int = 1, page_size: int = 50,
                     session: AsyncSession = Depends(get_session),
                     auth: AuthContext = Depends(get_auth)):
    """Очередь фоновых задач с фильтром (по умолчанию FAILED = DLQ-состояние)."""
    auth.require("admin.monitoring")
    from app.models.system import Job

    stmt = select(Job).where(Job.organization_id == auth.organization_id)
    if status and status.upper() != "ALL":
        stmt = stmt.where(Job.status == status.upper())
    if job_type:
        stmt = stmt.where(Job.job_type == job_type)
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar() or 0
    rows = (await session.execute(
        stmt.order_by(Job.created_at.desc())
        .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return paginated([{
        "id": j.id, "job_type": j.job_type, "queue": j.queue, "status": j.status,
        "attempts": j.attempts, "max_attempts": j.max_attempts,
        "error": (j.error or "")[:400], "error_code": j.error_code,
        "idempotency_key": j.idempotency_key,
        "created_at": str(j.created_at or ""), "completed_at": str(j.completed_at or ""),
    } for j in rows], page=page, page_size=page_size, total=total)


@router.post("/admin/jobs/{job_id}/requeue")
async def admin_job_requeue(job_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Вернуть FAILED/RETRYING-задачу в очередь (QUEUED, attempts=0, error очищен).

    Операционная обработка dead-letter: ручной повтор осознанный (аудит), не
    автоматический спам ретраев. Идемпотентный ключ сохраняется — повторная
    постановка той же бизнес-операции дедуплицируется штатно.
    """
    auth.require("admin.monitoring")
    from app.models.system import Job

    job = (await session.execute(select(Job).where(
        Job.id == job_id, Job.organization_id == auth.organization_id))).scalars().first()
    if not job:
        raise NotFound("Задача не найдена")
    if job.status not in ("FAILED", "RETRYING"):
        raise BusinessRuleBlocked(
            f"В повтор можно вернуть FAILED/RETRYING задачу; текущий статус: {job.status}",
            code="JOB_NOT_DEAD")
    old = {"status": job.status, "attempts": job.attempts, "error": (job.error or "")[:200]}
    job.status = "QUEUED"
    job.attempts = 0
    job.error = None
    job.error_code = None
    job.completed_at = None
    job.started_at = None
    from app.core.db import utcnow as _utcnow

    job.scheduled_at = _utcnow()
    await audit_service.audit(session, entity_type="job", entity_id=job.id,
                              action="REQUEUE", old_value=old,
                              new_value={"status": "QUEUED"},
                              organization_id=auth.organization_id, source="API")
    await session.commit()
    return ok({"id": job.id, "status": job.status, "attempts": job.attempts})


class DeadLetterCancelIn(BaseModel):
    reason: str = Field(min_length=1)


# W14-4 (R-05-028, ТЗ 5.28): статусы Job, отменяемые напрямую в CANCELLED.
# FAILED (DLQ) включён сознательно: осознанная отмена мёртвой задачи — часть
# контракта DLQ (ТЗ 10.36/W14 Block A A4.1) — requeue остаётся альтернативой.
# PENDING в модели не существует (enum: QUEUED|RUNNING|COMPLETED|FAILED|
# CANCELLED|RETRYING), но принимается для совместимости с клиентским контрактом.
# Исправление регресса W14-3 Block A (NameError-коммит d83c15f): FAILED был
# утерян из множества — cancel FAILED → 409 JOB_NOT_DEAD вместо CANCELLED.
CANCELABLE_JOB_STATUSES = {"PENDING", "QUEUED", "RETRYING", "FAILED"}
TERMINAL_JOB_STATUSES = {"COMPLETED", "CANCELLED"}


def _job_timeline(job) -> list[dict]:
    """Честная реконструкция хронологии задачи из агрегатов модели Job.

    Отдельной таблицы логов попыток (JobAttempt/JobLog) в схеме нет — детальные
    логи не ведутся, и эндпоинт это НЕ скрывает (поле detail_logs_available).
    """
    timeline: list[dict] = []
    if job.created_at:
        timeline.append({"ts": str(job.created_at), "event": "QUEUED",
                         "attempt": 0, "detail": "задача поставлена в очередь"})
    if job.started_at:
        timeline.append({"ts": str(job.started_at), "event": "RUNNING",
                         "attempt": job.attempts, "detail": f"попытка {job.attempts} из {job.max_attempts}"})
    if job.status == "RETRYING" and job.scheduled_at:
        timeline.append({"ts": str(job.scheduled_at), "event": "RETRY_SCHEDULED",
                         "attempt": job.attempts, "detail": "следующая попытка по backoff (ТЗ 14.42)"})
    if job.completed_at:
        event = {"COMPLETED": "COMPLETED", "FAILED": "FAILED", "CANCELLED": "CANCELLED"}.get(job.status, job.status)
        detail = "обработчик вернул результат" if job.status == "COMPLETED" else (
            "исчерпаны попытки — DLQ (повтор: POST /admin/jobs/{id}/requeue)" if job.status == "FAILED"
            else "отмена зафиксирована")
        timeline.append({"ts": str(job.completed_at), "event": event,
                         "attempt": job.attempts, "detail": detail})
    return timeline


@router.get("/admin/jobs/{job_id}/logs")
async def admin_job_logs(job_id: str, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Логи/попытки фоновой задачи (R-05-028, ТЗ 5.28 — наблюдаемость живых задач).

    Источники — агрегаты модели Job (attempts, error, error_code, timestamps):
    per-attempt логов в схеме НЕТ, и ответ честно помечает это
    (detail_logs_available=false), а не выдумывает записи. error усечён до 4000
    символов — как его хранит воркер (app/core/jobs.py fail).
    """
    auth.require("admin.monitoring")
    from app.models.system import Job

    job = (await session.execute(select(Job).where(
        Job.id == job_id, Job.organization_id == auth.organization_id))).scalars().first()
    if not job:
        raise NotFound("Задача не найдена")
    return ok({
        "id": job.id, "job_type": job.job_type, "queue": job.queue, "status": job.status,
        "attempts": job.attempts, "max_attempts": job.max_attempts,
        "progress": job.progress, "progress_stage": job.progress_stage,
        "error": (job.error or "")[:4000] or None,
        "error_code": job.error_code,
        "created_at": str(job.created_at or ""), "started_at": str(job.started_at or ""),
        "completed_at": str(job.completed_at or ""),
        # честная пометка: детальных per-attempt логов не ведётся
        "detail_logs_available": False,
        "timeline": _job_timeline(job),
    })


async def _cancel_queued_job(session, job, reason: str, organization_id: str) -> dict:
    """Перевод НЕ-запущенной/DLQ-задачи (QUEUED/RETRYING/PENDING/FAILED) в CANCELLED.

    Общая логика для POST /admin/jobs/{id}/cancel (W14-4 R-05-028) и
    bulk-action jobs/cancel (R-05-052): аудит как у requeue/cancel-FAILED,
    коммит делает вызывающий эндпоинт.
    """
    from app.core.db import utcnow as _utcnow

    old = {"status": job.status, "attempts": job.attempts, "error": (job.error or "")[:200]}
    job.status = "CANCELLED"
    job.completed_at = _utcnow()
    job.scheduled_at = None
    await audit_service.audit(session, entity_type="job", entity_id=job.id,
                              action="CANCEL", old_value=old,
                              new_value={"status": "CANCELLED", "reason": reason[:500]},
                              organization_id=organization_id, source="API")
    return {"id": job.id, "status": job.status, "reason": reason[:500]}


@router.post("/admin/jobs/{job_id}/cancel")
async def admin_job_cancel(job_id: str, body: DeadLetterCancelIn,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Отмена задачи: dead-letter (FAILED) и живые (W14-4 R-05-028, ТЗ 5.28/10.36).

    Семантика по фактическому статусу (не врать о возможностях):
      - FAILED — осознанная отмена DLQ-задачи (прежний контракт W14 Block A);
      - QUEUED/RETRYING/PENDING — задача ещё не выполняется: прямой перевод в
        терминальный CANCELLED с причиной, аудит;
      - RUNNING — cooperative-cancel: выполнение прервать извне нельзя, воркер
        не опрашивает флаг внутри обработчика; честно ставится маркер
        cancel_requested в payload (метаданные задачи), ответ 202 с объяснением —
        задача может завершиться штатно; аудит CANCEL_REQUESTED;
      - COMPLETED/CANCELLED — терминальные, 409.
    Причина обязательна, операция аудируется (ТЗ 10.36).
    """
    auth.require("admin.monitoring")
    reason = body.reason.strip()
    if not reason:
        raise ValidationFailed("Причина отмены обязательна (осознанная операция, ТЗ 10.36)")
    from app.core.db import utcnow as _utcnow
    from fastapi.responses import JSONResponse

    from app.core.envelope import current_request_id
    from app.models.system import Job

    job = (await session.execute(select(Job).where(
        Job.id == job_id, Job.organization_id == auth.organization_id))).scalars().first()
    if not job:
        raise NotFound("Задача не найдена")
    if job.status in TERMINAL_JOB_STATUSES:
        # код JOB_NOT_DEAD сохранён (контракт W14 Block A A4.4: повторный
        # cancel не-отменяемой задачи → 409 JOB_NOT_DEAD)
        raise BusinessRuleBlocked(
            f"Задача в терминальном статусе {job.status} — отменить нельзя",
            code="JOB_NOT_DEAD")
    if job.status == "RUNNING":
        # честный cooperative-cancel: маркер в payload задачи (не выдумываем отмену)
        payload = dict(job.payload or {})
        payload["cancel_requested"] = True
        payload["cancel_requested_at"] = _utcnow().isoformat()
        payload["cancel_reason"] = reason[:500]
        job.payload = payload
        await audit_service.audit(session, entity_type="job", entity_id=job.id,
                                  action="CANCEL_REQUESTED",
                                  old_value={"status": job.status},
                                  new_value={"cancel_requested": True, "reason": reason[:500]},
                                  organization_id=auth.organization_id, source="API")
        await session.commit()
        return JSONResponse(status_code=202, content={
            "data": {"id": job.id, "status": job.status, "cancel_requested": True,
                     "note": "Задача выполняется: мгновенное прерывание невозможно, "
                             "воркеру передан маркер cancel_requested; задача может "
                             "завершиться штатно — проверяйте GET /admin/jobs/{id}/logs"},
            "meta": {"request_id": current_request_id()}})
    if job.status not in CANCELABLE_JOB_STATUSES:
        raise BusinessRuleBlocked(
            f"Отменить можно FAILED (DLQ) или живую QUEUED/RETRYING задачу; текущий статус: {job.status}",
            code="JOB_NOT_DEAD")
    result = await _cancel_queued_job(session, job, reason, auth.organization_id)
    await session.commit()
    return ok(result)


@router.get("/outbox/events")
async def list_outbox_events(status: str = "FAILED", event_type: str | None = None,
                             page: int = 1, page_size: int = 50,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Состояние доставки событий (outbox) с фильтром по статусу (admin.monitoring).

    DISCARDED — терминальный статус осознанно отменённых dead-letter событий
    (POST /outbox/events/{id}/cancel, ТЗ 10.36/§12).
    """
    auth.require("admin.monitoring")
    if status not in ("PENDING", "PROCESSED", "FAILED", "DISCARDED"):
        raise ValidationFailed("Недопустимый статус outbox-события",
                               details={"allowed": ["PENDING", "PROCESSED", "FAILED", "DISCARDED"]})
    query = select(OutboxEvent).where(
        OutboxEvent.organization_id == auth.organization_id,
        OutboxEvent.status == status)
    if event_type:
        query = query.where(OutboxEvent.event_type == event_type)
    total = (await session.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    rows = (await session.execute(query.order_by(OutboxEvent.created_at.desc())
                                  .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return paginated([{
        "id": e.id, "event_type": e.event_type, "aggregate_type": e.aggregate_type,
        "aggregate_id": e.aggregate_id, "status": e.status,
        "retry_count": e.retry_count, "last_error": (e.last_error or "")[:500],
        "next_retry_at": e.next_retry_at, "created_at": e.created_at,
        "published_at": e.published_at,
    } for e in rows], page, page_size, total)


@router.post("/outbox/events/{event_id}/requeue")
async def requeue_outbox_event(event_id: str, session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    """Вернуть FAILED-событие в обработку (PENDING, retry_count=0) — admin.monitoring.

    Операция для dead-letter: после устранения причины сбоя администратор
    возвращает событие в конвейер process_outbox. Счётчик попыток обнуляется —
    requeue означает «новый цикл обработки»; повторный сбой снова уйдёт в
    FAILED с полным следом (last_error). PENDING/PROCESSED не переотправляются
    (at-least-once уже гарантирует доставку активных событий).
    """
    auth.require("admin.monitoring")
    event = (await session.execute(select(OutboxEvent).where(
        OutboxEvent.id == event_id,
        OutboxEvent.organization_id == auth.organization_id))).scalars().first()
    if not event:
        raise NotFound("Outbox-событие не найдено")
    if event.status != "FAILED":
        raise ValidationFailed(
            "В повторную обработку переводятся только FAILED-события",
            details={"status": event.status})
    old_status, old_retries, old_error = event.status, event.retry_count, event.last_error
    event.status = "PENDING"
    event.retry_count = 0
    event.next_retry_at = None
    event.last_error = None
    await audit_service.audit(session, entity_type="outbox_event", entity_id=event.id,
                              action="REQUEUE",
                              old_value={"status": old_status, "retry_count": old_retries,
                                         "last_error": (old_error or "")[:200]},
                              new_value={"status": "PENDING", "retry_count": 0},
                              organization_id=auth.organization_id,
                              source="API")
    await session.commit()
    return ok({"id": event.id, "status": event.status, "retry_count": event.retry_count})


@router.post("/outbox/events/{event_id}/cancel")
async def cancel_outbox_event(event_id: str, body: DeadLetterCancelIn,
                              session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Осознанное отбрасывание dead-letter события (ТЗ 10.36/§12; R-10-066/R-14-032).

    Только FAILED-события переводятся в терминальный DISCARDED: конвейер
    process_outbox выбирает только PENDING — отброшенное событие никогда
    не переотправляется и не переотрабатывается (в отличие от requeue).
    last_error сохраняется для диагностики; причина обязательна, операция
    аудируется («ручные операции осознанные и аудируемые», ТЗ 10.36/§12).
    """
    auth.require("admin.monitoring")
    reason = body.reason.strip()
    if not reason:
        raise ValidationFailed("Причина отмены обязательна (осознанная операция, ТЗ 10.36)")
    event = (await session.execute(select(OutboxEvent).where(
        OutboxEvent.id == event_id,
        OutboxEvent.organization_id == auth.organization_id))).scalars().first()
    if not event:
        raise NotFound("Outbox-событие не найдено")
    if event.status != "FAILED":
        raise ValidationFailed(
            "Отбросить можно только FAILED (dead-letter) событие",
            details={"status": event.status})
    old_status, old_error = event.status, event.last_error
    event.status = "DISCARDED"
    event.next_retry_at = None
    await audit_service.audit(session, entity_type="outbox_event", entity_id=event.id,
                              action="CANCEL",
                              old_value={"status": old_status,
                                         "last_error": (old_error or "")[:200]},
                              new_value={"status": "DISCARDED", "reason": reason[:500]},
                              organization_id=auth.organization_id,
                              source="API")
    await session.commit()
    return ok({"id": event.id, "status": event.status, "reason": reason[:500]})


# --- W14 Block D: AI Governance / Registry / Calibration (ТЗ 7.7, 7.54, 11.21, 11.57, 11.59) ---

class AiModeIn(BaseModel):
    mode: str = Field(..., description="FULL_AI | LIMITED_AI | RULES_ONLY | MANUAL")


@router.get("/admin/ai/agents")
async def admin_ai_agents(session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Agent Registry (ТЗ 7.7): код-реестр (полный контракт: purpose/input/output/
    tools/permissions/status) + строки таблицы ai_agents (статус/автономность)."""
    auth.require("ai.run")
    from app.ai.agents import AGENT_SPECS, AGENT_RUNNERS
    from app.ai.tools import TOOLS
    from app.models.ai import AiAgent

    rows = (await session.execute(select(AiAgent).where(
        (AiAgent.organization_id.is_(None)) |
        (AiAgent.organization_id == auth.organization_id)))).scalars().all()
    by_code: dict[str, list] = {}
    for a in rows:
        by_code.setdefault(a.code, []).append(a)
    out = []
    for spec in AGENT_SPECS:
        db_rows = by_code.get(spec.code, [])
        unknown_tools = [t for t in spec.tools if t not in TOOLS]
        out.append({
            "code": spec.code, "name": spec.name, "purpose": spec.purpose,
            "input_type": spec.input_type, "task_types": spec.task_types,
            "output_schema": spec.output_schema, "tools": spec.tools,
            "unknown_tools": unknown_tools,  # честность реестра: tools вне Tool Registry
            "permissions": spec.permissions, "status": spec.status,
            "model_policy": spec.model_policy, "autonomy_level": spec.autonomy_level,
            "self_check": spec.self_check,
            "runner_registered": spec.code in AGENT_RUNNERS,
            "db_status": db_rows[0].status if db_rows else None,
            "db_autonomy_level": db_rows[0].autonomy_level if db_rows else None,
            "in_ai_agents_table": bool(db_rows),
        })
    return ok({"agents": out, "total": len(out),
               "agents_without_runner": [a["code"] for a in out if not a["runner_registered"]]})


@router.get("/admin/ai/tools")
async def admin_ai_tools(auth: AuthContext = Depends(get_auth)):
    """Tool Registry (ТЗ 7.54): каждый tool с полным контрактом
    name/description/input_schema/output_schema/permission_level/risk_level/allowed_agents."""
    auth.require("ai.run")
    from app.ai.tools import tools_registry

    return ok({"tools": tools_registry(), "total": len(tools_registry())})


@router.get("/admin/ai/governance")
async def admin_ai_governance(session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """AI Governance Dashboard (ТЗ 11.57): runs, success/failure rate, cost,
    latency, top agents, top errors, human review stats — честные агрегаты
    из ai_runs/ai_tasks/ai_feedback (mock-провайдер отмечен в meta)."""
    auth.require("admin.ai")
    from app.models.ai import AiFeedback, AiFinding, AiRun, AiTask

    org = auth.organization_id
    runs_total = int((await session.execute(
        select(func.count()).select_from(AiRun).where(AiRun.organization_id == org))).scalar() or 0)
    runs_ok = int((await session.execute(
        select(func.count()).select_from(AiRun).where(
            AiRun.organization_id == org, AiRun.status == "COMPLETED"))).scalar() or 0)
    runs_failed = int((await session.execute(
        select(func.count()).select_from(AiRun).where(
            AiRun.organization_id == org, AiRun.status == "FAILED"))).scalar() or 0)
    total_cost = float((await session.execute(
        select(func.coalesce(func.sum(AiRun.cost), 0.0)).where(
            AiRun.organization_id == org))).scalar() or 0.0)
    latencies = (await session.execute(
        select(AiRun.latency_ms).where(AiRun.organization_id == org,
                                       AiRun.latency_ms.isnot(None)))).scalars().all()
    sorted_lat = sorted(latencies)
    def _pct(p: float) -> int | None:
        if not sorted_lat:
            return None
        idx = min(len(sorted_lat) - 1, max(0, round(p / 100 * (len(sorted_lat) - 1))))
        return int(sorted_lat[idx])

    # Top agents: runs + cost из ai_runs
    by_agent_rows = (await session.execute(
        select(AiRun.agent_code, func.count(), func.coalesce(func.sum(AiRun.cost), 0.0))
        .where(AiRun.organization_id == org, AiRun.agent_code.isnot(None))
        .group_by(AiRun.agent_code))).all()
    top_agents = sorted(
        [{"agent": code, "runs": n, "cost": round(float(cost), 6)} for code, n, cost in by_agent_rows],
        key=lambda x: x["runs"], reverse=True)[:10]

    # Top errors: failure_type + текст ошибки из ai_tasks
    failure_rows = (await session.execute(
        select(AiTask.failure_type, func.count())
        .where(AiTask.organization_id == org, AiTask.status == "FAILED",
               AiTask.failure_type.isnot(None))
        .group_by(AiTask.failure_type))).all()
    top_errors = sorted([{"failure_type": ft or "UNKNOWN", "count": n} for ft, n in failure_rows],
                        key=lambda x: x["count"], reverse=True)[:10]

    # Human Review stats (ТЗ 9.77, 11.22): фидбек по findings + очередь ревью
    feedback_rows = (await session.execute(
        select(AiFeedback.feedback_type, func.count())
        .where(AiFeedback.organization_id == org)
        .group_by(AiFeedback.feedback_type))).all()
    review_pending = int((await session.execute(
        select(func.count()).select_from(AiFinding).where(
            AiFinding.organization_id == org,
            AiFinding.status.in_(["REVIEW_REQUIRED", "DETECTED"])))).scalar() or 0)
    tasks_total = int((await session.execute(
        select(func.count()).select_from(AiTask).where(AiTask.organization_id == org))).scalar() or 0)
    tasks_completed = int((await session.execute(
        select(func.count()).select_from(AiTask).where(
            AiTask.organization_id == org, AiTask.status == "COMPLETED"))).scalar() or 0)
    return ok({
        "runs": {"total": runs_total, "completed": runs_ok, "failed": runs_failed,
                 "success_rate": round(runs_ok / runs_total, 4) if runs_total else None,
                 "failure_rate": round(runs_failed / runs_total, 4) if runs_total else None},
        "tasks": {"total": tasks_total, "completed": tasks_completed,
                  "completion_rate": round(tasks_completed / tasks_total, 4) if tasks_total else None},
        "cost": {"total": round(total_cost, 6),
                 "provider_note": "фактический провайдер — см. GET /ai/provider (mock/LLM)"},
        "latency_ms": {"p50": _pct(50), "p95": _pct(95), "samples": len(sorted_lat)},
        "top_agents": top_agents,
        "top_errors": top_errors,
        "human_review": {
            "feedback_total": sum(n for _, n in feedback_rows),
            "feedback_by_type": {ft: n for ft, n in feedback_rows},
            "findings_pending_review": review_pending},
    })


@router.get("/admin/ai/calibration")
async def admin_ai_calibration(session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    """Confidence Calibration (ТЗ 11.21): AI prediction (confidence) ×
    human decision (feedback CONFIRMED/REJECTED) по бакетам уверенности.

    Метрики честные: acceptance_rate по бакету, brier-оценка по бинарному
    исходу (CONFIRMED=1, REJECTED=0, остальное исключается), coverage."""
    auth.require("admin.ai")
    from app.models.ai import AiFeedback, AiFinding

    rows = (await session.execute(
        select(AiFinding, AiFeedback.feedback_type)
        .join(AiFeedback, AiFeedback.ai_finding_id == AiFinding.id)
        .where(AiFinding.organization_id == auth.organization_id,
               AiFinding.confidence.isnot(None)))).all()
    buckets = [
        {"bucket": "0-50", "min": 0.0, "max": 0.5},
        {"bucket": "50-70", "min": 0.5, "max": 0.7},
        {"bucket": "70-90", "min": 0.7, "max": 0.9},
        {"bucket": "90-100", "min": 0.9, "max": 1.01},
    ]
    out = []
    brier_sum = 0.0
    brier_n = 0
    for b in buckets:
        items = [(f, fb) for f, fb in rows
                 if b["min"] <= float(f.confidence) < b["max"]
                 and fb in ("CONFIRMED", "REJECTED")]
        confirmed = sum(1 for _, fb in items if fb == "CONFIRMED")
        rejected = len(items) - confirmed
        acc = round(confirmed / len(items), 4) if items else None
        out.append({"bucket": b["bucket"], "samples": len(items),
                    "confirmed": confirmed, "rejected": rejected,
                    "human_acceptance_rate": acc,
                    "avg_predicted_confidence": round(
                        sum(float(f.confidence) for f, _ in items) / len(items), 4) if items else None})
        for f, fb in items:
            outcome = 1.0 if fb == "CONFIRMED" else 0.0
            brier_sum += (float(f.confidence) - outcome) ** 2
            brier_n += 1
    other = sum(1 for _, fb in rows if fb not in ("CONFIRMED", "REJECTED"))
    return ok({
        "buckets": out,
        "brier_score": round(brier_sum / brier_n, 4) if brier_n else None,
        "calibrated_samples": brier_n,
        "excluded_feedback": other,
        "note": "Brier — фактическая калибровка на human decisions; "
                "при пустых данных метрика None (не выдумывается)",
    })


@router.get("/admin/ai/mode")
async def get_ai_mode(session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Текущий режим деградации AI (ТЗ 11.59) + описание ступеней."""
    auth.require("ai.run")
    from app.ai.gateway import AI_MODES, get_org_ai_mode

    mode = await get_org_ai_mode(session, auth.organization_id)
    return ok({"mode": mode, "modes": AI_MODES, "ladder": "FULL_AI → LIMITED_AI → RULES_ONLY → MANUAL",
               "note": "RULES_ONLY: платные вызовы запрещены, детерминированный контур; "
                       "MANUAL: AI-вызовы отключены честным отказом"})


@router.patch("/admin/ai/mode")
async def set_ai_mode(body: AiModeIn, session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Переключение режима деградации AI организации (ТЗ 11.59); право admin.ai."""
    auth.require("admin.ai")
    from app.ai.gateway import AI_MODES, get_org_ai_mode

    mode = (body.mode or "").upper()
    if mode not in AI_MODES:
        raise ValidationFailed(f"mode — один из {AI_MODES}")
    org = (await session.execute(select(Organization).where(
        Organization.id == auth.organization_id))).scalars().first()
    if not org:
        raise NotFound("Организация не найдена")
    old_mode = await get_org_ai_mode(session, auth.organization_id)
    org.settings = {**(org.settings or {}), "ai_degradation_mode": mode}
    session.add(org)
    await audit_service.audit(session, entity_type="organization", entity_id=org.id,
                              action="AI_MODE_CHANGE", old_value={"ai_degradation_mode": old_mode},
                              new_value={"ai_degradation_mode": mode},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"mode": mode, "previous": old_mode})


# ===========================================================================
# W14 BLOCK H — OBSERVABILITY (ч.14, R-14-008..087)
# Разделение прав (ТЗ 14.89, R-14-072): чтение наблюдаемости — admin.monitoring;
# инфраструктурные операции (maintenance mode, self-heal) — admin.infrastructure;
# AI-стоимость — admin.ai. Логика — в app/services/observability_service.py и
# app/core/{observability,resilience}.py; circuit breaker — app/core/resilience.py.
# ===========================================================================

from app.core import observability as obs  # noqa: E402
from app.core import resilience  # noqa: E402
from app.core.errors import Forbidden  # noqa: E402
from app.services import observability_service as obs_svc  # noqa: E402


class IncidentIn(BaseModel):
    title: str
    severity: str = "WARNING"            # INFO|WARNING|ERROR|CRITICAL (ТЗ 14.68)
    services: list[str] = Field(default_factory=list)
    organizations_affected: list[str] = Field(default_factory=list)
    business_impact: str = ""
    root_cause: str = ""
    actions: list[str] = Field(default_factory=list)
    resolution: str = ""


class PostmortemIn(BaseModel):
    what_happened: str = ""
    why: str = ""
    what_failed: str = ""
    why_detection_was_late: str = ""
    business_impact: str = ""
    what_prevents_recurrence: str = ""


class SelfHealIn(BaseModel):
    action: str
    target_id: str | None = None
    reason: str = Field(min_length=3)


class MaintenanceIn(BaseModel):
    enabled: bool
    scope: str = "SYSTEM"                # SYSTEM | org-level (orgs[] — см. честную пометку)
    message: str = ""
    organizations: list[str] = Field(default_factory=list)


def _honesty_meta(*keys: str) -> dict:
    return {"honesty": {
        "in_memory_reset_after_restart": [k for k in (
            "latency_ring", "trace_stages", "circuit_breakers") if not keys or k in keys],
        "persistent": [k for k in ("incidents_jsonl", "system_status", "jobs", "audit_logs")
                       if not keys or k not in ("latency_ring", "trace_stages", "circuit_breakers")],
    }}


@router.get("/admin/observability/metrics")
async def observability_metrics(session: AsyncSession = Depends(get_session),
                                auth: AuthContext = Depends(get_auth)):
    """Метрики по таксономии ТЗ 14.12: SYSTEM/APPLICATION/BUSINESS/AI/INTEGRATION/SECURITY
    + DATABASE + jobs по очередям (R-14-009/010/011/014/015). p50/p95/p99 — из
    in-memory latency ring (R-14-010); честные ограничения помечены."""
    auth.require("admin.monitoring")
    org = auth.organization_id
    system = await obs_svc.system_metrics(session)
    application = {"http": obs.window_stats(300), "window_all": obs.window_stats(3600)}
    database = await obs_svc.database_metrics(session)
    business = await obs_svc.business_metrics(session, org)
    ai = await obs_svc.ai_metrics_summary(session, org)
    integration = await obs_svc.integration_metrics(session, org)
    security = await obs_svc.security_metrics(session, org)
    jm = await obs_svc.job_metrics(session, org)
    # failure rate jobs за 24ч (ТЗ 14.19) — из фактических записей (наивные UTC, как в БД)
    since = dt.datetime.utcnow() - dt.timedelta(hours=24)
    failed_24 = int((await session.execute(text(
        "SELECT COUNT(*) FROM jobs WHERE organization_id=:o AND status='FAILED' AND created_at >= :s"),
        {"o": org, "s": since})).scalar() or 0)
    completed_24 = int((await session.execute(text(
        "SELECT COUNT(*) FROM jobs WHERE organization_id=:o AND status='COMPLETED' AND created_at >= :s"),
        {"o": org, "s": since})).scalar() or 0)
    jm["failure_rate_24h"] = round(failed_24 / max(1, failed_24 + completed_24), 4)
    return ok({
        "taxonomy": {"SYSTEM": system, "APPLICATION": application, "DATABASE": database,
                     "BUSINESS": business, "AI": ai, "INTEGRATION": integration,
                     "SECURITY": security},
        "jobs": jm,
        "maintenance": await obs.maintenance_state(),
    }, meta=_honesty_meta())


@router.get("/admin/observability/trace/{correlation_id}")
async def observability_trace(correlation_id: str,
                              session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Distributed trace сложного сценария по correlation/request_id (ТЗ 14.11, R-14-008):
    стадии RFQ→OCR→AI→Quote с фактическими длительностями там, где велись
    (jobs pipeline / documents pipeline / audit); где не велись — detail=false (честно)."""
    auth.require("admin.monitoring")
    data = await obs_svc.reconstruct_trace(session, auth.organization_id, correlation_id)
    return ok(data, meta=_honesty_meta("trace_stages"))


@router.get("/admin/observability/sla")
async def observability_sla(session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Бизнес-SLA (ТЗ 14.31, R-14-025): RFQ response / clarification / supplier quote /
    critical issue — within / approaching / breached из фактических дедлайнов и статусов."""
    auth.require("admin.monitoring")
    return ok(await obs_svc.sla_report(session, auth.organization_id))


@router.get("/admin/observability/regression")
async def observability_regression(window_seconds: int = 300,
                                   auth: AuthContext = Depends(get_auth)):
    """Регрессионный мониторинг (ТЗ 14.78, R-14-064/065): error rate / p95 окно-к-окну."""
    auth.require("admin.monitoring")
    return ok(obs.regression_windows(max(30, min(3600, window_seconds))),
              meta=_honesty_meta("latency_ring"))


@router.get("/admin/observability/capacity")
async def observability_capacity(session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    """Capacity trends (ТЗ 14.82, R-14-066): рост users/documents/ai_runs/audit по дням
    из существующих журналов; прогноз помечен как прогноз; расчёт за доступный период."""
    auth.require("admin.monitoring")
    return ok(await obs_svc.capacity_trends(session, auth.organization_id))


@router.get("/admin/observability/slo")
async def observability_slo(session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """SLO цели (ТЗ 14.74, R-14-063): начальные целевые значения конфига + текущие
    измерения по доступным данным (error budget — оценочный, окно с запуска процесса)."""
    auth.require("admin.monitoring")
    targets = obs.slo_targets()  # config/slo.json (R-14-063) или встроенные дефолты
    http = obs.window_stats(3600)
    # фактические измерения по доступным данным (честно: окно = uptime процесса)
    from app.models.ai import AiTask

    runs_total = int((await session.execute(text(
        "SELECT COUNT(*) FROM ai_tasks WHERE organization_id=:o"), {"o": auth.organization_id})).scalar() or 0)
    runs_ok = int((await session.execute(text(
        "SELECT COUNT(*) FROM ai_tasks WHERE organization_id=:o AND status='COMPLETED'"),
        {"o": auth.organization_id})).scalar() or 0)
    measured = {
        "api_availability": (1 - (http.get("error_rate") or 0)) if http.get("count") else None,
        "api_latency_p95_ms": http.get("p95_ms"),
        "ai_task_success": round(runs_ok / runs_total, 4) if runs_total else None,
    }
    budget = {"note": "error budget оценочный по uptime процесса (ring in-memory, ТЗ 14.75)",
              "api_error_rate_window_1h": http.get("error_rate")}
    return ok({"targets": targets, "measured": measured, "error_budget": budget},
              meta=_honesty_meta("latency_ring"))


@router.get("/admin/observability/consistency-check")
async def observability_consistency(session: AsyncSession = Depends(get_session),
                                    auth: AuthContext = Depends(get_auth)):
    """Automated consistency checks (R-14-080): ORPHAN RECORDS / INVALID STATES /
    BROKEN LINKS / DUPLICATES / CONFLICTS — 8 реальных проверок по схеме."""
    auth.require("admin.monitoring")
    return ok(await obs_svc.consistency_checks(session, auth.organization_id))


@router.get("/admin/observability/analysis")
async def observability_analysis(session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    """Operational AI analysis (R-14-081, ТЗ 14.81 ч.2): система анализирует свои
    failed jobs/интеграции/очереди → findings. Детерминированный движок (не LLM — честно)."""
    auth.require("admin.monitoring")
    return ok(await obs_svc.operational_analysis(session, auth.organization_id))


@router.get("/admin/observability/ai/observability")
async def observability_ai(session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """AI observability (R-14-074..076, ТЗ 14.92-14.94): СТЫК с Block D —
    техническая телеметрия AI-оркестратора и качество: /admin/ai/governance
    (источник истины), здесь — failure classification (14.93) + HITL-метрики (14.94)
    + трейс Task→Agent→Model→Tool (Block D: ai_tasks/ai_runs/ai_tool_calls)."""
    auth.require("admin.monitoring")
    org = auth.organization_id
    # Failure classification: фактические failure_type из ai_tasks/ai_runs → классы ТЗ 14.93
    tz_classes = ("MODEL_TIMEOUT", "MODEL_ERROR", "INVALID_OUTPUT", "SCHEMA_ERROR",
                  "RETRIEVAL_ERROR", "TOOL_ERROR", "POLICY_DENIED", "LOW_CONFIDENCE",
                  "HUMAN_REJECTED")
    rows = (await session.execute(text(
        "SELECT failure_type, COUNT(*) FROM ai_tasks WHERE organization_id=:o "
        "AND failure_type IS NOT NULL GROUP BY failure_type"), {"o": org})).all()
    classification = {ft: int(n) for ft, n in rows}
    mapping = {"TIMEOUT": "MODEL_TIMEOUT", "PROVIDER_ERROR": "MODEL_ERROR",
               "INVALID_OUTPUT": "SCHEMA_ERROR", "INTERNAL_ERROR": "MODEL_ERROR"}
    normalized: dict[str, int] = {}
    for ft, n in classification.items():
        key = mapping.get(ft, ft if ft in tz_classes else "MODEL_ERROR")
        normalized[key] = normalized.get(key, 0) + n
    # HITL (ТЗ 14.94): accepted/edited/rejected из ai_feedback (Block D)
    fb_rows = (await session.execute(text(
        "SELECT feedback_type, COUNT(*) FROM ai_feedback WHERE organization_id=:o "
        "GROUP BY feedback_type"), {"o": org})).all()
    fb = {k: int(v) for k, v in fb_rows}
    hitl = {
        "accepted": fb.get("CONFIRMED", 0),
        "edited": fb.get("CORRECTED", 0) + fb.get("PARTIALLY_CORRECT", 0),
        "rejected": fb.get("REJECTED", 0) + fb.get("NOT_RELEVANT", 0),
        "by_type": fb,
    }
    accepted_total = hitl["accepted"] + hitl["edited"] + hitl["rejected"]
    return ok({
        "source_of_truth": {"governance": "/api/v1/admin/ai/governance (runs/cost/latency/top agents)",
                            "calibration": "/api/v1/admin/ai/calibration",
                            "trace": "ai_tasks → ai_runs → ai_tool_calls (ТЗ 14.92, Block D)"},
        "failure_classification": {"raw": classification, "tz_14_93": normalized,
                                   "note": "failure_type фиксируется фактическим кодом (Block D); "
                                           "нормализация к классам ТЗ 14.93"},
        "hitl_metrics": {**hitl,
                         "acceptance_rate": round((hitl["accepted"] + hitl["edited"]) /
                                                  accepted_total, 4) if accepted_total else None},
    })


@router.get("/admin/observability/ai/cost")
async def observability_ai_cost(session: AsyncSession = Depends(get_session),
                                auth: AuthContext = Depends(get_auth)):
    """AI cost по org/user/project/agent/model/provider/день (ТЗ 14.24, R-14-020):
    фактический агрегат из ai_runs (cost сохраняется при каждом вызове, Block D);
    user/project — через ai_tasks. Бюджетные лимиты — Block D/G (ai_budget)."""
    auth.require("admin.ai")
    org = auth.organization_id
    rows = (await session.execute(text(
        "SELECT date(r.started_at) d, r.agent_code, r.model, r.provider, "
        "COUNT(*), COALESCE(SUM(r.cost),0), COALESCE(SUM(r.input_tokens),0), "
        "COALESCE(SUM(r.output_tokens),0) "
        "FROM ai_runs r WHERE r.organization_id=:o GROUP BY d, r.agent_code, r.model, r.provider "
        "ORDER BY d DESC LIMIT 200"), {"o": org})).all()
    by_day: dict[str, dict] = {}
    for d, agent, model, provider, n, cost, tin, tout in rows:
        key = str(d)
        slot = by_day.setdefault(key, {"date": key, "runs": 0, "cost": 0.0, "agents": {}})
        slot["runs"] += int(n)
        slot["cost"] = round(slot["cost"] + float(cost), 6)
        a = slot["agents"].setdefault(agent or "unknown", {"runs": 0, "cost": 0.0,
                                                           "models": {}, "input_tokens": 0,
                                                           "output_tokens": 0})
        a["runs"] += int(n)
        a["cost"] = round(a["cost"] + float(cost), 6)
        a["input_tokens"] += int(tin or 0)
        a["output_tokens"] += int(tout or 0)
        a["models"][model] = a["models"].get(model, 0) + int(n)
    # user/project разрез — через ai_tasks (requested_by / project_id)
    up_rows = (await session.execute(text(
        "SELECT t.requested_by, t.project_id, COUNT(*), COALESCE(SUM(r.cost),0) "
        "FROM ai_runs r JOIN ai_tasks t ON t.id = r.ai_task_id "
        "WHERE r.organization_id=:o GROUP BY t.requested_by, t.project_id LIMIT 100"),
        {"o": org})).all()
    by_user: dict[str, float] = {}
    by_project: dict[str, float] = {}
    for user, project, n, cost in up_rows:
        if user:
            by_user[user] = round(by_user.get(user, 0.0) + float(cost), 6)
        if project:
            by_project[project] = round(by_project.get(project, 0.0) + float(cost), 6)
    total = float((await session.execute(text(
        "SELECT COALESCE(SUM(cost),0) FROM ai_runs WHERE organization_id=:o"),
        {"o": org})).scalar() or 0.0)
    return ok({
        "organization_id": org, "total_cost": round(total, 6),
        "by_day": list(by_day.values())[:30],
        "by_user": by_user, "by_project": by_project,
        "dimensions_note": "org (scope) / user / project / agent / model / provider / день; "
                           "месяц — агрегат по дням",
        "budget_guard": "Block D/G: GET /admin/billing/ai-budget (80% warn / 100% policy)",
    })


@router.get("/admin/observability/circuit-breakers")
async def observability_breakers(auth: AuthContext = Depends(get_auth)):
    """Circuit breakers (ТЗ 14.37, R-14-029): состояние per-зависимости
    NORMAL/OPEN/HALF_OPEN; in-memory, честно."""
    auth.require("admin.monitoring")
    return ok({"breakers": resilience.snapshot(),
               "machine": "NORMAL → OPEN → WAIT → HALF_OPEN → RECOVER (ТЗ 14.37)"},
              meta=_honesty_meta("circuit_breakers"))


@router.get("/admin/observability/incidents")
async def list_incidents(status: str | None = None, limit: int = 50,
                         auth: AuthContext = Depends(get_auth)):
    """Incident journal (ТЗ 14.72, R-14-061/062): персистентный JSONL
    (storage/logs/incidents.jsonl) + postmortem-шаблон (ТЗ 14.73)."""
    auth.require("admin.monitoring")
    rows = obs.read_incidents(limit=min(200, limit), status=status)
    return ok({"incidents": rows, "postmortem_template": obs.POSTMORTEM_TEMPLATE,
               "journal_path": str(obs.incidents_path())})


@router.post("/admin/observability/incidents")
async def create_incident(body: IncidentIn, auth: AuthContext = Depends(get_auth)):
    """Создать запись инцидента (R-14-061); severity INFO..CRITICAL (ТЗ 14.68)."""
    auth.require("admin.monitoring")
    incident = obs.append_incident(body.model_dump())
    return ok(incident)


@router.post("/admin/observability/incidents/{incident_id}/postmortem")
async def add_postmortem(incident_id: str, body: PostmortemIn,
                         auth: AuthContext = Depends(get_auth)):
    """Postmortem по шаблону ТЗ 14.73 (WHAT HAPPENED / WHY / ... / blameless)."""
    auth.require("admin.monitoring")
    if obs.find_incident(incident_id) is None:
        raise NotFound("Инцидент не найден")
    # Шаблон ТЗ 14.73 — база; заполненные поля постмортема поверх (blameless включён)
    postmortem = dict(obs.POSTMORTEM_TEMPLATE)
    postmortem.update(body.model_dump())
    updated = obs.update_incident(incident_id, {"postmortem": postmortem,
                                                "status": "RESOLVED"})
    return ok(updated)


@router.post("/admin/observability/synthetic-probe")
async def run_synthetic_probe(session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Synthetic monitoring on-demand (ТЗ 14.76, R-14-065): DB / auth-crypto /
    read-only API / queue; воркер также гоняет пробник по расписанию
    (SYNTHETIC_EVERY_MINUTES=15)."""
    auth.require("admin.monitoring")
    probe = await obs.run_synthetic_probe(session)
    return ok(probe)


@router.get("/admin/maintenance")
async def get_maintenance(auth: AuthContext = Depends(get_auth)):
    """Состояние maintenance mode (ТЗ 14.88, R-14-071)."""
    auth.require("admin.monitoring")
    return ok(await obs.maintenance_state())


@router.post("/admin/maintenance")
async def set_maintenance(body: MaintenanceIn, session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Включить/выключить maintenance mode (R-14-071): бизнес-трафик → 503 MAINTENANCE;
    /live /ready /health /metrics и admin-контур остаются доступны.
    Требует admin.infrastructure (ТЗ 14.89: инфраструктура — отдельное право)."""
    auth.require("admin.infrastructure")
    from app.core import audit as audit_service
    from app.core.db import utcnow
    from app.models.system import SystemStatus

    value = {"enabled": bool(body.enabled), "scope": body.scope or "SYSTEM",
             "message": (body.message or "")[:500],
             "organizations": body.organizations or [],
             "updated_at": utcnow().isoformat() + "Z", "updated_by": auth.user_id}
    await session.merge(SystemStatus(key=obs.MAINTENANCE_KEY, value=value))
    obs.invalidate_maintenance_cache()
    await audit_service.audit(session, entity_type="system", entity_id=obs.MAINTENANCE_KEY,
                              action="MAINTENANCE_MODE", new_value=value,
                              source="API", actor_type="USER", user_id=auth.user_id,
                              organization_id=auth.organization_id)
    await session.commit()
    note = None
    if body.organizations:
        note = ("org-level scope зафиксирован в значении флага; middleware в текущей "
                "одноинстансовой топологии применяет SYSTEM-гейт честно — org-фильтр "
                "применяется при явном маршрутизировании (см. docs/dev/OPERATIONS_MODEL.md)")
    return ok({**value, "note": note})


@router.post("/admin/observability/self-heal")
async def self_heal(body: SelfHealIn, session: AsyncSession = Depends(get_session),
                    auth: AuthContext = Depends(get_auth)):
    """Self-healing safe actions (R-14-082): retry_job / reconnect_connector /
    revalidate_credentials — БЕЛЫЙ список + аудит; опасные действия запрещены (403).
    Требует admin.infrastructure (ТЗ 14.89)."""
    auth.require("admin.infrastructure")
    try:
        result = await obs_svc.self_heal(session, auth.organization_id, auth.user_id,
                                         body.action, body.target_id, body.reason)
    except PermissionError as exc:
        raise Forbidden(str(exc))
    except ValueError as exc:
        raise ValidationFailed(str(exc))
    except LookupError as exc:
        raise NotFound(str(exc))
    return ok(result, meta={"safe_actions": obs.SELF_HEAL_SAFE_ACTIONS,
                            "forbidden_actions": sorted(obs.SELF_HEAL_FORBIDDEN_ACTIONS)})


@router.get("/admin/observability/dashboard")
async def observability_dashboard(session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """Operational dashboard (ТЗ 14.64-14.66, R-14-055/056): агрегат всех метрик
    одним ответом + корреляция техотказа с бизнес-цепочкой (Supplier API DOWN →
    поставки под риском) + открытые инциденты."""
    auth.require("admin.monitoring")
    org = auth.organization_id
    system = await obs_svc.system_metrics(session)
    database = await obs_svc.database_metrics(session)
    jobs = await obs_svc.job_metrics(session, org)
    integration = await obs_svc.integration_metrics(session, org)
    security = await obs_svc.security_metrics(session, org)
    business = await obs_svc.business_metrics(session, org)
    correlation = await obs_svc.business_correlation(session, org)
    incidents_open = obs.read_incidents(status="OPEN", limit=20)
    return ok({
        "system_status": {"components_preview": {"DATABASE": "OK" if not database.get("error") else "DEGRADED",
                                                 "STORAGE_PCT": system.get("disk_percent"),
                                                 "CPU_PCT": system.get("cpu_percent")},
                          "deep_health": "GET /api/health (полный состав: API/DATABASE/QUEUE/"
                                         "STORAGE/AI/OCR/WORKER/OUTBOX/BACKUP/RECOVERY_KIT)"},
        "http": obs.window_stats(300),
        "database": {"size_mb": database.get("file_size_mb"),
                     "tables": database.get("table_count"),
                     "protection": database.get("protection")},
        "jobs": {"totals": jobs["totals"], "bulkhead": jobs["bulkhead_policy"],
                 "failure_rate_24h": None},
        "integrations": {"states": integration["states"], "stale": integration["stale_count"],
                         "items": integration["items"][:10]},
        "security": security,
        "business": business,
        "incident_correlation": correlation,
        "incidents_open": incidents_open,
        "breakers": resilience.snapshot(),
    }, meta=_honesty_meta())


# --- W15 Block D (R-03-061 + R-13-067): доменная retention-политика (ТЗ 9.103/3.61) ---

class RetentionPolicyIn(BaseModel):
    """Политика {домен: {days, enabled[, overrides]}}; домены whitelist —
    documents/logs/emails/notifications/audit (валидация в сервисе)."""
    policy: dict = Field(default_factory=dict)


@router.get("/admin/retention-policy")
async def get_retention_domain_policy(session: AsyncSession = Depends(get_session),
                                      auth: AuthContext = Depends(get_auth)):
    """Доменная retention-политика организации (documents/logs/emails/notifications/audit)."""
    auth.require("admin.settings")
    from app.services import retention_service

    return ok(await retention_service.get_policy(session, auth.organization_id))


@router.put("/admin/retention-policy")
async def put_retention_domain_policy(body: RetentionPolicyIn,
                                      session: AsyncSession = Depends(get_session),
                                      auth: AuthContext = Depends(get_auth)):
    """Сохранить политику: валидация доменов/days/enabled/overrides + аудит."""
    auth.require("admin.settings")
    from app.services import retention_service

    saved = await retention_service.set_policy(session, auth.organization_id,
                                               body.policy, user_id=auth.user_id)
    await session.commit()
    return ok(saved)


@router.post("/admin/retention/apply")
async def apply_retention_policy(dry_run: bool = True,
                                 session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    """Применить политику: dry_run (по умолчанию) — только кандидаты;
    apply — удаление (documents → soft, logs/emails/notifications/audit → hard),
    аудит + идемпотентность (повтор по тем же данным → 0)."""
    auth.require("admin.settings")
    from app.services import retention_service

    result = await retention_service.apply_retention(
        session, auth.organization_id, dry_run=dry_run, user_id=auth.user_id)
    await session.commit()
    return ok(result)
