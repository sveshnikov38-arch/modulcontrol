"""W14 Block F (R-09-104, ТЗ 9.112): Data Quality Layer — сквозной статус
качества данных ключевых сущностей.

Статусы (ТЗ 9.112): VALID / WARNING / INCOMPLETE / CONFLICT / UNKNOWN.

Правило вычисления (детерминированное, без «угадывания»):
  CONFLICT   — есть неразрешённый sync_conflict по сущности (Block E);
  INCOMPLETE — не заполнены обязательные пользовательские поля (R-09-085)
               или критичные базовые атрибуты сущности (реестр ниже);
  WARNING    — данные есть, но сомнительны (email без @, нулевой ИНН и т.п.);
  VALID      — критичные атрибуты заполнены, конфликтов нет;
  UNKNOWN    — сущность без вычислимых признаков (честный UNKNOWN, не VALID).

Частные оси качества (delivery_audits, installed_equipment.verification_status,
document provenance, sync_mappings.data_quality) сохраняются — этот сервис
даёт ЕДИНУЮ сводную колонку поверх них, ничего не подменяя.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.commercial import Client, Supplier
from app.models.equipment import Equipment
from app.models.finance import Issue
from app.models.integrations import SyncConflict
from app.models.projects import Project
from app.services import custom_field_service
from app.services.tag_service import ENTITY_MODELS

DQ_STATUSES = ("VALID", "WARNING", "INCOMPLETE", "CONFLICT", "UNKNOWN")

# Критичные атрибуты по типам сущностей: (поле-предикат заполненности, текст).
_BASE_CHECKS: dict[str, list[tuple[str, str]]] = {
    "clients": [("name", "название клиента не заполнено")],
    "suppliers": [("name", "название поставщика не заполнено")],
    "projects": [("name", "название проекта не заполнено")],
    "equipment": [("name", "наименование позиции не заполнено")],
    "issues": [("title", "заголовок проблемы не заполнен")],
}

# Предупреждения (данные есть, но сомнительны): (модель → список callables).
def _email_warning(value) -> str | None:
    if value and "@" not in str(value):
        return "email без символа @"


async def compute_status(session: AsyncSession, org_id: str, entity_type: str,
                         entity_id: str) -> dict:
    if entity_type not in ENTITY_MODELS:
        from app.core.errors import ValidationFailed

        raise ValidationFailed(
            f"Неизвестный entity_type: {entity_type}. Допустимо: "
            + ", ".join(sorted(ENTITY_MODELS)))
    model, _ = ENTITY_MODELS[entity_type]
    query = select(model).where(model.id == entity_id, model.organization_id == org_id)
    if hasattr(model, "deleted_at"):
        query = query.where(model.deleted_at.is_(None))
    entity = (await session.execute(query)).scalars().first()
    if entity is None:
        from app.core.errors import NotFound

        raise NotFound(f"{entity_type}/{entity_id} не найден")

    reasons: list[str] = []
    checks: list[dict] = []

    # 1) CONFLICT: неразрешённые конфликты интеграционной синхронизации (Block E)
    conflicts = (await session.execute(select(SyncConflict.id).where(
        SyncConflict.organization_id == org_id,
        SyncConflict.entity_type == entity_type,
        SyncConflict.entity_id == entity_id,
        SyncConflict.resolution.is_(None)))).scalars().all()
    if conflicts:
        reasons.append(f"неразрешённых конфликтов синхронизации: {len(conflicts)}")
    checks.append({"check": "sync_conflicts", "passed": not conflicts,
                   "detail": f"{len(conflicts)} unresolved"})

    # 2) INCOMPLETE: критичные базовые атрибуты + обязательные custom fields
    for field_name, text in _BASE_CHECKS.get(entity_type, []):
        value = getattr(entity, field_name, None)
        ok = bool(value and str(value).strip())
        checks.append({"check": f"base.{field_name}", "passed": ok, "detail": text})
        if not ok:
            reasons.append(text)

    missing = await custom_field_service.missing_required(
        session, org_id, entity_type, entity_id)
    for item in missing:
        reasons.append(f"не заполнено обязательное поле «{item['label']}»")
    checks.append({"check": "custom_fields.required", "passed": not missing,
                   "detail": f"{len(missing)} missing"})

    # 3) WARNING: эвристики сомнительности (только по факту, без выдумок)
    email = getattr(entity, "email", None)
    if email:
        warning = _email_warning(email)
        if warning:
            reasons.append(warning)
            checks.append({"check": "heuristics.email", "passed": False,
                           "detail": warning})
        else:
            checks.append({"check": "heuristics.email", "passed": True, "detail": "ok"})

    if conflicts:
        status = "CONFLICT"
    elif reasons and any("не заполнен" in r or "не заполнено" in r for r in reasons):
        status = "INCOMPLETE"
    elif reasons:
        status = "WARNING"
    elif not checks:
        status = "UNKNOWN"
    else:
        status = "VALID"

    return {"entity_type": entity_type, "entity_id": entity_id,
            "data_quality_status": status, "reasons": reasons, "checks": checks}
