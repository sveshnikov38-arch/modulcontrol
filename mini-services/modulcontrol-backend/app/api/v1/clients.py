"""Clients API: связанные объекты (ТЗ 5.10) + дедупликация (roadmap C-2)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok, paginated
from app.core.errors import NotFound, ValidationFailed
from app.models.commercial import Client, ClientContact
from app.models.projects import Project
from app.models.quotes import Quote
from app.models.finance import Issue
from app.services.analytics_service import client_intelligence
from app.services.counterparty_dedup_service import find_client_duplicates

router = APIRouter()


class ClientDupCheckIn(BaseModel):
    """Кандидаты-дубли проверяются по тем же полям, что видит форма создания."""
    name: str | None = None
    inn: str | None = None
    email: str | None = None
    phone: str | None = None


@router.post("/duplicates-check")
async def clients_duplicates_check(body: ClientDupCheckIn,
                                   session: AsyncSession = Depends(get_session),
                                   auth: AuthContext = Depends(get_auth)):
    """Поиск кандидатов-дублей клиента ПЕРЕД созданием (roadmap C-2 кр.2).

    Read-only: ничего не создаёт и не меняет. Политика среза — warning,
    не блок: создание при предупреждении разрешено (GAP-007 «только suggest,
    не авто-merge»), решение за пользователем. Кандидаты — только своей
    организации (ТЗ 13.50: чужие данные не раскрываются).
    """
    auth.require("client.create")
    candidates = await find_client_duplicates(
        session, auth.organization_id,
        name=body.name, inn=body.inn, email=body.email, phone=body.phone)
    return ok({
        "candidates": candidates,
        "policy": "WARN_NOT_BLOCK",
        "policy_note": "Совпадение по ИНН — доказанное совпадение; по имени/контакту — "
                       "потенциальное сходство (филиалы и разные юрлица могут совпадать "
                       "по имени). Создание при предупреждении не блокируется; слияние "
                       "карточек — открытое решение владельца.",
        "checked_fields": {"name": bool(body.name), "inn": bool(body.inn),
                           "email": bool(body.email), "phone": bool(body.phone)},
    })


async def _client_or_404(session: AsyncSession, auth: AuthContext, client_id: str) -> Client:
    client = (await session.execute(select(Client).where(
        Client.id == client_id, Client.organization_id == auth.organization_id))).scalars().first()
    if not client:
        raise NotFound("Клиент не найден")
    return client


def _clamp_page(page: int, page_size: int) -> tuple[int, int]:
    """Санитизация пагинации: page >= 1, 1 <= page_size <= 200."""
    return max(1, page), min(max(1, page_size), 200)


@router.get("/{client_id}/contacts")
async def list_contacts(client_id: str, page: int = 1, page_size: int = 50,
                        session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Контакты клиента — списочный конверт с meta.page/page_size/total (ТЗ 5.3, R-05-003)."""
    auth.require("client.read")
    await _client_or_404(session, auth, client_id)
    total = (await session.execute(select(func.count()).select_from(ClientContact)
                                   .where(ClientContact.client_id == client_id))).scalar_one()
    page, page_size = _clamp_page(page, page_size)
    rows = (await session.execute(select(ClientContact).where(ClientContact.client_id == client_id)
                                  .order_by(ClientContact.created_at)
                                  .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return paginated([{"id": c.id, "name": c.name, "position": c.position, "email": c.email,
                       "phone": c.phone, "is_primary": c.is_primary} for c in rows],
                     page, page_size, total)


class ContactPatchIn(BaseModel):
    """Правка контакта (R-05-010, ТЗ 5.10: контакты — правка человеком)."""
    name: str | None = None
    position: str | None = None
    email: str | None = None
    phone: str | None = None
    messenger: str | None = None
    is_primary: bool | None = None
    notes: str | None = None


@router.patch("/{client_id}/contacts/{contact_id}")
async def patch_contact(client_id: str, contact_id: str, body: ContactPatchIn,
                        session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Редактирование контакта клиента (R-05-010: ранее контакт только создавался).
    Org-scope через клиента; аудит UPDATE."""
    from app.core import audit as audit_service

    auth.require("client.update")
    await _client_or_404(session, auth, client_id)
    contact = (await session.execute(select(ClientContact).where(
        ClientContact.id == contact_id, ClientContact.client_id == client_id))).scalars().first()
    if not contact:
        raise NotFound("Контакт не найден")
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if not changes:
        raise ValidationFailed("Нет полей для изменения")
    if "name" in changes and not str(changes["name"]).strip():
        raise ValidationFailed("Имя контакта не может быть пустым")
    old = {k: getattr(contact, k) for k in changes}
    for k, v in changes.items():
        setattr(contact, k, v)
    if changes.get("is_primary") is True:
        # E2E-аудит (08.12.2026, пункт 3): единственность primary — установка
        # is_primary=true снимает флаг с прежнего primary-контакта (переключение).
        others = (await session.execute(select(ClientContact).where(
            ClientContact.client_id == client_id,
            ClientContact.is_primary.is_(True),
            ClientContact.id != contact.id))).scalars().all()
        for c in others:
            c.is_primary = False
    await audit_service.audit(session, entity_type="client_contact", entity_id=contact.id,
                              action="UPDATE", old_value=old, new_value=changes,
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": contact.id, "name": contact.name, "position": contact.position,
               "email": contact.email, "phone": contact.phone,
               "is_primary": contact.is_primary, "notes": contact.notes})


@router.delete("/{client_id}/contacts/{contact_id}")
async def delete_contact(client_id: str, contact_id: str,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Удаление контакта клиента (R-05-010). Org-scope через клиента; аудит DELETE."""
    from app.core import audit as audit_service

    auth.require("client.update")
    await _client_or_404(session, auth, client_id)
    contact = (await session.execute(select(ClientContact).where(
        ClientContact.id == contact_id, ClientContact.client_id == client_id))).scalars().first()
    if not contact:
        raise NotFound("Контакт не найден")
    await audit_service.audit(session, entity_type="client_contact", entity_id=contact.id,
                              action="DELETE", old_value={"name": contact.name, "email": contact.email},
                              organization_id=auth.organization_id)
    await session.delete(contact)
    await session.commit()
    return ok({"id": contact_id, "deleted": True})


@router.get("/{client_id}/projects")
async def client_projects(client_id: str, page: int = 1, page_size: int = 50,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    auth.require("project.read")
    await _client_or_404(session, auth, client_id)
    total = (await session.execute(select(func.count()).select_from(Project).where(
        Project.client_id == client_id, Project.organization_id == auth.organization_id))).scalar_one()
    page, page_size = _clamp_page(page, page_size)
    rows = (await session.execute(select(Project).where(
        Project.client_id == client_id, Project.organization_id == auth.organization_id)
        .order_by(Project.created_at.desc())
        .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return paginated([{"id": p.id, "number": p.number, "name": p.name, "status": p.status,
                       "health": p.health_status} for p in rows], page, page_size, total)


@router.get("/{client_id}/quotes")
async def client_quotes(client_id: str, page: int = 1, page_size: int = 50,
                        session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    auth.require("quote.read")
    await _client_or_404(session, auth, client_id)
    total = (await session.execute(select(func.count()).select_from(Quote).where(
        Quote.client_id == client_id, Quote.organization_id == auth.organization_id))).scalar_one()
    page, page_size = _clamp_page(page, page_size)
    rows = (await session.execute(select(Quote).where(
        Quote.client_id == client_id, Quote.organization_id == auth.organization_id)
        .order_by(Quote.created_at.desc())
        .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return paginated([{"id": q.id, "number": q.number, "title": q.title, "status": q.status, "total": q.total} for q in rows],
                     page, page_size, total)


@router.get("/{client_id}/issues")
async def client_issues(client_id: str, page: int = 1, page_size: int = 50,
                        session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    auth.require("issue.read")
    await _client_or_404(session, auth, client_id)
    issue_filter = (Issue.organization_id == auth.organization_id,
                    Issue.status.notin_(["CLOSED", "REJECTED"]),
                    Issue.project_id.in_(select(Project.id).where(Project.client_id == client_id)))
    total = (await session.execute(select(func.count()).select_from(Issue).where(*issue_filter))).scalar_one()
    page, page_size = _clamp_page(page, page_size)
    rows = (await session.execute(select(Issue).where(*issue_filter)
                                  .order_by(Issue.created_at.desc())
                                  .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return paginated([{"id": i.id, "number": i.number, "title": i.title, "severity": i.severity, "status": i.status} for i in rows],
                     page, page_size, total)


@router.get("/{client_id}/intelligence")
async def client_intelligence_metrics(client_id: str, session: AsyncSession = Depends(get_session),
                                      auth: AuthContext = Depends(get_auth)):
    """Client Intelligence — полные метрики (ТЗ 49 ч.1): RFQ/КП, win rate, средний чек,
    цикл сделки, договоры, открытые issues, последняя активность. Методика — в ответе."""
    auth.require("analytics.read")
    await _client_or_404(session, auth, client_id)
    metrics = await client_intelligence(session, auth.organization_id, client_id)
    return ok(metrics)


@router.get("/{client_id}/risk")
async def client_risk_summary(client_id: str, session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Client Risk (W15-A2, R-10-073, ТЗ 10.73) — риск клиента по фактическим данным.

    Read-only срез: payment просрочки (Revenue PLANNED в прошлом — честный прокси,
    модели платежей в контуре нет), цикл переговоров (RFQ→КП/договор), частота
    изменений (ChangeRequest), претензии (Issues); вердикт low/medium/high по
    порогам org settings client_risk; нет метрик → insufficient_data. Методика —
    в ответе (methodology). Право — существующее client.read (чтение карточки).
    """
    auth.require("client.read")
    await _client_or_404(session, auth, client_id)
    from app.services.client_risk_service import compute_client_risk

    return ok(await compute_client_risk(session, auth.organization_id, client_id))


@router.get("/{client_id}/analytics")
async def client_analytics(client_id: str, session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Client Intelligence (ТЗ 49 ч.2).
    Legacy-поля сохранены (фронт catalog.tsx читает projects_total/projects_completed/
    total_revenue/avg_margin_percent), сверху добавлены полные метрики intelligence."""
    auth.require("analytics.read")
    await _client_or_404(session, auth, client_id)
    projects = (await session.execute(select(Project).where(
        Project.client_id == client_id, Project.organization_id == auth.organization_id))).scalars().all()
    won = [p for p in projects if p.status == "COMPLETED"]
    metrics = await client_intelligence(session, auth.organization_id, client_id)
    # ФИНАНСОВЫЙ КАНОН: выручка/маржа клиента — признанная выручка (акты APPROVED)
    # и подтверждённые затраты из единого слоя; авансы не признаются выручкой,
    # мёртвые projects.actual_* не читаются.
    from app.services.finance_canon import compute_project_financials

    total_revenue, revenue_recorded, margin_percents = 0.0, 0.0, []
    for p in projects:
        canon = await compute_project_financials(session, p.id, project=p)
        total_revenue += canon.revenue["recognized"]
        revenue_recorded += canon.revenue["recorded_total"]
        if canon.revenue["recognized"] > 0:
            margin_percents.append(canon.margins["actual"]["percent"])
    return ok({
        "projects_total": len(projects), "projects_completed": len(won),
        "total_revenue": total_revenue,
        "revenue_recorded": round(revenue_recorded, 2),
        "avg_margin_percent": round(sum(margin_percents) / len(margin_percents), 1) if margin_percents else None,
        "margin_kind": "PROJECT_ACTUAL_MARGIN",
        **{k: v for k, v in metrics.items() if k != "methodology"},
        "methodology": metrics["methodology"],
    })
