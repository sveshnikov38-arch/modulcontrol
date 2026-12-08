"""Suppliers API: Supplier Intelligence (ТЗ 48 ч.2, 5.11) + дедупликация (C-2)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok
from app.core.errors import NotFound
from app.models.equipment import SupplierOffer
from app.models.procurement import PurchaseOrder, SupplierQuote
from app.models.supply import Delivery
from app.models.commercial import Supplier, SupplierContact
from app.services.analytics_service import supplier_intelligence
from app.services.counterparty_dedup_service import find_supplier_duplicates

router = APIRouter()


class SupplierDupCheckIn(BaseModel):
    """Кандидаты-дубли проверяются по тем же полям, что видит форма создания."""
    name: str | None = None
    inn: str | None = None
    email: str | None = None
    phone: str | None = None


@router.post("/duplicates-check")
async def suppliers_duplicates_check(body: SupplierDupCheckIn,
                                     session: AsyncSession = Depends(get_session),
                                     auth: AuthContext = Depends(get_auth)):
    """Поиск кандидатов-дублей поставщика ПЕРЕД созданием (roadmap C-2 кр.2).

    Read-only; политика — warning, не блок; кандидаты только своей организации.
    """
    auth.require("supplier.create")
    candidates = await find_supplier_duplicates(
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


async def _supplier_or_404(session: AsyncSession, auth: AuthContext, supplier_id: str) -> Supplier:
    s = (await session.execute(select(Supplier).where(
        Supplier.id == supplier_id, Supplier.organization_id == auth.organization_id))).scalars().first()
    if not s:
        raise NotFound("Поставщик не найден")
    return s


@router.get("/{supplier_id}/contacts")
async def supplier_contacts(supplier_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    auth.require("supplier.read")
    await _supplier_or_404(session, auth, supplier_id)
    rows = (await session.execute(select(SupplierContact).where(SupplierContact.supplier_id == supplier_id))).scalars().all()
    return ok([{"id": c.id, "name": c.name, "email": c.email, "phone": c.phone} for c in rows])


@router.get("/{supplier_id}/equipment")
async def supplier_equipment(supplier_id: str, session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    auth.require("supplier.read")
    await _supplier_or_404(session, auth, supplier_id)
    offers = (await session.execute(select(SupplierOffer).where(SupplierOffer.supplier_id == supplier_id))).scalars().all()
    return ok([{"id": o.id, "equipment_id": o.equipment_id, "external_article": o.external_article,
                "price": o.price, "currency": o.currency, "availability": o.availability,
                "lead_time_days": o.lead_time_days} for o in offers])


@router.get("/{supplier_id}/orders")
async def supplier_orders(supplier_id: str, session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    auth.require("procurement.read")
    await _supplier_or_404(session, auth, supplier_id)
    rows = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.supplier_id == supplier_id, PurchaseOrder.organization_id == auth.organization_id))).scalars().all()
    return ok([{"id": p.id, "number": p.number, "status": p.status, "total": p.total,
                "expected_delivery_date": p.expected_delivery_date} for p in rows])


@router.get("/{supplier_id}/intelligence")
async def supplier_intelligence_metrics(supplier_id: str, session: AsyncSession = Depends(get_session),
                                        auth: AuthContext = Depends(get_auth)):
    """Supplier Intelligence — полные метрики (ТЗ 48 ч.1): on-time, задержки,
    недопоставки, замены, претензии, индекс цен. Методика — в ответе (methodology)."""
    auth.require("analytics.read")
    await _supplier_or_404(session, auth, supplier_id)
    metrics = await supplier_intelligence(session, auth.organization_id, supplier_id)
    return ok(metrics)


@router.get("/{supplier_id}/analytics")
async def supplier_analytics(supplier_id: str, session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Supplier Intelligence: заказы, отклонения, недопоставки, замены (ТЗ 48 ч.2, 7.24).
    Legacy-поля сохранены (фронт catalog.tsx читает orders_total/deliveries_total и т.д.),
    сверху добавлены полные метрики intelligence (обратно-совместимое расширение)."""
    auth.require("analytics.read")
    await _supplier_or_404(session, auth, supplier_id)
    orders = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.supplier_id == supplier_id))).scalars().all()
    deliveries = (await session.execute(select(Delivery).where(Delivery.supplier_id == supplier_id))).scalars().all()
    quotes_n = (await session.execute(select(func.count(SupplierQuote.id)).where(
        SupplierQuote.supplier_id == supplier_id))).scalar() or 0
    metrics = await supplier_intelligence(session, auth.organization_id, supplier_id)
    return ok({
        "orders_total": len(orders),
        # Документная метрика (Σ заголовков PO), НЕ канонические обязательства (D-10)
        "orders_total_amount": sum(float(o.total or 0) for o in orders),
        "orders_total_amount_basis": "DOCUMENT_TOTAL",
        "orders_total_amount_note": "сумма заголовков заказов поставщика (документная "
                                    "метрика); не смешивается с каноническими "
                                    "обязательствами по позициям (D-10)",
        "deliveries_total": len(deliveries),
        "deliveries_with_deviations": sum(1 for d in deliveries if d.status in ("PARTIALLY_ACCEPTED", "REJECTED")),
        "supplier_quotes_total": int(quotes_n),
        "reliability_note": "Статистика хранится отдельно от AI-интерпретации (ТЗ 7.24)",
        **{k: v for k, v in metrics.items() if k != "methodology"},
        "methodology": metrics["methodology"],
    })


@router.get("/{supplier_id}/price-history")
async def supplier_price_history(supplier_id: str, session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    """W2-3 (roadmap C-5, критерий 2): история цен поставщика (ТЗ 9.26, 12.30 —
    append-only) + расчёт средней по каждому оборудованию — базлайн ценовой
    аномалии закупочных правил. Честно: истории нет → averages пуст (не
    выдуманный базлайн). Записи с supplier_quote_id трассируются к принятому КП."""
    auth.require("supplier.read")
    await _supplier_or_404(session, auth, supplier_id)
    from app.models.equipment import Equipment, SupplierPriceHistory

    rows = (await session.execute(
        select(SupplierPriceHistory, Equipment.name)
        .join(Equipment, Equipment.id == SupplierPriceHistory.equipment_id)
        .where(SupplierPriceHistory.supplier_id == supplier_id,
               SupplierPriceHistory.organization_id == auth.organization_id)
        .order_by(SupplierPriceHistory.recorded_at.desc())
        .limit(200))).all()
    averages = (await session.execute(
        select(SupplierPriceHistory.equipment_id, SupplierPriceHistory.currency,
               func.avg(SupplierPriceHistory.price), func.count(SupplierPriceHistory.id))
        .where(SupplierPriceHistory.supplier_id == supplier_id,
               SupplierPriceHistory.organization_id == auth.organization_id)
        .group_by(SupplierPriceHistory.equipment_id, SupplierPriceHistory.currency))).all()
    return ok({
        "supplier_id": supplier_id,
        "history": [{"id": h.id, "equipment_id": h.equipment_id, "equipment_name": name,
                     "price": float(h.price), "currency": h.currency,
                     "recorded_at": h.recorded_at.isoformat() if h.recorded_at else None,
                     "source": h.source,
                     "supplier_quote_id": h.supplier_quote_id} for h, name in rows],
        "averages": [{"equipment_id": equipment_id, "currency": currency,
                      "avg_price": round(float(avg), 2), "points": int(points)}
                     for equipment_id, currency, avg, points in averages],
    })
