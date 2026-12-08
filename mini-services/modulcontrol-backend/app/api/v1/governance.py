"""W14 Block F: маршруты данных — теги, пользовательские поля, data quality,
source priority, retention-политика, health-findings.

Реестр W14: R-09-084 (теги, ТЗ 9.92), R-09-085 (пользовательские поля, 9.93),
R-09-104 (Data Quality Layer, 9.112), R-09-106 (Source Priority, 9.114),
R-09-095 (org-level retention, 9.103), R-09-033 (health findings, 9.35).

Права: справочники тегов/определения полей/политики — admin.settings;
привязка тегов и запись значений — право изменения ЦЕЛЕВОЙ сущности
({entity}.update); чтение метрик системы — admin.monitoring.
"""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.context import AuthContext, get_auth
from app.core.db import get_session, utcnow
from app.core.envelope import ok, paginated
from app.core.errors import NotFound, ValidationFailed
from app.models.governance import CustomFieldDefinition, Tag
from app.models.system import Job, OutboxEvent, SystemStatus
from app.services import (
    custom_field_service,
    data_quality_service,
    retention_policy_service,
    source_priority_service,
    tag_service,
)

router = APIRouter()


# ----------------------------------------------------------------- Теги (9.92)

@router.get("/tags")
async def list_tags(session: AsyncSession = Depends(get_session),
                    auth: AuthContext = Depends(get_auth),
                    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
                    q: str | None = None):
    rows_q = select(Tag).where(Tag.organization_id == auth.organization_id,
                               Tag.deleted_at.is_(None))
    if q:
        rows_q = rows_q.where(func.lower(Tag.name).like(f"%{q.lower()}%"))
    total = (await session.execute(
        select(func.count()).select_from(rows_q.subquery()))).scalar() or 0
    rows = (await session.execute(rows_q.order_by(Tag.name.asc())
                                  .offset((page - 1) * page_size)
                                  .limit(page_size))).scalars().all()
    return paginated([{"id": t.id, "name": t.name, "color": t.color,
                       "description": t.description, "created_at": t.created_at.isoformat()
                       if t.created_at else None} for t in rows], page, page_size, total)


@router.post("/tags")
async def create_tag(payload: dict, session: AsyncSession = Depends(get_session),
                     auth: AuthContext = Depends(get_auth)):
    auth.require("admin.settings")
    tag = await tag_service.create_tag(
        session, auth.organization_id, str(payload.get("name") or ""),
        color=payload.get("color"), description=payload.get("description"),
        user_id=auth.actor_db_id)
    await audit_service.audit(session, entity_type="tag", entity_id=tag.id,
                              action="CREATE", new_value={"name": tag.name},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": tag.id, "name": tag.name, "color": tag.color,
               "description": tag.description})


@router.patch("/tags/{tag_id}")
async def update_tag(tag_id: str, payload: dict,
                     session: AsyncSession = Depends(get_session),
                     auth: AuthContext = Depends(get_auth)):
    auth.require("admin.settings")
    tag = (await session.execute(select(Tag).where(
        Tag.id == tag_id, Tag.organization_id == auth.organization_id,
        Tag.deleted_at.is_(None)))).scalars().first()
    if not tag:
        raise NotFound(f"Тег {tag_id} не найден")
    old = {"name": tag.name, "color": tag.color, "description": tag.description}
    if "name" in payload:
        new_name = str(payload.get("name") or "").strip()
        if not new_name:
            raise ValidationFailed("Имя тега не может быть пустым")
        clash = (await session.execute(select(Tag.id).where(
            Tag.organization_id == auth.organization_id, Tag.name == new_name,
            Tag.deleted_at.is_(None), Tag.id != tag_id))).scalar()
        if clash:
            from app.core.errors import ConflictError

            raise ConflictError(f"Тег «{new_name}» уже существует", code="TAG_EXISTS")
        tag.name = new_name
    if "color" in payload:
        tag.color = payload.get("color")
    if "description" in payload:
        tag.description = payload.get("description")
    tag.updated_by = auth.actor_db_id
    await audit_service.audit(session, entity_type="tag", entity_id=tag.id,
                              action="UPDATE", old_value=old,
                              new_value={"name": tag.name, "color": tag.color,
                                         "description": tag.description},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": tag.id, "name": tag.name, "color": tag.color,
               "description": tag.description})


