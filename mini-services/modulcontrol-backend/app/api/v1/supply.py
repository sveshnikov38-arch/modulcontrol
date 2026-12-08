"""Supply API: приёмка поставки, аудит, недопоставки (ТЗ 5.31, 33-35 ч.2).

Roadmap §16 (приёмка и трассировка): результаты осмотра по позициям пишутся
сервером ТОЛЬКО через POST /deliveries/{id}/transition из INSPECTION; связь
позиции поставки со спецификацией наследует явный FK позиции заказа (без
эвристик), ручное сопоставление — отдельный эндпоинт с неизменяемым аудитом.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service, events
from app.core.context import AuthContext, get_auth
from app.core.db import get_session, utcnow, with_sqlite_locked_retry
from app.core.envelope import ok
from sqlalchemy.exc import IntegrityError

from app.core.errors import ConflictError, NotFound, ValidationFailed
from app.models.equipment import Equipment
from app.models.procurement import PurchaseOrder, PurchaseOrderItem
from app.models.supply import Delivery, DeliveryAudit, DeliveryItem, Shortage, StockItem, StockMovement, Warehouse

router = APIRouter()

# Терминальные статусы поставки (машина DELIVERY, domain/workflows.py): трассировка
# принятых объёмов заморожена — связи позиций не переписываются задним числом.
# W15-A1 (ТЗ 10.39, R-10-039): ACCEPTED_WITH_APPROVAL — терминальный статус
# согласованной приёмки замены (аддитивно).
DELIVERY_TERMINAL_STATUSES = ("ACCEPTED", "PARTIALLY_ACCEPTED", "REJECTED",
                              "ACCEPTED_WITH_APPROVAL")
# Статусы поставок, результат осмотра которых учитывается как факт приёмки
# (тот же контракт, что и в Demand Engine / финансовом каноне).
# W15-A1 (R-10-039): согласованная приёмка — тоже факт приёмки (товар принят):
# ACTUAL-затраты, LATE-lifecycle и Demand Coverage считают её наравне с ACCEPTED.
DELIVERY_ACCEPTED_STATUSES = ("ACCEPTED", "PARTIALLY_ACCEPTED", "ACCEPTED_WITH_APPROVAL")

# W1-FINAL-HARDENING (GAP-049, отчёт FINAL RELEASE BLOCKER CLOSURE 17.10 §5.5–5.6):
# маскироваться под обычный конфликт 409 имеет право ТОЛЬКО ожидаемое нарушение
# уникальности приёмки ux_delivery_items_delivery_po_item — иные IntegrityError
# (FK/CHECK/другие таблицы/другие индексы) пробрасываются как есть (неожиданная
# ошибка БД не должна выглядеть как штатный конфликт).
def _is_acceptance_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    msg = str(orig) if orig is not None else str(exc)
    return ("UNIQUE constraint failed" in msg
            and "delivery_items.delivery_id" in msg
            and "delivery_items.purchase_order_item_id" in msg)


class DeliveryItemIn(BaseModel):
    purchase_order_item_id: str | None = None
    equipment_id: str | None = None
    specification_item_id: str | None = None
    description: str = ""
    # P0 INTEGRITY HARDENING: количества приёмки неотрицательны — отрицательная
    # поставка не может «отмотать» received_quantity заказа назад (ТЗ 33 ч.2:
    # факт получения — неотрицательный учтённый объём)
    ordered_quantity: float = Field(default=0, ge=0)
    delivered_quantity: float = Field(default=0, ge=0)
    accepted_quantity: float | None = Field(default=None, ge=0)
    condition: str | None = None
    serial_numbers: list[str] | None = None
    source_document_ref: str | None = None  # позиция накладной для lineage (ТЗ 9.110)
    unit_price: float | None = None  # P0-6: фактическая цена из накладной (нет → PRICE_DEVIATION UNKNOWN)


class ReceiveDeliveryIn(BaseModel):
    delivery_date: str | None = None
    waybill_number: str | None = None
    items: list[DeliveryItemIn]
    # W13-2 складской контур: склад прихода принятых позиций (ТЗ 4.34, 55 ч.2).
    # Не задан → единственный склад org; если складов нет — приход не выполняется,
    # ответ честно это фиксирует (warehouse_note), поставка НЕ блокируется.
    warehouse_id: str | None = None


async def _resolve_inbound_warehouse(
    session: AsyncSession, auth: AuthContext, warehouse_id: str | None,
) -> tuple[Warehouse | None, str | None]:
    """Склад прихода: явный warehouse_id (org-проверка) → единственный склад org → None.

    Возвращаем (склад | None, причина | None). None без причины не бывает:
    система всегда объясняет, почему приход на склад не выполнен (честность ТЗ 2 ч.1).
    """
    if warehouse_id:
        wh = (await session.execute(select(Warehouse).where(
            Warehouse.id == warehouse_id, Warehouse.organization_id == auth.organization_id))).scalars().first()
        if not wh:
            raise NotFound("Склад не найден: warehouse_id недействителен")
        if wh.status != "ACTIVE":
            raise ValidationFailed(
                f"Склад «{wh.name}» неактивен (status={wh.status}): приход на неактивный склад запрещён")
        return wh, None
    warehouses = (await session.execute(select(Warehouse).where(
        Warehouse.organization_id == auth.organization_id, Warehouse.status == "ACTIVE")
        .order_by(Warehouse.created_at))).scalars().all()
    if len(warehouses) == 1:
        return warehouses[0], None
    if len(warehouses) == 0:
        return None, ("Приход на склад не выполнен: в организации нет активных складов. "
                      "Создайте склад (resources/warehouses) и укажите его при приёмке.")
    return None, (f"Приход на склад не выполнен: в организации {len(warehouses)} активных складов "
                  "и склад не указан явно — выбор за пользователем (не эвристика).")


async def _apply_stock_in(
    session: AsyncSession, *, auth: AuthContext, warehouse: Warehouse,
    equipment_id: str, quantity: float, delivery: Delivery,
) -> StockMovement:
    """Приход на склад: ensure StockItem (SAVEPOINT) + атомарный инкремент + движение IN.

    Инкремент выполняется ОДНИМ UPDATE на стороне БД (P0-паттерн: параллельные
    приёмки не теряют обновления). Создание строки остатка — в SAVEPOINT: гонка
    двух приёмок одного оборудования откатывает только savepoint (uq_stock_wh_eq),
    внешняя транзакция приёмки не затрагивается.
    """
    try:
        async with session.begin_nested():
            existing = (await session.execute(select(StockItem.id).where(
                StockItem.warehouse_id == warehouse.id,
                StockItem.equipment_id == equipment_id))).scalar()
            if existing is None:
                session.add(StockItem(
                    organization_id=auth.organization_id, warehouse_id=warehouse.id,
                    equipment_id=equipment_id, quantity=0, reserved_quantity=0))
                await session.flush()
    except IntegrityError:
        # Строка создана параллельной приёмкой — дальнейший инкремент её покроет.
        pass
    await session.execute(
        update(StockItem)
        .where(StockItem.warehouse_id == warehouse.id, StockItem.equipment_id == equipment_id)
        .values(quantity=func.coalesce(StockItem.quantity, 0) + quantity,
                updated_at=utcnow())
        .execution_options(synchronize_session=False))
    balance = float((await session.execute(select(StockItem.quantity).where(
        StockItem.warehouse_id == warehouse.id,
        StockItem.equipment_id == equipment_id))).scalar() or 0)
    movement = StockMovement(
        organization_id=auth.organization_id, stock_item_id=(await session.execute(
            select(StockItem.id).where(StockItem.warehouse_id == warehouse.id,
                                       StockItem.equipment_id == equipment_id))).scalar(),
        warehouse_id=warehouse.id, kind="IN", quantity=quantity, balance_after=balance,
        delivery_id=delivery.id, project_id=delivery.project_id,
        reason=f"Приёмка поставки {delivery.number}",
        created_by=auth.user_id)
    session.add(movement)
    await session.flush()
    return movement


async def _validate_spec_item_link(session: AsyncSession, auth: AuthContext,
                                   spec_item_id: str, delivery: Delivery,
                                   po_item: PurchaseOrderItem | None) -> None:
    """Валидация явной связи позиции поставки с позицией спецификации (roadmap §16).

    Правила сопоставления (без эвристик):
      - позиция спецификации должна существовать в ЭТОЙ организации (чужая org
        неотличима от несуществующей — существование не раскрывается);
      - позиция спецификации должна принадлежать проекту поставки (тот же
        проект — спецификация проекта, двойной учёт исключён);
      - если позиция заказа уже имеет подтверждённую связь, явная ссылка должна
        СОВПАДАТЬ с ней: противоречие → отказ (молчаливая перезапись запрещена).
    """
    from app.models.projects import Specification, SpecificationItem, SpecificationVersion

    spec_item = (await session.execute(select(SpecificationItem).where(
        SpecificationItem.id == spec_item_id,
        SpecificationItem.organization_id == auth.organization_id))).scalars().first()
    if not spec_item:
        raise ValidationFailed("Позиция спецификации не найдена: specification_item_id недействителен")
    spec_project = (await session.execute(
        select(Specification.project_id)
        .join(SpecificationVersion, SpecificationVersion.specification_id == Specification.id)
        .where(SpecificationVersion.id == spec_item.specification_version_id))).scalars().first()
    if spec_project and delivery.project_id and spec_project != delivery.project_id:
        raise ValidationFailed(
            "Позиция спецификации принадлежит другому проекту: связь поставки со "
            "спецификацией возможна только внутри проекта поставки",
            details={"specification_item_id": spec_item_id, "spec_project_id": spec_project,
                     "delivery_project_id": delivery.project_id})
    if po_item is not None and po_item.specification_item_id \
            and po_item.specification_item_id != spec_item_id:
        raise ValidationFailed(
            "Позиция заказа уже связана с другой позицией спецификации: явное "
            "противоречие не принимается — подтверждённая связь не перезаписывается "
            "молча (lineage SPEC → PO → DELIVERY)",
            details={"purchase_order_item_id": po_item.id,
                     "po_specification_item_id": po_item.specification_item_id,
                     "provided_specification_item_id": spec_item_id})


@router.post("/deliveries/{delivery_id}/receive")
async def receive_delivery(delivery_id: str, body: ReceiveDeliveryIn,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Регистрация фактического получения → DELIVERY_RECEIVED → автоаудит (ТЗ 5.31, 10.58).

    Lineage (roadmap §16): позиция поставки без явной ссылки наследует
    specification_item_id позиции заказа (явный FK цепочки SPEC → PO → DELIVERY;
    отсутствие связи остаётся неподтверждённым — ложный FK не создаётся).
    """
    auth.require("supply.update")
    delivery = (await session.execute(select(Delivery).where(
        Delivery.id == delivery_id, Delivery.organization_id == auth.organization_id))).scalars().first()
    if not delivery:
        raise NotFound("Поставка не найдена")
    # W1-FINAL-HARDENING: идентификатор фиксируется в локальной строке ДО любых
    # flush-точек: session.rollback() ПОЛНОСТЬЮ истекает объекты сессии, и обращение
    # delivery.id в обработчике конфликта запустило бы ленивую загрузку вне
    # greenlet-контекста (MissingGreenlet → 500 вместо 409) — латентный дефект
    # предсуществующего commit-обработчика, попутно закрыт тем же хоистингом.
    delivery_id_str = delivery.id
    if delivery.status in ("RECEIVED", "INSPECTION", "ACCEPTED", "PARTIALLY_ACCEPTED", "REJECTED"):
        raise ValidationFailed(f"Поставка уже принята (статус {delivery.status})")

    delivery.status = "RECEIVED"
    delivery.received_by = auth.user_id
    delivery.received_at = utcnow()
    if body.delivery_date:
        from datetime import date as date_cls

        delivery.delivery_date = date_cls.fromisoformat(body.delivery_date)
    if body.waybill_number:
        delivery.waybill_number = body.waybill_number

    # P0-6: изоляция — позиция поставки может ссылаться ТОЛЬКО на позицию заказа
    # ЭТОЙ поставки (иначе чужая позиция другого проекта/заказа легитимно выглядит
    # источником расхождения в аудите и цене). Доставка без заказа вообще не может
    # ссылаться на позиции заказов.
    po_items_by_id: dict[str, PurchaseOrderItem] = {}
    for item in body.items:
        if item.purchase_order_item_id:
            if not delivery.purchase_order_id:
                raise ValidationFailed(
                    "Поставка без заказа не может ссылаться на позиции заказа (purchase_order_item_id)")
            po_item = (await session.execute(select(PurchaseOrderItem).where(
                PurchaseOrderItem.id == item.purchase_order_item_id))).scalars().first()
            if not po_item:
                raise NotFound("Позиция заказа не найдена: purchase_order_item_id недействителен")
            if po_item.purchase_order_id != delivery.purchase_order_id:
                raise ValidationFailed(
                    "Позиция поставки принадлежит другому заказу: кросс-заказные/кросс-проектные "
                    "ссылки запрещены (изоляция аудита поставок, P0-6)",
                    details={"purchase_order_item_id": item.purchase_order_item_id,
                             "item_purchase_order_id": po_item.purchase_order_id,
                             "delivery_purchase_order_id": delivery.purchase_order_id})
            po_items_by_id[item.purchase_order_item_id] = po_item
        # Roadmap §16: явная ссылка на спецификацию валидируется (org/проект/противоречие);
        # наследование от позиции заказа выполняется ниже, при создании строки.
        if item.specification_item_id:
            await _validate_spec_item_link(
                session, auth, item.specification_item_id, delivery,
                po_items_by_id.get(item.purchase_order_item_id or ""))

    for item in body.items:
        po_item = po_items_by_id.get(item.purchase_order_item_id or "")
        # Lineage: явный FK позиции заказа — основание связи; без явной ссылки и
        # без связи у позиции заказа связь остаётся неподтверждённой (None).
        spec_item_id = item.specification_item_id or (po_item.specification_item_id if po_item else None)
        session.add(DeliveryItem(
            delivery_id=delivery.id, purchase_order_item_id=item.purchase_order_item_id,
            equipment_id=item.equipment_id, specification_item_id=spec_item_id,
            description=item.description, ordered_quantity=item.ordered_quantity,
            delivered_quantity=item.delivered_quantity,
            accepted_quantity=item.accepted_quantity if item.accepted_quantity is not None else item.delivered_quantity,
            condition=item.condition, serial_numbers=item.serial_numbers,
            source_document_ref=item.source_document_ref, unit_price=item.unit_price,
        ))
        # W1-FINAL-HARDENING (GAP-049, DEF-027): pending INSERT материализуется
        # ЯВНЫМ flush ДО атомарного инкремента received_quantity. Раньше первый
        # flush выполнялся неявным autoflush'ем на UPDATE-инкременте ВНЕ
        # try/except, покрывавшего только commit(), — проигравший в гонке
        # приёмок получал 500 вместо 409. Теперь нарушение UNIQUE детектируется
        # здесь: полный откат проигравшей транзакции + детерминированный 409
        # (ConflictError, DELIVERY_DUPLICATE_ITEM). Семантика записи не менялась:
        # те же INSERT/UPDATE в одной транзакции с одним commit на операцию;
        # обработчик на commit() сохранён как второй рубеж (defense-in-depth).
        try:
            await session.flush()
        except IntegrityError as exc:
            await session.rollback()
            if _is_acceptance_unique_violation(exc):
                raise ConflictError(
                    "Позиция приёмки уже зарегистрирована параллельной операцией "
                    "(UNIQUE delivery_id+purchase_order_item_id); обновите состояние поставки "
                    "и повторите чтение перед новым приёмом",
                    details={"delivery_id": delivery_id_str, "code_hint": "DELIVERY_DUPLICATE_ITEM"},
                ) from exc
            raise
        # Обновляем received_quantity в позиции заказа: АТОМНЫЙ инкремент на стороне
        # БД (P0 INTEGRITY HARDENING: read-modify-write двух параллельных приёмок
        # терял обновления — инкремент выполняется одним UPDATE)
        if po_item:
            await session.execute(
                update(PurchaseOrderItem)
                .where(PurchaseOrderItem.id == po_item.id)
                .values(received_quantity=func.coalesce(PurchaseOrderItem.received_quantity, 0)
                        + item.delivered_quantity)
                .execution_options(synchronize_session=False))

    # W13-2 складской контур (ТЗ 4.34, 55 ч.2, 12.25 Warehouse Truth): принятые
    # позиции с equipment_id приходуются на склад движением IN (append-only
    # ledger). Приход не блокирует приёмку: если склад не определён (не указан
    # и складов не ровно один) — приёмка проходит, ответ честно фиксирует причину.
    # Финансы НЕ затрагиваются: ACTUAL-затрата материала уже создаётся
    # finance_service по приёмке (source_type=DELIVERY) — вторая проводка
    # задвоила бы себестоимость (двойной учёт запрещён).
    warehouse_note: str | None = None
    stock_in_count = 0
    warehouse, wh_note = await _resolve_inbound_warehouse(session, auth, body.warehouse_id)
    warehouse_note = wh_note
    if warehouse is not None:
        for item in body.items:
            accepted = item.accepted_quantity if item.accepted_quantity is not None else item.delivered_quantity
            if item.equipment_id and accepted and float(accepted) > 0:
                await _apply_stock_in(
                    session, auth=auth, warehouse=warehouse,
                    equipment_id=item.equipment_id, quantity=float(accepted),
                    delivery=delivery)
                stock_in_count += 1

    # Авто-статус заказа — ТОЛЬКО через статус-машину PURCHASE_ORDER (P0 INTEGRITY
    # HARDENING, 15.10.2026; ТЗ 10.36 — линейная машина SENT→CONFIRMED→
    # PARTIALLY_RECEIVED→RECEIVED→CLOSED). Приёмка больше не «перепрыгивает»
    # подтверждение поставщика (SENT→RECEIVED/PARTIALLY_RECEIVED — был прямой
    # обход машины) и не принимает поставки по закрытым/отменённым заказам.
    if delivery.purchase_order_id:
        from app.domain import workflows as _workflows

        po = (await session.execute(select(PurchaseOrder).where(
            PurchaseOrder.id == delivery.purchase_order_id,
            PurchaseOrder.organization_id == auth.organization_id))).scalars().first()
        if not po:
            raise NotFound("Заказ поставки не найден")
        if po.status not in ("CONFIRMED", "PARTIALLY_RECEIVED", "RECEIVED"):
            raise ValidationFailed(
                f"Приёмка по заказу {po.number} в статусе {po.status} невозможна: "
                "заказ должен быть подтверждён поставщиком (SENT → CONFIRMED); "
                "закрытые и отменённые заказы поставки не принимают")
        po_items_all = (await session.execute(select(PurchaseOrderItem).where(
            PurchaseOrderItem.purchase_order_id == delivery.purchase_order_id)
            .execution_options(populate_existing=True))).scalars().all()
        fully_received = bool(po_items_all) and all(
            float(p.received_quantity or 0) >= float(p.quantity or 0) for p in po_items_all)
        target = "RECEIVED" if fully_received else "PARTIALLY_RECEIVED"
        if po.status != target:
            # легальные авто-переходы: CONFIRMED→PARTIALLY_RECEIVED/RECEIVED,
            # PARTIALLY_RECEIVED→RECEIVED; rest affirmatively запрещены машиной
            _workflows.assert_transition("PURCHASE_ORDER", po.status, target)
            old_po_status = po.status
            po.status = target
            from app.services import finance_service as _finance

            await _finance.sync_po_committed_cost(session, po)
            await events.emit_event(session, event_type="PURCHASE_ORDER_STATUS_CHANGED",
                                    entity_type="purchase_order", entity_id=po.id,
                                    payload={"from": old_po_status, "to": target,
                                             "via": "receive", "delivery_id": delivery.id},
                                    organization_id=auth.organization_id)
            await audit_service.audit(session, entity_type="purchase_order", entity_id=po.id,
                                      action="TRANSITION", old_value={"status": old_po_status},
                                      new_value={"status": target, "via": "receive"},
                                      organization_id=auth.organization_id)

    await events.emit_event(session, event_type="DELIVERY_RECEIVED", entity_type="delivery",
                            entity_id=delivery.id, payload={"items": len(body.items)},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="delivery", entity_id=delivery.id, action="RECEIVE",
                              new_value={"items": len(body.items)}, organization_id=auth.organization_id)
    await session.flush()

    # Автоматический аудит ORDERED vs DELIVERED vs SPECIFICATION (детерминированный, ТЗ 10.58).
    # P0 INTEGRITY HARDENING: ОДИН commit на операцию — приёмка, позиции, статус
    # заказа, аудит и delivery-auditing фиксируются атомарно (частичная фиксация
    # двумя фазами создавала рассинхрон при отказе между commit'ами).
    from app.services.delivery_audit_service import audit_delivery

    await audit_delivery(session, delivery)
    # W1-5/GAP-049 (DEF-027): уникальность (delivery_id, purchase_order_item_id)
    # гарантирует БД (ux_delivery_items_delivery_po_item). Гонка двух параллельных
    # receive → у проигравшей транзакции IntegrityError → 409 вместо дубля позиции;
    # атомарный инкремент received_quantity не тронут (P0-F3).
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError(
            "Позиция приёмки уже зарегистрирована параллельной операцией "
            "(UNIQUE delivery_id+purchase_order_item_id); обновите состояние поставки "
            "и повторите чтение перед новым приёмом",
            details={"delivery_id": delivery_id_str, "code_hint": "DELIVERY_DUPLICATE_ITEM"},
        ) from exc
    return ok({"id": delivery_id_str, "status": delivery.status,
               "stock_movements": stock_in_count,
               "warehouse": {"id": warehouse.id, "name": warehouse.name} if warehouse else None,
               "warehouse_note": warehouse_note})


