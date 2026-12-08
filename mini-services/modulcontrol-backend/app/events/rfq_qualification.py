"""Clarification-цикл: повторный RFQ-анализ после ответа на уточнение (C-1 / GAP-001).

ТЗ §10.23 (Clarification Workflow) + дорожная карта C-1 (критерий 3):
«ответ на уточнение триггерит повторный RFQ_ANALYZER (событие)». Раньше
ANSWERED только возвращал требование из CLARIFICATION в EXTRACTED — повторный
анализ запускался только вручную (POST /rfqs/{id}/analyze).

Решение: clarification_action (ANSWER) эмитит RFQ_CLARIFICATION_ANSWERED;
подписчик ставит AI-задачу RFQ_ANALYZER для RFQ (тот же job-контракт, что у
POST /rfqs/{id}/analyze). Бюджет AI контролирует gateway (enforce_ai_budget,
W1-4: reject → BUDGET_EXCEEDED с фиксацией отказа) — дублирующая проверка
лимита здесь не нужна и не делается.

Гарантии:
- событие чужой организации не влияет на чужие данные: RFQ резолвится в
  org-контексте события (process_outbox), не найден — выход;
- дедуп: активная (QUEUED/RUNNING) AI-задача RFQ_ANALYZER по этому RFQ —
  новая не ставится (один повторный анализ покрывает ответ, повторная
  доставка события at-least-once не создаёт шторм задач);
- отказ постановки не роняет разгребание outbox (исключение → SAVEPOINT +
  повторная доставка).

Хендлер НЕ коммитит: commit делает process_outbox (соглашение подписчиков).
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import events
from app.models.system import Job

logger = logging.getLogger("modulcontrol.events.rfq_qualification")


async def _find_active_analysis(session: AsyncSession, organization_id: str,
                                rfq_id: str) -> str | None:
    """Незавершённая AI-задача повторного анализа этого RFQ: её id или None (дедуп)."""
    found = await session.execute(
        select(Job.id).where(
            Job.organization_id == organization_id,
            Job.job_type == "AI_ANALYSIS",
            Job.status.in_(["QUEUED", "RUNNING"]),
        ).limit(1))
    # payload-фильтр по агенту/сущности — в Python (JSON-поле; объём активных
    # AI-задач мал, ограничен лимитом ai_runs_month организации)
    for row in found.scalars():
        job = (await session.execute(select(Job).where(Job.id == row))).scalars().first()
        payload = (job.payload or {}) if job else {}
        if (payload.get("agent_code") == "RFQ_ANALYZER"
                and payload.get("entity_type") == "rfq"
                and payload.get("entity_id") == rfq_id):
            return job.id
    return None


@events.on("RFQ_CLARIFICATION_ANSWERED")
async def schedule_rfq_reanalysis(session: AsyncSession, organization_id: str,
                                  event_type: str, entity_type: str, entity_id: str,
                                  payload: dict) -> None:
    """Ответ на уточнение → постановка AI-задачи повторного анализа RFQ."""
    if not organization_id or not entity_id:
        return
    try:
        from app.models.commercial import Rfq

        rfq = (await session.execute(select(Rfq).where(
            Rfq.id == entity_id, Rfq.organization_id == organization_id))).scalars().first()
        if rfq is None:
            return  # чужая организация / RFQ удалён — ничего не делаем
        # C1-c: связка применения(й) с ФАКТИЧЕСКОЙ задачей повторного анализа.
        # Дедуп активной задачи остаётся (один повторный анализ покрывает ответ,
        # повторная доставка не создаёт шторм задач), но тогда применение линкуется
        # к УЖЕ существующей активной задаче — она покрывает этот ответ так же.
        answer_id = (payload or {}).get("answer_id")
        clarification_id = (payload or {}).get("clarification_id")
        from sqlalchemy import update

        from app.models.commercial import RequirementAnswerApplication

        async def _link_applications(job_id: str) -> None:
            if answer_id:
                await session.execute(
                    update(RequirementAnswerApplication)
                    .where(RequirementAnswerApplication.organization_id == organization_id,
                           RequirementAnswerApplication.answer_id == answer_id)
                    .values(reanalysis_job_id=job_id))
            elif clarification_id:
                await session.execute(
                    update(RequirementAnswerApplication)
                    .where(RequirementAnswerApplication.organization_id == organization_id,
                           RequirementAnswerApplication.clarification_id == clarification_id)
                    .values(reanalysis_job_id=job_id))

        active = await _find_active_analysis(session, organization_id, rfq.id)
        if active is not None:
            await _link_applications(active)
            logger.info("rfq_reanalysis_dedup", extra={"props": {
                "event": event_type, "rfq_id": rfq.id, "job_id": active,
                "answer_id": answer_id}})
            return
        # Прямое создание Job (без idempotency-ключа): повторные ответы должны
        # триггерить НОВЫЙ анализ; дедуп активных задач — _find_active_analysis.
        job = Job(
            organization_id=organization_id,
            job_type="AI_ANALYSIS",
            payload={"agent_code": "RFQ_ANALYZER", "task_type": "RFQ_ANALYSIS",
                     "entity_type": "rfq", "entity_id": rfq.id,
                     "requested_by": None, "trigger": event_type,
                     "clarification_id": clarification_id,
                     "answer_id": answer_id},
            queue="ai",
            priority=60,
            max_attempts=3,
        )
        session.add(job)
        await session.flush()
        await _link_applications(job.id)
        logger.info("rfq_reanalysis_enqueued", extra={"props": {
            "event": event_type, "rfq_id": rfq.id, "job_id": job.id,
            "answer_id": answer_id}})
    except Exception:
        logger.exception("rfq_reanalysis_failed",
                         extra={"props": {"event": event_type, "entity_id": entity_id}})
