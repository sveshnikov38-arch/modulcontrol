"""Обработчик job DEMAND_RECALC: событийный пересчёт потребности (GAP-016).

Ставится подписчиком app/events/demand_recalc.py на события приёмки поставок
и смены статусов заказов. Выполняет ровно тот же жизненный цикл, что и
ручной POST /projects/{id}/demand/recalculate (build_demand_coverage +
sync_demand_issues + sync_shortage_lifecycle), в контексте воркера
(SYSTEM, org-контекст задачи выставляется runner'ом).

Идемпотентность: повторный пересчёт не создаёт дублей авто-Issues
(fingerprint-дедуп sync_demand_issues) и не возрождает ручные решения
shortage-resolution; обработка job при retry безопасна.
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import jobs
from app.core.errors import NotFound
from app.models.projects import Project

logger = logging.getLogger("modulcontrol.workers.demand")


@jobs.job_handler("DEMAND_RECALC")
async def handle_demand_recalc(session: AsyncSession, job) -> dict:
    project_id = str((job.payload or {}).get("project_id") or "")
    if not project_id:
        return {"skipped": True, "reason": "payload без project_id"}
    project = (await session.execute(select(Project).where(
        Project.id == project_id,
        Project.organization_id == job.organization_id))).scalars().first()
    if project is None:
        raise NotFound(f"Проект {project_id} не найден в организации задачи")

    from app.services.demand_service import (build_demand_coverage,
                                             sync_demand_issues,
                                             sync_shortage_lifecycle)

    rows = await build_demand_coverage(session, project_id=project_id,
                                       organization_id=job.organization_id)
    issues_sync = await sync_demand_issues(session, organization_id=job.organization_id,
                                           project_id=project_id, rows=rows)
    shortages_sync = await sync_shortage_lifecycle(session, project_id=project_id, rows=rows)

    created = issues_sync.get("created") or []
    updated = issues_sync.get("updated") or []
    resolved = issues_sync.get("resolved") or []
    result = {
        "project_id": project_id,
        "rows": len(rows),
        "issues_created": len(created),
        "issues_updated": len(updated),
        "issues_resolved": len(resolved),
        "shortages_closed": len(shortages_sync.get("closed") or []),
        "shortages_partially_closed": len(shortages_sync.get("partially_closed") or []),
        "trigger": (job.payload or {}).get("trigger"),
    }
    logger.info("demand_recalc_done", extra={"props": {k: result[k] for k in
                                                       ("project_id", "rows", "issues_created",
                                                        "issues_updated", "issues_resolved")}})
    return result
