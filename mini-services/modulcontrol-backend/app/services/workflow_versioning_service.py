"""Workflow Versioning (W15-A2, R-10-088, ТЗ 10.88) — версии workflow с миграционной политикой.

Первисточник — ТЗ §10.88 «Workflow Versioning»:

    RFQ Workflow v1 | RFQ Workflow v2
    Существующий RFQ не должен внезапно перескочить в новый workflow
    без миграционной политики.

Модель версий (без миграций — только существующие таблицы):
- WorkflowDefinition (workflows) — ВЕРСИЯ workflow сущности (entity_type,
  version_number, status ACTIVE); seed bootstrap создаёт v1 для каждого типа;
- WorkflowInstance (workflow_instances) — ПИНН сущности на версию: строка
  (entity_type, entity_id) → workflow_id. РАНТАЙМ-машину статусов не трогаем:
  instance здесь — только запись привязки к версии (current_state хранит
  initial-состояние версии на момент пина, transitions этой записью не
  движутся);

Активация (ТЗ 10.89: org customization + аудит):
- активная версия типа = Organization.settings['workflow_versions'][<TYPE>]
  .active_workflow_id; выставляется ТОЛЬКО админ-эндпоинтом POST
  /admin/workflows/activate (право admin.settings, аудит через app.core.audit);
- МИГРАЦИОННАЯ ПОЛИТИКА mode=NEW_ONLY (единственная поддержанная): активация
  действует ТОЛЬКО на новые сущности. Перед активацией фиксируется
  previous_workflow_id (версия, действовавшая до активации: прежний указатель,
  а если его не было — активная WorkflowDefinition с максимальной
  version_number, кроме активируемой). Существующие сущности БЕЗ пина
  резолвятся на previous_workflow_id — старый RFQ никогда не получает v2.

Резолв версии сущности (resolve_for_entity):
  1) есть WorkflowInstance → ПИН (сущность живёт на своей версии);
  2) нет пина → previous_workflow_id (политика NEW_ONLY);
  3) нет previous (активаций не было) → active_workflow_id;
  4) настроек нет вовсе → активная WorkflowDefinition с максимальной
     version_number (де-факто v1; честный fallback, не выдумка).

Пиннинг при создании (pin_instance, идемпотентно):
- точки создания RFQ: generic-CRUD (after_write-хук ResourceSpec rfqs),
  конверсия лида (leads.to-rfq), импорт (rfq_import.create_rfq_from_rows);
- версия на момент создания — resolve_active_version (active_workflow_id /
  максимальная ACTIVE); нет ни одной версии → пина нет, возвращается None
  (честно: версионируемый контур не настроен — ничего не утверждаем).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.system import WorkflowDefinition, WorkflowInstance

logger = logging.getLogger("modulcontrol.workflow_versioning")

SETTING_KEY = "workflow_versions"
# Единственная поддержанная миграционная политика (ТЗ 10.88: «без миграционной
# политики нельзя» — NEW_ONLY гарантирует, что существующие сущности не прыгают)
SUPPORTED_MODES = ("NEW_ONLY",)


def versioning_config(org_settings: dict | None) -> dict[str, Any]:
    """Срез настроек версионирования: {entity_type: {active, previous, mode, at}}."""
    raw = (org_settings or {}).get(SETTING_KEY) or {}
    return raw if isinstance(raw, dict) else {}


def _policy_for(org_settings: dict | None, entity_type: str) -> dict:
    cfg = versioning_config(org_settings).get((entity_type or "").upper())
    return cfg if isinstance(cfg, dict) else {}


async def _org(session: AsyncSession, organization_id: str):
    from app.models.tenancy import Organization

    return (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()


async def _latest_active_definition(session: AsyncSession, organization_id: str,
                                    entity_type: str, exclude_id: str | None = None) -> WorkflowDefinition | None:
    rows = (await session.execute(
        select(WorkflowDefinition).where(
            WorkflowDefinition.organization_id == organization_id,
            WorkflowDefinition.entity_type == (entity_type or "").upper(),
            WorkflowDefinition.status == "ACTIVE")
        .order_by(WorkflowDefinition.version_number.desc(),
                  WorkflowDefinition.created_at.desc()))).scalars().all()
    for row in rows:
        if exclude_id is None or row.id != exclude_id:
            return row
    return None


async def resolve_active_version(session: AsyncSession, organization_id: str,
                                 entity_type: str) -> str | None:
    """Версия, назначаемая НОВЫМ сущностям (для пиннинга при создании)."""
    org = await _org(session, organization_id)
    active = _policy_for(org.settings if org else None, entity_type).get("active_workflow_id")
    if active:
        return active
    latest = await _latest_active_definition(session, organization_id, entity_type)
    return latest.id if latest else None


async def resolve_for_entity(session: AsyncSession, organization_id: str,
                             entity_type: str, entity_id: str) -> str | None:
    """Резолв версии сущности (ТЗ 10.88): пин → previous → active → latest ACTIVE.

    Гарантия «старый RFQ не получает v2»: сущность с пином живёт на своей
    версии; сущность без пина (создана до активации) — на previous_workflow_id
    (версия, действовавшая до последней активации, NEW_ONLY).
    """
    et = (entity_type or "").upper()
    if entity_id:
        instance = (await session.execute(select(WorkflowInstance).where(
            WorkflowInstance.entity_type == et,
            WorkflowInstance.entity_id == entity_id))).scalars().first()
        if instance is not None:
            return instance.workflow_id
    org = await _org(session, organization_id)
    policy = _policy_for(org.settings if org else None, et)
    if policy.get("previous_workflow_id"):
        return policy["previous_workflow_id"]
    if policy.get("active_workflow_id"):
        return policy["active_workflow_id"]
    latest = await _latest_active_definition(session, organization_id, et)
    return latest.id if latest else None


async def pin_instance(session: AsyncSession, organization_id: str,
                       entity_type: str, entity_id: str) -> str | None:
    """Пиннинг версии на момент создания сущности (идемпотентно).

    Пин создаётся один раз (повторные вызовы — чтение, ничего не меняют);
    версионируемый контур не настроен (нет активной версии) → None (честно).
    Вызывается из точек создания сущности; сбой пиннинга не должен ломать
    создание — вызывающий хук изолирует try/except (fail-open с журналом).
    """
    et = (entity_type or "").upper()
    if not entity_id:
        return None
    existing = (await session.execute(select(WorkflowInstance).where(
        WorkflowInstance.entity_type == et,
        WorkflowInstance.entity_id == entity_id))).scalars().first()
    if existing is not None:
        return existing.workflow_id
    workflow_id = await resolve_active_version(session, organization_id, et)
    if not workflow_id:
        return None
    definition = (await session.execute(select(WorkflowDefinition).where(
        WorkflowDefinition.id == workflow_id))).scalars().first()
    instance = WorkflowInstance(
        organization_id=organization_id,
        workflow_id=workflow_id,
        entity_type=et,
        entity_id=entity_id,
        # информационное поле: initial-состояние версии на момент пина; машина
        # статусов сущности (app/domain/workflows.py) НЕ управляется этой записью
        current_state=((definition.definition or {}).get("initial") if definition else None)
        or "PINNED",
    )
    session.add(instance)
    await session.flush()
    logger.info("workflow_version_pinned", extra={"props": {
        "organization_id": organization_id, "entity_type": et,
        "entity_id": entity_id, "workflow_id": workflow_id}})
    return workflow_id


async def activate_version(session: AsyncSession, organization_id: str, entity_type: str,
                           workflow_id: str, mode: str = "NEW_ONLY",
                           actor_user_id: str | None = None) -> dict:
    """Активация версии workflow типа (админ-действие, аудит через app.core.audit).

    mode=NEW_ONLY (единственный поддержанный): активная версия применяется
    только к новым сущностям; previous_workflow_id = версия до активации
    (прежний указатель, иначе активная WorkflowDefinition с максимальной
    version_number кроме активируемой) — существующие сущности без пина
    остаются на previous (ТЗ 10.88).
    """
    from app.core import audit as audit_service, events

    et = (entity_type or "").strip().upper()
    if not et:
        raise ValueError("entity_type не задан")
    if (mode or "").strip().upper() not in SUPPORTED_MODES:
        raise ValueError(f"Неподдержанная миграционная политика: {mode}. "
                         f"Поддержано: {', '.join(SUPPORTED_MODES)}")
    org = await _org(session, organization_id)
    if org is None:
        raise ValueError("Организация не найдена")
    definition = (await session.execute(select(WorkflowDefinition).where(
        WorkflowDefinition.id == workflow_id,
        WorkflowDefinition.organization_id == organization_id,
        WorkflowDefinition.entity_type == et))).scalars().first()
    if definition is None:
        raise LookupError("Версия workflow не найдена в организации для указанного типа")
    if (definition.status or "").upper() != "ACTIVE":
        raise ValueError(f"Версия не в статусе ACTIVE (текущий: {definition.status})")
    previous_cfg = _policy_for(org.settings, et)
    previous = previous_cfg.get("active_workflow_id")
    if not previous:
        fallback = await _latest_active_definition(session, organization_id, et,
                                                   exclude_id=definition.id)
        previous = fallback.id if fallback else None
    settings = dict(org.settings or {})
    wf_cfg = dict(settings.get(SETTING_KEY) or {})
    new_policy = {
        "active_workflow_id": definition.id,
        "previous_workflow_id": previous,
        "mode": (mode or "NEW_ONLY").strip().upper(),
        "workflow_name": definition.name,
        "version_number": definition.version_number,
        "activated_at": datetime.now(timezone.utc).isoformat(),
        **({"activated_by": actor_user_id} if actor_user_id else {}),
    }
    settings[SETTING_KEY] = {**wf_cfg, **{et: new_policy}}
    old_policy = dict(previous_cfg) if previous_cfg else None
    org.settings = settings
    await session.flush()
    await audit_service.audit(
        session, entity_type="workflow_definition", entity_id=definition.id,
        action="ACTIVATE",
        old_value={"entity_type": et, "policy": old_policy},
        new_value={"entity_type": et, "policy": new_policy,
                   "migration_mode": new_policy["mode"]},
        user_id=actor_user_id, organization_id=organization_id)
    await events.emit_event(
        session, event_type="WORKFLOW_VERSION_ACTIVATED",
        entity_type="workflow_definition", entity_id=definition.id,
        payload={"entity_type": et, "workflow_id": definition.id,
                 "previous_workflow_id": previous, "mode": new_policy["mode"]},
        organization_id=organization_id)
    logger.info("workflow_version_activated", extra={"props": {
        "organization_id": organization_id, "entity_type": et,
        "workflow_id": definition.id, "previous_workflow_id": previous,
        "mode": new_policy["mode"]}})
    return {"entity_type": et, **new_policy}
