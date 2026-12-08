"""Invoices API (R-03-072, W15-D): счета организации за подписку/услуги.

БИЛЛИНГ-КОНТУР: не пересекается с финансовым каноном проекта
(costs/revenues/acts — app/models/finance.py не тронуты).

Права (существующий каталог, прав billing.* в проекте нет — честно):
  list/get  → finance.read (FINANCIAL_MANAGER+);
  create/patch/delete/transition → finance.update (владелец/админ/финменеджер).
Машина статусов: DRAFT → ISSUED → PAID|VOID (DRAFT → VOID допустим);
номер уникален в организации (409 INVOICE_NUMBER_EXISTS); org-изоляция:
чужая организация → 404. created_by/updated_by — общий стамповщик (R-09-006).
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.context import AuthContext, get_auth
from app.core.db import get_session, utcnow
from app.core.envelope import ok, paginated
from app.core.errors import ConflictError, NotFound, ValidationFailed
from app.models.invoicing import INVOICE_STATUSES, INVOICE_TRANSITIONS, Invoice
from app.repositories.invoices import InvoiceRepository

router = APIRouter()


def _payload(inv: Invoice) -> dict:
    return {
        "id": inv.id,
        "number": inv.number,
        "client_id": inv.client_id,
        "plan": inv.plan,
        "subscription_id": inv.subscription_id,
        "period_start": inv.period_start,
        "period_end": inv.period_end,
        "amount": float(inv.amount) if inv.amount is not None else None,
        "currency": inv.currency,
        "status": inv.status,
        "issued_at": inv.issued_at,
        "paid_at": inv.paid_at,
        "due_date": inv.due_date,
        "void_reason": inv.void_reason,
        "meta": inv.meta or {},
        "created_at": inv.created_at,
        "updated_at": inv.updated_at,
        "created_by": inv.created_by,
        "updated_by": inv.updated_by,
    }


async def _invoice_or_404(view_id: str, session: AsyncSession, auth: AuthContext) -> Invoice:
    """W15-G (R-05-068): доступ через InvoiceRepository (org-scope обязателен)."""
    inv = await InvoiceRepository(session, auth.organization_id).get(view_id)
    if not inv:
        raise NotFound("Счёт не найден")
    return inv


async def _ensure_number_free(session: AsyncSession, organization_id: str,
                              number: str, exclude_id: str | None = None) -> None:
    """Уникальность номера в организации — запрос-предикат репозитория;
    решение об ошибке (409) — здесь, в API (ТЗ 5.68)."""
    if await InvoiceRepository(session, organization_id).number_taken(number, exclude_id=exclude_id):
        raise ConflictError(f"Счёт с номером «{number}» уже существует в организации",
                            code="INVOICE_NUMBER_EXISTS")


class InvoiceCreateIn(BaseModel):
    number: str = Field(min_length=1, max_length=64)
    client_id: str | None = None
    plan: str | None = Field(default=None, max_length=32)
    subscription_id: str | None = Field(default=None, max_length=64)
    period_start: datetime | None = None
    period_end: datetime | None = None
    amount: float | None = Field(default=None, ge=0)
    currency: str = Field(default="RUB", min_length=3, max_length=8)
    due_date: datetime | None = None
    meta: dict = Field(default_factory=dict)


class InvoicePatchIn(BaseModel):
    number: str | None = Field(default=None, min_length=1, max_length=64)
    client_id: str | None = None
    plan: str | None = Field(default=None, max_length=32)
    subscription_id: str | None = Field(default=None, max_length=64)
    period_start: datetime | None = None
    period_end: datetime | None = None
    amount: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=8)
    due_date: datetime | None = None
    meta: dict | None = None


class InvoiceTransitionIn(BaseModel):
    to_status: str = Field(min_length=1, max_length=16)
    reason: str | None = Field(default=None, max_length=2000)


@router.get("/invoices")
async def list_invoices(status: str | None = None,
                        client_id: str | None = None,
                        page: int = Query(default=1, ge=1),
                        page_size: int = Query(default=50, ge=1, le=200),
                        session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Счета организации (org-изоляция; фильтры status/client_id)."""
    auth.require("finance.read")
    rows, total = await InvoiceRepository(session, auth.organization_id).list_page(
        status=status, client_id=client_id, page=page, page_size=page_size)
    return paginated([_payload(i) for i in rows], page=page, page_size=page_size, total=total)


