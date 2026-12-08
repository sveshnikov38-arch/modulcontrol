"""AI-воркер: выполняет AiTask через Orchestrator (ТЗ 14.21, 11.3)."""
from __future__ import annotations

from sqlalchemy import select

from app.core import jobs
from app.models.ai import AiTask


@jobs.job_handler("AI_ANALYSIS")
async def run_ai_analysis(session: AsyncSession, job) -> dict:
    from app.ai.agents import run_agent

    payload = job.payload
    task = await run_agent(
        session,
        organization_id=job.organization_id,
        agent_code=payload["agent_code"],
        task_type=payload["task_type"],
        entity_type=payload.get("entity_type"),
        entity_id=payload.get("entity_id"),
        requested_by=payload.get("requested_by"),
        context=payload.get("context") or {},
        priority=job.priority,
    )
    return {"ai_task_id": task.id, "status": task.status, "output": task.output}


@jobs.job_handler("PROJECT_AUDIT")
async def project_audit_job(session: AsyncSession, job) -> dict:
    from app.ai.agents import run_agent

    task = await run_agent(
        session, organization_id=job.organization_id, agent_code="PROJECT_AUDITOR",
        task_type="PROJECT_ANALYSIS", entity_type="project", entity_id=job.payload["project_id"],
        requested_by=job.payload.get("requested_by"), priority=job.priority,
    )
    return {"ai_task_id": task.id, "status": task.status}


# W14 Block D (R-08-015/R-07-036, ТЗ 8.15): REPORT_GENERATION — job-тип из ТЗ,
# исполняется Reporting Agent'ом (отчёт из structured data + evidence).
@jobs.job_handler("REPORT_GENERATION")
async def report_generation_job(session: AsyncSession, job) -> dict:
    from app.ai.agents import run_agent

    payload = job.payload
    task = await run_agent(
        session, organization_id=job.organization_id, agent_code="REPORTING_AGENT",
        task_type="REPORT_GENERATION", entity_type=payload.get("entity_type", "project"),
        entity_id=payload["entity_id"], requested_by=payload.get("requested_by"),
        context=payload.get("context") or {}, priority=job.priority,
    )
    return {"ai_task_id": task.id, "status": task.status}
