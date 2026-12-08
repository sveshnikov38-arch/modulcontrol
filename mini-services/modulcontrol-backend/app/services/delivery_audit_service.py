"""Delivery Audit: автоматическая проверка ORDERED vs DELIVERED vs SPECIFICATION (ТЗ 6.26, 10.37-10.39, 34 ч.2).

P0-6 Delivery Audit Extension — аддитивное расширение СУЩЕСТВУЮЩЕГО audit engine
(тот же сервис, те же правила Rules Engine, тот же Issue Engine; Demand Coverage
не дублируется — граница зафиксирована: аудит отвечает «что произошло с поставкой
против заказа», потребность считает только Demand Engine).

ЗАФИКСИРОВАННАЯ СЕМАНТИКА ТИПОВ (единственный источник определений):

SHORTAGE (существующий тип, уточнена математика частичных поставок)
    Условие: накопительный недовоз по позиции заказа > 0:
        ordered = PurchaseOrderItem.quantity
        delivered_total = PurchaseOrderItem.received_quantity (накопленно)
        shortage = max(ordered − delivered_total, 0)
    Для поставок без заказа: ordered = DeliveryItem.ordered_quantity,
    delivered_total = delivered_quantity (входной контроль без сверки).
    Issue дедуплицируется по позиции заказа (entity=purchase_order_item), запись
    Shortage обновляется, а не дублируется. Lifecycle: OPEN → RESOLVED при
    физическом покрытии (P0-5 sync_shortage_lifecycle — не изменён).

QUANTITY_DEVIATION / WRONG_ITEM / UNAUTHORIZED_SUBSTITUTION (существующие типы)
    Правила sys-wrong-item / sys-unauthorized-substitution — без изменений;
    факт конкретной поставки (entity=delivery_item), авто-resolve не определён,
    закрытие ручное, история сохраняется.

OVERDELIVERY (новый)
    Условие: delivered_total > ordered → excess = max(delivered_total − ordered, 0).
    Показывает ordered / delivered / excess / source. Излишек НЕ увеличивает
    проектную потребность (REQUIRED определяется спецификацией в Demand Engine —
    структурно невозможно) и не считается автоматически покрытием дополнительной
    потребности. Lifecycle: OPEN → UPDATED (новые поставки той же позиции) →
    RESOLVED ТОЛЬКО вручную (возврат/согласование — бизнес-решение; авто-условия
    закрытия нет). financial_impact = excess × baseline цена заказа.
    Severity MEDIUM.

LATE_DELIVERY (новый)
    promised = PurchaseOrderItem.expected_date → fallback PurchaseOrder.expected_delivery_date
      (последняя зафиксированная обещанная дата на момент регистрации поставки;
       история изменений ETA — в audit trail PATCH, аудит детерминирован).
    actual = Delivery.delivery_date → fallback received_at (дата).
    Условие: actual > promised → days_late = actual − promised.
    Нет promised или actual → статус UNKNOWN, отклонение НЕ выдумывается.
    Lifecycle: OPEN при обнаружении (на приёмке) → RESOLVED автоматически, когда
    поставка принята (ACCEPTED/PARTIALLY_ACCEPTED = «фактическая поставка
    получена»); факт нарушения остаётся в истории (resolution, audit, findings
    прошлых прогонов). schedule_impact_days = days_late. Severity HIGH.

PRICE_DEVIATION (новый)
    baseline = PurchaseOrderItem.unit_price (согласованная закупочная стоимость).
    actual   = DeliveryItem.unit_price (факт из накладной/счёта; nullable).
    Нет baseline или actual → статус UNKNOWN, значение НЕ выдумывается.
    Условие: round(actual − baseline, 2) ≠ 0 → delta, delta_percent,
    financial_impact = delta × поставленное количество (положительный = удорожание).
    Lifecycle: OPEN → UPDATED; авто-resolve НЕТ — историческое отклонение
    сохраняется как факт («RESOLVED ≠ событие никогда не происходило»), закрытие
    ручное, evidence сохраняется. Severity MEDIUM.

ДЕДУПЛИКАЦИЯ (ТЗ п.5-6 P0-6):
    Прогон аудита создаёт НОВУЮ строку DeliveryAudit (append-only история прогонов)
    — это журнал обнаружений, не «новый finding при каждом recalculate». Держатель
    lifecycle — Issue (source_type=DELIVERY_AUDIT): дедуп по fingerprint
    (project, type, entity); повторное обнаружение ОБНОВЛЯЕТ Issue (occurrence_count,
    снимки) — один deviation ≠ бесконечное количество Issues. Ручные Issues
    (source_type=USER) и финальные решения человека не перезаписываются.

    ИММУТАБЕЛЬНЫЕ ФАКТЫ ПОСТАВКИ (LATE_DELIVERY / PRICE_DEVIATION / OVERDELIVERY):
    отклонение привязано к конкретной поставке (дата/цена/накопленный излишек не
    переписываются задним числом). Если Issue ЭТОЙ ЖЕ поставки по тому же
    fingerprint уже RESOLVED (LATE — поставка принята; PRICE/OVER — ручное
    закрытие «сверили/согласовали»), повторный аудит ТОЙ ЖЕ поставки НЕ создаёт
    новый Issue: finding ссылается на существующий закрытый Issue (факт остаётся
    в истории: resolution, resolved_at, audit, прошлые прогоны findings).
    OVERDELIVERY — накопительный факт позиции заказа: закрытый Issue
    переоткрывается новым циклом ТОЛЬКО если излишек ВЫРОС сверх записанного
    (иначе ручное согласование излишка не имело бы силы). Для LATE/PRICE граница
    — поставка: новая поставка той же позиции с новым нарушением = новый цикл.
    SHORTAGE не входит в этот гвард: его lifecycle (возврат дефицита → новый
    цикл) зафиксирован в P0-5 и не изменяется.

EVIDENCE: каждый finding несёт источники (PO, PO item, Delivery, Delivery item,
supplier, документ/накладная, дата, количество, цена). AI может помогать
интерпретировать документы, но детерминированный аудит опирается только на
структурированные факты БД.

KROSS-PROJECT ISOLATION: поставка привязана к проекту заказа (P0-5, validate
create); receive проверяет принадлежность позиций поставки заказу поставки
(P0-6, см. api/v1/supply.py). Организационная изоляция — tenant_guard.
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit, events
from app.core.db import utcnow
from app.domain.rules import evaluate_condition, builtin_rules
from app.models.finance import Issue
from app.models.procurement import PurchaseOrder, PurchaseOrderItem
from app.models.supply import Delivery, DeliveryAudit, DeliveryItem, Shortage
from app.models.equipment import Equipment
from app.services.issue_service import (
    AUTO_RESOLVABLE_STATUSES,
    create_issue,
    make_fingerprint,
    resolve_issue,
)

# Статусы поставки, в которых приёмка завершена («фактическая поставка получена»)
_DELIVERY_ACCEPTED = ("ACCEPTED", "PARTIALLY_ACCEPTED")

# Статусы, в которых запись Shortage может обновляться аудитом (ручные решения не трогаем)
_SHORTAGE_SYNC_STATUSES = ("OPEN", "PARTIALLY_CLOSED")


def _r3(x) -> float:
    """Округление количеств до 3 знаков (Numeric(18,3)) — без плавающей пыли."""
    return round(float(x or 0), 3)


def _r2(x) -> float:
    """Округление денег до 2 знаков (Numeric(18,2))."""
    return round(float(x or 0), 2)


def _item_facts(item: DeliveryItem, order_item: PurchaseOrderItem | None,
                spec_equipment_id: str | None) -> dict:
    """Факты позиции для правил и findings.

    Накопительные величины по позиции заказа (стабильны при повторном аудите):
    delivered_total = received_quantity заказа ПОСЛЕ приёмки текущей поставки.
    Для поставки без заказа — факты самой позиции поставки.
    """
    delivered_this = float(item.delivered_quantity or 0)
    if order_item is not None:
        ordered = float(order_item.quantity or 0)
        delivered_total = float(order_item.received_quantity or 0)
    else:
        ordered = float(item.ordered_quantity or 0)
        delivered_total = delivered_this
    shortage = max(ordered - delivered_total, 0.0) if ordered else 0.0
    excess = max(delivered_total - ordered, 0.0)
    matches_order = (order_item is None) or (item.equipment_id == order_item.equipment_id)
    matches_spec = (spec_equipment_id is None) or (item.equipment_id == spec_equipment_id)
    return {
        "item": {
            # ключи, потребляемые правилами Rules Engine (sys-shortage и др.)
            "ordered_quantity": _r3(ordered),
            "delivered_quantity": _r3(delivered_total),
            "shortage_quantity": _r3(shortage),
            "excess_quantity": _r3(excess),
            "equipment_matches_order": matches_order,
            "equipment_matches_spec": matches_spec,
            "approved_substitution": item.condition == "REPLACED",  # замена прошла через approved change
            "equipment_id": item.equipment_id,
            "condition": item.condition,
            # P0-6: факты для findings
            "delivered_this_time": _r3(delivered_this),
            "accepted_quantity": _r3(item.accepted_quantity),
            "rejected_quantity": _r3(item.rejected_quantity),
        }
    }


def _evidence(delivery: Delivery, item: DeliveryItem,
              order_item: PurchaseOrderItem | None, po: PurchaseOrder | None) -> dict:
    """Источники факта для drill-down (структурированные данные БД, не AI-гипотезы)."""
    return {
        "purchase_order_id": po.id if po else delivery.purchase_order_id,
        "po_number": po.number if po else None,
        "purchase_order_item_id": order_item.id if order_item else None,
        "delivery_id": delivery.id,
        "delivery_number": delivery.number,
        "delivery_item_id": item.id,
        "supplier_id": delivery.supplier_id or (po.supplier_id if po else None),
        "document_id": delivery.document_id,
        "waybill_number": delivery.waybill_number,
        "source_document_ref": item.source_document_ref,
        "date": delivery.delivery_date.isoformat() if delivery.delivery_date else None,
        "quantity": _r3(item.delivered_quantity),
        "price": _r2(item.unit_price) if item.unit_price is not None else None,
    }


def _lifecycle(issue) -> str:
    """Снимок lifecycle Issue для finding: OPEN (открытые статусы) или RESOLVED."""
    if issue is None:
        return "OPEN"
    return "RESOLVED" if issue.status == "RESOLVED" else "OPEN"


async def _resolved_issue_of_delivery(
    session: AsyncSession, delivery: Delivery, issue_type: str,
    entity_type: str, entity_id: str | None,
) -> Issue | None:
    """P0-6 дедуп иммутабельных фактов: Issue ЭТОЙ поставки по тому же отклонению,
    уже RESOLVED (факт зафиксирован и закрыт). Повторный аудит той же поставки
    не создаёт новый Issue — история одного нарушения не дублируется."""
    fp = make_fingerprint(delivery.project_id, issue_type, entity_type, entity_id)
    return (await session.execute(select(Issue).where(
        Issue.organization_id == delivery.organization_id,
        Issue.fingerprint == fp,
        Issue.type == issue_type,
        Issue.source_type == "DELIVERY_AUDIT",
        Issue.source_id == delivery.id,
        Issue.status == "RESOLVED",
    ).order_by(Issue.resolved_at.desc()).limit(1))).scalars().first()


async def _resolved_overdelivery_issue(
    session: AsyncSession, delivery: Delivery,
    entity_type: str, entity_id: str | None, excess: float,
) -> Issue | None:
    """P0-6 дедуп OVERDELIVERY (накопительный факт позиции заказа).

    Закрытый Issue по излишку этой позиции блокирует новый цикл, пока текущий
    накопленный излишек не превышает записанный при закрытии (ручное согласование
    излишка остаётся в силе). Излишек ВЫРОС → новое нарушение → новый цикл.
    """
    fp = make_fingerprint(delivery.project_id, "OVERDELIVERY", entity_type, entity_id)
    rows = (await session.execute(select(Issue).where(
        Issue.organization_id == delivery.organization_id,
        Issue.fingerprint == fp,
        Issue.type == "OVERDELIVERY",
        Issue.source_type == "DELIVERY_AUDIT",
        Issue.status == "RESOLVED",
    ).order_by(Issue.resolved_at.desc()))).scalars().all()
    for issue in rows:
        recorded = float((issue.difference or {}).get("excess") or 0)
        if excess <= recorded + 1e-9:
            return issue
    return None


async def _upsert_shortage_record(session: AsyncSession, delivery: Delivery, item: DeliveryItem,
                                  order_item: PurchaseOrderItem | None, po: PurchaseOrder | None,
                                  ordered: float, delivered_total: float, shortage: float,
                                  issue) -> Shortage:
    """Запись Shortage дедуплицируется по позиции заказа (P0-6).

    Повторная частичная поставка/повторный аудит ОБНОВЛЯЮТ открытую запись
    (количества, ожидаемая дата, Issue), а не создают новую — иначе ворота
    закрытия и Control Center считают призрачные недопоставки. Ручные статусы
    (CLOSED/CANCELLED) не перезаписываются.
    """
    existing = None
    if order_item is not None:
        existing = (await session.execute(select(Shortage).where(
            Shortage.organization_id == delivery.organization_id,
            Shortage.project_id == delivery.project_id,
            Shortage.purchase_order_item_id == order_item.id,
            Shortage.status.in_(_SHORTAGE_SYNC_STATUSES),
        ))).scalars().first()
    if existing is None and order_item is None:
        existing = (await session.execute(select(Shortage).where(
            Shortage.organization_id == delivery.organization_id,
            Shortage.project_id == delivery.project_id,
            Shortage.delivery_item_id == item.id,
            Shortage.status.in_(_SHORTAGE_SYNC_STATUSES),
        ))).scalars().first()

    expected_date = None
    if order_item is not None:
        expected_date = order_item.expected_date or (po.expected_delivery_date if po else None)

    if existing is not None:
        old = {"ordered_quantity": _r3(existing.ordered_quantity),
               "delivered_quantity": _r3(existing.delivered_quantity),
               "shortage_quantity": _r3(existing.shortage_quantity),
               "status": existing.status}
        existing.ordered_quantity = _r3(ordered)
        existing.delivered_quantity = _r3(delivered_total)
        existing.shortage_quantity = _r3(shortage)
        if expected_date is not None:
            existing.expected_delivery_date = expected_date
        if issue is not None and not existing.issue_id:
            existing.issue_id = issue.id
        # реальный дефицит при новой поставке → запись снова активна (из
        # PARTIALLY_CLOSED — «остаток в пути» — в OPEN, «дефицит на площадке»);
        # согласовано с sync_shortage_lifecycle (Demand recalc вернёт статус по GAP)
        if shortage > 0 and existing.status == "PARTIALLY_CLOSED":
            existing.status = "OPEN"
        await audit.audit(session, entity_type="shortage", entity_id=existing.id, action="UPDATE",
                          old_value=old,
                          new_value={"ordered_quantity": _r3(existing.ordered_quantity),
                                     "delivered_quantity": _r3(existing.delivered_quantity),
                                     "shortage_quantity": _r3(existing.shortage_quantity),
                                     "status": existing.status,
                                     "delivery_id": delivery.id},
                          source="DELIVERY_AUDIT", organization_id=delivery.organization_id)
        return existing

    row = Shortage(
        organization_id=delivery.organization_id, project_id=delivery.project_id,
        purchase_order_id=delivery.purchase_order_id,
        purchase_order_item_id=order_item.id if order_item else None,
        delivery_id=delivery.id, delivery_item_id=item.id, equipment_id=item.equipment_id,
        specification_item_id=item.specification_item_id,
        ordered_quantity=_r3(ordered), delivered_quantity=_r3(delivered_total),
        shortage_quantity=_r3(shortage), status="OPEN", expected_delivery_date=expected_date,
        issue_id=issue.id if issue is not None else None,
    )
    session.add(row)
    return row


async def audit_delivery(session: AsyncSession, delivery: Delivery, notify_users: list[str] | None = None) -> DeliveryAudit:
    """При получении поставки система автоматически сверяет (ТЗ 5.31, 8.19).

    P0-6: поверх существующих правил добавлены детекторы OVERDELIVERY,
    LATE_DELIVERY, PRICE_DEVIATION; findings — структурированный журнал с
    evidence/impact/action; Issues и Shortage дедуплицируются по позиции заказа.

    W15-A1 (R-10-038, ТЗ 10.38 «Delivery Inspection»): 8 аспектов входного
    контроля агрегируются в summary["aspects"]: quantity, equipment, article,
    manufacturer, serial, condition, documentation, substitution. Новые аспекты
    (article/manufacturer/serial/condition/documentation) — отдельные findings;
    НЕТ данных для вывода → NOT_CHECKED (не pass/fail — значение не выдумывается).
    """
    deviations: list[dict] = []   # компактный журнал прежней формы (обратная совместимость)
    findings: list[dict] = []     # P0-6: полные структурированные находки (drill-down)
    short_rules = [r for r in builtin_rules() if r["entity_type"] == "DELIVERY_ITEM"]

    items = (await session.execute(select(DeliveryItem).where(DeliveryItem.delivery_id == delivery.id))).scalars().all()
    quantity_status = equipment_status = document_status = substitution_status = "OK"
    overdelivery_status = "OK"
    schedule_status = "UNKNOWN"   # нет promised/actual даты → UNKNOWN, не выдумываем
    price_status = "UNKNOWN"      # нет baseline/actual цены → UNKNOWN, не выдумываем
    # W15-A1 (R-10-038): новые аспекты 8-факторного осмотра; нет данных → NOT_CHECKED
    article_flags: list[str] = []
    manufacturer_flags: list[str] = []
    serial_flags: list[str] = []
    condition_flags: list[str] = []

    po = None
    if delivery.purchase_order_id:
        po = (await session.execute(select(PurchaseOrder).where(
            PurchaseOrder.id == delivery.purchase_order_id))).scalars().first()

    # W15-A1 (R-10-038): documentation — привязанные документы поставки (накладная
    # Delivery.document_id либо DocumentLink); нет ни одного → NOT_CHECKED (не fail)
    from app.models.documents import DocumentLink

    doc_link = (await session.execute(select(DocumentLink.id).where(
        DocumentLink.organization_id == delivery.organization_id,
        DocumentLink.entity_type.in_(("delivery", "DELIVERY")),
        DocumentLink.entity_id == delivery.id).limit(1))).scalars().first()
    document_status = "OK" if (delivery.document_id or doc_link) else "NOT_CHECKED"

    for item in items:
        order_item = None
        if item.purchase_order_item_id:
            order_item = (await session.execute(
                select(PurchaseOrderItem).where(PurchaseOrderItem.id == item.purchase_order_item_id))).scalars().first()
        spec_equipment_id = None
        if item.specification_item_id:
            from app.models.projects import SpecificationItem

            spec_item = (await session.execute(
                select(SpecificationItem).where(SpecificationItem.id == item.specification_item_id))).scalars().first()
            spec_equipment_id = spec_item.equipment_id if spec_item else None

        facts = _item_facts(item, order_item, spec_equipment_id)
        ordered_qty = facts["item"]["ordered_quantity"]
        delivered_total = facts["item"]["delivered_quantity"]
        shortage_qty = facts["item"]["shortage_quantity"]
        excess_qty = facts["item"]["excess_quantity"]
        delivered_this = facts["item"]["delivered_this_time"]

        eq_name = item.description or "Позиция"
        eq_row = None
        if item.equipment_id:
            eq_row = (await session.execute(select(Equipment).where(Equipment.id == item.equipment_id))).scalars().first()
            if eq_row is not None:
                eq_name = eq_row.name or eq_name
        baseline_price = float(order_item.unit_price or 0) if order_item else None

        # --- 1) Существующие правила Rules Engine (детерминированно, без AI — ТЗ 10.12-10.14)
        for rule in short_rules:
            if evaluate_condition(rule["condition"], facts):
                params = rule["action"].get("params", {})
                if rule["id"] == "sys-shortage" and shortage_qty <= 0:
                    continue
                fin_impact = _r2(shortage_qty * baseline_price) if (order_item and shortage_qty) else None
                # P0-6: дедуп Issue по позиции заказа (частичные поставки обновляют
                # существующую проблему вместо плодения дублей); без заказа — по позиции поставки
                entity_type = "purchase_order_item" if order_item is not None else "delivery_item"
                entity_id = order_item.id if order_item is not None else item.id
                title = f"{rule['name']}: {eq_name}" + (f" (не хватает {shortage_qty:g})" if shortage_qty else "")
                description = "; ".join([
                    f"Заказано: {ordered_qty:g}", f"Поставлено накопленно: {delivered_total:g}",
                    *( [f"Не хватает: {shortage_qty:g}"] if shortage_qty else [] ),
                    "Позиция не соответствует спецификации" if not facts["item"]["equipment_matches_spec"] else "",
                ]) or None
                issue, created = await create_issue(
                    session,
                    organization_id=delivery.organization_id,
                    project_id=delivery.project_id,
                    title=title,
                    issue_type=params.get("type", "QUANTITY_DEVIATION"),
                    description=description,
                    severity=params.get("severity", "HIGH"),
                    source_type="DELIVERY_AUDIT", source_id=delivery.id,
                    entity_type=entity_type, entity_id=entity_id,
                    expected_value={"ordered": ordered_qty, "equipment": order_item.equipment_id if order_item else None},
                    actual_value={"delivered": delivered_total, "equipment": item.equipment_id},
                    difference={"quantity": shortage_qty} if shortage_qty else None,
                    financial_impact=fin_impact,
                    notify_users=notify_users,
                    refresh={"title": title, "description": description,
                             "expected_value": {"ordered": ordered_qty, "equipment": order_item.equipment_id if order_item else None},
                             "actual_value": {"delivered": delivered_total, "equipment": item.equipment_id},
                             "difference": {"quantity": shortage_qty} if shortage_qty else None,
                             **({"financial_impact": fin_impact} if fin_impact is not None else {})},
                )
                if rule["id"] == "sys-shortage":
                    await _upsert_shortage_record(
                        session, delivery, item, order_item, po,
                        ordered_qty, delivered_total, shortage_qty, issue)
                    quantity_status = "DEVIATIONS" if created else quantity_status
                    deviations.append({"type": "SHORTAGE", "item": eq_name, "ordered": ordered_qty,
                                       "delivered": delivered_total, "shortage": shortage_qty, "issue": issue.number})
                    findings.append({
                        "type": "SHORTAGE", "status": _lifecycle(issue), "item": eq_name,
                        "equipment_id": item.equipment_id,
                        "expected": {"ordered": ordered_qty},
                        "actual": {"delivered": delivered_total, "delivered_this_time": delivered_this},
                        "difference": {"shortage": shortage_qty},
                        "evidence": _evidence(delivery, item, order_item, po),
                        "impact": {"financial_impact": fin_impact, "schedule_impact_days": None,
                                   "message": f"Недопоставка {shortage_qty:g} ед. по заказу"},
                        "action": "Дозаказать остаток или согласовать изменение потребности (Demand Coverage покажет GAP)",
                        "issue": {"id": issue.id, "number": issue.number, "status": issue.status},
                    })
                elif rule["id"] == "sys-wrong-item":
                    equipment_status = "DEVIATIONS"
                    deviations.append({"type": "WRONG_ITEM", "item": eq_name, "issue": issue.number})
                    findings.append({
                        "type": "WRONG_ITEM", "status": _lifecycle(issue), "item": eq_name,
                        "equipment_id": item.equipment_id,
                        "expected": {"equipment_id": order_item.equipment_id if order_item else None},
                        "actual": {"equipment_id": item.equipment_id},
                        "difference": {"equipment_mismatch": True},
                        "evidence": _evidence(delivery, item, order_item, po),
                        "impact": {"financial_impact": None, "schedule_impact_days": None,
                                   "message": "Поставлена другая позиция"},
                        "action": "Оформить возврат или согласованную замену (change request)",
                        "issue": {"id": issue.id, "number": issue.number, "status": issue.status},
                    })
                    # W2-3 (roadmap C-5, критерий 3): цепочное действие правила
                    # TRIGGER_AI_ANALYSIS → SUBSTITUTION_ANALYST раньше не
                    # исполнялось (действие отсутствовало в _ACTION_EXECUTORS —
                    # авто-эскалация замены была мёртвой). Исполняем цепочку из
                    # ДАННЫХ правила (не автодействие: только AI-задача анализа;
                    # результат — Finding с evidence существующего раннера).
                    then_params = ((rule.get("action") or {}).get("then") or {}).get("params") or {}
                    if then_params.get("agent"):
                        from app.services.rule_engine import trigger_ai_analysis

                        await trigger_ai_analysis(
                            session, organization_id=delivery.organization_id,
                            agent=str(then_params["agent"]),
                            entity_type="delivery_item", entity_id=item.id,
                            rule_id=rule["id"], trigger="DELIVERY_AUDIT")
                elif rule["id"] == "sys-unauthorized-substitution":
                    substitution_status = "DEVIATIONS"
                    deviations.append({"type": "UNAUTHORIZED_SUBSTITUTION", "item": eq_name, "issue": issue.number})
                    findings.append({
                        "type": "UNAUTHORIZED_SUBSTITUTION", "status": _lifecycle(issue), "item": eq_name,
                        "equipment_id": item.equipment_id,
                        "expected": {"equipment_id": spec_equipment_id},
                        "actual": {"equipment_id": item.equipment_id},
                        "difference": {"substitution_unapproved": True},
                        "evidence": _evidence(delivery, item, order_item, po),
                        "impact": {"financial_impact": None, "schedule_impact_days": None,
                                   "message": "Замена не согласована через change request"},
                        "action": "Согласовать замену или оформить возврат",
                        "issue": {"id": issue.id, "number": issue.number, "status": issue.status},
                    })
                    await events.emit_event(session, event_type="SUBSTITUTION_DETECTED",
                                            entity_type="delivery", entity_id=delivery.id,
                                            payload={"issue": issue.number}, organization_id=delivery.organization_id)

        # --- 2) P0-6: OVERDELIVERY (излишек не увеличивает потребность и не «хороший» результат сам по себе)
        if excess_qty > 0:
            overdelivery_status = "DEVIATIONS"
            fin_impact = _r2(excess_qty * baseline_price) if baseline_price is not None else None
            entity_type = "purchase_order_item" if order_item is not None else "delivery_item"
            entity_id = order_item.id if order_item is not None else item.id
            # P0-6 дедуп иммутабельного факта: закрытый Issue по излишку этой позиции
            # блокирует новый цикл, пока излишек не вырос сверх записанного
            settled = await _resolved_overdelivery_issue(session, delivery, entity_type, entity_id, excess_qty)
            if settled is not None:
                deviations.append({"type": "OVERDELIVERY", "item": eq_name, "ordered": ordered_qty,
                                   "delivered": delivered_total, "excess": excess_qty, "issue": settled.number})
                findings.append({
                    "type": "OVERDELIVERY", "status": "RESOLVED", "item": eq_name,
                    "equipment_id": item.equipment_id,
                    "expected": {"ordered": ordered_qty},
                    "actual": {"delivered": delivered_total, "delivered_this_time": delivered_this},
                    "difference": {"excess": excess_qty},
                    "evidence": _evidence(delivery, item, order_item, po),
                    "impact": {"financial_impact": fin_impact, "schedule_impact_days": None,
                               "message": "Излишек уже согласован/оформлен (Issue закрыт) — повторный аудит не создаёт новое нарушение"},
                    "action": "История излишка сохранена (Issue закрыт вручную)",
                    "issue": {"id": settled.id, "number": settled.number, "status": settled.status},
                })
            else:
                title = f"Излишняя поставка: {eq_name} (получено {delivered_total:g} из {ordered_qty:g})"
                description = "; ".join([
                    f"Заказано: {ordered_qty:g}", f"Поставлено накопленно: {delivered_total:g}",
                    f"Излишек: {excess_qty:g}",
                    "Излишек не увеличивает проектную потребность и требует решения (возврат/согласование)",
                ])
                issue, created = await create_issue(
                    session,
                    organization_id=delivery.organization_id,
                    project_id=delivery.project_id,
                    title=title,
                    issue_type="OVERDELIVERY",
                    description=description,
                    severity="MEDIUM",
                    source_type="DELIVERY_AUDIT", source_id=delivery.id,
                    entity_type=entity_type, entity_id=entity_id,
                    expected_value={"ordered": ordered_qty},
                    actual_value={"delivered": delivered_total},
                    difference={"excess": excess_qty},
                    financial_impact=fin_impact,
                    notify_users=notify_users,
                    refresh={"title": title, "description": description,
                             "expected_value": {"ordered": ordered_qty},
                             "actual_value": {"delivered": delivered_total},
                             "difference": {"excess": excess_qty},
                             **({"financial_impact": fin_impact} if fin_impact is not None else {})},
                )
                deviations.append({"type": "OVERDELIVERY", "item": eq_name, "ordered": ordered_qty,
                                   "delivered": delivered_total, "excess": excess_qty, "issue": issue.number})
                findings.append({
                    "type": "OVERDELIVERY", "status": _lifecycle(issue), "item": eq_name,
                    "equipment_id": item.equipment_id,
                    "expected": {"ordered": ordered_qty},
                    "actual": {"delivered": delivered_total, "delivered_this_time": delivered_this},
                    "difference": {"excess": excess_qty},
                    "evidence": _evidence(delivery, item, order_item, po),
                    "impact": {"financial_impact": fin_impact, "schedule_impact_days": None,
                               "message": f"Излишек {excess_qty:g} ед. — капитал заморожен, потребность проекта не увеличена"},
                    "action": "Решить: возврат поставщику или согласование оприходования излишка (ручное решение)",
                    "issue": {"id": issue.id, "number": issue.number, "status": issue.status},
                })
                await events.emit_event(session, event_type="OVERDELIVERY_DETECTED",
                                        entity_type="delivery", entity_id=delivery.id,
                                        payload={"issue": issue.number, "excess": excess_qty},
                                        organization_id=delivery.organization_id)

        # --- 3) P0-6: LATE_DELIVERY (promised/actual зафиксированы; UNKNOWN не выдумываем)
        promised = None
        if order_item is not None:
            promised = order_item.expected_date or (po.expected_delivery_date if po else None)
        actual_date = delivery.delivery_date or (delivery.received_at.date() if delivery.received_at else None)
        if promised is None or actual_date is None:
            schedule_status = "UNKNOWN" if schedule_status != "DEVIATIONS" else schedule_status
        else:
            days_late = (actual_date - promised).days
            if days_late > 0:
                schedule_status = "DEVIATIONS"
                entity_type = "purchase_order_item" if order_item is not None else "delivery_item"
                entity_id = order_item.id if order_item is not None else item.id
                # P0-6 дедуп иммутабельного факта: нарушение ЭТОЙ поставки уже
                # зафиксировано и закрыто → повторный аудит не создаёт новый Issue
                settled = await _resolved_issue_of_delivery(session, delivery, "LATE_DELIVERY", entity_type, entity_id)
                if settled is not None:
                    deviations.append({"type": "LATE_DELIVERY", "item": eq_name,
                                       "promised_date": promised.isoformat(),
                                       "actual_date": actual_date.isoformat(),
                                       "days_late": days_late, "issue": settled.number})
                    findings.append({
                        "type": "LATE_DELIVERY", "status": "RESOLVED", "item": eq_name,
                        "equipment_id": item.equipment_id,
                        "expected": {"promised_date": promised.isoformat()},
                        "actual": {"actual_date": actual_date.isoformat()},
                        "difference": {"days_late": days_late},
                        "evidence": _evidence(delivery, item, order_item, po),
                        "impact": {"financial_impact": None, "schedule_impact_days": int(settled.schedule_impact_days or days_late),
                                   "message": "Факт просрочки этой поставки уже зафиксирован и закрыт (RESOLVED ≠ «события не было»)"},
                        "action": "История нарушения сохранена в закрытом Issue и журнале аудита",
                        "issue": {"id": settled.id, "number": settled.number, "status": settled.status},
                    })
                else:
                    title = f"Просрочка поставки: {eq_name} — {days_late} дн. (обещано {promised.isoformat()})"
                    description = "; ".join([
                        f"Обещанная дата: {promised.isoformat()}",
                        f"Фактическая дата: {actual_date.isoformat()}",
                        f"Опоздание: {days_late} дн.",
                        "Факт нарушения сохраняется в истории после закрытия",
                    ])
                    issue, created = await create_issue(
                        session,
                        organization_id=delivery.organization_id,
                        project_id=delivery.project_id,
                        title=title,
                        issue_type="LATE_DELIVERY",
                        description=description,
                        severity="HIGH",
                        source_type="DELIVERY_AUDIT", source_id=delivery.id,
                        entity_type=entity_type, entity_id=entity_id,
                        schedule_impact_days=days_late,
                        expected_value={"promised_date": promised.isoformat()},
                        actual_value={"actual_date": actual_date.isoformat()},
                        difference={"days_late": days_late},
                        notify_users=notify_users,
                        refresh={"title": title, "description": description,
                                 "schedule_impact_days": days_late,
                                 "expected_value": {"promised_date": promised.isoformat()},
                                 "actual_value": {"actual_date": actual_date.isoformat()},
                                 "difference": {"days_late": days_late}},
                    )
                    if delivery.status in _DELIVERY_ACCEPTED:
                        # поставка уже принята → факт получен, lifecycle закрывается
                        # в этом же прогоне (нарушение остаётся в истории)
                        await resolve_issue(
                            session, issue, auto=True, source="DELIVERY_AUDIT",
                            resolution=(f"Автоматически закрыто Delivery Audit: поставка {delivery.number} принята — "
                                        f"факт опоздания {days_late} дн. сохранён в истории аудита."))
                    deviations.append({"type": "LATE_DELIVERY", "item": eq_name,
                                       "promised_date": promised.isoformat(),
                                       "actual_date": actual_date.isoformat(),
                                       "days_late": days_late, "issue": issue.number})
                    findings.append({
                        "type": "LATE_DELIVERY", "status": _lifecycle(issue), "item": eq_name,
                        "equipment_id": item.equipment_id,
                        "expected": {"promised_date": promised.isoformat()},
                        "actual": {"actual_date": actual_date.isoformat()},
                        "difference": {"days_late": days_late},
                        "evidence": _evidence(delivery, item, order_item, po),
                        "impact": {"financial_impact": None, "schedule_impact_days": days_late,
                                   "message": f"Поставка позже обещанной даты на {days_late} дн.; влияние на график проекта учитывается Demand Coverage (ETA/risk)"},
                        "action": "Зафиксировать нарушение в истории поставщика; закрытие — после приёмки поставки",
                        "issue": {"id": issue.id, "number": issue.number, "status": issue.status},
                    })
                    await events.emit_event(session, event_type="LATE_DELIVERY_DETECTED",
                                            entity_type="delivery", entity_id=delivery.id,
                                            payload={"issue": issue.number, "days_late": days_late},
                                            organization_id=delivery.organization_id)
            elif schedule_status != "DEVIATIONS":
                schedule_status = "OK"

        # --- 4) P0-6: PRICE_DEVIATION (baseline — согласованная цена заказа; UNKNOWN не выдумываем)
        actual_price = float(item.unit_price) if item.unit_price is not None else None
        if baseline_price is None or actual_price is None:
            if price_status != "DEVIATIONS":
                price_status = "UNKNOWN"
        else:
            delta = _r2(actual_price - baseline_price)
            if abs(delta) >= 0.005:
                price_status = "DEVIATIONS"
                delta_pct = round(delta / baseline_price * 100, 2) if baseline_price else None
                fin_impact = _r2(delta * delivered_this)
                entity_type = "purchase_order_item" if order_item is not None else "delivery_item"
                entity_id = order_item.id if order_item is not None else item.id
                # P0-6 дедуп иммутабельного факта: ценовое отклонение ЭТОЙ поставки
                # уже зафиксировано и закрыто («сверили накладную, согласовали») →
                # повторный аудит не создаёт новый Issue, история — факт
                settled = await _resolved_issue_of_delivery(session, delivery, "PRICE_DEVIATION", entity_type, entity_id)
                if settled is not None:
                    deviations.append({"type": "PRICE_DEVIATION", "item": eq_name,
                                       "baseline_price": _r2(baseline_price),
                                       "actual_price": _r2(actual_price),
                                       "delta": delta, "delta_percent": delta_pct,
                                       "financial_impact": fin_impact, "issue": settled.number})
                    findings.append({
                        "type": "PRICE_DEVIATION", "status": "RESOLVED", "item": eq_name,
                        "equipment_id": item.equipment_id,
                        "expected": {"baseline_price": _r2(baseline_price)},
                        "actual": {"actual_price": _r2(actual_price)},
                        "difference": {"delta": delta, "delta_percent": delta_pct},
                        "evidence": _evidence(delivery, item, order_item, po),
                        "impact": {"financial_impact": fin_impact, "schedule_impact_days": None,
                                   "message": "Отклонение цены этой поставки уже зафиксировано и закрыто — исторический факт сохраняется"},
                        "action": "История отклонения цены сохранена в закрытом Issue",
                        "issue": {"id": settled.id, "number": settled.number, "status": settled.status},
                    })
                else:
                    pct_txt = f"{delta_pct:+g}%" if delta_pct is not None else ""
                    title = (f"Отклонение цены: {eq_name} — "
                             f"{baseline_price:g} → {actual_price:g} {pct_txt}".strip())
                    description = "; ".join([
                        f"Согласованная цена (заказ): {baseline_price:g}",
                        f"Фактическая цена (накладная): {actual_price:g}",
                        f"Отклонение: {delta:+g}",
                        *( [f"Отклонение: {delta_pct:+g}%"] if delta_pct is not None else [] ),
                        f"Финансовое влияние поставки: {fin_impact:+g}",
                        "Историческое отклонение сохраняется как факт",
                    ])
                    issue, created = await create_issue(
                        session,
                        organization_id=delivery.organization_id,
                        project_id=delivery.project_id,
                        title=title,
                        issue_type="PRICE_DEVIATION",
                        description=description,
                        severity="MEDIUM",
                        source_type="DELIVERY_AUDIT", source_id=delivery.id,
                        entity_type=entity_type, entity_id=entity_id,
                        expected_value={"baseline_price": _r2(baseline_price)},
                        actual_value={"actual_price": _r2(actual_price)},
                        difference={"delta": delta, "delta_percent": delta_pct},
                        financial_impact=fin_impact,
                        notify_users=notify_users,
                        refresh={"title": title, "description": description,
                                 "expected_value": {"baseline_price": _r2(baseline_price)},
                                 "actual_value": {"actual_price": _r2(actual_price)},
                                 "difference": {"delta": delta, "delta_percent": delta_pct},
                                 "financial_impact": fin_impact},
                    )
                    deviations.append({"type": "PRICE_DEVIATION", "item": eq_name,
                                       "baseline_price": _r2(baseline_price),
                                       "actual_price": _r2(actual_price),
                                       "delta": delta, "delta_percent": delta_pct,
                                       "financial_impact": fin_impact, "issue": issue.number})
                    findings.append({
                        "type": "PRICE_DEVIATION", "status": _lifecycle(issue), "item": eq_name,
                        "equipment_id": item.equipment_id,
                        "expected": {"baseline_price": _r2(baseline_price)},
                        "actual": {"actual_price": _r2(actual_price)},
                        "difference": {"delta": delta, "delta_percent": delta_pct},
                        "evidence": _evidence(delivery, item, order_item, po),
                        "impact": {"financial_impact": fin_impact, "schedule_impact_days": None,
                                   "message": f"Отклонение цены {delta:+g} × {delivered_this:g} ед. = {fin_impact:+g}; влияние на стоимость/маржу проекта"},
                        "action": "Сверить накладную с заказом; при подтверждении — согласовать дополнительные затраты",
                        "issue": {"id": issue.id, "number": issue.number, "status": issue.status},
                    })
                    await events.emit_event(session, event_type="PRICE_DEVIATION_DETECTED",
                                            entity_type="delivery", entity_id=delivery.id,
                                            payload={"issue": issue.number, "delta": delta},
                                            organization_id=delivery.organization_id)
            elif price_status != "DEVIATIONS":
                price_status = "OK"

        # --- 5) W15-A1 (R-10-038, ТЗ 10.38): article / manufacturer / serial / condition.
        # Нет данных для вывода → NOT_CHECKED (не pass/fail — отклонение не выдумывается).
        order_eq_row = None
        if order_item is not None and order_item.equipment_id:
            order_eq_row = (await session.execute(
                select(Equipment).where(Equipment.id == order_item.equipment_id))).scalars().first()
        # article (артикул): part_number позиции поставки vs заказа
        d_part = (eq_row.part_number or "").strip().casefold() if (eq_row is not None and eq_row.part_number) else None
        o_part = (order_eq_row.part_number or "").strip().casefold() if (order_eq_row is not None and order_eq_row.part_number) else None
        if d_part is None or o_part is None:
            article_flags.append("NOT_CHECKED")
        elif d_part != o_part:
            article_flags.append("DEVIATIONS")
            findings.append({
                "type": "ARTICLE_CHECK", "status": "DEVIATIONS", "aspect": "article",
                "item": eq_name, "equipment_id": item.equipment_id,
                "expected": {"part_number": order_eq_row.part_number},
                "actual": {"part_number": eq_row.part_number},
                "evidence": _evidence(delivery, item, order_item, po),
                "impact": {"message": "Артикул поставленной позиции не совпадает с заказанной"},
                "action": "Сверить артикулы заказа и накладной; при расхождении — возврат или согласование",
            })
        else:
            article_flags.append("OK")
        # manufacturer: производитель оборудования поставки vs заказа
        if eq_row is None or order_eq_row is None or not eq_row.manufacturer_id or not order_eq_row.manufacturer_id:
            manufacturer_flags.append("NOT_CHECKED")
        elif eq_row.manufacturer_id != order_eq_row.manufacturer_id:
            manufacturer_flags.append("DEVIATIONS")
            findings.append({
                "type": "MANUFACTURER_CHECK", "status": "DEVIATIONS", "aspect": "manufacturer",
                "item": eq_name, "equipment_id": item.equipment_id,
                "expected": {"manufacturer_id": order_eq_row.manufacturer_id},
                "actual": {"manufacturer_id": eq_row.manufacturer_id},
                "evidence": _evidence(delivery, item, order_item, po),
                "impact": {"message": "Производитель поставленной позиции не совпадает с заказанной"},
                "action": "Проверить происхождение позиции; при подмене — WRONG_ITEM/замена через согласование",
            })
        else:
            manufacturer_flags.append("OK")
        # serial: серийные номера позиции (ТЗ 33 ч.2, 9.54); не предоставлены → NOT_CHECKED
        serials = item.serial_numbers if isinstance(item.serial_numbers, list) else None
        if serials:
            serial_flags.append("OK")
        else:
            serial_flags.append("NOT_CHECKED")
            findings.append({
                "type": "SERIAL_CHECK", "status": "NOT_CHECKED", "aspect": "serial",
                "item": eq_name, "equipment_id": item.equipment_id,
                "expected": {"serial_numbers": "предоставлены поставщиком"},
                "actual": {"serial_numbers": None},
                "evidence": _evidence(delivery, item, order_item, po),
                "impact": {"message": "Серийные номера не предоставлены — аспект не проверен (не pass/fail)"},
                "action": "Запросить серийные номера у поставщика/приёмки (ТЗ 33 ч.2)",
            })
        # condition: состояние позиции при приёмке (OK | DAMAGED | REPLACED | DEVIATION)
        if not item.condition:
            condition_flags.append("NOT_CHECKED")
        elif item.condition in ("DAMAGED", "DEVIATION"):
            condition_flags.append("DEVIATIONS")
            findings.append({
                "type": "CONDITION_CHECK", "status": "DEVIATIONS", "aspect": "condition",
                "item": eq_name, "equipment_id": item.equipment_id,
                "expected": {"condition": "OK"},
                "actual": {"condition": item.condition},
                "evidence": _evidence(delivery, item, order_item, po),
                "impact": {"message": f"Состояние позиции при осмотре: {item.condition}"},
                "action": "Оформить отклонение приёмки (rejected_quantity) или согласование",
            })
        else:
            condition_flags.append("OK")

    # --- W15-A1 (R-10-038): агрегат 8 аспектов осмотра (ТЗ 10.38) — статус аспекта:
    # DEVIATIONS (есть отклонение) > OK (есть проверенные без отклонений) > NOT_CHECKED
    def _aspect_status(flags: list[str]) -> str:
        if "DEVIATIONS" in flags:
            return "DEVIATIONS"
        if flags and all(f == "OK" for f in flags) and flags:
            return "OK"
        if "OK" in flags:
            return "OK"
        return "NOT_CHECKED"

    article_status = _aspect_status(article_flags)
    manufacturer_status = _aspect_status(manufacturer_flags)
    serial_status = _aspect_status(serial_flags)
    condition_status = _aspect_status(condition_flags)
    aspects = {
        "quantity": quantity_status, "equipment": equipment_status,
        "article": article_status, "manufacturer": manufacturer_status,
        "serial": serial_status, "condition": condition_status,
        "documentation": document_status, "substitution": substitution_status,
    }
    for aspect, status, ftype in (
            ("article", article_status, "ARTICLE_CHECK"),
            ("manufacturer", manufacturer_status, "MANUFACTURER_CHECK"),
            ("serial", serial_status, "SERIAL_CHECK"),
            ("condition", condition_status, "CONDITION_CHECK"),
            ("documentation", document_status, "DOCUMENTATION_CHECK")):
        if status == "OK" or any(f.get("type") == ftype for f in findings):
            continue
        findings.append({
            "type": ftype, "status": status, "aspect": aspect,
            "item": None, "equipment_id": None,
            "expected": {"data": "данные осмотра/документы"},
            "actual": {"data": None},
            "impact": {"message": f"Аспект «{aspect}»: данных для проверки нет — NOT_CHECKED (не pass/fail)"},
            "action": "Дополнить данные приёмки (осмотр/документы) для вердикта по аспекту",
        })

    # --- Lifecycle: LATE_DELIVERY закрывается, когда фактическая поставка получена/принята
    # (инлайн при обнаружении выше); факт нарушения остаётся в истории (resolution,
    # audit, findings прошлых прогонов). Повторный аудит принятой поставки ссылается
    # на закрытые Issues через гвард _resolved_issue_of_delivery — без дублирования циклов.

    overall = "OK" if not deviations else "DEVIATIONS"
    audit_row = DeliveryAudit(
        organization_id=delivery.organization_id, delivery_id=delivery.id, status=overall,
        quantity_status=quantity_status, equipment_status=equipment_status,
        document_status=document_status, substitution_status=substitution_status,
        overdelivery_status=overdelivery_status, schedule_status=schedule_status,
        price_status=price_status,
        # W15-A1 (R-10-038): аспекты входного контроля 10.38 — 8 факторов в aspects
        summary={"deviations": deviations, "findings": findings, "aspects": aspects},
        audited_by=None, audited_at=utcnow(),
    )
    session.add(audit_row)
    if deviations:
        await events.emit_event(session, event_type="SHORTAGE_DETECTED", entity_type="delivery", entity_id=delivery.id,
                                payload={"deviations": deviations}, organization_id=delivery.organization_id)
    await events.emit_event(session, event_type="DELIVERY_AUDITED", entity_type="delivery", entity_id=delivery.id,
                            payload={"status": overall}, organization_id=delivery.organization_id)
    await audit.audit(session, entity_type="delivery", entity_id=delivery.id, action="AUDIT",
                      new_value={"status": overall, "deviations": len(deviations)}, source="WORKER",
                      organization_id=delivery.organization_id)
    return audit_row


async def resolve_late_delivery_issues(session: AsyncSession, delivery: Delivery) -> list[dict]:
    """P0-6: авто-закрытие LATE_DELIVERY Issues принятой поставки (lifecycle типа).

    Вызывается из transition-эндпоинта (RECEIVED/INSPECTION → ACCEPTED/PARTIALLY_ACCEPTED)
    и инлайн из аудита при обнаружении на уже принятой поставке. Условие resolution:
    «фактическая поставка получена». Закрываются ТОЛЬКО собственные авто-Issue аудита
    ЭТОЙ поставки (source_type=DELIVERY_AUDIT, source_id=delivery.id — точная привязка;
    entity = позиции заказа/поставки этой поставки) из открытых статусов — ручные
    Issues, чужие поставки и финальные решения человека не перезаписываются. Факт
    нарушения сохраняется: RESOLVED ≠ «события не было» — resolution, resolved_at,
    audit, журнал findings прошлых прогонов остаются.
    """
    items = (await session.execute(select(DeliveryItem).where(DeliveryItem.delivery_id == delivery.id))).scalars().all()
    po_item_ids = [i.purchase_order_item_id for i in items if i.purchase_order_item_id]
    dlv_item_ids = [i.id for i in items]
    if not po_item_ids and not dlv_item_ids:
        return []
    rows = (await session.execute(select(Issue).where(
        Issue.organization_id == delivery.organization_id,
        Issue.source_type == "DELIVERY_AUDIT",
        Issue.source_id == delivery.id,
        Issue.type == "LATE_DELIVERY",
        Issue.status.in_(AUTO_RESOLVABLE_STATUSES),
    ))).scalars().all()
    resolved: list[dict] = []
    for issue in rows:
        days = int(issue.schedule_impact_days or 0)
        await resolve_issue(
            session, issue, auto=True, source="DELIVERY_AUDIT",
            resolution=(f"Автоматически закрыто Delivery Audit: поставка {delivery.number} принята — "
                        f"факт опоздания {days} дн. сохранён в истории аудита."),
        )
        resolved.append({"issue_id": issue.id, "number": issue.number, "type": issue.type,
                         "days_late": days})
    return resolved