@router.get("/invoices/{invoice_id}")
async def get_invoice(invoice_id: str,
                      session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    auth.require("finance.read")
    return ok(_payload(await _invoice_or_404(invoice_id, session, auth)))


@router.post("/invoices")
async def create_invoice(body: InvoiceCreateIn,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Создать счёт в статусе DRAFT (дальше — только переходы)."""
    auth.require("finance.create")
    number = body.number.strip()
    if not number:
        raise ValidationFailed("Номер счёта не может быть пустым")
    if body.period_start and body.period_end and body.period_end < body.period_start:
        raise ValidationFailed("period_end раньше period_start")
    await _ensure_number_free(session, auth.organization_id, number)
    # W15-G (R-05-068): запись через репозиторий (flush, БЕЗ commit — граница здесь,
    # в API; IntegrityError гонки на unique (org, number) всплывает из flush и
    # отображается в доменный 409 ЗДЕСЬ — решение об ошибке не в репозитории)
    try:
        inv = await InvoiceRepository(session, auth.organization_id).create(
            number=number,
            client_id=body.client_id,
            plan=body.plan,
            subscription_id=body.subscription_id,
            period_start=body.period_start,
            period_end=body.period_end,
            amount=body.amount,
            currency=(body.currency or "RUB").upper(),
            status="DRAFT",
            due_date=body.due_date,
            meta=body.meta or {},
        )
    except IntegrityError as exc:  # гонка на unique (org, number)
        await session.rollback()
        raise ConflictError(f"Счёт с номером «{number}» уже существует",
                            code="INVOICE_NUMBER_EXISTS") from exc
    await audit_service.audit(session, entity_type="invoice", entity_id=inv.id, action="CREATE",
                              new_value={"number": inv.number, "status": inv.status,
                                         "amount": inv.amount, "plan": inv.plan},
                              organization_id=auth.organization_id, source="API")
    await session.commit()
    return ok(_payload(inv))


@router.patch("/invoices/{invoice_id}")
async def patch_invoice(invoice_id: str, body: InvoicePatchIn,
                        session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Изменение — только в DRAFT (после выпуска счёт неизменяем, кроме переходов)."""
    auth.require("finance.update")
    inv = await _invoice_or_404(invoice_id, session, auth)
    if inv.status != "DRAFT":
        raise ConflictError(
            f"Счёт в статусе {inv.status} неизменяем — доступно только удаление/переходы DRAFT",
            code="INVOICE_IMMUTABLE")
    data = body.model_dump(exclude_unset=True)
    old = {k: getattr(inv, k) for k in ("number", "amount", "plan", "period_start", "period_end")}
    if "number" in data:
        new_number = (data["number"] or "").strip()
        if not new_number:
            raise ValidationFailed("Номер счёта не может быть пустым")
        await _ensure_number_free(session, auth.organization_id, new_number, exclude_id=inv.id)
        inv.number = new_number
    if "period_start" in data and "period_end" in data and \
            data["period_start"] and data["period_end"] and data["period_end"] < data["period_start"]:
        raise ValidationFailed("period_end раньше period_start")
    for field in ("client_id", "plan", "subscription_id", "period_start", "period_end",
                  "amount", "currency", "due_date", "meta"):
        if field in data:
            setattr(inv, field, data[field])
    try:
        # W15-G: flush через репозиторий; IntegrityError → доменный 409 (решение — API)
        await InvoiceRepository(session, auth.organization_id).update(inv)
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("Счёт с таким номером уже существует",
                            code="INVOICE_NUMBER_EXISTS") from exc
    await audit_service.audit(session, entity_type="invoice", entity_id=inv.id, action="UPDATE",
                              old_value={k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in old.items()},
                              new_value={k: (v.isoformat() if hasattr(v, "isoformat") else v)
                                         for k, v in data.items() if k != "meta"},
                              organization_id=auth.organization_id, source="API")
    await session.commit()
    return ok(_payload(inv))


@router.delete("/invoices/{invoice_id}")
async def delete_invoice(invoice_id: str,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Удалить черновик (DRAFT). Выпущенные счета не удаляются — только VOID."""
    auth.require("finance.update")
    inv = await _invoice_or_404(invoice_id, session, auth)
    if inv.status != "DRAFT":
        raise ConflictError(
            f"Счёт в статусе {inv.status} удалить нельзя — используйте переход в VOID",
            code="INVOICE_NOT_DELETABLE")
    await InvoiceRepository(session, auth.organization_id).delete(inv)
    await audit_service.audit(session, entity_type="invoice", entity_id=invoice_id, action="DELETE",
                              old_value={"number": inv.number, "status": inv.status},
                              organization_id=auth.organization_id, source="API")
    await session.commit()
    return ok({"id": invoice_id, "deleted": True})


@router.post("/invoices/{invoice_id}/transition")
async def transition_invoice(invoice_id: str, body: InvoiceTransitionIn,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Переход статуса: DRAFT→ISSUED|VOID, ISSUED→PAID|VOID (в противном случае 409)."""
    auth.require("finance.update")
    inv = await _invoice_or_404(invoice_id, session, auth)
    target = (body.to_status or "").strip().upper()
    if target not in INVOICE_STATUSES:
        raise ValidationFailed(f"Неизвестный статус счёта: {target}. Допустимо: {', '.join(INVOICE_STATUSES)}")
    allowed = INVOICE_TRANSITIONS.get(inv.status, set())
    if target not in allowed:
        raise ConflictError(
            f"Переход {inv.status} → {target} не разрешён (машина статусов счёта)",
            code="INVOICE_TRANSITION_ILLEGAL")
    if target == "VOID" and not (body.reason or "").strip():
        raise ValidationFailed("Переход в VOID требует reason (обоснование, аудит)")
    old = {"status": inv.status}
    inv.status = target
    now = utcnow()
    if target == "ISSUED":
        inv.issued_at = inv.issued_at or now
    elif target == "PAID":
        inv.paid_at = now
    elif target == "VOID":
        inv.void_reason = body.reason.strip()
    try:
        # W15-G: flush через репозиторий; IntegrityError → доменный 409 (решение — API)
        await InvoiceRepository(session, auth.organization_id).update(inv)
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("Конфликт при переходе счёта") from exc
    await audit_service.audit(session, entity_type="invoice", entity_id=inv.id, action="TRANSITION",
                              old_value=old,
                              new_value={"status": target, "reason": body.reason,
                                         "number": inv.number},
                              organization_id=auth.organization_id, source="API")
    await session.commit()
    return ok(_payload(inv))