def _parse_inspection_items(delivery: Delivery, items_by_id: dict[str, DeliveryItem],
                            payload: dict) -> list[tuple[DeliveryItem, float, float, str | None]]:
    """Разбор и серверная валидация результатов осмотра по позициям (roadmap §16).

    Возвращает кортежи (позиция, принято, отклонено, состояние). Нарушения → 422:
      - позиция не принадлежит этой поставке (валидация связанных строк);
      - отрицательные количества;
      - принято + отклонено > поставлено (факт не выдумывается).
    """
    raw_items = payload.get("items")
    if raw_items is None:
        return []
    if not isinstance(raw_items, list):
        raise ValidationFailed("items должен быть списком результатов осмотра по позициям")
    parsed: list[tuple[DeliveryItem, float, float, str | None]] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            raise ValidationFailed("Результат осмотра должен быть объектом {delivery_item_id, "
                                   "accepted_quantity, rejected_quantity, condition}")
        item_id = str(raw.get("delivery_item_id") or "")
        item = items_by_id.get(item_id)
        if item is None:
            raise ValidationFailed(
                "Позиция результата осмотра не принадлежит этой поставке: "
                "результаты принимаются только по позициям самой поставки",
                details={"delivery_item_id": item_id})
        try:
            accepted = float(raw.get("accepted_quantity", item.accepted_quantity or 0))
            rejected = float(raw.get("rejected_quantity", item.rejected_quantity or 0))
        except (TypeError, ValueError):
            raise ValidationFailed("Количество должно быть числом")
        condition = raw.get("condition")
        if condition is not None and not isinstance(condition, str):
            raise ValidationFailed("condition должен быть строкой (OK | DAMAGED | REPLACED | DEVIATION)")
        if accepted < 0 or rejected < 0:
            raise ValidationFailed("Принятое и отклонённое количество не могут быть отрицательными")
        if accepted + rejected > float(item.delivered_quantity or 0) + 1e-9:
            raise ValidationFailed(
                "Принято + отклонено не может превышать поставленное по позиции: "
                f"поставлено {float(item.delivered_quantity or 0):g}, "
                f"принято {accepted:g} + отклонено {rejected:g}",
                details={"delivery_item_id": item_id,
                         "delivered_quantity": float(item.delivered_quantity or 0),
                         "accepted_quantity": accepted, "rejected_quantity": rejected})
        parsed.append((item, accepted, rejected, condition))
    return parsed