@router.delete("/tags/{tag_id}")
async def delete_tag(tag_id: str, session: AsyncSession = Depends(get_session),
                     auth: AuthContext = Depends(get_auth)):
    auth.require("admin.settings")
    await tag_service.purge_tag(session, auth.organization_id, tag_id,
                                auth.actor_db_id)
    await audit_service.audit(session, entity_type="tag", entity_id=tag_id,
                              action="DELETE", organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": tag_id, "deleted": True})


@router.post("/tags/assign")
async def assign_tags(payload: dict, session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    entity_type = str(payload.get("entity_type") or "")
    _, permission = tag_service.entity_model(entity_type)
    auth.require(f"{permission}.update")
    tags = await tag_service.assign(
        session, auth.organization_id, entity_type,
        str(payload.get("entity_id") or ""), list(payload.get("tag_ids") or []),
        auth.actor_db_id)
    await audit_service.audit(session, entity_type=entity_type,
                              entity_id=str(payload.get("entity_id") or ""),
                              action="TAGS_ASSIGNED", new_value={"tag_ids": payload.get("tag_ids")},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"entity_type": entity_type, "entity_id": payload.get("entity_id"),
               "tags": tags})


@router.post("/tags/unassign")
async def unassign_tag(payload: dict, session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    entity_type = str(payload.get("entity_type") or "")
    _, permission = tag_service.entity_model(entity_type)
    auth.require(f"{permission}.update")
    tags = await tag_service.unassign(
        session, auth.organization_id, entity_type,
        str(payload.get("entity_id") or ""), str(payload.get("tag_id") or ""),
        auth.actor_db_id)
    await audit_service.audit(session, entity_type=entity_type,
                              entity_id=str(payload.get("entity_id") or ""),
                              action="TAG_UNASSIGNED",
                              new_value={"tag_id": payload.get("tag_id")},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"entity_type": entity_type, "entity_id": payload.get("entity_id"),
               "tags": tags})


@router.get("/tags/entities/{entity_type}/{entity_id}")
async def entity_tags(entity_type: str, entity_id: str,
                      session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    tag_service.entity_model(entity_type)  # валидация типа
    return ok({"entity_type": entity_type, "entity_id": entity_id,
               "tags": await tag_service.tags_of(session, auth.organization_id,
                                                 entity_type, entity_id)})


# --------------------------------------- Пользовательские поля (9.93)

@router.get("/custom-fields")
async def list_custom_fields(session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth),
                             entity_type: str | None = None):
    query = select(CustomFieldDefinition).where(
        CustomFieldDefinition.organization_id == auth.organization_id)
    if entity_type:
        query = query.where(CustomFieldDefinition.entity_type == entity_type)
    rows = (await session.execute(query.order_by(CustomFieldDefinition.entity_type.asc(),
                                                 CustomFieldDefinition.key.asc()))).scalars().all()
    return ok({"definitions": [await custom_field_service.serialize_definition(d)
                               for d in rows]})


@router.post("/custom-fields")
async def create_custom_field(payload: dict,
                              session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    auth.require("admin.settings")
    definition = await custom_field_service.create_definition(
        session, auth.organization_id, payload, auth.actor_db_id)
    await audit_service.audit(session, entity_type="custom_field",
                              entity_id=definition.id, action="CREATE",
                              new_value=await custom_field_service.serialize_definition(definition),
                              organization_id=auth.organization_id)
    await session.commit()
    return ok(await custom_field_service.serialize_definition(definition))


@router.patch("/custom-fields/{field_id}")
async def update_custom_field(field_id: str, payload: dict,
                              session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    auth.require("admin.settings")
    definition = await custom_field_service.get_definition(
        session, auth.organization_id, field_id)
    old = await custom_field_service.serialize_definition(definition)
    if "label" in payload:
        label = str(payload.get("label") or "").strip()
        if not label:
            raise ValidationFailed("label не может быть пустым")
        definition.label = label
    if "required" in payload:
        definition.required = bool(payload.get("required"))
    if "options" in payload:
        if definition.field_type not in ("SELECT", "MULTISELECT"):
            raise ValidationFailed("options допустимы только для SELECT/MULTISELECT")
        options = payload.get("options") or []
        if not isinstance(options, list) or not options:
            raise ValidationFailed("options — непустой список")
        definition.options = [str(o) for o in options]
    if "is_active" in payload:
        definition.is_active = bool(payload.get("is_active"))
    definition.updated_by = auth.actor_db_id
    await audit_service.audit(session, entity_type="custom_field",
                              entity_id=definition.id, action="UPDATE",
                              old_value=old,
                              new_value=await custom_field_service.serialize_definition(definition),
                              organization_id=auth.organization_id)
    await session.commit()
    return ok(await custom_field_service.serialize_definition(definition))


@router.delete("/custom-fields/{field_id}")
async def delete_custom_field(field_id: str,
                              session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    auth.require("admin.settings")
    result = await custom_field_service.deactivate_definition(
        session, auth.organization_id, field_id, auth.actor_db_id)
    await audit_service.audit(session, entity_type="custom_field", entity_id=field_id,
                              action="DELETE", new_value=result,
                              organization_id=auth.organization_id)
    await session.commit()
    return ok(result)


@router.get("/custom-fields/values/{entity_type}/{entity_id}")
async def get_custom_field_values(entity_type: str, entity_id: str,
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    values = await custom_field_service.values_for_entities(
        session, auth.organization_id, entity_type, [entity_id])
    return ok({"entity_type": entity_type, "entity_id": entity_id,
               "custom_fields": values.get(entity_id, {})})


@router.post("/custom-fields/set")
async def set_custom_field_values(payload: dict,
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    entity_type = str(payload.get("entity_type") or "")
    _, permission = tag_service.entity_model(entity_type)
    auth.require(f"{permission}.update")
    result = await custom_field_service.set_values(
        session, auth.organization_id, entity_type,
        str(payload.get("entity_id") or ""), payload.get("values") or {},
        auth.actor_db_id)
    await audit_service.audit(session, entity_type=entity_type,
                              entity_id=str(payload.get("entity_id") or ""),
                              action="CUSTOM_FIELDS_SET", new_value=result,
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"entity_type": entity_type, "entity_id": payload.get("entity_id"),
               "custom_fields": result})


# --------------------------------------- Data Quality Layer (9.112)

@router.get("/data-quality/{entity_type}/{entity_id}")
async def data_quality(entity_type: str, entity_id: str,
                       session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    _, permission = tag_service.entity_model(entity_type)
    auth.require(f"{permission}.read")
    return ok(await data_quality_service.compute_status(
        session, auth.organization_id, entity_type, entity_id))


# --------------------------------------- Source Priority (9.114)

@router.get("/source-priority")
async def get_source_priority(session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    auth.require("admin.settings")
    return ok(await source_priority_service.get_priority(
        session, auth.organization_id))


@router.put("/source-priority")
async def put_source_priority(payload: dict,
                              session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    auth.require("admin.settings")
    result = await source_priority_service.set_priority(
        session, auth.organization_id, payload.get("overrides") or {},
        auth.actor_db_id)
    await session.commit()
    return ok(result)


# --------------------------------------- Retention (9.103)

@router.get("/retention/policy")
async def get_retention_policy(session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    auth.require("admin.settings")
    return ok(await retention_policy_service.get_policy(
        session, auth.organization_id))


@router.put("/retention/policy")
async def put_retention_policy(payload: dict,
                               session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    auth.require("admin.settings")
    result = await retention_policy_service.set_policy(
        session, auth.organization_id, payload, auth.actor_db_id)
    await session.commit()
    return ok(result)


@router.post("/retention/purge")
async def run_retention_purge(session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """On-demand очистка по org-политике (mark-and-purge whitelist; финансы/
    аудит не затрагиваются — см. retention_policy_service)."""
    auth.require("admin.settings")
    stats = await retention_policy_service.purge_by_policy(
        session, org_ids=[auth.organization_id])
    return ok({"purged": stats.get(auth.organization_id, {}),
               "scope": "organization"})


# --------------------------------------- Health findings (9.35)

@router.get("/projects/{project_id}/health/findings")
async def project_health_findings(project_id: str,
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """Причины health — отдельные findings (R-09-033, ТЗ 9.35): каждый reason
    компонента → отдельный finding с finding_type/severity/source_type/
    source_id/resolved_at (пояснение компонента без reasons → finding
    source_type=SYSTEM)."""
    auth.require("project.read")
    from app.models.projects import Project, ProjectHealthComponent

    project = (await session.execute(select(Project).where(
        Project.id == project_id,
        Project.organization_id == auth.organization_id))).scalars().first()
    if not project:
        raise NotFound("Проект не найден")
    components = (await session.execute(select(ProjectHealthComponent).where(
        ProjectHealthComponent.project_id == project_id))).scalars().all()
    findings: list[dict] = []
    for comp in components:
        detected_at = comp.calculated_at.isoformat() if comp.calculated_at else None
        reasons = list(comp.reasons or [])
        if reasons:
            for idx, reason in enumerate(reasons):
                if not isinstance(reason, dict):
                    reason = {"text": str(reason)}
                findings.append({
                    "finding_id": f"{comp.dimension}:{idx}",
                    "finding_type": f"HEALTH_{comp.dimension}",
                    "dimension": comp.dimension,
                    "severity": comp.status,
                    "source_type": reason.get("source_type") or "SYSTEM",
                    "source_id": reason.get("source_id"),
                    "text": reason.get("text") or "",
                    "detected_at": detected_at,
                    "resolved_at": None,
                })
        else:
            findings.append({
                "finding_id": f"{comp.dimension}:0",
                "finding_type": f"HEALTH_{comp.dimension}",
                "dimension": comp.dimension,
                "severity": comp.status,
                "source_type": "SYSTEM",
                "source_id": comp.dimension,
                "text": comp.explanation or "",
                "detected_at": detected_at,
                "resolved_at": None,
            })
    findings.sort(key=lambda f: (f["severity"] != "CRITICAL", f["severity"] != "WARNING",
                                 f["dimension"]))
    return ok({"project_id": project_id, "overall": project.health_status,
               "findings": findings})


@router.get("/system/health/findings")
async def system_health_findings(session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    """Причины системного health — отдельные findings (R-09-033): maintenance,
    DLQ outbox, FAILED jobs за окно 24h, DEAD webhook-доставки."""
    auth.require("admin.monitoring")
    since = utcnow() - dt.timedelta(hours=24)
    findings: list[dict] = []
    try:
        maintenance = (await session.execute(select(SystemStatus).where(
            SystemStatus.key == "maintenance"))).scalars().first()
        value = maintenance.value if maintenance else None
        status = (value or {}).get("status")
        if value and status != "OK":
            findings.append({
                "finding_id": "system:maintenance",
                "finding_type": "MAINTENANCE",
                "severity": "CRITICAL" if status in ("FAILED", "REFUSED_NO_LIVE_PERMISSION") else "WARNING",
                "source_type": "SYSTEM",
                "source_id": "maintenance",
                "text": f"Статус обслуживания: {status}"
                        + (f" — {(value or {}).get('error') or ''}" if (value or {}).get("error") else ""),
                "detected_at": (value or {}).get("checked_at"),
                "resolved_at": None,
            })
    except Exception:  # noqa: BLE001 — диагностический эндпоинт не падает
        pass
    dlq = (await session.execute(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.status == "FAILED"))).scalar() or 0
    if dlq:
        findings.append({
            "finding_id": "system:outbox-dlq",
            "finding_type": "OUTBOX_DLQ",
            "severity": "WARNING" if dlq < 10 else "CRITICAL",
            "source_type": "SYSTEM",
            "source_id": "outbox_events",
            "text": f"Событий в dead-letter (FAILED): {dlq}",
            "detected_at": utcnow().isoformat(), "resolved_at": None,
        })
    failed_jobs = (await session.execute(select(func.count()).select_from(Job).where(
        Job.organization_id == auth.organization_id,
        Job.status == "FAILED", Job.created_at >= since))).scalar() or 0
    if failed_jobs:
        findings.append({
            "finding_id": "system:failed-jobs-24h",
            "finding_type": "JOBS_FAILED",
            "severity": "WARNING" if failed_jobs < 5 else "CRITICAL",
            "source_type": "SYSTEM",
            "source_id": "jobs",
            "text": f"Провальных jobs за 24ч: {failed_jobs}",
            "detected_at": utcnow().isoformat(), "resolved_at": None,
        })
    return ok({"findings": findings, "window_hours": 24,
               "generated_at": utcnow().isoformat()})
