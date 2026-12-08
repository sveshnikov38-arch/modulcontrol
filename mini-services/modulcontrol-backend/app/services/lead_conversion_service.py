"""Конверсия лида в клиента (P0-8 Workflow Integrity + C-2 GAP-007 кр.3).

ЕДИНСТВЕННАЯ реализация WON-конверсии: вызывается и из легального
POST /leads/{id}/transition, и из generic PATCH статуса лида (после того,
как PATCH прошёл статус-машину LEAD). Второй реализации конверсии нет:
PATCH lead.status=WON не может «провалиться» мимо создания/связывания
клиента и перепривязки RFQ — тот же сервис исполняет полный flow.

C-2 (roadmap кр.3 «конверсия лида не создаёт дубликат клиента», GAP-007
«конверсия лида (WON→client) с проверкой существующего»): перед созданием
карточки ищется существующий клиент организации —

  1. clients.converted_from_lead_id == lead.id — повторная конверсия того же
     лида возвращает ту же карточку (идемпотентность, включая гонки:
     UNIQUE ux_clients_converted_from_lead);
  2. точное совпадение нормализованного имени → связка с существующей
     карточкой (аудит BOUND_EXISTING_CLIENT с basis NORMALIZED_NAME_MATCH).
     Связка НЕ объединяет и не изменяет карточки (политики слияния нет —
     открытое решение владельца); она отменяема штатным PATCH /leads
     {client_id} и не удаляет данных.

При отсутствии кандидатов клиент создаётся как раньше (аудит
CONVERT_FROM_LEAD, событие CLIENT_CREATED). Событие CLIENT_CREATED при
связке НЕ эмитится — клиент не создавался.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service, events
from app.core.context import AuthContext
from app.models.commercial import Client, Lead, Rfq
from app.services.counterparty_dedup_service import find_client_by_lead_identity


async def convert_lead_to_client(session: AsyncSession, auth: AuthContext, lead: Lead) -> tuple[Client, bool]:
    """Создать клиента из лида или связать лида с существующим клиентом.

    Возвращает (клиент, создан). Существующие привязки не трогаем; RFQ лида
    без клиента перепривязываются на итогового клиента — далее КП по этим RFQ
    наследуют client_id как обычно. Все пути перехода в WON дают одинаковый
    след в аудите.
    """
    if lead.client_id:
        client = (await session.execute(select(Client).where(
            Client.id == lead.client_id, Client.organization_id == auth.organization_id))).scalars().first()
        if client:
            return client, False

    # C-2 GAP-007: проверка существующего (идемпотентность + связка по имени)
    candidate, basis = await find_client_by_lead_identity(session, auth.organization_id, lead)
    if candidate is not None:
        lead.client_id = candidate.id
        rfqs = (await session.execute(select(Rfq).where(
            Rfq.lead_id == lead.id, Rfq.organization_id == auth.organization_id,
            Rfq.client_id.is_(None)))).scalars().all()
        for rfq in rfqs:
            rfq.client_id = candidate.id
        await audit_service.audit(
            session, entity_type="lead", entity_id=lead.id,
            action="BOUND_EXISTING_CLIENT",
            old_value={"client_id": None},
            new_value={"client_id": candidate.id, "client_name": candidate.name,
                       "basis": basis, "lead_id": lead.id},
            organization_id=auth.organization_id)
        return candidate, False

    was_created = True
    client = Client(
        organization_id=auth.organization_id,
        name=lead.name,
        source=lead.source,
        status="ACTIVE",
        notes=f"Создан автоматически из лида «{lead.name}»",
        metadata_={"converted_from_lead": lead.id,
                   "lead_estimated_value": float(lead.estimated_value or 0)},
        converted_from_lead_id=lead.id,
    )
    session.add(client)
    try:
        # SAVEPOINT: гонка двух WON-переходов одного лида — второй INSERT
        # получает IntegrityError по ux_clients_converted_from_lead; SAVEPOINT
        # откатывает только клиентскую вставку, внешняя транзакция (статус
        # лида, аудит) жива; связываемся с карточкой победившей транзакции
        # (SQLite сериализует запись: к моменту нашего INSERT чужая вставка
        # уже закоммичена).
        async with session.begin_nested():
            await session.flush()
    except IntegrityError:
        winner = (await session.execute(select(Client).where(
            Client.organization_id == auth.organization_id,
            Client.deleted_at.is_(None),
            Client.converted_from_lead_id == lead.id))).scalars().first()
        if winner is None:
            raise
        client = winner
        was_created = False
    lead.client_id = client.id
    # Перепривязка RFQ лида: у новых RFQ появится client_id и КП унаследуют его
    rfqs = (await session.execute(select(Rfq).where(
        Rfq.lead_id == lead.id, Rfq.organization_id == auth.organization_id,
        Rfq.client_id.is_(None)))).scalars().all()
    for rfq in rfqs:
        rfq.client_id = client.id
    if was_created:
        await events.emit_event(session, event_type="CLIENT_CREATED", entity_type="client",
                                entity_id=client.id,
                                payload={"name": client.name, "converted_from_lead": lead.id},
                                organization_id=auth.organization_id)
        await audit_service.audit(session, entity_type="client", entity_id=client.id,
                                  action="CONVERT_FROM_LEAD",
                                  new_value={"lead_id": lead.id, "name": client.name},
                                  organization_id=auth.organization_id)
    else:
        # проигравшая гонка: карточку создал параллельный WON-переход
        await audit_service.audit(session, entity_type="lead", entity_id=lead.id,
                                  action="BOUND_EXISTING_CLIENT",
                                  old_value={"client_id": None},
                                  new_value={"client_id": client.id, "client_name": client.name,
                                             "basis": "CONVERSION_RACE_LOSER", "lead_id": lead.id},
                                  organization_id=auth.organization_id)
    return client, was_created
