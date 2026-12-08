"""W16 Module A (R-01-043, ТЗ ч.1 §29): отраслевая конфигурация и справочник
типов документов.

Цепочка Industry→Rules→Document Types→Equipment Types→Workflows→Validation
Rules — единый org-scoped механизм: профиль ссылается на сущности существующих
конфигурируемых уровней; активация профиля привязывает его к организации с
аудитом. Ядро системы остаётся отраслево-нейтральным.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok, paginated
from app.core.errors import ConflictError, NotFound, ValidationFailed
from app.models.industry import (
    DOC_TYPE_STATUSES,
    INDUSTRY_CONFIG_LEVELS,
    INDUSTRY_STATUSES,
    DocumentType,
    IndustryProfile,
)
from app.models.system import BusinessRule, FeatureFlag, WorkflowDefinition
from app.models.equipment import EquipmentCategory
from app.services import holding_service

router = APIRouter()

RESERVED_CONFIG_KEYS = {"id", "code", "name", "status", "organization_id", "created_at", "updated_at"}


def _norm_code(code: str) -> str:
    return (code or "").strip().upper()


async def _validate_config(session: AsyncSession, org_id: str, config: dict) -> dict:
    """Валидация ссылок профиля на существующие org-scoped сущности.

    Возвращает отчёт {level: {present: [...], missing: [...]}} — профиль может
    быть сохранён только если ВСЕ ссылки существуют (fail-closed), иначе 422.
    """
    report: dict = {}
    for level in INDUSTRY_CONFIG_LEVELS:
        refs = config.get(level) or []
        if not isinstance(refs, list):
            raise ValidationFailed(f"Уровень «{level}» конфигурации должен быть списком")
        present: list = []
        missing: list = []
        if level == "rules":
            rows = (await session.execute(select(BusinessRule.id).where(
                BusinessRule.organization_id == org_id))).scalars().all()
            known = set(rows)
            for ref in refs:
                (present if ref in known else missing).append(ref)
        elif level == "document_types":
            rows = (await session.execute(select(DocumentType.code).where(
                DocumentType.organization_id == org_id))).scalars().all()
            known = {_norm_code(c) for c in rows}
            for ref in refs:
                (present if _norm_code(str(ref)) in known else missing).append(ref)
        elif level == "equipment_categories":
            rows = (await session.execute(select(EquipmentCategory.id).where(
                EquipmentCategory.organization_id == org_id))).scalars().all()
            known = set(rows)
            for ref in refs:
                (present if ref in known else missing).append(ref)
        elif level == "workflows":
            rows = (await session.execute(select(WorkflowDefinition.id).where(
                WorkflowDefinition.organization_id == org_id))).scalars().all()
            known = set(rows)
            for ref in refs:
                (present if ref in known else missing).append(ref)
        elif level == "validation_rules":
            for item in refs:
                if not isinstance(item, dict) or not item.get("name") \
                        or not item.get("entity_type") or not isinstance(item.get("condition"), dict):
                    missing.append(item)
                else:
                    present.append(item)
        report[level] = {"present": present, "missing": missing}
    failed = {level: r["missing"] for level, r in report.items() if r["missing"]}
    if failed:
        raise ValidationFailed("Профиль ссылается на несуществующие сущности организации",
                               details={"missing": failed})
    return report


class IndustryIn(BaseModel):
    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=255)
    description: str = ""
    status: str = "DRAFT"
    config: dict = Field(default_factory=dict)


class IndustryPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    status: str | None = None
    config: dict | None = None


class DocumentTypeIn(BaseModel):
    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=255)
    description: str = ""
    status: str = "ACTIVE"
    default_classification: str = ""


class DocumentTypePatch(BaseModel):
    name: str | None = None
    description: str | None = None
    status: str | None = None
    default_classification: str | None = None


def _profile_out(p: IndustryProfile, report: dict | None = None) -> dict:
    data = {"id": p.id, "code": p.code, "name": p.name, "description": p.description,
            "status": p.status, "config": p.config, "created_at": p.created_at.isoformat(),
            "updated_at": p.updated_at.isoformat()}
    if report is not None:
        data["resolution"] = report
    return data


def _doc_type_out(d: DocumentType) -> dict:
    return {"id": d.id, "code": d.code, "name": d.name, "description": d.description,
            "status": d.status, "default_classification": d.default_classification}


@router.get("/industries")
async def list_industries(session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    auth.require("industries.read")
    rows = (await session.execute(
        select(IndustryProfile)
        .where(IndustryProfile.organization_id == auth.organization_id)
        .order_by(IndustryProfile.name))).scalars().all()
    return ok([_profile_out(p) for p in rows])


@router.post("/industries")
async def create_industry(body: IndustryIn, session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    auth.require("industries.manage")
    code = _norm_code(body.code)
    if body.status not in INDUSTRY_STATUSES:
        raise ValidationFailed("Недопустимый статус отраслевого профиля")
    dup = (await session.execute(select(IndustryProfile.id).where(
        IndustryProfile.organization_id == auth.organization_id,
        IndustryProfile.code == code))).scalars().first()
    if dup:
        raise ConflictError("Отраслевой профиль с таким кодом уже существует")
    config = {k: v for k, v in (body.config or {}).items() if k in INDUSTRY_CONFIG_LEVELS}
    if config:
        await _validate_config(session, auth.organization_id, config)
    profile = IndustryProfile(organization_id=auth.organization_id, code=code,
                              name=body.name.strip(), description=body.description,
                              status=body.status, config=config,
                              created_by=auth.actor_db_id)
    session.add(profile)
    await session.flush()
    await audit_service.audit(session, entity_type="industry_profile", entity_id=profile.id,
                              action="CREATE", new_value={"code": code, "status": body.status},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok(_profile_out(profile))


@router.get("/industries/{profile_id}")
async def get_industry(profile_id: str, session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    auth.require("industries.read")
    profile = (await session.execute(select(IndustryProfile).where(
        IndustryProfile.id == profile_id,
        IndustryProfile.organization_id == auth.organization_id))).scalars().first()
    if not profile:
        raise NotFound("Отраслевой профиль не найден")
    report = await _validate_config(session, auth.organization_id, profile.config or {})
    return ok(_profile_out(profile, report))


@router.patch("/industries/{profile_id}")
async def patch_industry(profile_id: str, body: IndustryPatch,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    auth.require("industries.manage")
    profile = (await session.execute(select(IndustryProfile).where(
        IndustryProfile.id == profile_id,
        IndustryProfile.organization_id == auth.organization_id))).scalars().first()
    if not profile:
        raise NotFound("Отраслевой профиль не найден")
    if body.status is not None and body.status not in INDUSTRY_STATUSES:
        raise ValidationFailed("Недопустимый статус отраслевого профиля")
    if profile.status == "ARCHIVED" and (body.status is None or body.status == "ARCHIVED"):
        raise ValidationFailed("Архивный профиль изменять нельзя — сначала восстановите его")
    old = {"status": profile.status, "name": profile.name}
    if body.name is not None:
        profile.name = body.name.strip()
    if body.description is not None:
        profile.description = body.description
    if body.status is not None:
        profile.status = body.status
    if body.config is not None:
        config = {k: v for k, v in body.config.items() if k in INDUSTRY_CONFIG_LEVELS}
        await _validate_config(session, auth.organization_id, config)
        profile.config = config
    await audit_service.audit(session, entity_type="industry_profile", entity_id=profile.id,
                              action="UPDATE", old_value=old,
                              new_value={"status": profile.status, "name": profile.name,
                                         "config_keys": sorted((profile.config or {}).keys())},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok(_profile_out(profile))


@router.delete("/industries/{profile_id}")
async def archive_industry(profile_id: str, session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Жизненный цикл: архивация (без разрушения истории правил/ссылок)."""
    auth.require("industries.manage")
    profile = (await session.execute(select(IndustryProfile).where(
        IndustryProfile.id == profile_id,
        IndustryProfile.organization_id == auth.organization_id))).scalars().first()
    if not profile:
        raise NotFound("Отраслевой профиль не найден")
    profile.status = "ARCHIVED"
    org = await holding_service.get_org(session, auth.organization_id)
    if org and (org.settings or {}).get("industry_profile_id") == profile.id:
        org.settings = {**(org.settings or {}), "industry_profile_id": None,
                        "industry_code": None}
    await audit_service.audit(session, entity_type="industry_profile", entity_id=profile.id,
                              action="ARCHIVE", organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": profile.id, "status": profile.status})


@router.post("/industries/{profile_id}/apply")
async def apply_industry(profile_id: str, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Активация профиля для организации: Industry → org.settings + аудит."""
    auth.require("industries.manage")
    profile = (await session.execute(select(IndustryProfile).where(
        IndustryProfile.id == profile_id,
        IndustryProfile.organization_id == auth.organization_id))).scalars().first()
    if not profile:
        raise NotFound("Отраслевой профиль не найден")
    if profile.status != "ACTIVE":
        raise ValidationFailed("Активировать можно только профиль в статусе ACTIVE "
                               "(жизненный цикл: DRAFT → ACTIVE → ARCHIVED)")
    await _validate_config(session, auth.organization_id, profile.config or {})
    org = await holding_service.get_org(session, auth.organization_id)
    if org is None:
        raise NotFound("Организация не найдена")
    org.settings = {**(org.settings or {}), "industry_profile_id": profile.id,
                    "industry_code": profile.code}
    await audit_service.audit(session, entity_type="organization", entity_id=org.id,
                              action="INDUSTRY_APPLIED",
                              new_value={"industry_profile_id": profile.id,
                                         "industry_code": profile.code},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"applied": True, "industry_profile_id": profile.id, "industry_code": profile.code})


# --- Справочник типов документов (Document Types) ---

@router.get("/document-types")
async def list_document_types(session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    auth.require("industries.read")
    rows = (await session.execute(
        select(DocumentType)
        .where(DocumentType.organization_id == auth.organization_id)
        .order_by(DocumentType.code))).scalars().all()
    return ok([_doc_type_out(d) for d in rows])


@router.post("/document-types")
async def create_document_type(body: DocumentTypeIn,
                               session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    auth.require("industries.manage")
    code = _norm_code(body.code)
    if body.status not in DOC_TYPE_STATUSES:
        raise ValidationFailed("Недопустимый статус типа документа")
    dup = (await session.execute(select(DocumentType.id).where(
        DocumentType.organization_id == auth.organization_id,
        DocumentType.code == code))).scalars().first()
    if dup:
        raise ConflictError("Тип документа с таким кодом уже существует")
    item = DocumentType(organization_id=auth.organization_id, code=code,
                        name=body.name.strip(), description=body.description,
                        status=body.status,
                        default_classification=(body.default_classification or "").strip())
    session.add(item)
    await session.flush()
    await audit_service.audit(session, entity_type="document_type", entity_id=item.id,
                              action="CREATE", new_value={"code": code},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok(_doc_type_out(item))


@router.patch("/document-types/{type_id}")
async def patch_document_type(type_id: str, body: DocumentTypePatch,
                              session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    auth.require("industries.manage")
    item = (await session.execute(select(DocumentType).where(
        DocumentType.id == type_id,
        DocumentType.organization_id == auth.organization_id))).scalars().first()
    if not item:
        raise NotFound("Тип документа не найден")
    if body.status is not None and body.status not in DOC_TYPE_STATUSES:
        raise ValidationFailed("Недопустимый статус типа документа")
    if body.name is not None:
        item.name = body.name.strip()
    if body.description is not None:
        item.description = body.description
    if body.status is not None:
        item.status = body.status
    if body.default_classification is not None:
        item.default_classification = body.default_classification.strip()
    await audit_service.audit(session, entity_type="document_type", entity_id=item.id,
                              action="UPDATE", new_value={"status": item.status},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok(_doc_type_out(item))


@router.delete("/document-types/{type_id}")
async def archive_document_type(type_id: str, session: AsyncSession = Depends(get_session),
                                auth: AuthContext = Depends(get_auth)):
    auth.require("industries.manage")
    item = (await session.execute(select(DocumentType).where(
        DocumentType.id == type_id,
        DocumentType.organization_id == auth.organization_id))).scalars().first()
    if not item:
        raise NotFound("Тип документа не найден")
    item.status = "ARCHIVED"
    await audit_service.audit(session, entity_type="document_type", entity_id=item.id,
                              action="ARCHIVE", organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": item.id, "status": item.status})
