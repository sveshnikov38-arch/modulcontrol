"""Procurement API: потребность (demand), позиции заявки, размещение заказа у поставщика,
сравнение поставщиков (ТЗ 5.30, 27-32 ч.2). UI-цепочка: Потребность → Заявка (+позиции) →
Заказ поставщику → Поставка (supply.py)."""
from __future__ import annotations

from datetime import date as date_cls

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service, events
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok
from app.core.errors import NotFound, ValidationFailed
from app.models.commercial import Supplier
from app.models.equipment import Equipment, SupplierOffer
from app.models.projects import Project
from app.models.procurement import ProcurementRequest, ProcurementRequestItem, PurchaseOrder, PurchaseOrderItem, SupplierQuote, SupplierQuoteItem

router = APIRouter()


class RequestItemIn(BaseModel):
    equipment_id: str
    quantity: float = 1
    planned_price: float | None = None
    specification_item_id: str | None = None
    required_date: str | None = None


async def _validate_spec_item_for_request(session: AsyncSession, auth: AuthContext,
                                          spec_item_id: str, pr: ProcurementRequest) -> None:
    """Валидация явной связи позиции заявки с позицией спецификации (W2-7, roadmap D-2 §16).

    Зеркалит семантику _validate_spec_item_link (supply.py) для первого звена
    цепочки снабжения «спецификация → потребность → заявка»: позиция заявки —
    прямой сервисный вызов ВНЕ generic CRUD (org_foreign_keys W2-6 здесь не
    применяется), поэтому ссылка проверяется в самой точке создания.

    Правила (без эвристик):
      - позиция спецификации должна существовать в ЭТОЙ организации (чужая org
        неотличима от несуществующей — существование не раскрывается);
      - позиция спецификации должна принадлежать проекту заявки (спецификация
        проекта; связь закупки со спецификацией чужого проекта запрещена —
        lineage SPEC → PO → DELIVERY остаётся внутри проекта).
    """
    from app.models.projects import Specification, SpecificationItem, SpecificationVersion

    spec_item = (await session.execute(select(SpecificationItem).where(
        SpecificationItem.id == spec_item_id,
        SpecificationItem.organization_id == auth.organization_id))).scalars().first()
    if not spec_item:
        raise ValidationFailed("Позиция спецификации не найдена: specification_item_id недействителен")
    spec_project_id = (await session.execute(
        select(Specification.project_id)
        .join(SpecificationVersion, SpecificationVersion.specification_id == Specification.id)
        .where(SpecificationVersion.id == spec_item.specification_version_id))).scalars().first()
    if spec_project_id and pr.project_id and spec_project_id != pr.project_id:
        raise ValidationFailed(
            "Позиция спецификации принадлежит другому проекту: связь заявки со "
            "спецификацией возможна только внутри проекта заявки (lineage SPEC → PO → DELIVERY)",
            details={"specification_item_id": spec_item_id, "spec_project_id": spec_project_id,
                     "request_project_id": pr.project_id})


class PlaceOrderIn(BaseModel):
    supplier_id: str
    order_date: str | None = None
    expected_delivery_date: str | None = None
    currency: str = "RUB"
    # Регрессия W13-7 D-5: цены заказа берутся из внесённого предложения поставщика
    # (ТЗ 30-31 ч.2: КП поставщика → заказ). Без этого total PO = 0 и обязательство
    # в финансовом каноне фиксируется нулём.
    supplier_quote_id: str | None = None


async def _org_request(session: AsyncSession, request_id: str, org_id: str) -> ProcurementRequest:
    pr = (await session.execute(select(ProcurementRequest).where(
        ProcurementRequest.id == request_id, ProcurementRequest.organization_id == org_id))).scalars().first()
    if not pr:
        raise NotFound("Заявка на закупку не найдена")
    return pr


async def _next_po_number(session: AsyncSession, org_id: str) -> str:
    """Автономер PO-… внутри организации (устойчив к удалённым номерам: max числового хвоста)."""
    rows = (await session.execute(select(PurchaseOrder.number).where(
        PurchaseOrder.organization_id == org_id, PurchaseOrder.number.like("PO-%")))).scalars().all()
    max_seq = 0
    for n in rows:
        tail = n[3:] if n else ""
        if tail.isdigit():
            max_seq = max(max_seq, int(tail))
    return f"PO-{max_seq + 1:05d}"


