"""Событийный пересчёт потребности (Demand Engine, GAP-016 / REQ-199 / REQ-206 / DEF-010).

Проблема (DEF-010, backlog §9 п.2): пересчёт demand запускался только вручную
(POST /projects/{id}/demand/recalculate) или открытием вкладки. Между приёмкой
поставки / сменой статуса заказа и следующим ручным пересчётом shortage/GAP
оставались устаревшими на неограниченное окно времени.

Решение (этот модуль): подписчики доменных событий приёмки и закупки
ставят отложенную job DEMAND_RECALC в очередь воркера. Воркер выполняет
пересчёт в том же цикле (≤1 цикл воркера, критерий приёмки GAP-016 #1).

Гарантии:
- идемпотентность: sync_demand_issues дедуплицирует авто-Issues по fingerprint
  (повторная доставка события НЕ создаёт дублей — критерий #2);
- дедуп/батчинг (защита от шторма при массовых приёмках): на активную
  job DEMAND_RECALC проекта (QUEUED/RUNNING) новые события того же проекта
  НЕ наслаивают вторую job — один пересчёт покрывает все накопившиеся события,
  т.к. пересчёт строится по фактическому состоянию БД, а не по payload;
- событие другого проекта/организации не влияет на чужие данные (project_id
  резолвится по сущности в org-контексте события);
- отказ постановки job не роняет обработку outbox-пачки: исключение из
  подписчика обрабатывается конвейером process_outbox (SAVEPOINT + retry) —
  событие останется непроцессенным и будет доставлено повторно (at-least-once).

Хендлер НЕ коммитит: commit делает process_outbox после обработки события
(см. app/events/subscribers.py — соглашение подписчиков).
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import events, jobs
from app.models.procurement import PurchaseOrder
from app.models.projects import ChangeRequest
from app.models.supply import Delivery
from app.models.system import Job

logger = logging.getLogger("modulcontrol.events.demand_recalc")

JOB_TYPE = "DEMAND_RECALC"


async def _resolve_project_id(session: AsyncSession, entity_type: str,
                              entity_id: str) -> str | None:
    """project_id проекта, к которому относится сущность события.

    Delivery несёт project_id напрямую (fallback — проект его заказа);
    PurchaseOrder — напрямую. Сущность ищется в текущем org-контексте события
    (устанавливается process_outbox) — чужие организации не резолвятся.
    """
    if entity_type == "delivery":
        dlv = (await session.execute(select(Delivery).where(
            Delivery.id == entity_id))).scalars().first()
        if dlv is None:
            return None
        if dlv.project_id:
            return dlv.project_id
        if not dlv.purchase_order_id:
            return None
        po = (await session.execute(select(PurchaseOrder).where(
            PurchaseOrder.id == dlv.purchase_order_id))).scalars().first()
        return po.project_id if po else None
    if entity_type == "purchase_order":
        po = (await session.execute(select(PurchaseOrder).where(
            PurchaseOrder.id == entity_id))).scalars().first()
        return po.project_id if po else None
    # MASTER SPEC S6 (группа D/H): применение Change Request пересоздаёт спецификацию —
    # потребность проекта обязана пересчитаться после apply (раньше события
    # CHANGE_IMPLEMENTED не имели подписчика-исполнителя).
    if entity_type == "change_request":
        cr = (await session.execute(select(ChangeRequest).where(
            ChangeRequest.id == entity_id))).scalars().first()
        return cr.project_id if cr else None
    return None


async def _active_recalc_exists(session: AsyncSession, organization_id: str,
                                project_id: str) -> bool:
    """Есть ли уже незавершённая job пересчёта этого проекта (дедуп/батчинг)."""
    found = await session.execute(
        select(Job.id).where(
            Job.organization_id == organization_id,
            Job.job_type == JOB_TYPE,
            Job.status.in_(["QUEUED", "RUNNING"]),
            Job.idempotency_key == f"demand-recalc:{project_id}",
        ).limit(1))
    return found.scalars().first() is not None


@events.on("DELIVERY_STATUS_CHANGED", "PURCHASE_ORDER_STATUS_CHANGED")
async def schedule_demand_recalc(session: AsyncSession, organization_id: str,
                                 event_type: str, entity_type: str, entity_id: str,
                                 payload: dict) -> None:
    """Событие приёмки/закупки → постановка (дедуплицированной) job DEMAND_RECALC."""
    if not organization_id or not entity_id:
        return
    project_id = await _resolve_project_id(session, entity_type, entity_id)
    if not project_id:
        # Поставка/заказ без проекта не влияют на demand-покрытие проекта
        # (build_demand_coverage считается по project_id) — пересчёт не нужен.
        return
    if await _active_recalc_exists(session, organization_id, project_id):
        logger.info("demand_recalc_dedup",
                    extra={"props": {"event": event_type, "project_id": project_id}})
        return
    # Дедуп делает _active_recalc_exists (QUEUED/RUNNING, ключ demand-recalc:project).
    # jobs.enqueue не используется намеренно: его idempotency-семантика (ТЗ 3.18)
    # возвращает существующую job и по COMPLETED — постоянный ключ заблокировал бы
    # ВСЕ последующие пересчёты проекта после первого выполнения; без ключа дедуп
    # между событиями невозможен. Прямое создание Job даёт нужное сочетание:
    # ключ для дедуп-поиска + семантика «COMPLETED не блокирует новый пересчёт».
    session.add(Job(
        organization_id=organization_id,
        job_type=JOB_TYPE,
        payload={"project_id": project_id, "trigger": event_type,
                 "entity_type": entity_type, "entity_id": entity_id},
        queue="default",
        priority=60,  # выше фоновых low, ниже интерактивных high_priority
        idempotency_key=f"demand-recalc:{project_id}",
        max_attempts=3,
    ))
    await session.flush()
    logger.info("demand_recalc_enqueued",
                extra={"props": {"event": event_type, "project_id": project_id}})


# MASTER SPEC S6: применение CR → пересчёт потребности (тот же дедуп/батчинг,
# что и для приёмки/закупки: активная job проекта не дублируется).
@events.on("CHANGE_IMPLEMENTED")
async def schedule_demand_recalc_on_change(session: AsyncSession, organization_id: str,
                                           event_type: str, entity_type: str, entity_id: str,
                                           payload: dict) -> None:
    """CHANGE_IMPLEMENTED → дедуплицированная job DEMAND_RECALC проекта."""
    if not organization_id or not entity_id:
        return
    project_id = await _resolve_project_id(session, "change_request", entity_id)
    if not project_id:
        return
    if await _active_recalc_exists(session, organization_id, project_id):
        logger.info("demand_recalc_dedup",
                    extra={"props": {"event": event_type, "project_id": project_id}})
        return
    session.add(Job(
        organization_id=organization_id,
        job_type=JOB_TYPE,
        payload={"project_id": project_id, "trigger": event_type,
                 "entity_type": entity_type, "entity_id": entity_id},
        queue="default",
        priority=60,
        idempotency_key=f"demand-recalc:{project_id}",
        max_attempts=3,
    ))
    await session.flush()
    logger.info("demand_recalc_enqueued",
                extra={"props": {"event": event_type, "project_id": project_id}})
