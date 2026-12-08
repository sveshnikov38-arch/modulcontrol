"""Equipment API: поиск, матчинг, аналоги (ТЗ 5.15-5.16, 14-15 ч.2)."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import accepted, ok, paginated
from app.core.errors import NotFound, ValidationFailed
from app.domain.matching import normalize_article
from app.models.equipment import Equipment, EquipmentAlternative, EquipmentParameter, Manufacturer
from app.services.matching_service import candidate_to_dict, match_requirement

router = APIRouter()


@router.get("/equipment/search")
async def equipment_search(q: str = Query(..., min_length=1),
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Поиск: артикул/название/производитель/параметры (ТЗ 14 ч.2)."""
    auth.require("equipment.read")
    ql = f"%{q.lower()}%"
    rows = (await session.execute(
        select(Equipment, Manufacturer.name)
        .join(Manufacturer, Manufacturer.id == Equipment.manufacturer_id, isouter=True)
        .where(Equipment.organization_id == auth.organization_id, Equipment.deleted_at.is_(None),
               or_(func.lower(Equipment.name).like(ql),
                   func.lower(func.coalesce(Equipment.part_number, "")).like(ql),
                   func.lower(func.coalesce(Equipment.model, "")).like(ql),
                   func.lower(func.coalesce(Equipment.normalized_part_number, "")).like(normalize_article(q)),
               )).limit(25))).all()
    return ok([{"id": e.id, "name": e.name, "model": e.model, "part_number": e.part_number,
                "default_price": e.default_price, "currency": e.default_currency,
                "manufacturer": m_name or (e.technical_attributes or {}).get("manufacturer")}
               for e, m_name in rows])


class MatchIn(BaseModel):
    requirement_id: str


@router.post("/equipment/match")
async def equipment_match(body: MatchIn, session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Matching Engine: score ≠ техническая совместимость (ТЗ 5.15)."""
    auth.require("equipment.read")
    from app.models.commercial import Requirement

    req = (await session.execute(select(Requirement).where(
        Requirement.id == body.requirement_id, Requirement.organization_id == auth.organization_id))).scalars().first()
    if not req:
        raise NotFound("Требование не найдено")
    candidates = await match_requirement(session, auth.organization_id, req)
    return ok({"matches": [candidate_to_dict(c) for c in candidates]})


@router.get("/equipment/{equipment_id}/alternatives")
async def list_alternatives(equipment_id: str, page: int = 1, page_size: int = 50,
                            session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    auth.require("equipment.read")
    flt = (EquipmentAlternative.organization_id == auth.organization_id,
           EquipmentAlternative.source_equipment_id == equipment_id)
    total = (await session.execute(select(func.count()).select_from(EquipmentAlternative).where(*flt))).scalar_one()
    page, page_size = max(1, page), min(max(1, page_size), 200)
    rows = (await session.execute(select(EquipmentAlternative).where(*flt)
                                  .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return paginated([{"id": a.id, "alternative_equipment_id": a.alternative_equipment_id,
                       "classification": a.classification, "compatibility_score": a.compatibility_score,
                       "reason": a.reason, "approved": a.approved} for a in rows], page, page_size, total)


@router.post("/equipment/{equipment_id}/suggest-alternatives")
async def suggest_alternatives(equipment_id: str,
                               session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    """AI-предложение аналогов для позиции каталога (R-05-016, ТЗ 5.16).

    Тонкая обёртка над общим AI-контуром: job SUBSTITUTION_ANALYST по позиции
    (тот же агент, что в RFQ-анализе) — предлагает альтернативы/совместимость.
    Подтверждение человека — ОТДЕЛЬНО: POST /equipment-alternatives/{id}/approve
    (ТЗ 4.14: AI не может POTENTIAL → APPROVED). Долгая операция → 202 Accepted
    {job_id, status: QUEUED} (ТЗ 5.5, R-05-005); результат — GET /jobs/{job_id}.
    """
    from app.core import jobs as _jobs
    from app.core.billing import enforce_limit_by_org_id

    auth.require("equipment.read")
    auth.require("ai.run")
    eq = (await session.execute(select(Equipment).where(
        Equipment.id == equipment_id,
        Equipment.organization_id == auth.organization_id))).scalars().first()
    if not eq:
        raise NotFound("Оборудование не найдено")
    await enforce_limit_by_org_id(session, auth.organization_id, "ai_runs_month")
    job = await _jobs.enqueue(session, job_type="AI_ANALYSIS", queue="ai",
                              payload={"agent_code": "SUBSTITUTION_ANALYST",
                                       "task_type": "SUBSTITUTION_ANALYST",
                                       "entity_type": "equipment", "entity_id": eq.id,
                                       "requested_by": auth.user_id, "context": {}},
                              organization_id=auth.organization_id)
    await session.commit()
    return accepted(job.id)


class AlternativeIn(BaseModel):
    alternative_equipment_id: str
    classification: str = "POTENTIAL_ALTERNATIVE"
    compatibility_score: float | None = None
    reason: str | None = None


@router.post("/equipment/{equipment_id}/alternatives")
async def add_alternative(equipment_id: str, body: AlternativeIn,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """AI может предложить альтернативу; APPROVED ставится отдельной операцией (ТЗ 5.16)."""
    allowed = {"ORIGINAL", "APPROVED_ALTERNATIVE", "POTENTIAL_ALTERNATIVE", "INCOMPATIBLE", "UNKNOWN"}
    if body.classification not in allowed:
        raise ValidationFailed(f"Классификация должна быть одной из: {', '.join(sorted(allowed))}")
    if body.classification == "APPROVED_ALTERNATIVE":
        auth.require("equipment.approve_alternative")
    alt = EquipmentAlternative(
        organization_id=auth.organization_id, source_equipment_id=equipment_id,
        alternative_equipment_id=body.alternative_equipment_id, classification=body.classification,
        compatibility_score=body.compatibility_score, reason=body.reason,
        approved=body.classification == "APPROVED_ALTERNATIVE",
        approved_by=auth.user_id if body.classification == "APPROVED_ALTERNATIVE" else None,
        approved_at=datetime.utcnow() if body.classification == "APPROVED_ALTERNATIVE" else None,
    )
    session.add(alt)
    await session.commit()
    return ok({"id": alt.id, "classification": alt.classification})


@router.post("/equipment-alternatives/{alternative_id}/approve")
async def approve_alternative(alternative_id: str, session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Подтверждение аналога — только человек (ТЗ 4.14: AI не может POTENTIAL → APPROVED)."""
    auth.require("equipment.approve_alternative")
    alt = (await session.execute(select(EquipmentAlternative).where(
        EquipmentAlternative.id == alternative_id,
        EquipmentAlternative.organization_id == auth.organization_id))).scalars().first()
    if not alt:
        raise NotFound("Альтернатива не найдена")
    alt.classification = "APPROVED_ALTERNATIVE"
    alt.approved = True
    alt.approved_by = auth.user_id
    alt.approved_at = datetime.utcnow()
    await audit_service.audit(session, entity_type="equipment_alternative", entity_id=alt.id,
                              action="APPROVE", new_value={"classification": "APPROVED_ALTERNATIVE"},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": alt.id, "classification": alt.classification})
