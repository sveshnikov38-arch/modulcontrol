"""Issues & Risks API (ТЗ 5.34-5.35, 13 ч.1). Ручное создание/изменение проблем — Issue Center."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.context import AuthContext, get_auth
from app.core.db import get_session, utcnow
from app.core.envelope import accepted, ok, paginated
from app.core.errors import AppError, BusinessRuleBlocked, NotFound, ValidationFailed
from app.core.jobs import enqueue
from app.domain import workflows
from app.models.execution import Task
from app.models.finance import Issue, Risk
from app.models.projects import Project
from app.models.tenancy import User
from app.services.issue_service import DEDUP_OPEN_STATUSES, make_fingerprint, next_issue_number
from app.services.security_service import (assert_abac, check_expected_version,
                                           visible_project_ids_subquery)

router = APIRouter()


async def _assert_issue_readable(session: AsyncSession, auth: AuthContext, issue: Issue) -> None:
    """W14 Block G (R-13-013/015): наследование видимости проекта.

    Issue.visibility-колонки нет (запрет миграций): приватность наследуется от
    проекта — issue приватного/командного проекта недоступен тем, кому недоступен
    проект (404, без раскрытия существования). Issues без проекта — org-scoped
    (как и раньше). Отказ журналируется ABAC_DENIED.
    """
    if not issue.project_id:
        return
    from app.models.projects import Project

    project = (await session.execute(select(Project).where(
        Project.id == issue.project_id,
        Project.organization_id == auth.organization_id))).scalars().first()
    if project is not None:
        await assert_abac(session, auth, "read", "project", project)

# 12 типов проблем (ТЗ 13 ч.1); сверено с фактическими типами в seed/правилах
ISSUE_TYPES = {
    "QUANTITY_MISMATCH", "PRICE_DEVIATION", "MISSING_ITEM", "DOCUMENT_MISSING",
    "UNAUTHORIZED_SUBSTITUTION", "SCHEDULE_DELAY", "BUDGET_EXCEEDED",
    "CONTRACT_DEVIATION", "QUALITY", "PAYMENT", "SCOPE_CREEP", "OTHER",
}
ISSUE_SEVERITIES = {"CRITICAL", "HIGH", "MEDIUM", "LOW"}
# MASTER SPEC S4: статусы, допустимые прямым PATCH. RESOLVED удалён — он
# ставится только через POST /issues/{id}/resolve (обязательное обоснование,
# ТЗ 10.47); PATCH по-прежнему не может ставить CLOSED/ACCEPTED_RISK.
# REJECTED возвращён в PATCH (машина разрешает его только из UNDER_REVIEW).
PATCHABLE_STATUSES = {"NEW", "UNDER_REVIEW", "CONFIRMED", "IN_PROGRESS", "REJECTED"}
_NULLABLE_FIELDS = {"description", "owner_user_id", "due_date", "financial_impact", "schedule_impact_days"}


def _jsonable(value):
    """AuditLog.response_body (JsonType) — date/Decimal приводим к строке."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _issue_payload(issue: Issue, *, deduplicated: bool | None = None) -> dict:
    data = {"id": issue.id, "number": issue.number, "project_id": issue.project_id,
            "type": issue.type, "severity": issue.severity, "status": issue.status,
            "title": issue.title, "description": issue.description,
            "source_type": issue.source_type, "owner_user_id": issue.owner_user_id,
            "due_date": issue.due_date, "financial_impact": issue.financial_impact,
            "schedule_impact_days": issue.schedule_impact_days, "created_at": issue.created_at,
            # P0-7: связь с исходной сущностью (напр. change_request:<cr>:<категория>)
            "entity_type": issue.entity_type, "entity_id": issue.entity_id}
    if deduplicated is not None:
        data["deduplicated"] = deduplicated
    return data


class ResolveIn(BaseModel):
    resolution: str
    accept_risk: bool = False


class IssueCreateIn(BaseModel):
    """Ручное создание проблемы (ТЗ 5.34, 13 ч.1).

    type/severity валидируются в эндпоинте (ValidationFailed → единый формат ошибок):
    pydantic field_validator кладёт объект ValueError в ctx ошибки RequestValidationError,
    который не JSON-сериализуем в обработчике errors.py.
    """
    project_id: str | None = None
    type: str
    severity: str = "MEDIUM"
    title: str = Field(min_length=3, max_length=255)
    description: str | None = None
    owner_user_id: str | None = None
    due_date: date | None = None
    financial_impact: float | None = None
    schedule_impact_days: int | None = None


