"""W14 Block F (R-09-106, ТЗ 9.114): org-конфигурируемый Source Priority.

Реестр рангов и разрешение конфликтов — app/domain/source_priority.py
(детерминированно, не AI; решение человека — RESOLVED_BY_USER). Здесь:
- GET: канонический реестр + обобщённые виды (manual/import/integration/ai)
  + org-переопределения из organization.settings;
- PUT: валидированная запись переопределений (ключ из реестра, ранг 1..99)
  в organization.settings["source_priority"]["overrides"] + аудит;
- применение: truth_service.build_project_truth → resolve_facts(org_settings)
  (провенанс/конфликты проекта); integration_sync (SOURCE_PRIORITY-политика
  sync_conflicts, Block E) НЕ ломается — коннекторные источники читаются как
  раньше (connector_state.sandbox_configuration.source_priority).
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.errors import ValidationFailed
from app.domain.source_priority import (
    ORG_SETTINGS_KEY, SOURCE_KIND_RANKS, SOURCE_PRIORITY,
)
from app.models.tenancy import Organization

RANK_MIN, RANK_MAX = 1, 99


def registry_payload() -> dict:
    return {
        "sources": [{"source_type": k, "rank": v["rank"], "label": v["label"]}
                    for k, v in SOURCE_PRIORITY.items()],
        "source_kinds": [{"source_type": k, "default_rank": v}
                         for k, v in SOURCE_KIND_RANKS.items()],
    }


async def get_priority(session: AsyncSession, org_id: str) -> dict:
    org = (await session.execute(select(Organization).where(
        Organization.id == org_id))).scalars().first()
    stored = ((org.settings or {}).get(ORG_SETTINGS_KEY) if org else None) or {}
    overrides = {k: int(v) for k, v in (stored.get("overrides") or {}).items()}
    return {
        **registry_payload(),
        "overrides": overrides,
        "scope": "organization",
        "note": "переопределение ранга действует на разрешение фактов "
                "проекта (resolve_facts) — конфликты остаются видимыми "
                "(UNRESOLVED) до явного решения пользователя",
    }


async def set_priority(session: AsyncSession, org_id: str, overrides: dict,
                       user_id: str | None) -> dict:
    if not isinstance(overrides, dict):
        raise ValidationFailed("overrides — объект {source_type: rank}")
    allowed = set(SOURCE_PRIORITY) | set(SOURCE_KIND_RANKS)
    clean: dict[str, int] = {}
    for source_type, rank in overrides.items():
        if source_type not in allowed:
            raise ValidationFailed(
                f"Неизвестный источник: {source_type}. Допустимо: "
                + ", ".join(sorted(allowed)))
        if isinstance(rank, bool) or not isinstance(rank, int) \
                or not (RANK_MIN <= rank <= RANK_MAX):
            raise ValidationFailed(
                f"Ранг {source_type}: целое {RANK_MIN}..{RANK_MAX}")
        clean[source_type] = int(rank)
    org = (await session.execute(select(Organization).where(
        Organization.id == org_id))).scalars().first()
    if not org:
        from app.core.errors import NotFound

        raise NotFound("Организация не найдена")
    merged = {**(org.settings or {})}
    old = merged.get(ORG_SETTINGS_KEY)
    merged[ORG_SETTINGS_KEY] = {"overrides": clean}
    org.settings = merged
    await audit(session, entity_type="organization", entity_id=org_id,
                action="SOURCE_PRIORITY_UPDATED", old_value=old,
                new_value={"overrides": clean}, organization_id=org_id)
    return {"overrides": clean, "scope": "organization"}