def _apply_inspection_results(parsed: list[tuple[DeliveryItem, float, float, str | None]]) -> None:
    """Применение проверенных результатов осмотра к позициям (факт приёмки)."""
    for item, accepted, rejected, condition in parsed:
        item.accepted_quantity = accepted
        item.rejected_quantity = rejected
        if condition:
            item.condition = condition


def _full_acceptance(items: list[DeliveryItem]) -> bool:
    """Все позиции приняты полностью (принято = поставлено, отклонений нет)."""
    return all(float(i.accepted_quantity or 0) >= float(i.delivered_quantity or 0) - 1e-9
               and float(i.rejected_quantity or 0) <= 1e-9 for i in items)


def _full_rejection(items: list[DeliveryItem]) -> bool:
    """Все позиции отклонены (принято 0, отклонено = поставлено)."""
    return all(float(i.accepted_quantity or 0) <= 1e-9
               and float(i.rejected_quantity or 0) >= float(i.delivered_quantity or 0) - 1e-9
               for i in items)


@router.post("/deliveries/{delivery_id}/transition")
async def delivery_transition(delivery_id: str, payload: dict,
                              session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Легальный переход статуса поставки по статус-машине DELIVERY (P0-5, roadmap §16).

    Единственный путь приёмки (generic PATCH статуса → 409 ENDPOINT_ONLY):
      EXPECTED → IN_TRANSIT → (POST /receive) → RECEIVED → INSPECTION →
      ACCEPTED | PARTIALLY_ACCEPTED | REJECTED (терминальные).

    Результаты осмотра по позициям (roadmap §16):
      - optional items: [{delivery_item_id, accepted_quantity, rejected_quantity,
        condition?}] — ТОЛЬКО для переходов из INSPECTION в терминальный статус;
      - серверная валидация: позиция принадлежит поставке, количества
        неотрицательны, принято + отклонено ≤ поставлено;
      - ACCEPTED требует полной приёмки всех позиций (отклонение хотя бы одной
        позиции не позволяет принять всю поставку — подсказка PARTIALLY_ACCEPTED);
        это защита «отдельная позиция отклонена ≠ вся поставка принята»;
      - PARTIALLY_ACCEPTED: без результатов осмотра сохраняются количества,
        зафиксированные при приёмке (частичная поставка, принятая по факту —
        существующий контракт); полный комплект с отклонениями запрещён —
        подсказка REJECTED (всё отклонено);
      - REJECTED отклоняет всю поставку: принято = 0, отклонено = поставленному
        (результаты по позициям применить нельзя — только согласиться);
      - отклонение позиций требует основания (reason) — фиксируется в
        неизменяемом аудите вместе с автором и результатами по позициям.

    Повторное применение невозможно: терминальные статусы не имеют исходящих
    переходов в машине DELIVERY → повтор → 422 WORKFLOW_ERROR.
    """
    auth.require("supply.update")
    delivery = (await session.execute(select(Delivery).where(
        Delivery.id == delivery_id, Delivery.organization_id == auth.organization_id))).scalars().first()
    if not delivery:
        raise NotFound("Поставка не найдена")
    from app.domain import workflows

    to_status = str(payload.get("to_status") or "")
    workflows.assert_transition("DELIVERY", delivery.status, to_status)
    old = delivery.status

    reason = payload.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise ValidationFailed("reason должен быть строкой (основание приёмки/отклонения)")
    reason = (reason or "").strip() or None

    items = (await session.execute(select(DeliveryItem).where(
        DeliveryItem.delivery_id == delivery.id))).scalars().all()
    items_by_id = {i.id: i for i in items}
    # W15-A1 (R-10-039): BLOCKED из INSPECTION — тоже переход осмотра (результаты
    # по позициям принимаются, основание блокировки обязательно); приёмка по
    # согласованию (ACCEPTED_WITH_APPROVAL) идёт из BLOCKED без новых результатов.
    inspection_transition = old == "INSPECTION" and (to_status in DELIVERY_TERMINAL_STATUSES
                                                     or to_status == "BLOCKED")
    if payload.get("items") is not None and not inspection_transition:
        raise ValidationFailed(
            "Результаты осмотра по позициям принимаются только при переходе из "
            "INSPECTION в терминальный статус (ACCEPTED / PARTIALLY_ACCEPTED / REJECTED) "
            "или BLOCKED (ТЗ 10.39)",
            details={"current_state": old, "requested_state": to_status})
    parsed = _parse_inspection_items(delivery, items_by_id, payload) if inspection_transition else []

    # W15-A1 (R-10-039): BLOCKED — расхождение осмотра блокирует приёмку; основание
    # обязательно (аудит должен объяснять, что именно заблокировано)
    if to_status == "BLOCKED" and not reason:
        raise ValidationFailed(
            "Блокировка приёмки (BLOCKED) требует основания: укажите reason "
            "(расхождение фиксируется в неизменяемом аудите, ТЗ 10.39)")
    # W15-A1 (R-10-039): ACCEPTED_WITH_APPROVAL — приёмка СОГЛАСОВАННОЙ замены:
    # доказательство — approved EquipmentAlternative по оборудованию позиций
    # поставки (approved=True); без доказательства 422 (подмена не «по честному слову»)
    if to_status == "ACCEPTED_WITH_APPROVAL":
        if not reason:
            raise ValidationFailed(
                "Приёмка по согласованию (ACCEPTED_WITH_APPROVAL) требует основания: "
                "укажите reason со ссылкой на согласование замены (ТЗ 10.39)")
        from app.models.equipment import EquipmentAlternative

        item_equipment_ids = {i.equipment_id for i in items if i.equipment_id}
        approved_alt = None
        if item_equipment_ids:
            approved_alt = (await session.execute(
                select(EquipmentAlternative.id).where(
                    EquipmentAlternative.approved.is_(True),
                    EquipmentAlternative.source_equipment_id.in_(item_equipment_ids)).limit(1)
            )).scalars().first()
        if approved_alt is None:
            raise ValidationFailed(
                "ACCEPTED_WITH_APPROVAL требует согласованной замены: нет approved "
                "EquipmentAlternative по оборудованию позиций поставки — согласуйте "
                "замену (change request / альтернативу) или используйте REJECTED",
                details={"hint": "approved substitution обязательна (ТЗ 10.39)"})
        payload = dict(payload or {})
        payload["approved_substitution"] = {"alternative_id": approved_alt,
                                            "via": "supply.transition"}

    if to_status == "REJECTED":
        # Вся поставка отклонена: принято 0, отклонено = поставленному. Результаты
        # по позициям, если переданы, должны согласовываться с полным отклонением.
        for item, accepted, rejected, _cond in parsed:
            if accepted > 1e-9 or rejected < float(item.delivered_quantity or 0) - 1e-9:
                raise ValidationFailed(
                    "Полное отклонение поставки не согласуется с результатами осмотра: "
                    "REJECTED означает, что ни одна единица не принята "
                    "(принято = 0, отклонено = поставленному); частичный результат — "
                    "это PARTIALLY_ACCEPTED",
                    details={"delivery_item_id": item.id, "accepted_quantity": accepted,
                             "rejected_quantity": rejected})
        _apply_inspection_results([(i, 0.0, float(i.delivered_quantity or 0), None) for i in items])
    elif to_status == "ACCEPTED":
        _apply_inspection_results(parsed)
        if not _full_acceptance(items):
            raise ValidationFailed(
                "Полная приёмка (ACCEPTED) требует, чтобы каждая позиция была принята "
                "полностью (принято = поставлено, отклонений нет). Есть отклонённые или "
                "непроверенные позиции — используйте PARTIALLY_ACCEPTED с результатами "
                "осмотра по позициям",
                details={"delivery_item_id": next(
                    (i.id for i in items
                     if float(i.accepted_quantity or 0) < float(i.delivered_quantity or 0) - 1e-9
                     or float(i.rejected_quantity or 0) > 1e-9), None)})
    elif to_status == "PARTIALLY_ACCEPTED":
        _apply_inspection_results(parsed)
        if _full_rejection(items):
            raise ValidationFailed(
                "Все позиции отклонены — это REJECTED, а не PARTIALLY_ACCEPTED "
                "(основание отклонения обязательно)",
                details={"hint": "REJECTED"})
    elif to_status == "BLOCKED":
        # W15-A1 (R-10-039): результаты осмотра фиксируются как факт (принято/
        # отклонено), приёмка заблокирована до урегулирования расхождения;
        # полный запрет/полная приёмка не проверяются — блокировка фиксирует состояние.
        _apply_inspection_results(parsed)

    any_rejected = any(float(i.rejected_quantity or 0) > 1e-9 for i in items)
    if any_rejected and not reason:
        raise ValidationFailed(
            "Отклонение количества требует основания: укажите reason (основание "
            "фиксируется в неизменяемом аудите приёмки)",
            details={"hint": "reason обязателен при rejected_quantity > 0"})

    delivery.status = to_status
    # P0-6 lifecycle: LATE_DELIVERY закрывается, когда фактическая поставка получена
    # (ACCEPTED/PARTIALLY_ACCEPTED); факт нарушения остаётся в истории (Issue RESOLVED
    # с resolution/resolved_at/audit). Только системные авто-Issue аудита.
    if to_status in DELIVERY_ACCEPTED_STATUSES:
        from app.services.delivery_audit_service import resolve_late_delivery_issues

        await resolve_late_delivery_issues(session, delivery)
        # P1-4: принятая поставка → ACTUAL COST (идемпотентно, авторитетный источник — Cost;
        # считаются только фактически принятые количества)
        from app.services import finance_service

        await finance_service.upsert_delivery_actual_costs(session, delivery)
    await events.emit_event(session, event_type="DELIVERY_STATUS_CHANGED",
                            entity_type="delivery", entity_id=delivery.id,
                            payload={"from": old, "to": to_status, "number": delivery.number,
                                     **({"reason": reason} if reason else {})},
                            organization_id=auth.organization_id)
    audit_new: dict = {"status": to_status}
    if reason:
        audit_new["reason"] = reason
    # W15-A1 (R-10-039): след согласованной замены — в неизменяемом аудите перехода
    if isinstance(payload, dict) and payload.get("approved_substitution"):
        audit_new["approved_substitution"] = payload["approved_substitution"]
    if inspection_transition:
        audit_new["items"] = [{"delivery_item_id": i.id,
                               "accepted_quantity": float(i.accepted_quantity or 0),
                               "rejected_quantity": float(i.rejected_quantity or 0)}
                              for i in items]
    await audit_service.audit(session, entity_type="delivery", entity_id=delivery.id,
                              action="TRANSITION", old_value={"status": old},
                              new_value=audit_new,
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": delivery.id, "status": delivery.status})


class DeliveryStockInIn(BaseModel):
    """Явное оприходование принятой поставки на склад (регрессия W13-7 D-8).

    Кейс: при приёмке склад не был определён (в организации не было ни одного
    склада) — приёмка прошла честно, приход не выполнен (см. warehouse_note).
    Склад создан позже. Этот эндпоинт выполняет отложенный приход ИДЕМПОТЕНТНО:
    движение IN создаётся только для позиций, по которым движения по этой
    поставке ещё нет (ключ delivery_id). Двойной приход исключён по построению;
    финансы не трогаются (ACTUAL-затрата уже существует от приёмки).
    """
    warehouse_id: str | None = None


@router.post("/deliveries/{delivery_id}/stock-in")
async def delivery_stock_in(delivery_id: str, body: DeliveryStockInIn,
                            session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    auth.require("supply.update")

    async def _do() -> dict:
        delivery = (await session.execute(select(Delivery).where(
            Delivery.id == delivery_id,
            Delivery.organization_id == auth.organization_id))).scalars().first()
        if not delivery:
            raise NotFound("Поставка не найдена")
        if delivery.status not in ("ACCEPTED", "PARTIALLY_ACCEPTED"):
            raise ValidationFailed(
                f"Оприходование возможно только по принятой поставке (статус {delivery.status}); "
                "приход выполняется автоматически в точке приёмки, если склад был определён")
        warehouse, wh_note = await _resolve_inbound_warehouse(session, auth, body.warehouse_id)
        if warehouse is None:
            raise ValidationFailed(wh_note or "Склад прихода не определён: укажите warehouse_id")
        items = (await session.execute(select(DeliveryItem).where(
            DeliveryItem.delivery_id == delivery.id))).scalars().all()
        # Фикс W13-7 D-SI-500 (регрессия автоматизированного E2E, шаг 11): повторное
        # оприходование падало 500 — битый подзапрос `select(StockItem).where(
        # select(StockItem.organization_id) == ...)` и мёртвый placeholder-блок
        # дедупликации. Идемпотентность обеспечивает per-item `prior`-проверка ниже:
        # движение IN по этой поставке и этому оборудованию не создаётся дважды.
        created = 0
        for item in items:
            accepted = float(item.accepted_quantity or 0)
            if not item.equipment_id or accepted <= 0:
                continue
            # Идемпотентность: было ли движение IN по этой поставке для этого оборудования?
            prior = (await session.execute(select(StockMovement.id).where(
                StockMovement.delivery_id == delivery.id, StockMovement.kind == "IN",
                StockMovement.stock_item_id.in_(select(StockItem.id).where(
                    StockItem.equipment_id == item.equipment_id))))).scalar()
            if prior:
                continue
            await _apply_stock_in(session, auth=auth, warehouse=warehouse,
                                  equipment_id=item.equipment_id, quantity=accepted,
                                  delivery=delivery)
            created += 1
        await session.commit()
        return ok({"delivery_id": delivery.id, "warehouse_id": warehouse.id,
                   "movements_created": created, "note": wh_note})

    # D-SI-500 (W16 приёмка, регресс-проба w16_dsi500_stock_in_retry): конкурентная
    # запись (HTTP + воркер) вызывает snapshot-upgrade гонку SQLITE_BUSY_SNAPSHOT,
    # которую busy_timeout не покрывает → 500 «database is locked». Операция
    # идемпотентна (per-item prior-проверка выше) — retry всей транзакции безопасен.
    return await with_sqlite_locked_retry(session, _do)


@router.get("/deliveries/{delivery_id}/items")
async def delivery_items(delivery_id: str, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Позиции поставки с результатами осмотра и доказуемыми связями (read-only, roadmap §16).

    Для каждой позиции: заказано/поставлено/принято/отклонено/состояние, связь с
    позицией заказа и СПОСОБ установления связи со спецификацией:
      PO_LINE      — унаследована от явного FK позиции заказа (цепочка SPEC → PO → DELIVERY);
      EXPLICIT     — указана явно (при регистрации / ручным сопоставлением), у позиции
                     заказа своей связи нет;
      MANUAL       — отличается от связи позиции заказа (ручное сопоставление);
      UNCONFIRMED  — связь не установлена (честное «не подтверждено», не выдумывается).
    """
    auth.require("supply.read")
    delivery = (await session.execute(select(Delivery).where(
        Delivery.id == delivery_id, Delivery.organization_id == auth.organization_id))).scalars().first()
    if not delivery:
        raise NotFound("Поставка не найдена")
    from app.models.projects import SpecificationItem

    rows = (await session.execute(
        select(DeliveryItem, Equipment.name, PurchaseOrderItem.specification_item_id,
               SpecificationItem.name, SpecificationItem.line_number, SpecificationItem.quantity)
        .join(Equipment, Equipment.id == DeliveryItem.equipment_id, isouter=True)
        .join(PurchaseOrderItem, PurchaseOrderItem.id == DeliveryItem.purchase_order_item_id, isouter=True)
        .join(SpecificationItem, SpecificationItem.id == DeliveryItem.specification_item_id, isouter=True)
        .where(DeliveryItem.delivery_id == delivery.id)
        .order_by(DeliveryItem.id))).all()
    out = []
    for di, eq_name, po_spec_id, spec_name, spec_line, spec_qty in rows:
        if di.specification_item_id is None:
            basis = "UNCONFIRMED"
        elif po_spec_id is not None and po_spec_id == di.specification_item_id:
            basis = "PO_LINE"
        elif po_spec_id is not None and po_spec_id != di.specification_item_id:
            basis = "MANUAL"
        else:
            basis = "EXPLICIT"
        out.append({
            "id": di.id, "purchase_order_item_id": di.purchase_order_item_id,
            "equipment_id": di.equipment_id, "equipment_name": eq_name,
            "specification_item_id": di.specification_item_id,
            "spec_link_basis": basis,
            "specification_name": spec_name,
            "specification_line_number": spec_line,
            "specification_quantity": float(spec_qty) if spec_qty is not None else None,
            "description": di.description,
            "ordered_quantity": float(di.ordered_quantity or 0),
            "delivered_quantity": float(di.delivered_quantity or 0),
            "accepted_quantity": float(di.accepted_quantity or 0),
            "rejected_quantity": float(di.rejected_quantity or 0),
            "condition": di.condition, "serial_numbers": di.serial_numbers,
            "unit_price": float(di.unit_price) if di.unit_price is not None else None,
            "source_document_ref": di.source_document_ref,
        })
    return ok(out)


@router.post("/deliveries/{delivery_id}/items/{item_id}/link-spec")
async def link_delivery_item_spec(delivery_id: str, item_id: str, payload: dict,
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """Ручное сопоставление позиции поставки с позицией спецификации (roadmap §16).

    Неоднозначная связь не подставляется автоматически — она остаётся
    UNCONFIRMED и связывается явно этим эндпоинтом. Смена связи фиксируется
    в неизменяемом аудите (SPEC_LINK_UPDATE: old → new). У терминальной
    (принятой/отклонённой) поставки трассировка заморожена — 422.
    """
    auth.require("supply.update")
    delivery = (await session.execute(select(Delivery).where(
        Delivery.id == delivery_id, Delivery.organization_id == auth.organization_id))).scalars().first()
    if not delivery:
        raise NotFound("Поставка не найдена")
    if delivery.status in DELIVERY_TERMINAL_STATUSES:
        raise ValidationFailed(
            f"Поставка в терминальном статусе {delivery.status}: трассировка принятых "
            "объёмов заморожена — связь со спецификацией не перезаписывается",
            details={"status": delivery.status})
    item = (await session.execute(select(DeliveryItem).where(
        DeliveryItem.id == item_id, DeliveryItem.delivery_id == delivery.id))).scalars().first()
    if not item:
        raise NotFound("Позиция поставки не найдена")
    spec_item_id = payload.get("specification_item_id")
    if spec_item_id is not None:
        if not isinstance(spec_item_id, str) or not spec_item_id.strip():
            raise ValidationFailed("specification_item_id должен быть непустой строкой или null")
        spec_item_id = spec_item_id.strip()
        po_item = None
        if item.purchase_order_item_id:
            po_item = (await session.execute(select(PurchaseOrderItem).where(
                PurchaseOrderItem.id == item.purchase_order_item_id))).scalars().first()
        await _validate_spec_item_link(session, auth, spec_item_id, delivery, po_item)
    old_link = item.specification_item_id
    if old_link == spec_item_id:
        # Идемпотентное повторное применение той же связи — без второй записи аудита
        return ok({"id": item.id, "specification_item_id": item.specification_item_id,
                   "changed": False})
    item.specification_item_id = spec_item_id
    await audit_service.audit(session, entity_type="delivery_item", entity_id=item.id,
                              action="SPEC_LINK_UPDATE",
                              old_value={"specification_item_id": old_link},
                              new_value={"specification_item_id": spec_item_id,
                                         "delivery_id": delivery.id, "number": delivery.number},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": item.id, "specification_item_id": item.specification_item_id, "changed": True})


@router.get("/deliveries/{delivery_id}/audit")
async def get_audit(delivery_id: str, session: AsyncSession = Depends(get_session),
                    auth: AuthContext = Depends(get_auth)):
    """Сохранённый результат аудита поставки (read-only).

    P0-6 (backward-compatible): прежние поля без изменений; добавлены
    findings (структурированные находки с evidence/impact/action/lifecycle),
    types (множество типов отклонений) и статусы новых типов.
    """
    auth.require("supply.read")
    row = (await session.execute(select(DeliveryAudit).join(Delivery, Delivery.id == DeliveryAudit.delivery_id).where(
        DeliveryAudit.delivery_id == delivery_id, Delivery.organization_id == auth.organization_id)
        .order_by(DeliveryAudit.audited_at.desc()).limit(1))).scalars().first()
    if not row:
        raise NotFound("Аудит ещё не выполнялся")
    summary = row.summary or {}
    deviations = summary.get("deviations", [])
    return ok({"status": row.status, "quantity_status": row.quantity_status,
               "equipment_status": row.equipment_status, "document_status": row.document_status,
               "substitution_status": row.substitution_status,
               # P0-6: аддитивные поля (старые клиенты их игнорируют)
               "overdelivery_status": row.overdelivery_status,
               "schedule_status": row.schedule_status,
               "price_status": row.price_status,
               "types": sorted({d.get("type") for d in deviations if d.get("type")}),
               "findings": summary.get("findings", []),
               "summary": summary})


@router.post("/deliveries/{delivery_id}/audit")
async def manual_audit(delivery_id: str, session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    auth.require("supply.read")
    delivery = (await session.execute(select(Delivery).where(
        Delivery.id == delivery_id, Delivery.organization_id == auth.organization_id))).scalars().first()
    if not delivery:
        raise NotFound("Поставка не найдена")
    from app.services.delivery_audit_service import audit_delivery

    result = await audit_delivery(session, delivery)
    await session.commit()
    summary = result.summary or {}
    return ok({"status": result.status,
               "deviations": summary.get("deviations", []),
               # P0-6: аддитивно — полные находки и статусы новых типов
               "findings": summary.get("findings", []),
               "types": sorted({d.get("type") for d in summary.get("deviations", []) if d.get("type")}),
               "overdelivery_status": result.overdelivery_status,
               "schedule_status": result.schedule_status,
               "price_status": result.price_status})


@router.get("/shortages")
async def list_shortages(session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Shortage Engine: незакрытые недопоставки (ТЗ 34 ч.2, 6.25).

    Roadmap §19: фильтр сознательно оставляет CANCELLED/RESOLVED_ADMIN в списке —
    принятые административные решения видимы пользователю (история решений —
    GET /shortages/{id}); физически закрытые (CLOSED, авто) скрыты как прежде.
    """
    auth.require("supply.read")
    rows = (await session.execute(select(Shortage).where(
        Shortage.organization_id == auth.organization_id,
        Shortage.status != "CLOSED").order_by(Shortage.shortage_quantity.desc()))).scalars().all()
    return ok([{"id": s.id, "project_id": s.project_id, "equipment_id": s.equipment_id,
                "ordered_quantity": s.ordered_quantity, "delivered_quantity": s.delivered_quantity,
                "shortage_quantity": s.shortage_quantity, "status": s.status,
                "expected_delivery_date": s.expected_delivery_date, "issue_id": s.issue_id,
                # Roadmap §19 (аддитивно): связи и время создания для карточки решения
                "purchase_order_id": s.purchase_order_id, "delivery_id": s.delivery_id,
                "created_at": s.created_at} for s in rows])


class ShortageResolveIn(BaseModel):
    decision: str  # CANCEL_NEED (отмена потребности) | ADMIN_RESOLVE (административное разрешение)
    reason: str    # обязательное основание решения (≥10 символов)


# Решение → целевой статус машины SHORTAGE (domain/workflows.py, roadmap §19).
# CLOSED сюда НЕ входит: физическое покрытие ставит только Demand recalc.
SHORTAGE_DECISION_TARGETS = {"CANCEL_NEED": "CANCELLED", "ADMIN_RESOLVE": "RESOLVED_ADMIN"}


@router.get("/shortages/{shortage_id}")
async def get_shortage(shortage_id: str,
                       session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    """Карточка недопоставки: количества, связи, история решений (roadmap §19).

    Решения (ручные RESOLVE и автоматические AUTO_CLOSE/AUTO_PROGRESS) читаются
    из неизменяемого audit_logs — отдельного хранения автор/основание в записи
    Shortage нет по дизайну (append-only аудит, ТЗ 13.42-13.47). GET без side effects.
    """
    auth.require("supply.read")
    from app.core.audit import AuditLog
    from app.models.finance import Issue
    from app.models.procurement import PurchaseOrder
    from app.models.supply import Delivery
    from app.models.tenancy import User

    sh = (await session.execute(select(Shortage).where(
        Shortage.id == shortage_id,
        Shortage.organization_id == auth.organization_id))).scalars().first()
    if not sh:
        raise NotFound("Недопоставка не найдена")
    po_number = delivery_number = None
    if sh.purchase_order_id:
        po = (await session.execute(select(PurchaseOrder.number).where(
            PurchaseOrder.id == sh.purchase_order_id))).scalar()
        po_number = po
    if sh.delivery_id:
        dlv = (await session.execute(select(Delivery.number).where(
            Delivery.id == sh.delivery_id))).scalar()
        delivery_number = dlv
    issue = None
    if sh.issue_id:
        i = (await session.execute(select(Issue).where(Issue.id == sh.issue_id))).scalars().first()
        if i and i.organization_id == auth.organization_id:
            issue = {"id": i.id, "number": i.number, "type": i.type, "status": i.status,
                     "source_type": i.source_type, "resolution": i.resolution,
                     "resolved_at": i.resolved_at}
    decision_rows = (await session.execute(
        select(AuditLog).where(
            AuditLog.organization_id == auth.organization_id,
            AuditLog.entity_type == "shortage",
            AuditLog.entity_id == sh.id,
            AuditLog.action.in_(("RESOLVE", "AUTO_CLOSE", "AUTO_PROGRESS")),
        ).order_by(AuditLog.created_at.desc()).limit(20))).scalars().all()
    user_ids = {r.user_id for r in decision_rows if r.user_id}
    users: dict[str, dict] = {}
    if user_ids:
        for u in (await session.execute(select(User).where(User.id.in_(user_ids)))).scalars().all():
            users[u.id] = {"email": u.email,
                           "name": (f"{u.first_name} {u.last_name}".strip() or u.email)}
    decisions = [{"action": r.action,
                  "from": (r.old_value or {}).get("status"),
                  "to": (r.new_value or {}).get("status"),
                  "decision": (r.new_value or {}).get("decision"),
                  "reason": (r.new_value or {}).get("reason"),
                  "user_id": r.user_id, "user": users.get(r.user_id or ""),
                  "source": r.source, "created_at": r.created_at} for r in decision_rows]
    return ok({"id": sh.id, "project_id": sh.project_id, "equipment_id": sh.equipment_id,
               "ordered_quantity": sh.ordered_quantity, "delivered_quantity": sh.delivered_quantity,
               "shortage_quantity": sh.shortage_quantity, "status": sh.status,
               "expected_delivery_date": sh.expected_delivery_date,
               "purchase_order_id": sh.purchase_order_id, "purchase_order_number": po_number,
               "delivery_id": sh.delivery_id, "delivery_number": delivery_number,
               "specification_item_id": sh.specification_item_id,
               "issue": issue, "decisions": decisions, "created_at": sh.created_at})


@router.post("/shortages/{shortage_id}/resolve")
async def resolve_shortage(shortage_id: str, payload: ShortageResolveIn,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Ручное административное решение по недопоставке (roadmap §19, машина SHORTAGE).

    Два различных решения — НЕ взаимозаменяемы между собой и с CLOSED:
      CANCEL_NEED   → CANCELLED: потребность снята/признана дубликатом, недопоставка
                      не будет дозаказана. Основание обязательно. Фиктивного
                      физического покрытия не создаёт: количества, приёмки,
                      покрытия Demand и финансы не изменяются.
      ADMIN_RESOLVE → RESOLVED_ADMIN: факт нехватки остаётся фактом; решение
                      закрывает закупочное сопровождение (дозаказ не требуется)
                      с обязательным основанием. Предупреждение пользователю:
                      сам физический дефицит не исчезает.
    Защита от автопересчёта (существующий контракт): sync_shortage_lifecycle
    селектирует только OPEN/PARTIALLY_CLOSED — ручной статус не перезаписывается;
    повторная недопоставке по той же позиции создаёт НОВУЮ OPEN-запись
    (дедап аудита поставок по _SHORTAGE_SYNC_STATUSES). Повтор вызова без
    Idempotency-Key отклоняется машиной (422 WORKFLOW_ERROR) — дублирующего
    эффекта нет; с ключом — идемпотентный replay middleware'ом.
    """
    auth.require("supply.update")
    sh = (await session.execute(select(Shortage).where(
        Shortage.id == shortage_id,
        Shortage.organization_id == auth.organization_id))).scalars().first()
    if not sh:
        raise NotFound("Недопоставка не найдена")
    decision = str(payload.decision or "").strip().upper()
    to_status = SHORTAGE_DECISION_TARGETS.get(decision)
    if not to_status:
        raise ValidationFailed("Неизвестное решение: допустимо CANCEL_NEED или ADMIN_RESOLVE")
    reason = str(payload.reason or "").strip()
    if len(reason) < 10:
        raise ValidationFailed("Основание решения обязательно — минимум 10 символов")
    from app.domain import workflows

    workflows.assert_transition("SHORTAGE", sh.status, to_status)
    requirements = workflows.transition_requirements("SHORTAGE", sh.status, to_status)
    if requirements.get("permission"):
        auth.require(requirements["permission"])
    old_status = sh.status
    sh.status = to_status
    await audit_service.audit(session, entity_type="shortage", entity_id=sh.id,
                              action="RESOLVE",
                              old_value={"status": old_status},
                              new_value={"status": to_status, "decision": decision,
                                         "reason": reason},
                              organization_id=auth.organization_id)
    await events.emit_event(session, event_type="SHORTAGE_STATUS_CHANGED",
                            entity_type="shortage", entity_id=sh.id,
                            payload={"from": old_status, "to": to_status,
                                     "decision": decision, "equipment_id": sh.equipment_id},
                            organization_id=auth.organization_id)
    # Связанный Issue конкретной недопоставки закрывается вслед за решением —
    # ТОЛЬКО системный (source_type=DELIVERY_AUDIT) и только в перезаписываемых
    # статусах (образец: авто-закрытие demand_service.py); ручные Issues
    # пользователей (source_type=USER) не затрагиваются.
    if sh.issue_id:
        from app.models.finance import Issue
        from app.services.demand_service import AUTO_RESOLVABLE_STATUSES
        from app.services.issue_service import resolve_issue

        linked = (await session.execute(select(Issue).where(
            Issue.id == sh.issue_id,
            Issue.source_type == "DELIVERY_AUDIT",
            Issue.status.in_(AUTO_RESOLVABLE_STATUSES),
        ))).scalars().first()
        if linked:
            verdict = ("потребность отменена" if decision == "CANCEL_NEED"
                       else "административно разрешено, физический дефицит сохранялся")
            await resolve_issue(session, linked, auto=True, source="SHORTAGE_RESOLUTION",
                                resolution=(f"Закрыто решением ответственного ({verdict}). "
                                            f"Основание: {reason}"))
    await session.commit()
    return ok({"id": sh.id, "status": sh.status, "decision": decision})


@router.get("/stock")
async def list_stock(warehouse_id: str | None = None,
                     session: AsyncSession = Depends(get_session),
                     auth: AuthContext = Depends(get_auth)):
    """Складские остатки org'а (ТЗ 4.34, Task 26-e): org-изоляция через StockItem.organization_id
    (tenant_guard автозаполняет колонку при создании; backfill в core/migrations.py — legacy)."""
    auth.require("supply.read")
    query = (select(StockItem, Warehouse.name, Equipment.name)
             .join(Warehouse, Warehouse.id == StockItem.warehouse_id)
             .join(Equipment, Equipment.id == StockItem.equipment_id)
             .where(StockItem.organization_id == auth.organization_id))
    if warehouse_id:
        query = query.where(StockItem.warehouse_id == warehouse_id)
    rows = (await session.execute(query.order_by(Warehouse.name, Equipment.name))).all()
    return ok([{
        "id": s.id, "warehouse_id": s.warehouse_id, "warehouse": wh_name,
        "equipment_id": s.equipment_id, "equipment": eq_name,
        "quantity": float(s.quantity or 0), "reserved": float(s.reserved_quantity or 0),
        "available": float(s.quantity or 0) - float(s.reserved_quantity or 0),
        "updated_at": s.updated_at,
    } for s, wh_name, eq_name in rows])


# --- W13-2 складской контур: выдача на проект, корректировка, журнал (ТЗ 4.34, 55 ч.2) ---

class StockIssueIn(BaseModel):
    stock_item_id: str
    project_id: str
    quantity: float = Field(gt=0)
    reason: str | None = None


class StockAdjustIn(BaseModel):
    stock_item_id: str
    new_quantity: float = Field(ge=0)
    reason: str


@router.get("/stock/movements")
async def list_stock_movements(stock_item_id: str | None = None, project_id: str | None = None,
                               limit: int = 100,
                               session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    """Append-only журнал складских движений (ТЗ 4.34: объяснимость остатков).

    Подписи справочников (склад/оборудование/проект) — только своей организации:
    join по org-владельцу справочника, чужие сущности неотличимы от отсутствующих.
    """
    auth.require("supply.read")
    from app.models.projects import Project

    query = (select(StockMovement, Warehouse.name, Equipment.name, Project.number)
             .join(Warehouse, Warehouse.id == StockMovement.warehouse_id)
             .join(Equipment, Equipment.id == StockItem.equipment_id)
             .join(StockItem, StockItem.id == StockMovement.stock_item_id)
             .outerjoin(Project, Project.id == StockMovement.project_id)
             .where(StockMovement.organization_id == auth.organization_id))
    if stock_item_id:
        query = query.where(StockMovement.stock_item_id == stock_item_id)
    if project_id:
        query = query.where(StockMovement.project_id == project_id)
    rows = (await session.execute(query.order_by(StockMovement.created_at.desc())
                                  .limit(min(limit, 500)))).all()
    return ok([{
        "id": m.id, "kind": m.kind, "quantity": float(m.quantity),
        "balance_after": float(m.balance_after or 0),
        "warehouse": wh_name, "equipment": eq_name,
        "project_id": m.project_id, "project_number": p_number,
        "delivery_id": m.delivery_id, "reason": m.reason,
        "created_at": m.created_at, "created_by": m.created_by,
    } for m, wh_name, eq_name, p_number in rows])


@router.post("/stock/issue")
async def issue_stock(body: StockIssueIn,
                      session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Выдача материала со склада на проект (ТЗ 55 ч.2: выдача материалов).

    Fail-closed: списание невозможно при недостатке доступного остатка
    (quantity − reserved). Движение OUT — append-only.

    Финансовая семантика (двойной учёт запрещён): стоимость материала УЖЕ
    учтена в ACTUAL проекта приёмкой поставки (Cost source_type=DELIVERY).
    Выдача НЕ создаёт вторую Cost-проводку. Если исходная поставка привязана
    к другому проекту — ответ честно сообщает это (cost_note), перенос
    стоимости — только явной ручной корректировкой владельцем (не автомагия).
    """
    auth.require("supply.update")
    from app.models.finance import Cost
    from app.models.projects import Project

    row = (await session.execute(
        select(StockItem, Warehouse.name, Equipment.name)
        .join(Warehouse, Warehouse.id == StockItem.warehouse_id)
        .join(Equipment, Equipment.id == StockItem.equipment_id)
        .where(StockItem.id == body.stock_item_id,
               Warehouse.organization_id == auth.organization_id))).first()
    if not row:
        raise NotFound("Остаток не найден")
    stock, wh_name, eq_name = row
    project = (await session.execute(select(Project).where(
        Project.id == body.project_id, Project.organization_id == auth.organization_id))).scalars().first()
    if not project:
        raise NotFound("Проект не найден")
    available = float(stock.quantity or 0) - float(stock.reserved_quantity or 0)
    if body.quantity > available + 1e-9:
        raise ValidationFailed(
            f"Недостаточно остатка: доступно {available} (на складе {float(stock.quantity or 0)}, "
            f"резерв {float(stock.reserved_quantity or 0)}), запрошено {body.quantity}")

    # Атомарное списание: условие по доступному остатку в самом UPDATE (P0-паттерн)
    result = await session.execute(
        update(StockItem)
        .where(StockItem.id == stock.id,
               func.coalesce(StockItem.quantity, 0) - func.coalesce(StockItem.reserved_quantity, 0) >= body.quantity)
        .values(quantity=StockItem.quantity - body.quantity, updated_at=utcnow())
        .execution_options(synchronize_session=False))
    if result.rowcount == 0:
        raise ValidationFailed("Остаток изменён параллельной операцией — обновите данные и повторите")
    balance_after = available - body.quantity

    # Финансовая прозрачность: где учтена стоимость этого оборудования (ACTUAL от поставок)
    cost_rows = (await session.execute(
        select(Cost.project_id, Project.number)
        .join(Project, Project.id == Cost.project_id)
        .where(Cost.source_type == "DELIVERY", Cost.category == "EQUIPMENT",
               Cost.status == "ACTUAL", Cost.organization_id == auth.organization_id,
               Cost.description.like(f"%{eq_name}%"))
        .limit(5))).all()
    cost_note: str | None = None
    if cost_rows:
        proj_list = ", ".join(sorted({n for _, n in cost_rows if n}))
        cost_note = (f"Стоимость «{eq_name}» уже учтена в ACTUAL-затратах проекта(ов): {proj_list} "
                     "(проводка создаётся приёмкой поставки). Выдача новой затраты не создаёт — "
                     "защита от двойного учёта.")
    elif float(stock.quantity or 0) == 0:
        cost_note = (f"По «{eq_name}» в организации нет ACTUAL-затрат от приёмок поставок "
                     "(закупка не отслеживалась в системе). Стоимость выданного материала "
                     "можно отразить ручной затратой проекта (category=EQUIPMENT).")

    movement = StockMovement(
        organization_id=auth.organization_id, stock_item_id=stock.id,
        warehouse_id=stock.warehouse_id, kind="OUT", quantity=-body.quantity,
        balance_after=balance_after, project_id=project.id,
        reason=body.reason or f"Выдача на проект {project.number}",
        created_by=auth.user_id)
    session.add(movement)
    await session.flush()  # id до аудита (audit_logs.entity_id NOT NULL)
    await audit_service.audit(session, entity_type="stock_movement", entity_id=movement.id,
                              action="ISSUE", new_value={"stock_item_id": stock.id,
                                                         "project_id": project.id,
                                                         "quantity": body.quantity,
                                                         "warehouse": wh_name, "equipment": eq_name},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": movement.id, "kind": "OUT", "quantity": body.quantity,
               "balance_after": balance_after, "warehouse": wh_name, "equipment": eq_name,
               "project_id": project.id, "cost_note": cost_note})


@router.post("/stock/adjust")
async def adjust_stock(body: StockAdjustIn,
                       session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    """Корректировка остатка (инвентаризация/списание): движение ADJUST, append-only.

    Факт фактического пересчёта фиксируется честно: delta = факт − учёт; причина
    обязательна (без причины корректировка не проводится — ТЗ: объяснимость значений).
    """
    auth.require("supply.update")
    row = (await session.execute(
        select(StockItem, Warehouse.name, Equipment.name)
        .join(Warehouse, Warehouse.id == StockItem.warehouse_id)
        .join(Equipment, Equipment.id == StockItem.equipment_id)
        .where(StockItem.id == body.stock_item_id,
               Warehouse.organization_id == auth.organization_id))).first()
    if not row:
        raise NotFound("Остаток не найден")
    stock, wh_name, eq_name = row
    current = float(stock.quantity or 0)
    delta = round(body.new_quantity - current, 3)
    await session.execute(
        update(StockItem).where(StockItem.id == stock.id)
        .values(quantity=body.new_quantity, updated_at=utcnow())
        .execution_options(synchronize_session=False))
    movement = StockMovement(
        organization_id=auth.organization_id, stock_item_id=stock.id,
        warehouse_id=stock.warehouse_id, kind="ADJUST", quantity=delta,
        balance_after=body.new_quantity, reason=body.reason, created_by=auth.user_id)
    session.add(movement)
    await session.flush()  # id до аудита (audit_logs.entity_id NOT NULL)
    await audit_service.audit(session, entity_type="stock_movement", entity_id=movement.id,
                              action="ADJUST", old_value={"quantity": current},
                              new_value={"quantity": body.new_quantity, "reason": body.reason},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": movement.id, "kind": "ADJUST", "delta": delta,
               "balance_after": body.new_quantity,
               "warehouse": wh_name, "equipment": eq_name})