class IssueUpdateIn(BaseModel):
    """Ручное изменение проблемы; статус ограничен открытыми переходами (валидация в эндпоинте).

    W14 Block G (R-13-052): expected_updated_at — токен версии для optimistic
    concurrency (updated_at из последнего чтения); расхождение → 409 VERSION_CONFLICT.
    """
    title: str | None = Field(default=None, min_length=3, max_length=255)
    description: str | None = None
    severity: str | None = None
    owner_user_id: str | None = None
    due_date: date | None = None
    financial_impact: float | None = None
    schedule_impact_days: int | None = None
    status: str | None = None
    expected_updated_at: str | None = None


@router.post("/issues")
async def create_issue(body: IssueCreateIn, session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    """Ручное создание проблемы (permission issue.create).

    - project_id проверяется на принадлежность организации (tenant check);
    - номер ISS-{n:05d} с retry при гонке на уникальном (organization_id, number);
    - дедупликация по fingerprint (project, type, manual) среди открытых issues (ТЗ 10.48);
    - audit CREATE + событие ISSUE_CREATED в outbox.
    """
    auth.require("issue.create")
    if body.type not in ISSUE_TYPES:
        raise ValidationFailed(f"Недопустимый тип проблемы: {body.type}",
                               details={"allowed": sorted(ISSUE_TYPES)})
    if body.severity not in ISSUE_SEVERITIES:
        raise ValidationFailed(f"Недопустимая критичность: {body.severity}",
                               details={"allowed": sorted(ISSUE_SEVERITIES)})
    if body.project_id:
        project = (await session.execute(select(Project).where(
            Project.id == body.project_id, Project.organization_id == auth.organization_id))).scalars().first()
        if not project:
            raise ValidationFailed("Проект не найден в вашей организации")

    fingerprint = make_fingerprint(body.project_id, body.type, "manual", None)
    # P1-9: ручной дедуп НЕ считает RESOLVED открытой проблемой (RESOLVED — закрытая
    # глава): иначе пользователь получал RESOLVED-issue вместо нового активного.
    # История прежнего цикла сохраняется (resolution/resolved_at/occurrence_count).
    existing = (await session.execute(select(Issue).where(
        Issue.organization_id == auth.organization_id,
        Issue.fingerprint == fingerprint,
        Issue.status.in_(DEDUP_OPEN_STATUSES),
    ))).scalars().first()
    if existing:
        # та же открытая проблема уже зарегистрирована — возвращаем её (ТЗ 10.48)
        existing.occurrence_count += 1
        await audit_service.audit(session, entity_type="issue", entity_id=existing.id,
                                  action="OCCURRENCE", new_value={"occurrence_count": existing.occurrence_count},
                                  organization_id=auth.organization_id, source="API")
        await session.commit()
        return ok(_issue_payload(existing, deduplicated=True))

    last_error: Exception | None = None
    for attempt in range(2):  # retry один раз при гонке нумерации
        try:
            number = await next_issue_number(session, auth.organization_id)
            issue = Issue(
                organization_id=auth.organization_id,
                number=number,
                # project_id обязателен в конструкторе: без него ручная проблема
                # создавалась с project_id=NULL и не попадала в раздел проекта
                # (fingerprint её учитывал, а конструктор — нет; найдено E2E Task 32)
                project_id=body.project_id,
                type=body.type,
                severity=body.severity,
                status="NEW",
                title=body.title,
                description=body.description,
                source_type="USER",
                entity_type="manual",
                fingerprint=fingerprint,
                financial_impact=body.financial_impact,
                schedule_impact_days=body.schedule_impact_days,
                owner_user_id=body.owner_user_id,
                due_date=body.due_date,
            )
            session.add(issue)
            await session.flush()
            await audit_service.emit_event(
                session, event_type="ISSUE_CREATED", entity_type="issue", entity_id=issue.id,
                payload={"issue_id": issue.id, "severity": issue.severity,
                         "project_id": issue.project_id, "title": issue.title},
                organization_id=auth.organization_id)
            await audit_service.audit(session, entity_type="issue", entity_id=issue.id, action="CREATE",
                                      new_value={"type": issue.type, "severity": issue.severity, "title": issue.title},
                                      organization_id=auth.organization_id, source="API")
            await session.commit()
            return ok(_issue_payload(issue, deduplicated=False))
        except IntegrityError as exc:  # UniqueConstraint (organization_id, number)
            await session.rollback()
            last_error = exc
    raise AppError("Не удалось назначить номер проблемы из-за конкурентной записи — повторите запрос",
                   code="ENTITY_CONFLICT", status_code=409) from last_error


@router.patch("/issues/{issue_id}")
async def update_issue(issue_id: str, body: IssueUpdateIn, session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    """Ручное изменение проблемы (permission issue.update).

    Разрешены title/description/severity/owner_user_id/due_date/financial_impact/
    schedule_impact_days/status; CLOSED/ACCEPTED_RISK ставятся только через
    POST /issues/{id}/resolve (ТЗ 10.47). Audit UPDATE со старыми значениями.
    """
    auth.require("issue.update")
    issue = (await session.execute(select(Issue).where(
        Issue.id == issue_id, Issue.organization_id == auth.organization_id))).scalars().first()
    if not issue:
        raise NotFound("Проблема не найдена")
    # W14 Block G: наследование видимости проекта + optimistic concurrency (R-13-052)
    await _assert_issue_readable(session, auth, issue)
    check_expected_version(issue, body.model_dump())

    data = body.model_dump(exclude_unset=True)
    data.pop("expected_updated_at", None)  # concurrency-токен — не поле модели (R-13-052)
    if data.get("severity") is not None and data["severity"] not in ISSUE_SEVERITIES:
        raise ValidationFailed(f"Недопустимая критичность: {data['severity']}",
                               details={"allowed": sorted(ISSUE_SEVERITIES)})
    if data.get("status") in ("CLOSED", "ACCEPTED_RISK"):
        raise ValidationFailed("Используйте POST /issues/{id}/resolve для закрытия проблемы"
                               " (ACCEPTED_RISK) — CLOSED достижим через RESOLVED/REJECTED"
                               " либо merge дубля (POST /issues/{id}/merge)")
    new_status = data.get("status")
    if new_status is not None and new_status not in PATCHABLE_STATUSES:
        close_hint = ""
        if new_status in ("RESOLVED", "CLOSED", "ACCEPTED_RISK"):
            close_hint = ("; RESOLVED/ACCEPTED_RISK — только через POST /issues/{id}/resolve"
                          " (обязательное обоснование), CLOSED — финализация"
                          .replace("{id}", str(issue.id)))
        raise ValidationFailed(f"Недопустимый статус: {new_status}{close_hint}",
                               details={"allowed": sorted(PATCHABLE_STATUSES),
                                        "note": "RESOLVED — только через POST /issues/{id}/resolve"
                                                " (обязательное обоснование)"})
    # MASTER SPEC S4: произвольная смена статуса generic PATCH не обходит машину
    # ISSUE (новый промпт §9: «нельзя изменить статус простым произвольным
    # значением»; «нельзя обойти проверки через generic PATCH»)
    if new_status is not None and new_status != issue.status:
        from app.domain.workflows import assert_transition, allowed_targets, transition_denied_message

        try:
            assert_transition("ISSUE", issue.status, new_status)
        except Exception as exc:
            targets = allowed_targets("ISSUE", issue.status)
            via_resolve = [t for t in targets if t in ("RESOLVED", "ACCEPTED_RISK", "CLOSED")]
            plain = [t for t in targets if t not in via_resolve]
            msg = transition_denied_message("ISSUE", issue.status, new_status)
            if plain:
                msg = f"Недопустимый переход ISSUE: {issue.status} → {new_status}. Доступно из {issue.status}: {', '.join(plain)}"
                if via_resolve:
                    msg += f"; через POST /issues/{issue.id}/resolve: {', '.join(via_resolve)}"
            elif via_resolve:
                msg = (f"Недопустимый переход ISSUE: {issue.status} → {new_status}. "
                       f"Из статуса {issue.status} доступны только закрытие через "
                       f"POST /issues/{issue.id}/resolve: {', '.join(via_resolve)}")
            raise ValidationFailed(
                msg,
                details={"allowed": targets,
                         "note": "RESOLVED — только через POST /issues/{id}/resolve"
                                 " (обязательное обоснование)",
                         "reason": str(exc)}) from exc
    # незадаваемые NULL допустимы только для nullable-полей
    data = {k: v for k, v in data.items() if v is not None or k in _NULLABLE_FIELDS}
    if not data:
        return ok(_issue_payload(issue))

    old_value = {field: _jsonable(getattr(issue, field)) for field in data}
    for field, value in data.items():
        setattr(issue, field, value)
    await audit_service.audit(session, entity_type="issue", entity_id=issue.id, action="UPDATE",
                              old_value=old_value,
                              new_value={k: _jsonable(v) for k, v in data.items()},
                              organization_id=auth.organization_id, source="API")
    await session.commit()
    return ok(_issue_payload(issue))


@router.get("/issues")
async def list_issues(session: AsyncSession = Depends(get_session), auth: AuthContext = Depends(get_auth),
                      project_id: str | None = None, type: str | None = None,
                      severity: str | None = None, status: str | None = None,
                      owner: str | None = None, tag_id: str | None = None,
                      page: int = 1, page_size: int = 50):
    """Issue Center с фильтрами (ТЗ 43 ч.2). W14 Block F: фильтр по тегу (R-09-084)."""
    auth.require("issue.read")
    query = select(Issue).where(Issue.organization_id == auth.organization_id)
    # W14 Block G (R-13-015): наследование видимости проекта в списке проблем
    _vis_cond = or_(Issue.project_id.is_(None),
                    Issue.project_id.in_(visible_project_ids_subquery(auth, Project)))
    query = query.where(_vis_cond)
    if project_id:
        query = query.where(Issue.project_id == project_id)
    if type:
        query = query.where(Issue.type == type)
    if severity:
        query = query.where(Issue.severity == severity)
    if status:
        query = query.where(Issue.status == status)
    if owner:
        query = query.where(Issue.owner_user_id == owner)
    if tag_id:
        # W14 Block F (R-09-084): org-scoped фильтр по тегу
        from app.models.governance import EntityTag

        query = query.where(Issue.id.in_(select(EntityTag.entity_id).where(
            EntityTag.organization_id == auth.organization_id,
            EntityTag.entity_type == "issues", EntityTag.tag_id == tag_id)))
    total = (await session.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    rows = (await session.execute(query.order_by(Issue.created_at.desc())
                                  .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    items = [{"id": i.id, "number": i.number, "project_id": i.project_id, "type": i.type,
              "severity": i.severity, "status": i.status, "title": i.title,
              "financial_impact": i.financial_impact, "schedule_impact_days": i.schedule_impact_days,
              "expected_value": i.expected_value, "actual_value": i.actual_value,
              "owner_user_id": i.owner_user_id, "created_at": i.created_at,
              # MASTER SPEC S5: merge дублей + счётчик переобнаружений
              "merged_into_id": i.merged_into_id, "occurrence_count": i.occurrence_count,
              "due_date": i.due_date} for i in rows]
    # W14 Block F (R-09-084/085): additive-обогащение тегами (сбой не ломает выдачу)
    try:
        from app.services import tag_service

        tags_map = await tag_service.tags_for_entities(
            session, auth.organization_id, "issues", [i["id"] for i in items])
        for item in items:
            item["tags"] = tags_map.get(item["id"], [])
    except Exception:  # noqa: BLE001 — UI-обогащение не критично для выдачи
        pass
    return paginated(items, page, page_size, total)


@router.get("/issues/{issue_id}")
async def get_issue(issue_id: str, session: AsyncSession = Depends(get_session),
                    auth: AuthContext = Depends(get_auth)):
    auth.require("issue.read")
    issue = (await session.execute(select(Issue).where(
        Issue.id == issue_id, Issue.organization_id == auth.organization_id))).scalars().first()
    if not issue:
        raise NotFound("Проблема не найдена")
    await _assert_issue_readable(session, auth, issue)
    return ok({"id": issue.id, "number": issue.number, "title": issue.title,
               "description": issue.description, "type": issue.type, "severity": issue.severity,
               "status": issue.status, "source_type": issue.source_type,
               "expected_value": issue.expected_value, "actual_value": issue.actual_value,
               "difference": issue.difference, "financial_impact": issue.financial_impact,
               "schedule_impact_days": issue.schedule_impact_days, "resolution": issue.resolution,
               # P0-5 (история lifecycle): кто/когда закрыл и сколько переобнаружений
               "resolved_at": issue.resolved_at, "occurrence_count": issue.occurrence_count,
               # P0-7: связь с исходной сущностью (change_request:<cr>:<категория>)
               "entity_type": issue.entity_type, "entity_id": issue.entity_id,
               # MASTER SPEC S5: merge дублей — куда объединена (для дублей)
               "merged_into_id": issue.merged_into_id,
               "owner_user_id": issue.owner_user_id, "created_at": issue.created_at})


@router.post("/issues/{issue_id}/resolve")
async def resolve_issue(issue_id: str, body: ResolveIn, session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Закрытие критического Issue требует решения (ТЗ 10.47)."""
    auth.require("issue.resolve")
    issue = (await session.execute(select(Issue).where(
        Issue.id == issue_id, Issue.organization_id == auth.organization_id))).scalars().first()
    if not issue:
        raise NotFound("Проблема не найдена")
    # W14 Block G: наследование видимости проекта (ABAC)
    await _assert_issue_readable(session, auth, issue)
    # MASTER SPEC S4: обоснование обязательно для ЛЮБОЙ критичности (новый
    # промпт §9: «нельзя формально закрыть вопрос, если исходная причина и
    # требуемые доказательства отсутствуют»); переход проверяется машиной ISSUE.
    from app.core.errors import ValidationFailed
    from app.domain.workflows import assert_transition

    if not body.resolution.strip():
        raise ValidationFailed("Для закрытия проблемы требуется обоснование (resolution)")
    target = "ACCEPTED_RISK" if body.accept_risk else "RESOLVED"
    try:
        assert_transition("ISSUE", issue.status, target)
    except Exception as exc:
        from app.core.errors import BusinessRuleBlocked
        from app.domain.workflows import transition_denied_message

        raise BusinessRuleBlocked(
            transition_denied_message("ISSUE", issue.status, target)
            + " (проблема закрывается через этот эндпоинт с обязательным обоснованием)",
            details={"rule": "ISSUE_STATE_MACHINE",
                     "note": ("RESOLVED достижим только из IN_PROGRESS (сначала"
                              " переведите проблему в работу); ACCEPTED_RISK —"
                              " из любого открытого статуса")}) from exc
    issue.status = target
    issue.resolution = body.resolution
    from app.core.db import utcnow

    issue.resolved_at = utcnow()
    await audit_service.audit(session, entity_type="issue", entity_id=issue.id, action="RESOLVE",
                              old_value={"status": issue.status}, new_value={"resolution": body.resolution},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": issue.id, "status": issue.status})


# ============================================================ MASTER SPEC S5 (группа G)
# ТЗ 43 ч.2: единый центр проблем с действиями; сущность действий — Task
# (assignee/due/status/history, source USER), связанная с проблемой issue_id.
# Merge дублей: дубль закрывается CLOSED (не RESOLVED — ручной dedup не заявляет
# устранения причины, новый промпт §11), occurrence_count переносится на первичную.

ISSUE_TERMINAL_STATUSES = {"CLOSED", "ACCEPTED_RISK"}
ISSUE_RESOLVED_STATUSES = {"RESOLVED", "REJECTED"}


class IssueActionIn(BaseModel):
    """Назначение действия по проблеме — создаёт Task(issue_id=...)."""
    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=4000)
    assignee_id: str | None = None
    due_date: date | None = None
    priority: str = "NORMAL"


def _task_payload(t: Task) -> dict:
    return {"id": t.id, "issue_id": t.issue_id, "project_id": t.project_id,
            "title": t.title, "description": t.description,
            "assignee_id": t.assignee_id, "due_date": t.due_date,
            "priority": t.priority, "status": t.status,
            "source_type": t.source_type, "source_id": t.source_id,
            "created_at": t.created_at, "completed_at": t.completed_at}


@router.get("/issues/{issue_id}/actions")
async def list_issue_actions(issue_id: str, session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Действия по проблеме (Task с issue_id; ТЗ 43 ч.2, новый промпт §11)."""
    auth.require("issue.read")
    issue = (await session.execute(select(Issue).where(
        Issue.id == issue_id, Issue.organization_id == auth.organization_id))).scalars().first()
    if not issue:
        raise NotFound("Проблема не найдена")
    rows = (await session.execute(
        select(Task).where(Task.organization_id == auth.organization_id,
                           Task.issue_id == issue.id)
        .order_by(Task.created_at.desc()))).scalars().all()
    return ok({"items": [_task_payload(t) for t in rows], "count": len(rows)})


@router.post("/issues/{issue_id}/actions")
async def create_issue_action(issue_id: str, body: IssueActionIn,
                              session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Назначить действие по проблеме (Task, source=USER; ТЗ 43 ч.2).

    Терминальным проблемам (CLOSED/ACCEPTED_RISK) действия не назначаются —
    закрывать работы по устранённому расхождению бессмысленно (история остаётся
    доступной через GET).
    """
    auth.require("issue.update")
    issue = (await session.execute(select(Issue).where(
        Issue.id == issue_id, Issue.organization_id == auth.organization_id))).scalars().first()
    if not issue:
        raise NotFound("Проблема не найдена")
    # W14 Block G: наследование видимости проекта (ABAC)
    await _assert_issue_readable(session, auth, issue)
    if issue.status in ISSUE_TERMINAL_STATUSES:
        raise ValidationFailed("Проблема закрыта — назначение действий недоступно",
                               details={"status": issue.status})
    if body.assignee_id:
        assignee = (await session.execute(select(User).where(
            User.id == body.assignee_id))).scalars().first()
        if not assignee:
            raise ValidationFailed("Исполнитель не найден", details={"assignee_id": body.assignee_id})
    task = Task(
        organization_id=auth.organization_id,
        project_id=issue.project_id,
        issue_id=issue.id,
        title=body.title.strip(),
        description=body.description,
        assignee_id=body.assignee_id,
        due_date=body.due_date,
        priority=body.priority,
        status="NEW",
        source_type="USER",
        source_id=auth.user_id,
    )
    session.add(task)
    await session.flush()
    await audit_service.audit(session, entity_type="issue", entity_id=issue.id,
                              action="ISSUE_ACTION_ASSIGNED",
                              new_value={"task_id": task.id, "title": task.title,
                                         "assignee_id": body.assignee_id, "due_date": str(body.due_date or "")},
                              organization_id=auth.organization_id)
    await audit_service.emit_event(session, event_type="ISSUE_ACTION_ASSIGNED",
                                   entity_type="issue", entity_id=issue.id,
                                   payload={"task_id": task.id, "issue_number": issue.number,
                                            "assignee_id": body.assignee_id},
                                   organization_id=auth.organization_id)
    await session.commit()
    return ok(_task_payload(task))


class IssueMergeIn(BaseModel):
    """Объединение проблем: дубль (issue_id пути) → первичная (primary_issue_id)."""
    primary_issue_id: str
    reason: str | None = Field(default=None, max_length=2000)


@router.post("/issues/{issue_id}/merge")
async def merge_issue(issue_id: str, body: IssueMergeIn,
                      session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Merge дубля в первичную проблему (ТЗ 43 ч.2, новый промпт §11).

    Инварианты:
      - дубль закрывается статусом CLOSED с merged_into_id — НЕ RESOLVED:
        ручной dedup не заявляет устранения причины;
      - переход дубля в CLOSED валидируется статус-машиной ISSUE (только из
        открытых статусов; право issue.resolve);
      - occurrence_count дубля переносится на первичную (правило
        переобнаружения продолжает считать совокупность);
      - первичная остаётся активной со своим жизненным циклом;
      - merge аудируется (MERGE на обеих записях) и событие ISSUE_MERGED.
    """
    auth.require("issue.resolve")
    duplicate = (await session.execute(select(Issue).where(
        Issue.id == issue_id, Issue.organization_id == auth.organization_id))).scalars().first()
    if not duplicate:
        raise NotFound("Проблема (дубль) не найдена")
    primary = (await session.execute(select(Issue).where(
        Issue.id == body.primary_issue_id,
        Issue.organization_id == auth.organization_id))).scalars().first()
    if not primary:
        raise NotFound("Первичная проблема не найдена")
    # W14 Block G: наследование видимости проекта (ABAC) на обе проблемы
    await _assert_issue_readable(session, auth, duplicate)
    await _assert_issue_readable(session, auth, primary)
    if duplicate.id == primary.id:
        raise ValidationFailed("Проблему нельзя объединить с самой собой")
    if primary.status in ISSUE_TERMINAL_STATUSES or primary.status in ISSUE_RESOLVED_STATUSES:
        raise ValidationFailed(
            "Первичная проблема не активна — объединение в закрытую/решённую проблему "
            "скрыло бы расхождение", details={"primary_status": primary.status})
    if duplicate.status in ISSUE_TERMINAL_STATUSES:
        raise ValidationFailed("Дубль уже закрыт", details={"status": duplicate.status})
    try:
        workflows.assert_transition("ISSUE", duplicate.status, "CLOSED")
    except Exception as exc:
        raise BusinessRuleBlocked(
            f"Переход ISSUE {duplicate.status} → CLOSED запрещён статус-машиной",
            details={"rule": "ISSUE_STATE_MACHINE"}) from exc
    duplicate_original_status = duplicate.status
    duplicate.status = "CLOSED"
    duplicate.merged_into_id = primary.id
    duplicate.resolution = body.reason or f"Объединена с {primary.number} (merge дублей)"
    from app.core.db import utcnow as _utcnow

    duplicate.resolved_at = _utcnow()
    merged_occurrences = int(duplicate.occurrence_count or 1)
    primary.occurrence_count = int(primary.occurrence_count or 1) + merged_occurrences
    await audit_service.audit(session, entity_type="issue", entity_id=duplicate.id,
                              action="MERGE",
                              old_value={"status": duplicate_original_status},
                              new_value={"status": "CLOSED", "merged_into_id": primary.id,
                                         "primary_number": primary.number},
                              organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="issue", entity_id=primary.id,
                              action="MERGE_TARGET",
                              new_value={"merged_from": duplicate.id,
                                         "duplicate_number": duplicate.number,
                                         "occurrence_count": primary.occurrence_count},
                              organization_id=auth.organization_id)
    await audit_service.emit_event(session, event_type="ISSUE_MERGED",
                                   entity_type="issue", entity_id=primary.id,
                                   payload={"duplicate_id": duplicate.id,
                                            "duplicate_number": duplicate.number,
                                            "primary_id": primary.id,
                                            "occurrence_count_merged": merged_occurrences},
                                   organization_id=auth.organization_id)
    await session.commit()
    return ok({"duplicate_id": duplicate.id, "duplicate_status": duplicate.status,
               "primary_id": primary.id, "primary_number": primary.number,
               "occurrence_count": primary.occurrence_count})


class RiskIn(BaseModel):
    probability: float
    impact: float
    impact_kind: str | None = None
    financial_impact: float | None = None


@router.post("/risks/{risk_id}/assess")
async def assess_risk(risk_id: str, body: RiskIn, session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """RISK SCORE = PROBABILITY × IMPACT с методикой (ТЗ 14 ч.1)."""
    auth.require("risk.update")
    risk = (await session.execute(select(Risk).where(
        Risk.id == risk_id, Risk.organization_id == auth.organization_id))).scalars().first()
    if not risk:
        raise NotFound("Риск не найден")
    score = body.probability * body.impact
    risk.probability = body.probability
    risk.impact = body.impact
    risk.risk_score = score
    risk.risk_level = "CRITICAL" if score >= 16 else ("HIGH" if score >= 10 else ("MEDIUM" if score >= 5 else "LOW"))
    risk.status = "ASSESSED"
    risk.impact_kind = body.impact_kind
    risk.financial_impact = body.financial_impact
    risk.methodology = {
        "formula": "RISK SCORE = PROBABILITY × IMPACT",
        "probability": body.probability, "impact": body.impact, "score": score,
        "impact_kind": body.impact_kind, "note": "Влияние учитывает деньги/сроки/безопасность/договор/репутацию (ТЗ 14 ч.1)",
    }
    await session.commit()
    return ok({"id": risk.id, "risk_score": risk.risk_score, "risk_level": risk.risk_level})


@router.post("/projects/{project_id}/risk-analysis")
async def risk_analysis(project_id: str, session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """AI risk analysis → job (ТЗ 5.35)."""
    auth.require("ai.run")
    job = await enqueue(session, job_type="AI_ANALYSIS", queue="ai",
                        payload={"agent_code": "RISK_ANALYST", "task_type": "RISK_ANALYSIS",
                                 "entity_type": "project", "entity_id": project_id,
                                 "requested_by": auth.user_id},
                        organization_id=auth.organization_id)
    await session.commit()
    return accepted(job.id)