@router.get("/procurement-requests/{request_id}/items")
async def request_items(request_id: str, session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Позиции заявки (для карточки заявки и диалога размещения заказа)."""
    auth.require("procurement.read")
    await _org_request(session, request_id, auth.organization_id)
    rows = (await session.execute(select(ProcurementRequestItem, Equipment.name, Equipment.part_number)
                                  .join(Equipment, Equipment.id == ProcurementRequestItem.equipment_id, isouter=True)
                                  .where(ProcurementRequestItem.procurement_request_id == request_id))).all()
    return ok([{
        "id": item.id, "equipment_id": item.equipment_id, "name": eq_name or "—",
        "part_number": part_number, "quantity": float(item.quantity or 0),
        "planned_price": float(item.planned_price) if item.planned_price is not None else None,
        "required_date": item.required_date, "status": item.status, "supplier_id": item.supplier_id,
    } for item, eq_name, part_number in rows])


@router.post("/procurement-requests/{request_id}/items")
async def add_request_item(request_id: str, body: RequestItemIn,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Добавить позицию в заявку (например, из «Потребности проекта»).

    W2-7 (roadmap D-2): явная ссылка specification_item_id валидируется в точке
    создания (org + проект заявки) ДО записи — отказ не оставляет частичных
    записей/событий/аудита. Чужая org неотличима от несуществующей.
    """
    auth.require("procurement.create")
    pr = await _org_request(session, request_id, auth.organization_id)
    if pr.status in ("ORDERED", "CLOSED", "CANCELLED"):
        raise ValidationFailed(f"Заявка {pr.number} уже закрыта (статус {pr.status}) — позиции изменить нельзя")
    equipment = (await session.execute(select(Equipment).where(
        Equipment.id == body.equipment_id, Equipment.organization_id == auth.organization_id))).scalars().first()
    if not equipment:
        raise NotFound("Оборудование не найдено в справочнике")
    if body.quantity <= 0:
        raise ValidationFailed("Количество должно быть больше нуля")
    # W14-4 (R-09-086, ТЗ 9.94): сервисная валидация зеркалит CHECK-констрейнт
    # ck_procurement_request_items_planned_price_nonneg — честный 422 вместо 500 БД.
    if body.planned_price is not None and body.planned_price < 0:
        raise ValidationFailed("Плановая цена не может быть отрицательной")
    if body.specification_item_id:
        await _validate_spec_item_for_request(session, auth, body.specification_item_id, pr)
    item = ProcurementRequestItem(
        procurement_request_id=pr.id, equipment_id=equipment.id,
        specification_item_id=body.specification_item_id,
        quantity=body.quantity, planned_price=body.planned_price,
        required_date=date_cls.fromisoformat(body.required_date) if body.required_date else pr.required_date,
    )
    session.add(item)
    await session.commit()
    return ok({"id": item.id, "equipment_id": item.equipment_id, "quantity": float(item.quantity or 0)})


@router.post("/procurement-requests/{request_id}/place-order")
async def place_order(request_id: str, body: PlaceOrderIn,
                      session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Разместить заказ у поставщика по заявке (ТЗ 31 ч.2, 9.51).

    P1-2 (procurement workflow): place-order исполняет ЛЕГАЛЬНЫЙ переход
    state machine PROCUREMENT_REQUEST.APPROVED → ORDERED. Заказ можно разместить
    только по СОГЛАСОВАННОЙ заявке: IN_REVIEW → APPROVED требует право
    procurement.approve (generic PATCH / спец-механизмы — P0-8). Заявка в DRAFT
    или IN_REVIEW → 422 WORKFLOW_ERROR с легальным путём; скрытого согласования нет.

    Статус PO «SENT» при создании — явное, задокументированное следствие
    согласованной заявки: закупочное согласование выполняется один раз —
    на уровне заявки (procurement.approve), поэтому отдельный PO-путь
    DRAFT → REVIEW → APPROVAL → SENT не дублируется. Переход фиксируется
    в audit с указанием workflow-пути (никаких скрытых переходов).

    Атомарно: создаёт PurchaseOrder (номер авто, total по позициям), копирует позиции
    заявки в позиции заказа, заявку → ORDERED, позиции → ORDERED, событие
    PURCHASE_ORDER_CREATED (уведомление закупщикам + webhooks).
    """
    auth.require("procurement.create")
    pr = await _org_request(session, request_id, auth.organization_id)
    if pr.status in ("ORDERED", "CLOSED", "CANCELLED"):
        raise ValidationFailed(f"Заказ по заявке {pr.number} уже размещён или заявка закрыта ({pr.status})")
    from app.domain import workflows

    # P1-2: инвариант закупки — SENT/ORDERED невозможны без согласования.
    # APPROVED → ORDERED — единственный легальный путь в place-order.
    workflows.assert_transition("PROCUREMENT_REQUEST", pr.status, "ORDERED")
    supplier = (await session.execute(select(Supplier).where(
        Supplier.id == body.supplier_id, Supplier.organization_id == auth.organization_id))).scalars().first()
    if not supplier:
        raise NotFound("Поставщик не найден")
    items = (await session.execute(select(ProcurementRequestItem, Equipment.name)
                                   .join(Equipment, Equipment.id == ProcurementRequestItem.equipment_id, isouter=True)
                                   .where(ProcurementRequestItem.procurement_request_id == pr.id))).all()
    open_items = [(i, name) for i, name in items if i.status not in ("CANCELLED",)]
    if not open_items:
        raise ValidationFailed("В заявке нет позиций — добавьте позиции (например, из «Потребности проекта»), затем разместите заказ")

    # D-5: цены из предложения поставщика (если передано и валидно); fallback — planned_price заявки.
    quote_price_by_eq: dict[str | None, float] = {}
    used_quote = None
    if body.supplier_quote_id:
        used_quote = (await session.execute(select(SupplierQuote).where(
            SupplierQuote.id == body.supplier_quote_id,
            SupplierQuote.procurement_request_id == pr.id,
            SupplierQuote.organization_id == auth.organization_id))).scalars().first()
        if not used_quote:
            raise NotFound("Предложение поставщика не найдено у этой заявки")
        if used_quote.supplier_id != supplier.id:
            raise ValidationFailed("Предложение принадлежит другому поставщику")
        if used_quote.status not in ("RECEIVED", "COMPARING", "ACCEPTED"):
            raise ValidationFailed(f"Предложение в статусе {used_quote.status} — нельзя взять в заказ (нужно RECEIVED/COMPARING/ACCEPTED)")
        quote_items = (await session.execute(select(SupplierQuoteItem).where(
            SupplierQuoteItem.supplier_quote_id == used_quote.id))).scalars().all()
        for qi in quote_items:
            if qi.equipment_id and float(qi.quantity or 0) > 0:
                quote_price_by_eq[qi.equipment_id] = float(qi.unit_price or 0)

    def _unit_price(item: ProcurementRequestItem) -> float:
        eq_price = quote_price_by_eq.get(item.equipment_id)
        if eq_price is not None:
            return eq_price
        return float(item.planned_price or 0)

    po = PurchaseOrder(
        organization_id=auth.organization_id,
        project_id=pr.project_id, supplier_id=supplier.id, procurement_request_id=pr.id,
        number=await _next_po_number(session, auth.organization_id),
        status="SENT",  # заказ размещён у поставщика = отправлен (ТЗ 10.36); полномочие — согласование заявки (procurement.approve)
        order_date=date_cls.fromisoformat(body.order_date) if body.order_date else date_cls.today(),
        expected_delivery_date=date_cls.fromisoformat(body.expected_delivery_date) if body.expected_delivery_date else None,
        currency=body.currency,
        total=sum(float(i.quantity or 0) * _unit_price(i) for i, _ in open_items),
        created_by=auth.user_id,
    )
    session.add(po)
    await session.flush()
    for item, eq_name in open_items:
        session.add(PurchaseOrderItem(
            purchase_order_id=po.id, equipment_id=item.equipment_id,
            specification_item_id=item.specification_item_id,
            description=eq_name or "", quantity=item.quantity,
            unit_price=_unit_price(item), expected_date=po.expected_delivery_date,
        ))
        item.status = "ORDERED"
        item.supplier_id = supplier.id
    pr.status = "ORDERED"  # легальный переход APPROVED → ORDERED (assert выше)
    # ФИНАНСОВЫЙ КАНОН: PO → COMMITTED COST (авторитетный источник — Cost-запись,
    # не projects.actual_*); сумма синхронна заказу, валидация «total = Σ позиций»
    from app.services import finance_service

    await finance_service.ensure_po_total_consistent(session, po)   # защита от расхождения заголовка и позиций
    await finance_service.sync_po_committed_cost(session, po)
    await events.emit_event(session, event_type="PURCHASE_ORDER_CREATED", entity_type="purchase_order",
                            entity_id=po.id, payload={"number": po.number, "supplier_id": supplier.id,
                                                      "from_request": pr.number, "pr_status": "APPROVED"},
                            organization_id=auth.organization_id)
    # P1.5-1: контракт place-order заморожен — PO SENT есть разрешённое ПРОИЗВОДНОЕ
    # следствие согласованной заявки. Маркер структурный (не только free-text):
    # derived_from_request + pr_status читаются машиной (audit/analytics), источник
    # одобрения — procurement.approve на уровне заявки.
    await audit_service.audit(session, entity_type="purchase_order", entity_id=po.id, action="CREATE",
                              new_value={"number": po.number, "from_request": pr.number,
                                         "pr_status": "APPROVED", "derived_from_request": True,
                                         "supplier_quote_id": used_quote.id if used_quote else None,
                                         "price_source": "supplier_quote" if quote_price_by_eq else "request_planned_price",
                                         "workflow": "PROCUREMENT_REQUEST APPROVED→ORDERED (place-order); "
                                                     "PO SENT по согласованной заявке (procurement.approve)"},
                              organization_id=auth.organization_id)
    # P1.5-1 (parity): PR-сторона перехода APPROVED→ORDERED аудируется явно —
    # раньше производный переход был виден только со стороны PO.
    await audit_service.audit(session, entity_type="procurement_request", entity_id=pr.id, action="TRANSITION",
                              old_value={"status": "APPROVED"},
                              new_value={"status": "ORDERED", "via": "place-order", "po_id": po.id,
                                         "po_number": po.number,
                                         "workflow": "APPROVED→ORDERED (place-order; PO SENT derived)"},
                              organization_id=auth.organization_id)
    await session.commit()
    # W13-7 (D-PO-SRC): честный источник цен заказа в ответе — регрессия
    # regression_pr_planned_price_w13_7.py проверяет price_source явно:
    #   supplier_quote  — цены взяты из КП поставщика;
    #   request_planned_price — fallback плановой цены заявки;
    #   zeroes — заказ по нулям (заявка без плановой цены; легально, UI предупреждает).
    price_source = "supplier_quote" if quote_price_by_eq else (
        "request_planned_price"
        if any(float(i.planned_price or 0) > 0 for i, _ in open_items)
        else "zeroes")
    return ok({"id": po.id, "number": po.number, "status": po.status, "total": float(po.total or 0),
               "supplier_id": supplier.id, "items": len(open_items),
               "price_source": price_source})


@router.get("/purchase-orders/{order_id}/items")
async def purchase_order_items(order_id: str, session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    """Позиции заказа с остатком к поставке (quantity − received_quantity) — для регистрации поставки."""
    auth.require("procurement.read")
    po = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.id == order_id, PurchaseOrder.organization_id == auth.organization_id))).scalars().first()
    if not po:
        raise NotFound("Заказ не найден")
    rows = (await session.execute(select(PurchaseOrderItem, Equipment.name, Equipment.part_number)
                                  .join(Equipment, Equipment.id == PurchaseOrderItem.equipment_id, isouter=True)
                                  .where(PurchaseOrderItem.purchase_order_id == order_id)
                                  .order_by(PurchaseOrderItem.created_at))).all()
    return ok([{
        "id": item.id, "equipment_id": item.equipment_id, "name": eq_name or item.description or "—",
        "part_number": part_number, "quantity": float(item.quantity or 0),
        "received_quantity": float(item.received_quantity or 0),
        "remaining": max(0.0, float(item.quantity or 0) - float(item.received_quantity or 0)),
        "unit_price": float(item.unit_price or 0), "expected_date": item.expected_date,
        # Roadmap §16: явная связь позиции заказа с позицией спецификации — основание
        # lineage при регистрации поставки и для трассировки (SPEC → PO → DELIVERY)
        "specification_item_id": item.specification_item_id,
    } for item, eq_name, part_number in rows])


@router.get("/purchase-orders/{order_id}/total-check")
async def purchase_order_total_check(order_id: str, session: AsyncSession = Depends(get_session),
                                     auth: AuthContext = Depends(get_auth)):
    """Сверка «заголовок заказа vs Σ позиций» (финансовый канон, аудит F-07/D-10).

    Аддитивный эндпоинт детекции расхождения существующих данных: ни меньшая,
    ни большая сумма не выбирается молча; COMMITTED остаётся po.total до решения
    владельца об источнике истины (D-10).
    """
    auth.require("procurement.read")
    po = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.id == order_id, PurchaseOrder.organization_id == auth.organization_id))).scalars().first()
    if not po:
        raise NotFound("Заказ не найден")
    item_rows = (await session.execute(
        select(PurchaseOrderItem.unit_price, PurchaseOrderItem.quantity).where(
            PurchaseOrderItem.purchase_order_id == order_id))).all()
    items_total = sum(float(unit_price or 0) * float(qty or 0) for unit_price, qty in item_rows)
    po_total = float(po.total or 0)
    return ok({
        "po_id": po.id, "po_number": po.number, "po_status": po.status,
        "po_total": po_total,
        "items_total": round(items_total, 2),
        "items_count": len(item_rows),
        "total_mismatch": bool(item_rows) and abs(po_total - items_total) > 0.01,
        "total_difference": round(po_total - items_total, 2),
        "rule": "канон: PO.total = Σ(unit_price × quantity) позиций; заказ без позиций не проверяется",
        "note": "источник истины для существующего расхождения (заголовок или позиции) — решение владельца (D-10)",
    })


@router.get("/procurement-requests/{request_id}/supplier-quotes")
async def request_supplier_quotes(request_id: str, session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    auth.require("procurement.read")
    rows = (await session.execute(select(SupplierQuote).where(
        SupplierQuote.procurement_request_id == request_id,
        SupplierQuote.organization_id == auth.organization_id))).scalars().all()
    return ok([{"id": q.id, "supplier_id": q.supplier_id, "status": q.status, "total": q.total,
                "currency": q.currency, "delivery_days": q.delivery_days,
                "payment_terms": q.payment_terms, "ai_comment": q.ai_comment} for q in rows])


class SupplierQuoteItemIn(BaseModel):
    """Позиция предложения поставщика (ТЗ 30 ч.2)."""
    procurement_request_item_id: str | None = None
    equipment_id: str | None = None
    description: str
    quantity: float = 1
    unit_price: float = 0
    delivery_days: int | None = None
    is_alternative: bool = False
    notes: str | None = None


class SupplierQuoteIn(BaseModel):
    """Внесение предложения поставщика по заявке (ТЗ 30 ч.2; регрессия W13-7 D-3:
    без POST-эндпоинта сравнение поставщиков было недостижимо вне сид-данных)."""
    supplier_id: str
    number: str | None = None
    status: str = "RECEIVED"  # REQUESTED|RECEIVED
    valid_until: str | None = None
    currency: str = "RUB"
    delivery_days: int | None = None
    payment_terms: str | None = None
    warranty_months: int | None = None
    items: list[SupplierQuoteItemIn] = []


@router.post("/procurement-requests/{request_id}/supplier-quotes")
async def create_supplier_quote(request_id: str, body: SupplierQuoteIn,
                                session: AsyncSession = Depends(get_session),
                                auth: AuthContext = Depends(get_auth)):
    auth.require("procurement.create")
    request = (await session.execute(select(ProcurementRequest).where(
        ProcurementRequest.id == request_id,
        ProcurementRequest.organization_id == auth.organization_id))).scalars().first()
    if not request:
        raise NotFound("Заявка на закупку не найдена")
    if body.status not in ("REQUESTED", "RECEIVED"):
        raise ValidationFailed("Допустимые статусы предложения: REQUESTED, RECEIVED")
    supplier = (await session.execute(select(Supplier).where(
        Supplier.id == body.supplier_id,
        Supplier.organization_id == auth.organization_id))).scalars().first()
    if not supplier:
        raise NotFound("Поставщик не найден")
    # Позиции заявки — для привязки equipment_id и честной проверки покрытия (compare-suppliers).
    request_items = (await session.execute(select(ProcurementRequestItem).where(
        ProcurementRequestItem.procurement_request_id == request_id))).scalars().all()
    req_item_by_id = {i.id: i for i in request_items}
    quote = SupplierQuote(
        organization_id=auth.organization_id, supplier_id=body.supplier_id,
        procurement_request_id=request_id, number=body.number, status=body.status,
        valid_until=body.valid_until, currency=body.currency,
        total=0, delivery_days=body.delivery_days, payment_terms=body.payment_terms,
        warranty_months=body.warranty_months,
    )
    session.add(quote)
    await session.flush()
    total = 0.0
    for it in body.items:
        req_item = req_item_by_id.get(it.procurement_request_item_id) if it.procurement_request_item_id else None
        equipment_id = it.equipment_id or (req_item.equipment_id if req_item else None)
        if it.procurement_request_item_id and not req_item:
            raise ValidationFailed("Позиция заявки не найдена у этой заявки")
        session.add(SupplierQuoteItem(
            supplier_quote_id=quote.id, equipment_id=equipment_id,
            description=it.description, quantity=it.quantity,
            unit_price=it.unit_price, currency=body.currency,
            delivery_days=it.delivery_days, is_alternative=it.is_alternative,
            notes=it.notes,
        ))
        total += float(it.quantity or 0) * float(it.unit_price or 0)
    quote.total = total
    await audit_service.audit(session, entity_type="procurement_request", entity_id=request_id,
                              action="SUPPLIER_QUOTE_RECEIVED",
                              old_value=None,
                              new_value={"supplier_id": body.supplier_id, "total": total,
                                         "items": len(body.items), "status": body.status},
                              organization_id=auth.organization_id)
    await events.emit_event(session, event_type="SUPPLIER_QUOTE_RECEIVED", entity_type="procurement_request",
                            entity_id=request_id, payload={"supplier_id": body.supplier_id, "total": total},
                            organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": quote.id, "supplier_id": quote.supplier_id, "status": quote.status,
               "total": quote.total, "currency": quote.currency,
               "delivery_days": quote.delivery_days, "items": len(body.items)})


@router.get("/procurement-requests/{request_id}/compare-suppliers")
async def compare_suppliers(request_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Сравнительная таблица: не только «кто дешевле», но и соответствие/сроки (ТЗ 30 ч.2, 10.35)."""
    auth.require("procurement.read")
    quotes = (await session.execute(select(SupplierQuote).where(
        SupplierQuote.procurement_request_id == request_id,
        SupplierQuote.organization_id == auth.organization_id))).scalars().all()
    if not quotes:
        raise NotFound("Нет предложений поставщиков по заявке")
    items = (await session.execute(select(ProcurementRequestItem).where(
        ProcurementRequestItem.procurement_request_id == request_id))).scalars().all()
    required_by_equipment = {i.equipment_id: float(i.quantity or 0) for i in items if i.equipment_id}

    comparison = []
    cheapest = min(quotes, key=lambda q: float(q.total or 1e12))
    fastest = min(quotes, key=lambda q: q.delivery_days or 1e9)
    for q in quotes:
        quote_items = (await session.execute(select(SupplierQuoteItem).where(
            SupplierQuoteItem.supplier_quote_id == q.id))).scalars().all()
        covered = sum(float(qi.quantity or 0) for qi in quote_items if qi.equipment_id in required_by_equipment)
        required_total = sum(required_by_equipment.values()) or 1
        comparison.append({
            "supplier_quote_id": q.id, "supplier_id": q.supplier_id,
            "total": q.total, "delivery_days": q.delivery_days, "payment_terms": q.payment_terms,
            "warranty_months": q.warranty_months,
            "coverage_percent": round(100 * covered / required_total, 1),
            "is_cheapest": q.id == cheapest.id, "is_fastest": q.id == fastest.id,
        })
    return ok(comparison)


@router.get("/projects/{project_id}/demand")
async def project_demand(project_id: str, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Покрытие потребности (P0-5): REQUIRED → STOCK/RESERVED → ORDERED → CONFIRMED →
    EXPECTED → RECEIVED → GAP + row_status (COVERED/PARTIAL/OPEN/RISK) + риск остановки
    + источники каждого числа (drill-down).

    Backward compatibility: прежние поля required/stock/reserved/available/ordered/
    net_need сохранены с прежней семантикой; новые — только добавлены.
    Чистый расчёт без побочных эффектов (Issues синхронизирует POST /recalculate).
    """
    auth.require("procurement.read")
    project = (await session.execute(select(Project).where(
        Project.id == project_id, Project.organization_id == auth.organization_id))).scalars().first()
    if not project:
        raise NotFound("Проект не найден")
    from app.services.demand_service import build_demand_coverage

    rows = await build_demand_coverage(session, project_id=project_id,
                                       organization_id=auth.organization_id)
    return ok(rows)


@router.post("/projects/{project_id}/demand/recalculate")
async def project_demand_recalculate(project_id: str,
                                     session: AsyncSession = Depends(get_session),
                                     auth: AuthContext = Depends(get_auth)):
    """Пересчёт Demand + синхронизация жизненного цикла проблем (P0-5, ТЗ 9.47+).

    Право: procurement.recalc (GAP-016) — отдельное право на мутирующий пересчёт;
    ранее выполнялся под procurement.read (read-only мог менять данные).
    Событийный путь: та же логика выполняется воркером (job DEMAND_RECALC) при
    приёмке поставок/смене статусов заказов — app/events/demand_recalc.py +
    app/workers/handlers/demand.py; этот эндпоинт остаётся ручным пересчётом.

    Полный lifecycle (зафиксирован, см. demand_service):
      GAP > 0            → авто-Issue SUPPLY_SHORTAGE открыт (дедуп по fingerprint,
                           occurrence_count++ с audit; снимки обновляются);
      GAP уменьшился     → Issue обновляется актуальным состоянием;
      GAP = 0            → авто-Issue SUPPLY_SHORTAGE → RESOLVED (кто/когда видно:
                           resolution + resolved_at + audit source=DEMAND_COVERAGE);
                           запись, evidence и история сохраняются;
      ETA_AFTER_REQUIRED → SUPPLY_DELAY; флаг исчез → RESOLVED;
      недопоставка (Shortage аудита поставок) покрыта физически → CLOSED,
                           компенсирована в пути → PARTIALLY_CLOSED (см.
                           sync_shortage_lifecycle).

    Ручные Issues (source_type=USER) автоматикой не закрываются. Повторный
    пересчёт безопасен и не создаёт дублей; RESOLVED-запись дедупом не считается —
    возврат дефицита создаёт новый открытый Issue (GAP>0 обязан иметь активную
    проблему), прежний цикл остаётся в истории.
    """
    auth.require("procurement.recalc")
    project = (await session.execute(select(Project).where(
        Project.id == project_id, Project.organization_id == auth.organization_id))).scalars().first()
    if not project:
        raise NotFound("Проект не найден")
    from app.services.demand_service import (build_demand_coverage, sync_demand_issues,
                                             sync_shortage_lifecycle)

    rows = await build_demand_coverage(session, project_id=project_id,
                                       organization_id=auth.organization_id)
    sync = await sync_demand_issues(session, organization_id=auth.organization_id,
                                    project_id=project_id, rows=rows)
    shortages_sync = await sync_shortage_lifecycle(session, project_id=project_id, rows=rows)
    # Пересборка строк ПОСЛЕ синхронизаций: закрытие недопоставок меняет статусы/
    # риск-флаги — ответ пересчёта отражает уже синхронизированное состояние
    # (решения приняты по фактическому состоянию, строки показаны пост-фактум).
    rows = await build_demand_coverage(session, project_id=project_id,
                                       organization_id=auth.organization_id)
    await session.commit()
    return ok({"rows": rows, "issues": sync, "shortages": shortages_sync})


@router.post("/purchase-orders/{order_id}/transition")
async def purchase_order_transition(order_id: str, payload: dict,
                                    session: AsyncSession = Depends(get_session),
                                    auth: AuthContext = Depends(get_auth)):
    """Легальный переход статуса заказа по статус-машине PURCHASE_ORDER (P0-5).

    Ранее SENT → CONFIRMED («Подтверждено поставщиком») не имел легального
    эндпоинта — подтверждение было достижимо только generic PATCH (известный
    P0-8 CONFLICT). Эндпоинт аддитивный: поведение PATCH не изменено.
    """
    auth.require("procurement.update")
    po = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.id == order_id, PurchaseOrder.organization_id == auth.organization_id))).scalars().first()
    if not po:
        raise NotFound("Заказ не найден")
    from app.domain import workflows

    to_status = str(payload.get("to_status") or "")
    workflows.assert_transition("PURCHASE_ORDER", po.status, to_status)
    requirements = workflows.transition_requirements("PURCHASE_ORDER", po.status, to_status)
    if requirements.get("permission"):
        auth.require(requirements["permission"])
    old = po.status
    po.status = to_status
    # ФИНАНСОВЫЙ КАНОН: COMMITTED COST синхронен статусу/сумме заказа —
    # CANCELLED (и возврат в черновик) снимает производное обязательство,
    # исполнение (SENT/CONFIRMED/...) — создаёт/обновляет его.
    from app.services import finance_service

    await finance_service.sync_po_committed_cost(session, po)
    await events.emit_event(session, event_type="PURCHASE_ORDER_STATUS_CHANGED",
                            entity_type="purchase_order", entity_id=po.id,
                            payload={"from": old, "to": to_status, "number": po.number},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="purchase_order", entity_id=po.id,
                              action="TRANSITION", old_value={"status": old},
                              new_value={"status": to_status},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": po.id, "status": po.status})


@router.get("/procurement-rules/supplier-quotes/status")
async def supplier_quote_rules_status(session: AsyncSession = Depends(get_session),
                                      auth: AuthContext = Depends(get_auth)):
    """W2-3 (roadmap C-5): честное состояние закупочных правил организации (GET /procurement-rules/supplier-quotes/status).

    Пока правила не настроены (state=NOT_CONFIGURED/DISABLED/INVALID) —
    правила НЕАКТИВНЫ: процесс закупок не блокируется, находки не создаются.
    Порог ценовой аномалии — значение владельца (per-org); дефолт не выдумывается
    (прецедент W2-2/GAP-001). Изменение конфигурации — PATCH /admin/orgs
    (право admin.settings), ключ Organization.settings["procurement_rules"].
    """
    from app.services import procurement_rules_service

    auth.require("procurement.read")
    cfg = await procurement_rules_service.load_config(session, auth.organization_id)
    return ok({
        "setting_key": procurement_rules_service.SETTING_KEY,
        "state": cfg["state"],
        "valid": cfg["valid"],
        "enabled": cfg["enabled"],
        "price_anomaly_percent": cfg["price_anomaly_percent"],
        "expired_rule_active": bool(cfg["state"] == "VALID" and cfg["expired_rule_active"]),
        "price_anomaly_rule_active": bool(cfg["state"] == "VALID" and cfg["price_anomaly_rule_active"]),
        "problems": cfg.get("problems"),
        "rules": [
            {"id": r["id"], "name": r["name"], "defined": True}
            for r in procurement_rules_service.procurement_rules(cfg.get("price_anomaly_percent"))
        ] if cfg["state"] == "VALID" else [],
        "note": "Правила закупок активны только при явной настройке организации; "
                "отсутствие настройки ≠ нулевой порог (безопасный дефолт W2-2)",
    })


class SupplierQuoteItemIn(BaseModel):
    equipment_id: str | None = None
    description: str
    quantity: float = 1
    unit_price: float = 0
    currency: str = "RUB"
    delivery_days: int | None = None
    is_alternative: bool = False
    notes: str | None = None


@router.post("/supplier-quotes/{quote_id}/items")
async def add_supplier_quote_item(quote_id: str, payload: SupplierQuoteItemIn,
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """Позиция КП поставщика (REQ-061: сравнение КП по позициям — база закупочных
    правил C-5: ценовая аномалия считается по позициям с привязанным оборудованием).

    W2-3: у позиций КП не было API создания (GAP-020: процесс supplier-quotes
    почти не exercised) — адресное расширение без изменения существующих контрактов.
    КП должно принадлежать организации; статус REQUESTED/RECEIVED/COMPARING
    (принятое/отклонённое/истёкшее КП не редактируется по позициям).
    """
    from app.models.procurement import SupplierQuoteItem

    auth.require("procurement.update")
    quote = (await session.execute(select(SupplierQuote).where(
        SupplierQuote.id == quote_id,
        SupplierQuote.organization_id == auth.organization_id))).scalars().first()
    if not quote:
        raise NotFound("КП поставщика не найдено")
    if (quote.status or "") not in ("REQUESTED", "RECEIVED", "COMPARING"):
        raise ValidationFailed(
            f"Позиции КП в статусе {quote.status} не редактируются "
            "(принятое/отклонённое/истёкшее КП фиксируется как есть)")
    # W14-4 (R-09-086, ТЗ 9.94): сервисная валидация зеркалит CHECK-констрейнты
    # ck_supplier_quote_items_* — честный 422 вместо 500 БД.
    if payload.quantity <= 0:
        raise ValidationFailed("Количество позиции КП должно быть больше нуля")
    if payload.unit_price < 0:
        raise ValidationFailed("Цена позиции КП не может быть отрицательной")
    if payload.equipment_id:
        eq = (await session.execute(select(Equipment).where(
            Equipment.id == payload.equipment_id,
            Equipment.organization_id == auth.organization_id))).scalars().first()
        if not eq:
            raise NotFound("Оборудование не найдено")
    item = SupplierQuoteItem(
        supplier_quote_id=quote_id, equipment_id=payload.equipment_id,
        description=payload.description, quantity=payload.quantity,
        unit_price=payload.unit_price, currency=payload.currency,
        delivery_days=payload.delivery_days, is_alternative=payload.is_alternative,
        notes=payload.notes)
    session.add(item)
    await session.flush()
    await audit_service.audit(session, entity_type="supplier_quote", entity_id=quote_id,
                              action="ADD_ITEM", new_value={"item_id": item.id,
                                                            "equipment_id": payload.equipment_id,
                                                            "unit_price": payload.unit_price},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": item.id, "supplier_quote_id": quote_id, "equipment_id": item.equipment_id,
               "description": item.description, "quantity": float(item.quantity),
               "unit_price": float(item.unit_price), "currency": item.currency})
