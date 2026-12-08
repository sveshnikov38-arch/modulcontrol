"""CRUD-маршруты для сущностей без спец-логики: clients, suppliers, leads, equipment, warehouses, knowledge, tags..."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter
from sqlalchemy import func, select, update as sa_update
from app.api.v1.crud import ResourceSpec, build_crud_router
from app.core.errors import BusinessRuleBlocked, ConflictError, NotFound, ValidationFailed
from app.models.commercial import (
    Client, ClientContact, Lead, Rfq, Supplier, SupplierContact,
)
from app.models.equipment import Equipment, EquipmentAlternative, EquipmentCategory, EquipmentParameter, Manufacturer, SupplierOffer, SupplierPriceHistory
from app.models.execution import Act, AsBuiltDocument, InstalledEquipment, Task, WorkPackage
from app.models.finance import Budget, Cost, Issue, Revenue, Risk, ApprovalRequest
from app.models.integrations import EmailMessage, WebhookEndpoint
from app.models.ai import KnowledgeEntry as KE
from app.models.quotes import Quote
from app.models.projects import ChangeRequest, Contract, Project, Specification, SpecificationItem
from app.models.documents import Document
from app.models.procurement import ProcurementRequest, PurchaseOrder, SupplierQuote
from app.models.supply import Delivery, DeliveryItem, StockItem, Warehouse
from app.models.system import Comment

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.db import get_session
from app.core.context import AuthContext, get_auth
from app.core.envelope import ok
from sqlalchemy import select

router = APIRouter()


# ---------- Guards + ручной каскад перед удалением (SQLite: FK off, см. crud.py) ----------

def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


async def _installed_equipment_material_gate(session: AsyncSession, data: dict, payload: dict | None = None) -> None:
    """P1-6: материальные ворота монтажа (единственный путь создания InstalledEquipment —
    generic CRUD). Уровни разделены: BLOCKED (поставки нет — обхода нет),
    OVERRIDE_REQUIRED (превышение поставки — только с явным gate_override_reason,
    причина фиксируется в notes записи и audit), PASS/WARNING (разрешено)."""
    from app.core.errors import BusinessRuleBlocked, ValidationFailed
    from app.services.execution_gate_service import (
        GATE_BLOCKED, GATE_OVERRIDE_REQUIRED, OVERRIDE_MARKER, evaluate_material_gate)

    result = await evaluate_material_gate(
        session, project_id=data.get("project_id"), equipment_id=data.get("equipment_id"),
        quantity=float(data.get("quantity") or 1), delivery_item_id=data.get("delivery_item_id"))
    if result["status"] == GATE_BLOCKED:
        raise ValidationFailed("; ".join(result["reasons"]))
    if result["status"] == GATE_OVERRIDE_REQUIRED:
        override_reason = str((payload or {}).get("gate_override_reason") or data.get("gate_override_reason") or "").strip()
        if not override_reason:
            raise BusinessRuleBlocked(
                "; ".join(result["reasons"]) +
                " | Передайте gate_override_reason для явного override (фиксируется в audit)")
        notes = (data.get("notes") or "").strip()
        marker = f"{OVERRIDE_MARKER} {override_reason} | ворота: {result['reasons'][0]}"
        data["notes"] = f"{notes} {marker}".strip()[:2000]


async def _validate_delivery_create(session: AsyncSession, data: dict, payload: dict | None = None) -> None:
    """P0-5 (инвариант отсутствия двойного счёта): поставка, привязанная к заказу,
    учитывается в покрытии проекта ЭТОГО заказа. Разные project_id у поставки и
    заказа привели бы к учёту одних и тех же физических единиц в потребности
    двух проектов. project_id отсутствует → наследуется из заказа.

    Roadmap §16 (изоляция): заказ должен принадлежать организации создателя
    поставки — кросс-tenant ссылка неотличима от несуществующего заказа
    (существование чужого заказа не раскрывается)."""
    po_id = data.get("purchase_order_id")
    if not po_id:
        return
    po = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.id == po_id))).scalars().first()
    if not po or po.organization_id != data.get("organization_id"):
        from app.core.errors import ValidationFailed

        raise ValidationFailed("Заказ не найден: purchase_order_id недействителен")
    po_project = po.project_id
    body_project = data.get("project_id")
    if body_project and po_project and body_project != po_project:
        from app.core.errors import ValidationFailed

        raise ValidationFailed(
            "Поставка не может быть привязана к проекту, отличному от проекта заказа: "
            "одна физическая единица учитывается в потребности только одного проекта "
            "(защита от двойного счёта покрытия, P0-5)",
            details={"purchase_order_id": po_id, "po_project_id": po_project,
                     "body_project_id": body_project})
    if not body_project and po_project:
        data["project_id"] = po_project


async def _validate_delivery_update(session: AsyncSession, instance, data: dict,
                                    payload: dict) -> None:
    """Roadmap §16: PATCH поставки не может перевязать заказ небезопасно.

    - заказ должен существовать и принадлежать организации поставки
      (кросс-tenant перевязка невозможна);
    - перевязка запрещена, когда поставка уже принята (позиции ссылаются на
      позиции текущего заказа — изоляция аудита P0-6);
    - проект поставки должен оставаться проектом заказа (двойной счёт P0-5).
    """
    new_po_id = data.get("purchase_order_id")
    if new_po_id is None or new_po_id == instance.purchase_order_id:
        return
    po = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.id == new_po_id))).scalars().first()
    if not po or po.organization_id != instance.organization_id:
        from app.core.errors import ValidationFailed

        raise ValidationFailed("Заказ не найден: purchase_order_id недействителен")
    item_count = (await session.execute(select(func.count()).select_from(DeliveryItem).where(
        DeliveryItem.delivery_id == instance.id))).scalar() or 0
    if item_count > 0 or instance.status not in (None, "EXPECTED"):
        from app.core.errors import ValidationFailed

        raise ValidationFailed(
            "Перевязка заказа запрещена: поставка уже принята и содержит позиции, "
            "ссылающиеся на позиции текущего заказа (изоляция аудита поставок, P0-6)",
            details={"delivery_id": instance.id, "status": instance.status,
                     "items": int(item_count)})
    target_project = data.get("project_id", instance.project_id)
    if po.project_id and target_project and po.project_id != target_project:
        from app.core.errors import ValidationFailed

        raise ValidationFailed(
            "Поставка не может быть привязана к проекту, отличному от проекта заказа "
            "(защита от двойного счёта покрытия, P0-5)",
            details={"purchase_order_id": new_po_id, "po_project_id": po.project_id,
                     "delivery_project_id": target_project})


async def _lead_before_delete(session: AsyncSession, lead: Lead) -> None:
    """Лид удаляется мягко (deleted_at); RFQ отвязываем — семантика ondelete=SET NULL."""
    await session.execute(sa_update(Rfq).where(Rfq.lead_id == lead.id).values(lead_id=None))


async def _rfq_before_delete(session: AsyncSession, rfq: Rfq) -> None:
    """Удаление RFQ — мягкое (deleted_at, Task 26-e): договор/проект блокируют;
    требования/уточнения/документы СОХРАНЯЮТСЯ (история и восстановимость) —
    физический каскад убран: родитель остаётся в БД."""
    quotes_n = (await session.execute(
        select(func.count()).select_from(Quote).where(Quote.rfq_id == rfq.id))).scalar() or 0
    if quotes_n:
        raise BusinessRuleBlocked(
            f"Нельзя удалить RFQ: с ним связаны КП ({quotes_n}). Сначала удалите КП.")
    projects_n = (await session.execute(
        select(func.count()).select_from(Project).where(Project.rfq_id == rfq.id))).scalar() or 0
    if projects_n:
        raise BusinessRuleBlocked(
            f"Нельзя удалить RFQ: на его основе созданы проекты ({projects_n}).")


async def _rfq_after_write(session: AsyncSession, rfq: Rfq) -> None:
    """W15-A2 (R-10-088, ТЗ 10.88): пиннинг версии RFQ-workflow на момент создания.

    after_write-хук generic-CRUD (create и PATCH): WorkflowInstance ставится
    один раз (идемпотентно — см. workflow_versioning_service.pin_instance), поэтому
    PATCH лишь читает. Fail-open с журналом: сбой пиннинга версии не ломает
    создание RFQ (версионирование — метаданные миграционной политики, не контур).
    """
    try:
        from app.services import workflow_versioning_service

        await workflow_versioning_service.pin_instance(
            session, rfq.organization_id, "RFQ", rfq.id)
    except Exception:  # noqa: BLE001 — fail-open, зафиксировано в логе
        import logging

        logging.getLogger("modulcontrol.workflow_versioning").exception(
            "rfq_workflow_pin_failed", extra={"props": {"rfq_id": rfq.id}})


# ---------- P1.5: производная выручка акта (act → REVENUE, финансовый контракт) ----------

async def _validate_act_create(session: AsyncSession, data: dict, payload: dict | None = None) -> None:
    """Организационная изоляция закрывающего документа (roadmap §15):
    акт может ссылаться только на проект СВОЕЙ организации; пакет работ,
    если указан, обязан принадлежать тому же проекту. Иначе утверждённый
    акт мог бы признать выручку по чужому проекту (cross-tenant)."""
    from app.core.errors import ValidationFailed
    from app.models.execution import WorkPackage

    project = (await session.execute(
        select(Project).where(Project.id == data.get("project_id")))).scalars().first()
    if not project or project.organization_id != data.get("organization_id"):
        raise ValidationFailed("Проект акта недоступен в вашей организации")
    wp_id = data.get("work_package_id")
    if wp_id:
        wp = (await session.execute(
            select(WorkPackage).where(WorkPackage.id == wp_id))).scalars().first()
        if not wp or wp.project_id != project.id:
            raise ValidationFailed(
                "Пакет работ не принадлежит проекту акта")


async def _validate_act_update(session: AsyncSession, instance, data: dict,
                               payload: dict) -> None:
    """D-1 (W5, 25.10.2026): заморозка суммы акта, прошедшего утверждение.

    После перехода акта в APPROVED сумма не изменяется тихо: generic PATCH
    поля amount → 409 ACT_AMOUNT_FROZEN (семантика конфликта состояния,
    не 403). No-op PATCH (та же сумма) разрешён — идемпотентная правка без
    изменения значения не является коррекцией.

    Корректирующий коммит (W5 интеграционная приёмка, 25.10.2026): заморозка
    ДЕЙСТВУЕТ ПОСЛЕ УТВЕРЖДЕНИЯ НЕ ОБРАТИМО — маркер «был утверждён» это
    факт approved_by (пишется только сервером на SUBMITTED→APPROVED и
    сохраняется при последующих переходах как историческое доказательство).
    Аннулированный (REJECTED) или возвращённый на доработку (DRAFT) акт,
    прошедший утверждение, сумму СМЕНИТЬ НЕ МОЖЕТ: иначе смена статуса
    обнуляла бы заморозку и та же запись меняла бы сумму без новой версии
    (обход D-1). Легальная коррекция — ОТДЕЛЬНАЯ ЗАПИСЬ-ВЕРСИЯ, связанная
    с исходной: POST /acts/{id}/correct (execution.approve, причина
    обязательна) создаёт версию N+1 (DRAFT) с суммой-переносом; исходная
    утверждённая запись сохраняется неизменной (сумма/номер/approved_by),
    новая версия проходит повторное согласование (DRAFT→SUBMITTED→ворота
    D-1→APPROVED). Revenue синхронна фактическому состоянию каждой версии
    (sync_act_revenue), заднего пересчёта нет.
    """
    ever_approved = getattr(instance, "approved_by", None) is not None
    if (instance.status != "APPROVED" and not ever_approved) or "amount" not in data:
        return
    new_amount = data.get("amount")
    try:
        changed = new_amount is None or float(new_amount) != float(instance.amount or 0)
    except (TypeError, ValueError):
        changed = True
    if changed:
        from app.core.errors import ConflictError

        raise ConflictError(
            "Сумма акта, прошедшего утверждение, заморожена (D-1): изменение утверждённой "
            "суммы выполняется только через новую версию — POST /acts/{id}/correct "
            "создаёт версию N+1 (DRAFT), связанную с исходной, с повторным "
            "согласованием (SUBMITTED→ворота D-1→APPROVED); тихое изменение суммы "
            "утверждённого акта запрещено, исходная утверждённая запись сохраняется",
            code="ACT_AMOUNT_FROZEN",
            details={"act_id": instance.id, "status": instance.status,
                     "version_number": getattr(instance, "version_number", 1),
                     "frozen_amount": float(instance.amount or 0)})


async def _act_revenue_sync(session: AsyncSession, act: Act) -> None:
    """P1.5 (FLAG 2): цепочка act → Revenue подключена к generic CRUD актов.

    APPROVED-акт с суммой обязан иметь производную Revenue(ACTUAL, source_type=ACT);
    любое иное состояние (DRAFT/SUBMITTED/REJECTED/нет суммы) — производная запись
    снимается. Синхронизация идемпотентна (finance_service.sync_act_revenue).
    """
    from app.services import finance_service

    await finance_service.sync_act_revenue(session, act)


async def _act_revenue_purge(session: AsyncSession, act: Act) -> None:
    """P1.5: удаление акта снимает его производную Revenue (нет сироты без источника).

    D-1 версионирование (корректирующий коммит W5, 25.10.2026): исходная
    версия, замещённая коррекцией (superseded_by_act_id), НЕ УДАЛЯЕТСЯ —
    она финансовое доказательство утверждённой суммы; удаление разорвало бы
    цепочку версий и стёрло исходную утверждённую запись → 409
    ACT_SUPERSEDED. Замещающие версии (supersedes_act_id задан, преемника
    нет) удаляются по общим правилам (Revenue-гард сохранён).
    """
    if getattr(act, "superseded_by_act_id", None):
        from app.core.errors import ConflictError

        raise ConflictError(
            "Исходная версия акта замещена коррекцией и не удаляется (D-1): запись — "
            "финансовое доказательство утверждённой суммы, цепочка версий должна "
            "сохраняться; удаление доступно только актуальным (незамещённым) версиям",
            code="ACT_SUPERSEDED",
            details={"act_id": act.id, "superseded_by_act_id": act.superseded_by_act_id,
                     "version_number": getattr(act, "version_number", 1)})
    existing = (await session.execute(
        select(Revenue).where(Revenue.source_type == "ACT", Revenue.source_id == act.id))).scalars().first()
    if existing:
        await session.delete(existing)
        await session.flush()


# ---------- GAP-083 (W2-8, путь D-3): полиморфная ссылка documents.entity_id ----------
# Документы закрывают обязательные требования handover/closure gate
# (_missing_documents ищет по entity_type/entity_id БЕЗ org-фильтра — ссылка
# адресует проект напрямую). Раньше generic POST/PATCH /documents принимал
# ЛЮБОЙ entity_id: пользователь org B мог привязать документ к проекту org A
# и «закрыть» чужой missing-документ (CONTRACT/SPECIFICATION/ACT/AS_BUILT) в
# воротах закрытия. P0 hardening в /documents/upload уже валидирует цель;
# здесь зеркальная валидация generic-пути (единая карта типов).
# Известные типы валидируются по org (чужая org неотличима от несуществующей —
# ТЗ 13.50, существование не раскрывается); неизвестные типы НЕ блокируются —
# та же политика, что в upload (вопрос владельцу: экзотические привязки).

_DOCUMENT_ENTITY_MODELS: dict[str, type] = {
    "project": Project, "contract": Contract, "quote": Quote, "rfq": Rfq,
    "client": Client, "supplier": Supplier, "purchase_order": PurchaseOrder,
    "delivery": Delivery, "act": Act, "specification": Specification,
}


async def _validate_document_link(session: AsyncSession, data: dict,
                                  payload: dict | None = None) -> None:
    """GAP-083 (путь D-3): полиморфная цель документа — только объект СВОЕЙ организации."""
    from app.core.errors import ValidationFailed

    entity_type = str(data.get("entity_type") or "").strip().lower()
    entity_id = data.get("entity_id")
    if not entity_type or not entity_id:
        return
    model = _DOCUMENT_ENTITY_MODELS.get(entity_type)
    if model is None:
        return  # неизвестный тип — политика /documents/upload (не блокируем)
    target = (await session.execute(
        select(model).where(model.id == entity_id,
                            model.organization_id == data.get("organization_id")))).scalars().first()
    if not target:
        raise ValidationFailed(
            "Связанный объект не найден в вашей организации: entity_id недействителен",
            details={"entity_type": data.get("entity_type")})


async def _validate_document_link_update(session: AsyncSession, instance: Document,
                                         data: dict, payload: dict | None = None) -> None:
    """GAP-083: перевязка полиморфной цели через PATCH — та же проверка, что и при
    создании (изменяемые значения; entity_type берётся из существующей записи,
    если меняется только entity_id)."""
    merged = {
        "entity_type": data.get("entity_type", instance.entity_type),
        "entity_id": data.get("entity_id", instance.entity_id),
        "organization_id": instance.organization_id,
    }
    await _validate_document_link(session, merged)


async def _supplier_quote_price_history(session: AsyncSession, quote: SupplierQuote) -> None:
    """W2-3 (roadmap C-5, критерий 2): принятое КП поставщика фиксируется в
    истории цен (supplier_price_history, append-only ТЗ 9.26/12.30).

    Идемпотентность — по ссылке на КП (supplier_quote_id): повторный PATCH
    ACCEPTED / повторная обработка не создают дублей. Не-ACCEPTED статусы —
    no-op; ранее зафиксированные строки НЕ снимаются (история не перезаписывается).
    """
    from app.services import procurement_rules_service

    await procurement_rules_service.record_quote_price_history(session, quote)


# ---------- ФИНАНСОВЫЙ КАНОН: производное обязательство заказа (PO → COMMITTED COST) ----------

async def _po_finance_sync(session: AsyncSession, po: PurchaseOrder) -> None:
    """Канон: COMMITTED-запись заказа синхронна его сумме и статусу при любом
    create/PATCH generic-ресурса (place-order и transition синхронизируются отдельно).

    - сумма/статус изменены → Cost(amount=po.total) обновлён/снят (CANCELLED/DRAFT);
    - при наличии позиций расхождение «total ≠ Σ позиций» блокируется валидацией
      (аудит F-07: расхождение 753 340 vs 763 340 больше не возникает молча).
    """
    from app.services import finance_service

    await finance_service.ensure_po_total_consistent(session, po)
    await finance_service.sync_po_committed_cost(session, po)


# ---------- C-3: версии договоров (REQ-120) и правило «проект от ≥SIGNED» (В7) ----------

async def _contract_versions_sync(session: AsyncSession, contract: Contract) -> None:
    """C-3 (REQ-120): версии договора живут — v1 при создании, vN+1 при изменении
    VERSIONED-условий (append-only, «запрет переписывания»).

    Хук на generic create/PATCH; спец-путь from-quote фиксирует версии явно
    (app/api/v1/contracts.py). Идемпотентно: изменение только VERSIONED-полей
    создаёт версию, статусные переходы — нет (их фиксирует workflow-аудит).
    """
    from app.services.contract_version_service import sync_versions

    await sync_versions(session, contract)


async def _validate_supplier_create(session: AsyncSession, data: dict,
                                    payload: dict | None = None) -> None:
    """W14 Block F (R-04-065, ТЗ 4.56): UNIQUE(organization_id, name) поставщиков
    теперь гарантируется и на уровне БД (uq_suppliers_org_name, миграция 0046).
    Чтобы дубликат имени отдавался честным 409, а не IntegrityError→500,
    generic create предварительно проверяет имя (включая soft-удалённых
    поставщиков — они тоже занимают имя в уникальном индексе)."""
    name = str(data.get("name") or "").strip()
    if not name:
        return
    clash = (await session.execute(select(Supplier.id).where(
        Supplier.organization_id == data.get("organization_id"),
        Supplier.name == name))).scalar()
    if clash:
        from app.core.errors import ConflictError

        raise ConflictError(
            f"Поставщик с именем «{name}» уже существует в организации "
            "(UNIQUE(organization_id, name), R-04-065; дедуп-подсказки — "
            "GET /suppliers/duplicates/check)",
            code="SUPPLIER_NAME_EXISTS")


async def _validate_project_create(session: AsyncSession, data: dict,
                                   payload: dict | None = None) -> None:
    """C-3 (решение В7/Q11, флаг default-off): org.settings
    ["project_require_signed_contract"]=true → проект с привязкой договора
    допускается только от договора в статусе SIGNED и выше (409 BUSINESS_RULE_BLOCKED).

    D-C3-4 (фикс до верификации): crud.py вызывает validate_create-хуки с
    kwarg payload — его отсутствие в сигнатуре падало TypeError (500) на
    КАЖДОМ POST /projects (регресс канонических наборов lanes/procurement).

    Флаг выключен по умолчанию — ретро-политика 72 DRAFT-договоров отдельное
    решение владельца (Q11), живой контур не ломается. Существующая проверка
    FK (P1-8) не дублируется: несуществующий/чужой contract_id отклоняет FK.
    """
    contract_id = data.get("contract_id")
    if not contract_id:
        return
    from app.core.db import current_organization_id
    from app.models.tenancy import Organization

    org_id = current_organization_id.get()
    if not org_id:
        return
    org = (await session.execute(select(Organization).where(
        Organization.id == org_id))).scalars().first()
    if not org or not (org.settings or {}).get("project_require_signed_contract"):
        return
    contract = (await session.execute(select(Contract).where(
        Contract.id == contract_id, Contract.organization_id == org_id))).scalars().first()
    if not contract:
        return
    if contract.status not in ("SIGNED", "ACTIVE", "COMPLETED"):
        raise BusinessRuleBlocked(
            f"Правило организации (В7): проект создаётся только от договора в статусе "
            f"SIGNED и выше — договор {contract.number} в статусе «{contract.status}».")


async def _quote_before_delete(session: AsyncSession, quote: Quote) -> None:
    """Удаление КП — мягкое (deleted_at, Task 26-e): договор/проект блокируют;
    версии/позиции/margin checks СОХРАНЯЮТСЯ (история версий и diff) —
    физический каскад убран: родитель остаётся в БД."""
    contracts_n = (await session.execute(
        select(func.count()).select_from(Contract).where(Contract.quote_id == quote.id))).scalar() or 0
    if contracts_n:
        raise BusinessRuleBlocked(
            f"Нельзя удалить КП: на его основе заключены договоры ({contracts_n}).")
    projects_n = (await session.execute(
        select(func.count()).select_from(Project).where(Project.quote_id == quote.id))).scalar() or 0
    if projects_n:
        raise BusinessRuleBlocked(
            f"Нельзя удалить КП: с ним связаны проекты ({projects_n}).")


async def _change_before_delete(session: AsyncSession, cr: ChangeRequest) -> None:
    """W2-4: при удалении CR активные заявки согласования гасятся (CANCELLED) —
    чтобы в очереди согласований не оставались «вечные» заявки по несуществующей
    сущности (та же семантика, что у выхода КП из согласования в обход решения).
    Завершённые заявки сохраняются (история решений — ТЗ 10.56)."""
    from app.core.db import utcnow

    pendings = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.organization_id == cr.organization_id,
        ApprovalRequest.entity_type == "change", ApprovalRequest.entity_id == cr.id,
        ApprovalRequest.status == "PENDING"))).scalars().all()
    for p in pendings:
        p.status = "CANCELLED"
        p.completed_at = utcnow()


# ---------- D-3/D-7 (FINAL HARDENING): защита ручных финансовых записей ----------
# Единый контур входа фактов через generic API /costs и /revenues (UI-формы
# создания не имеют — любой клиентский путь проходит здесь). Системные
# синхронизации (PO→COMMITTED, delivery→ACTUAL, act→REVENUE) пишут через
# service-слой напрямую и этими guards НЕ затрагиваются.
#
# D-3: ручные ACTUAL-затраты — обязательное основание (description), автор/время/
# исходные данные (created_at/updated_at + audit_logs с user_id на каждое
# CREATE/UPDATE/DELETE), дедуп только по доказанной связи с первичным событием
# (source_type+source_id), НЕ по совпадению суммы/категории/даты.
# D-7: обычные записи — amount > 0; корректировки/сторнирования — отдельный тип
# источника CORRECTION с обязательной ссылкой на исходную строку (source_id),
# отрицательной суммой и защитой от избыточного сторнирования. Глобальные
# UNIQUE-ограничения НЕ вводятся: модель допускает несколько самостоятельных
# операций одного типа (несколько авансов по договору, несколько корректировок).

COST_SYSTEM_SOURCES = ("PURCHASE_ORDER", "DELIVERY")   # записи синхронизации заказов/поставок
REVENUE_SYSTEM_SOURCES = ("ACT",)                      # записи синхронизации актов
COST_USER_SOURCES = ("MANUAL", "AI", "CORRECTION", None)
REVENUE_USER_SOURCES = ("CONTRACT", "MANUAL", "CORRECTION", None)
CORRECTION = "CORRECTION"
_TOLERANCE = 0.01


def _amount_value(value) -> float | None:
    """amount как float или None (не число/пусто)."""
    if value is None or isinstance(value, bool) or isinstance(value, str):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


async def _validate_cost_create(session: AsyncSession, data: dict, payload: dict | None = None) -> None:
    """D-3/D-7: правила создания Cost через generic API (детали — над блоком guards)."""
    from app.core.errors import ValidationFailed

    source_type = data.get("source_type")
    status = data.get("status") or "PLANNED"
    amount = _amount_value(data.get("amount"))

    # Производные источники не создаются руками (только синхронизацией с первичным объектом)
    if source_type in COST_SYSTEM_SOURCES:
        raise ValidationFailed(
            f"source_type={source_type} — производная запись синхронизации заказа/поставки; "
            "через API затраты не создаются. Разместите заказ (PO) или примите поставку — "
            "факт/обязательство создаст синхронизатор.",
            details={"source_type": source_type})
    if source_type not in COST_USER_SOURCES:
        raise ValidationFailed(
            f"Недопустимый source_type затрат: {source_type}. Разрешены: MANUAL, AI, "
            "CORRECTION (корректировка со ссылкой на исходную строку).",
            details={"source_type": source_type})
    if status not in ("PLANNED", "ACTUAL"):
        # D-10: обязательства создаются размещением заказа, не ручной записью
        raise ValidationFailed(
            "Статус COMMITTED через ручное создание затрат недопустим: обязательства "
            "создаются размещением заказа (PO) и синхронизируются с ним (канон D-10).",
            details={"status": status})
    if amount is None:
        raise ValidationFailed("Сумма затраты обязательна и должна быть числом",
                               details={"amount": data.get("amount")})
    if status == "ACTUAL" and not str(data.get("description") or "").strip():
        # D-3: основание финансовой операции обязательно (аудируемая запись)
        raise ValidationFailed(
            "Для фактической затраты (ACTUAL) обязательно основание — заполните description",
            details={"field": "description", "status": status})
    if source_type == CORRECTION:
        await _validate_cost_correction(session, data, existing_amount=0.0)
    elif amount <= 0:
        # D-7: обычная операция — положительная сумма; отрицательные — только CORRECTION
        raise ValidationFailed(
            "Сумма обычной затраты должна быть положительной. Отрицательные суммы — "
            "только корректировки/сторнирование: source_type=CORRECTION со ссылкой "
            "source_id на исходную строку затрат.",
            details={"amount": amount, "hint_source_type": CORRECTION})
    if source_type == "MANUAL" and data.get("source_id"):
        # D-3: защита от случайного дублирования одного и того же первичного события.
        # НЕ запрещает независимые затраты с той же суммой/категорией/датой
        # (у них другой source_id/пустой).
        dup = (await session.execute(
            select(func.count()).select_from(Cost).where(
                Cost.organization_id == data["organization_id"],
                Cost.source_type == "MANUAL", Cost.source_id == data["source_id"],
                Cost.project_id == data.get("project_id")))).scalar() or 0
        if dup:
            raise ValidationFailed(
                "Затрата с этим первичным событием уже зарегистрирована "
                "(source_type=MANUAL, source_id совпадает) — возможное дублирование. "
                "Если операции независимы, не указывайте source_id или укажите "
                "собственный идентификатор события.",
                details={"duplicate_of": data["source_id"], "existing": int(dup),
                         "rule": "дедуп только по первичному событию, не по сумме/категории/дате"})


async def _validate_cost_correction(session: AsyncSession, data: dict, *, existing_amount: float) -> None:
    """D-7: корректировка затраты — ссылка на исходную строку, отрицательная сумма,
    без избыточного сторнирования. Исходная строка — пользовательский факт ACTUAL."""
    from app.core.errors import ValidationFailed

    original_id = data.get("source_id")
    if not original_id:
        raise ValidationFailed(
            "Корректировка обязана ссылаться на исходную запись затрат: заполните "
            "source_id идентификатором строки Cost, которая корректируется",
            details={"field": "source_id", "source_type": CORRECTION})
    original = (await session.execute(select(Cost).where(
        Cost.id == original_id, Cost.organization_id == data["organization_id"]))).scalars().first()
    if original is None:
        raise ValidationFailed("Исходная строка затрат не найдена: source_id недействителен",
                               details={"source_id": original_id})
    if original.source_type == CORRECTION:
        raise ValidationFailed(
            "Корректировка корректировки недопустима: source_id должен указывать на "
            "исходную строку факта, а не на другую корректировку",
            details={"source_id": original_id, "original_source_type": original.source_type})
    if original.status != "ACTUAL":
        raise ValidationFailed(
            "Корректировать можно только фактические строки (ACTUAL): обязательства "
            "заказов корректируются изменением заказа, плановые строки — удалением",
            details={"original_status": original.status, "source_id": original_id})
    if data.get("project_id") and original.project_id != data.get("project_id"):
        raise ValidationFailed(
            "Корректировка привязывается к проекту исходной строки затрат",
            details={"original_project_id": original.project_id,
                     "body_project_id": data.get("project_id")})
    if original.project_id:
        data["project_id"] = original.project_id
    if not str(data.get("description") or "").strip():
        raise ValidationFailed(
            "Для корректировки обязательно основание — заполните description "
            "(причина сторнирования)",
            details={"field": "description"})
    # категория наследуется от исходной строки (корректировка уменьшает её категорию)
    if not data.get("category"):
        data["category"] = original.category
    # статус наследуется: корректировка факта сама является фактом
    # (PLANNED-корректировка не изменила бы признанные суммы)
    data["status"] = original.status
    amount = _amount_value(data.get("amount"))
    if amount is None or amount >= 0:
        raise ValidationFailed(
            "Сумма корректировки (сторнирования) должна быть отрицательной — так в "
            "истории сохраняется след обычных операций: факт уменьшается явно",
            details={"amount": data.get("amount")})
    prior = (await session.execute(
        select(func.coalesce(func.sum(Cost.amount), 0.0)).where(
            Cost.source_type == CORRECTION, Cost.source_id == original.id,
            Cost.status == "ACTUAL"))).scalar() or 0.0
    corrected_total = float(prior) - existing_amount + amount
    if abs(corrected_total) > float(original.amount or 0) + _TOLERANCE:
        raise ValidationFailed(
            f"Избыточное сторнирование: сумма корректировок ({corrected_total:,.2f}) "
            f"превышает исходную затрату ({float(original.amount or 0):,.2f}).",
            details={"original_amount": float(original.amount or 0),
                     "prior_corrections": float(prior) - existing_amount,
                     "new_amount": amount})


async def _validate_cost_update(session: AsyncSession, instance: Cost, data: dict,
                                payload: dict | None = None) -> None:
    """D-3/D-7: правила изменения Cost через generic API."""
    from app.core.errors import ValidationFailed

    new_status = data.get("status") or instance.status
    new_source = data.get("source_type", instance.source_type)

    # Идентичность финансового факта (источник/событие) не переписывается:
    # ошибка — удалить запись (аудируется) и создать корректную заново
    if "source_type" in data and data["source_type"] != instance.source_type:
        raise ValidationFailed(
            "source_type финансовой записи не изменяется через PATCH (идентичность "
            "первичного события). Удалите запись (действие аудируется) и создайте "
            "корректную.", details={"field": "source_type"})
    if "source_id" in data and (data["source_id"] or None) != (instance.source_id or None):
        raise ValidationFailed(
            "source_id финансовой записи не изменяется через PATCH (идентичность "
            "первичного события).", details={"field": "source_id"})
    if new_source in COST_SYSTEM_SOURCES:
        raise ValidationFailed(
            f"source_type={new_source} — производная запись синхронизации; управляется "
            "первичным объектом (заказом/поставкой).",
            details={"source_type": new_source})
    if "status" in data:
        if data["status"] == "COMMITTED" and instance.status != "COMMITTED":
            raise ValidationFailed(
                "Статус COMMITTED через ручное изменение затрат недопустим: обязательства "
                "создаются размещением заказа (канон D-10).",
                details={"status": data["status"]})
        if instance.status == "ACTUAL" and data["status"] != "ACTUAL":
            # Факт не «расконсервируется» тихой сменой статуса: снятие факта —
            # корректировка (CORRECTION) или удаление записи, оба действия аудируются
            raise ValidationFailed(
                "Подтверждённый факт (ACTUAL) не переводится обратно в план. Для снятия "
                "факта используйте корректировку (source_type=CORRECTION со ссылкой "
                "source_id) или удаление записи — оба действия остаются в истории аудита.",
                details={"from_status": instance.status, "to_status": data["status"]})
    resulting_status = new_status
    resulting_description = data.get("description", instance.description)
    if resulting_status == "ACTUAL" and not str(resulting_description or "").strip():
        raise ValidationFailed(
            "Фактическая затрата (ACTUAL) требует основание — заполните description",
            details={"field": "description"})
    if new_source == CORRECTION:
        await _validate_cost_correction(
            session, {"source_id": data.get("source_id", instance.source_id),
                      "project_id": data.get("project_id", instance.project_id),
                      "category": data.get("category"),
                      "description": resulting_description,
                      "amount": data.get("amount", instance.amount),
                      "organization_id": instance.organization_id},
            existing_amount=float(instance.amount or 0))
    elif "amount" in data:
        amount = _amount_value(data["amount"])
        if amount is None or amount <= 0:
            raise ValidationFailed(
                "Сумма обычной затраты должна быть положительной. Отрицательные суммы — "
                "только корректировки: source_type=CORRECTION со ссылкой на исходную "
                "строку (создаётся новой записью).",
                details={"amount": data["amount"]})


async def _validate_revenue_create(session: AsyncSession, data: dict, payload: dict | None = None) -> None:
    """D-3/D-7: правила создания Revenue через generic API (симметрично costs)."""
    from app.core.errors import ValidationFailed

    source_type = data.get("source_type")
    status = data.get("status") or "PLANNED"
    amount = _amount_value(data.get("amount"))
    if source_type in REVENUE_SYSTEM_SOURCES:
        raise ValidationFailed(
            "source_type=ACT — производная выручка акта; создаётся синхронизатором при "
            "статусе акта APPROVED. Создайте/утвердите акт выполнения работ.",
            details={"source_type": source_type})
    if source_type not in REVENUE_USER_SOURCES:
        raise ValidationFailed(
            f"Недопустимый source_type выручки: {source_type}. Разрешены: CONTRACT "
            "(поступление по договору/аванс), MANUAL, CORRECTION (сторнирование со "
            "ссылкой на исходную строку).",
            details={"source_type": source_type})
    if status not in ("PLANNED", "ACTUAL"):
        raise ValidationFailed(
            "Недопустимый статус выручки (PLANNED/ACTUAL).",
            details={"status": status})
    if amount is None:
        raise ValidationFailed("Сумма поступления обязательна и должна быть числом",
                               details={"amount": data.get("amount")})
    if status == "ACTUAL" and not str(data.get("description") or "").strip():
        raise ValidationFailed(
            "Для фактического поступления (ACTUAL) обязательно основание — заполните "
            "description", details={"field": "description"})
    if source_type == CORRECTION:
        await _validate_revenue_correction(session, data, existing_amount=0.0)
    elif amount <= 0:
        raise ValidationFailed(
            "Сумма обычного поступления должна быть положительной. Отрицательные суммы — "
            "только сторнирование: source_type=CORRECTION со ссылкой source_id на "
            "исходную строку выручки.",
            details={"amount": amount, "hint_source_type": CORRECTION})


async def _validate_revenue_correction(session: AsyncSession, data: dict, *, existing_amount: float) -> None:
    """D-7: сторнирование выручки — ссылка на исходную строку, отрицательная сумма,
    без избыточного сторнирования. Производные ACT-записи сторнируются жизненным
    циклом акта (sync снимает выручку при уходе из APPROVED/удалении)."""
    from app.core.errors import ValidationFailed

    original_id = data.get("source_id")
    if not original_id:
        raise ValidationFailed(
            "Сторнирование обязано ссылаться на исходную запись выручки: заполните "
            "source_id идентификатором строки Revenue",
            details={"field": "source_id", "source_type": CORRECTION})
    original = (await session.execute(select(Revenue).where(
        Revenue.id == original_id, Revenue.organization_id == data["organization_id"]))).scalars().first()
    if original is None:
        raise ValidationFailed("Исходная строка выручки не найдена: source_id недействителен",
                               details={"source_id": original_id})
    if original.source_type in REVENUE_SYSTEM_SOURCES or original.source_type == CORRECTION:
        raise ValidationFailed(
            "Сторнируется строка выручки пользователя (CONTRACT/MANUAL). Выручка акта "
            "(ACT) снимается жизненным циклом акта, повторное сторнирование недопустимо.",
            details={"source_id": original_id, "original_source_type": original.source_type})
    if original.status != "ACTUAL":
        raise ValidationFailed(
            "Сторнировать можно только фактические поступления (ACTUAL)",
            details={"original_status": original.status, "source_id": original_id})
    if data.get("project_id") and original.project_id != data.get("project_id"):
        raise ValidationFailed(
            "Сторнирование привязывается к проекту исходной строки выручки",
            details={"original_project_id": original.project_id,
                     "body_project_id": data.get("project_id")})
    if original.project_id:
        data["project_id"] = original.project_id
    if not str(data.get("description") or "").strip():
        raise ValidationFailed(
            "Для сторнирования обязательно основание — заполните description (причина)",
            details={"field": "description"})
    # статус наследуется: сторнирование факта само является фактом
    data["status"] = original.status
    amount = _amount_value(data.get("amount"))
    if amount is None or amount >= 0:
        raise ValidationFailed(
            "Сумма сторнирования должна быть отрицательной",
            details={"amount": data.get("amount")})
    prior = (await session.execute(
        select(func.coalesce(func.sum(Revenue.amount), 0.0)).where(
            Revenue.source_type == CORRECTION, Revenue.source_id == original.id,
            Revenue.status == "ACTUAL"))).scalar() or 0.0
    corrected_total = float(prior) - existing_amount + amount
    if abs(corrected_total) > float(original.amount or 0) + _TOLERANCE:
        raise ValidationFailed(
            f"Избыточное сторнирование: сумма сторнирований ({corrected_total:,.2f}) "
            f"превышает исходное поступление ({float(original.amount or 0):,.2f}).",
            details={"original_amount": float(original.amount or 0),
                     "prior_corrections": float(prior) - existing_amount,
                     "new_amount": amount})


async def _validate_revenue_update(session: AsyncSession, instance: Revenue, data: dict,
                                   payload: dict | None = None) -> None:
    """D-3/D-7: правила изменения Revenue через generic API."""
    from app.core.errors import ValidationFailed

    if "source_type" in data and data["source_type"] != instance.source_type:
        raise ValidationFailed(
            "source_type финансовой записи не изменяется через PATCH (идентичность "
            "первичного события).", details={"field": "source_type"})
    if "source_id" in data and (data["source_id"] or None) != (instance.source_id or None):
        raise ValidationFailed(
            "source_id финансовой записи не изменяется через PATCH (идентичность "
            "первичного события).", details={"field": "source_id"})
    new_source = data.get("source_type", instance.source_type)
    if new_source in REVENUE_SYSTEM_SOURCES:
        raise ValidationFailed(
            "source_type=ACT — производная выручка акта; управляется актом.",
            details={"source_type": new_source})
    if "status" in data and instance.status == "ACTUAL" and data["status"] != "ACTUAL":
        raise ValidationFailed(
            "Подтверждённое поступление (ACTUAL) не переводится обратно в план. Для "
            "снятия используйте сторнирование (source_type=CORRECTION со ссылкой "
            "source_id) или удаление записи — оба действия аудируются.",
            details={"from_status": instance.status, "to_status": data["status"]})
    resulting_description = data.get("description", instance.description)
    if (data.get("status") or instance.status) == "ACTUAL" and not str(resulting_description or "").strip():
        raise ValidationFailed(
            "Фактическое поступление (ACTUAL) требует основание — заполните description",
            details={"field": "description"})
    if new_source == CORRECTION:
        await _validate_revenue_correction(
            session, {"source_id": data.get("source_id", instance.source_id),
                      "project_id": data.get("project_id", instance.project_id),
                      "description": resulting_description,
                      "amount": data.get("amount", instance.amount),
                      "organization_id": instance.organization_id},
            existing_amount=float(instance.amount or 0))
    elif "amount" in data:
        amount = _amount_value(data["amount"])
        if amount is None or amount <= 0:
            raise ValidationFailed(
                "Сумма обычного поступления должна быть положительной. Отрицательные "
                "суммы — только сторнирование (source_type=CORRECTION).",
                details={"amount": data["amount"]})


async def _guard_financial_derived(session: AsyncSession, instance) -> None:
    """D-3/D-7: производные финансовые записи (Cost: PURCHASE_ORDER/DELIVERY;
    Revenue: ACT) не изменяются и не удаляются через generic API — ими управляет
    синхронизация с первичным объектом (заказ, поставка, акт)."""
    from app.core.errors import BusinessRuleBlocked

    source_type = getattr(instance, "source_type", None)
    if source_type in COST_SYSTEM_SOURCES or source_type in REVENUE_SYSTEM_SOURCES:
        kind = "затрата" if source_type in COST_SYSTEM_SOURCES else "выручка"
        raise BusinessRuleBlocked(
            f"Производная {kind} (source_type={source_type}) управляется первичным "
            "объектом: измените заказ/поставку/акт — синхронизатор обновит или снимет "
            "производную запись. Прямое изменение/удаление через API запрещено "
            "(защита от рассинхронизации финансовых фактов).",
            details={"source_type": source_type, "source_id": getattr(instance, "source_id", None)})

RESOURCE_SPECS = {
    "clients": ResourceSpec(
        model=Client, permission="client", soft_delete=True, create_event="CLIENT_CREATED", limit_key="clients",
        # C-2 (GAP-040, §12 задания): серверная валидация обязательных полей на
        # ЛЮБОМ пути создания (UI и альтернативные endpoints равны) — без неё
        # POST без name падал IntegrityError'ом (500) вместо честного 422.
        required_fields=["name"],
        write_fields=["name", "legal_name", "inn", "kpp", "ogrn", "website", "industry", "status", "source", "notes", "metadata"],
        filter_fields=["status", "industry"], search_fields=["name", "legal_name", "inn"],
        # W14 Block F (R-09-084/085): теги + пользовательские поля
        tag_filterable=True, tag_enrich=True, custom_fields_enrich=True,
    ),
    "suppliers": ResourceSpec(
        model=Supplier, permission="supplier", soft_delete=True, limit_key="suppliers",
        # C-2: серверная валидация обязательных полей (та же причина, что у clients)
        required_fields=["name"],
        write_fields=["name", "legal_name", "inn", "country", "website", "status", "rating", "payment_terms", "default_currency", "notes"],
        filter_fields=["status", "country"], search_fields=["name", "legal_name", "inn"],
        # W14 Block F (R-09-084/085)
        tag_filterable=True, tag_enrich=True, custom_fields_enrich=True,
        validate_create=_validate_supplier_create,
    ),
    "equipment": ResourceSpec(
        model=Equipment, permission="equipment", soft_delete=True,
        write_fields=["manufacturer_id", "category_id", "name", "model", "part_number", "description",
                      "unit", "default_currency", "default_price", "status", "technical_attributes"],
        filter_fields=["status", "category_id", "manufacturer_id"], search_fields=["name", "model", "part_number"],
        # W14 Block F (R-09-084/085)
        tag_filterable=True, tag_enrich=True, custom_fields_enrich=True,
    ),
    "equipment-categories": ResourceSpec(
        model=EquipmentCategory, permission="equipment",
        write_fields=["parent_id", "name", "code"], search_fields=["name"],
    ),
    "warehouses": ResourceSpec(
        model=Warehouse, permission="warehouse",
        write_fields=["name", "address", "status"], search_fields=["name"],
    ),
    # P0-5: остатки по складу/позиции (прежде создавались только seed'ом —
    # покрыть потребность складом в smoke/UI было нечем). organization_id
    # автозаполняется tenant_guard'ом; UNIQUE (warehouse_id, equipment_id).
    "stock-items": ResourceSpec(
        model=StockItem, permission="warehouse",
        write_fields=["warehouse_id", "equipment_id", "quantity", "reserved_quantity"],
        filter_fields=["warehouse_id", "equipment_id"],
        # W3 B1 (кр.3): UNIQUE(warehouse_id, equipment_id) — дубль позиции → 409
        unique_conflict_message=("Позиция склада с такой парой склад+оборудование "
                                 "уже существует (UNIQUE warehouse+equipment)"),
        # GAP-082 (W2-6): склад/оборудование — org-владельческие цели
        org_foreign_keys={"warehouse_id": Warehouse, "equipment_id": Equipment},
    ),
    "contracts": ResourceSpec(
        model=Contract, permission="contract", soft_delete=True, number_field="number", number_prefix="CTR-",
        create_event="CONTRACT_CREATED",
        workflow_entity="CONTRACT",  # PATCH статуса = статус-машина CONTRACT (ворота завершения — те же)
        # C-3 (REQ-120): версии договора живут — v1 при создании, vN+1 при изменении
        # условий (append-only снимки; спец-путь from-quote фиксирует версии явно)
        after_write=_contract_versions_sync,
        write_fields=["client_id", "project_id", "quote_id", "number", "name", "status", "contract_type",
                      "contract_date", "start_date", "end_date", "contract_value", "currency", "document_id"],
        filter_fields=["status", "client_id", "project_id"], search_fields=["number", "name"],
        required_fields=["name"],
        # GAP-082 (W2-6): client/project/quote/document — org-владельческие цели
        org_foreign_keys={"client_id": Client, "project_id": Project,
                          "quote_id": Quote, "document_id": Document},
    ),
    "specifications": ResourceSpec(
        model=Specification, permission="specification",
        # P0-8: статус спецификации — только утверждением версии
        # (POST /specification-versions/{id}/approve и APPLY согласованного CR,
        # P0-7). Прямая запись (PATCH/POST status) запрещена: 409/422.
        status_immutable=True,
        status_immutable_hint="Статус спецификации устанавливается только утверждением "
                              "версии: POST /specification-versions/{version_id}/approve",
        write_fields=["project_id", "name", "number", "source_document_id", "created_by"],
        filter_fields=["project_id", "status"], search_fields=["name", "number"],
        required_fields=["project_id", "name"],
        # GAP-082 (W2-6): проект/документ-источник — org-владельческие цели
        org_foreign_keys={"project_id": Project, "source_document_id": Document},
    ),
    "change-requests": ResourceSpec(
        model=ChangeRequest, permission="change", number_field="number", number_prefix="CR-",
        # P0-8: жизненный цикл CR — только submit/approve/reject/apply (P0-7:
        # IMPLEMENTED достижим исключительно через POST /changes/{id}/apply).
        # PATCH status → 409 WORKFLOW_TRANSITION_REQUIRED (не тихое игнорирование).
        status_immutable=True,
        status_immutable_hint="Жизненный цикл CR: POST /changes/{id}/submit → "
                              "/approve | /reject → /apply (IMPLEMENTED только через apply)",
        write_fields=["project_id", "number", "type", "title", "description", "reason", "requested_by",
                      "financial_impact", "schedule_impact_days", "technical_impact"],
        filter_fields=["project_id", "status", "type"], search_fields=["number", "title"],
        required_fields=["project_id", "title"],
        # W2-4: активные заявки согласования гасятся при удалении CR
        before_delete=_change_before_delete,
        # GAP-082 (W2-6): проект — org-владельческая цель
        org_foreign_keys={"project_id": Project},
    ),
    "purchase-orders": ResourceSpec(
        model=PurchaseOrder, permission="procurement", number_field="number", number_prefix="PO-",
        create_event="PURCHASE_ORDER_CREATED",
        # P0-8: PATCH статуса = статус-машина PURCHASE_ORDER (APPROVAL→SENT требует
        # procurement.approve; создание сразу в SENT блокировано create-guard'ом)
        workflow_entity="PURCHASE_ORDER",
        write_fields=["project_id", "supplier_id", "procurement_request_id", "number", "status",
                      "order_date", "expected_delivery_date", "currency", "total", "document_id"],
        filter_fields=["status", "project_id", "supplier_id"], search_fields=["number"],
        required_fields=["supplier_id"],
        # ФИНАНСОВЫЙ КАНОН: производная COMMITTED-запись синхронна сумме/статусу заказа
        # при любом create/PATCH (общий PATCH total больше не оставляет Cost рассинхронным);
        # при наличии позиций расхождение «total ≠ Σ позиций» блокируется валидацией
        # (существующие данные детектируются /purchase-orders/{id}/total-check и warnings канона).
        after_write=_po_finance_sync,
        # GAP-082 (W2-6): проект/поставщик/заявка/документ — org-владельческие цели
        org_foreign_keys={"project_id": Project, "supplier_id": Supplier,
                          "procurement_request_id": ProcurementRequest, "document_id": Document},
    ),
    "procurement-requests": ResourceSpec(
        model=ProcurementRequest, permission="procurement", number_field="number", number_prefix="PR-",
        create_event="PURCHASE_REQUEST_CREATED",
        # P0-8: IN_REVIEW→APPROVED требует procurement.approve (машина + право);
        # создание сразу в CLOSED/APPROVED блокировано create-guard'ом
        workflow_entity="PROCUREMENT_REQUEST",
        write_fields=["project_id", "number", "status", "requested_by", "required_date", "priority"],
        filter_fields=["status", "project_id", "priority"], search_fields=["number"],
        required_fields=["project_id"],
        # GAP-082 (W2-6): проект — org-владельческая цель
        org_foreign_keys={"project_id": Project},
    ),
    "supplier-quotes": ResourceSpec(
        model=SupplierQuote, permission="procurement",
        write_fields=["supplier_id", "procurement_request_id", "number", "status", "valid_until",
                      "currency", "total", "delivery_days", "payment_terms", "warranty_months", "document_id"],
        filter_fields=["status", "supplier_id", "procurement_request_id"], search_fields=["number"],
        required_fields=["supplier_id", "procurement_request_id"],
        # P0 INTEGRITY HARDENING: контракт статуса (модель procurement.py)
        allowed_statuses=("REQUESTED", "RECEIVED", "COMPARING", "ACCEPTED", "REJECTED", "EXPIRED"),
        # W2-3 (roadmap C-5): реальные события для правил закупок (истёкшее КП,
        # ценовая аномалия — app/events/rule_runner.py) и запись истории цен
        # при ПРИНЯТИИ КП (идемпотентно, до коммита — атомарно с переходом).
        create_event="SUPPLIER_QUOTE_CREATED",
        update_event="SUPPLIER_QUOTE_UPDATED",
        after_write=_supplier_quote_price_history,
        # GAP-082 (W2-6): поставщик/заявка/документ — org-владельческие цели
        org_foreign_keys={"supplier_id": Supplier, "procurement_request_id": ProcurementRequest,
                          "document_id": Document},
    ),
    "deliveries": ResourceSpec(
        model=Delivery, permission="supply", number_field="number", number_prefix="DLV-",
        # P0-8: статус поставки — ТОЛЬКО через supply-эндпоинты (/receive — факт
        # получения, /transition — приёмка): generic PATCH статуса → 409
        # WORKFLOW_TRANSITION_REQUIRED. received_by — маркер приёмки, пишет
        # только /receive (из write_fields убран).
        workflow_entity="DELIVERY",
        # status в write_fields НЕ ради записи: PATCH статуса перехватывается
        # enforce_patch_status (ENDPOINT_ONLY) → 409 до setattr. Без него статус
        # отфильтровался бы тихо — обход должен давать явный 409, а не игнор.
        write_fields=["project_id", "purchase_order_id", "supplier_id", "number", "status",
                      "delivery_date", "document_id", "waybill_number"],
        filter_fields=["status", "project_id", "purchase_order_id"], search_fields=["number", "waybill_number"],
        # number не обязателен: автономер DLV- (клиент может передать свой накладной номер)
        # P0-5: поставка привязывается к проекту заказа (инвариант «одна единица —
        # один проект», защита от двойного счёта покрытия)
        validate_create=_validate_delivery_create,
        # Roadmap §16: PATCH не перевязывает заказ кросс-tenant и не рвёт ссылки
        # позиций на позиции заказа (валидация ДО применения — без частичного PATCH)
        validate_update=_validate_delivery_update,
        # GAP-082 (W2-6): org-валидация FK дополняет P0-5-хук (заказ): проект
        # (в т.ч. донаследованный из заказа), поставщик, документ — org-цели
        org_foreign_keys={"project_id": Project, "purchase_order_id": PurchaseOrder,
                          "supplier_id": Supplier, "document_id": Document},
    ),
    "work-packages": ResourceSpec(
        model=WorkPackage, permission="execution",
        # P0-8: переходы WP — только через POST /work-packages/{id}/transition
        # (ворота готовности Execution Readiness перед IN_PROGRESS, фиксация дат):
        # generic PATCH статуса → 409 WORKFLOW_TRANSITION_REQUIRED
        workflow_entity="WORK_PACKAGE",
        # status — только для перехвата guard'ом (409), прямая запись запрещена
        write_fields=["project_id", "name", "code", "description", "planned_start", "planned_end",
                      "actual_start", "actual_end", "progress_percent", "status", "owner_user_id"],
        filter_fields=["project_id", "status"], search_fields=["name", "code"],
        required_fields=["project_id", "name"],
        # GAP-082 (W2-6): проект — org-владельческая цель (owner_user_id — платформенный
        # пользователь, не org-владельческая сущность: не объявляется)
        org_foreign_keys={"project_id": Project},
    ),
    "tasks": ResourceSpec(
        model=Task, permission="execution",
        # P0-8: completed_at — маркер завершения (lifecycle), прямой записью не ставится
        write_fields=["project_id", "work_package_id", "issue_id", "title", "description", "assignee_id",
                      "status", "priority", "source_type", "source_id", "planned_start", "planned_end",
                      "due_date"],
        filter_fields=["project_id", "status", "priority", "assignee_id"], search_fields=["title"],
        required_fields=["title"],
        # P0 INTEGRITY HARDENING: контракт статуса задачи (модель execution.py);
        # MASTER SPEC S4: смена статуса — через машину TASK (NEW→IN_PROGRESS→
        # DONE/CANCELLED); OVERDUE ставит только планировщик серверно
        allowed_statuses=("NEW", "IN_PROGRESS", "DONE", "CANCELLED", "OVERDUE"),
        workflow_entity="TASK",
        # GAP-082 (W2-6): проект/пакет/issue — org-владельческие цели (assignee_id —
        # платформенный пользователь: не объявляется; source_id — полиморфный)
        org_foreign_keys={"project_id": Project, "work_package_id": WorkPackage, "issue_id": Issue},
    ),
    "installed-equipment": ResourceSpec(
        model=InstalledEquipment, permission="execution",
        # P0-8: статус/верификация монтажа — только через POST /installed-equipment/{id}/verify
        # (несоответствие без approved change создаёт UNAUTHORIZED_SUBSTITUTION Issue):
        # прямой PATCH статуса мимо верификации невозможен
        write_fields=["project_id", "equipment_id", "specification_item_id", "delivery_item_id",
                      "work_package_id", "model", "serial_number", "location", "quantity",
                      "installation_date", "installed_by", "notes"],
        filter_fields=["project_id", "status", "verification_status"], search_fields=["serial_number", "model", "location"],
        required_fields=["project_id"],
        # P1-6: материальные ворота — монтаж невозможен без принятой поставки;
        # превышение поставки — только с явным gate_override_reason (BLOCKED/OVERRIDE/PASS)
        validate_create=_installed_equipment_material_gate,
        # GAP-082 (W2-6): org-цели; delivery_item_id НЕ объявлен — модель DeliveryItem
        # без organization_id (владение через поставку; связность с проектом — ворота P1-6)
        org_foreign_keys={"project_id": Project, "equipment_id": Equipment,
                          "specification_item_id": SpecificationItem, "work_package_id": WorkPackage},
    ),
    "acts": ResourceSpec(
        model=Act, permission="execution", number_field="number", number_prefix="ACT-",
        write_fields=["project_id", "work_package_id", "number", "type", "status", "act_date", "amount", "document_id"],
        filter_fields=["project_id", "status", "type"], search_fields=["number"],
        required_fields=["project_id"],
        # P0-8/roadmap §15: статус акта — ТОЛЬКО через POST /acts/{id}/transition
        # (утверждение закрывающего документа: SUBMITTED→APPROVED формирует
        # признанную выручку, approved_by пишет сервер). generic PATCH статуса
        # → 409 WORKFLOW_TRANSITION_REQUIRED (ENDPOINT_ONLY). status в
        # write_fields НЕ ради записи: без него обход фильтровался бы тихо.
        workflow_entity="ACT",
        # P1.5 (финансовый контракт act → REVENUE): производная выручка синхронна
        # с актом при создании/изменении; удаление акта снимает производную запись.
        validate_create=_validate_act_create,
        # D-1 (W5): заморозка суммы акта, прошедшего утверждение (необратимо,
        # маркер approved_by) — PATCH суммы → 409 ACT_AMOUNT_FROZEN; легальная
        # коррекция — отдельная запись-версия POST /acts/{id}/correct (серверные
        # колонки version_number/supersedes_act_id/superseded_by_act_id/
        # correction_reason в write_fields НЕ входят — фиктивную версию через
        # generic API создать нельзя); замещённая исходная версия не удаляется
        validate_update=_validate_act_update,
        after_write=_act_revenue_sync,
        before_delete=_act_revenue_purge,
        # GAP-082 (W2-6): project/work_package уже org-валидирует _validate_act_create;
        # здесь дополняется документ (org-цель)
        org_foreign_keys={"document_id": Document},
    ),
    "as-built-documents": ResourceSpec(
        model=AsBuiltDocument, permission="execution",
        # P0 INTEGRITY HARDENING (дефект 5, 15.10.2026): статус исполнительной
        # документации — только через спец-эндпоинты POST /as-built/{id}/check
        # (сверка → CHECKED/CONFLICT) и POST /as-built/{id}/transition
        # (утверждение CHECKED→APPROVED); generic PATCH статуса → 409
        # WORKFLOW_TRANSITION_REQUIRED (ENDPOINT_ONLY). checked_by из write_fields
        # убран — атрибуцию сверки пишет только сервер.
        workflow_entity="AS_BUILT",
        # status в write_fields НЕ ради записи: PATCH статуса перехватывается
        # guard'ом (409) до setattr — обход должен давать явный 409, а не игнор
        write_fields=["project_id", "document_id", "status"],
        filter_fields=["project_id", "status"], search_fields=[],
        required_fields=["project_id"],
        # GAP-082 (W2-6): проект/документ — org-владельческие цели
        org_foreign_keys={"project_id": Project, "document_id": Document},
    ),
    "budgets": ResourceSpec(
        model=Budget, permission="finance",
        write_fields=["project_id", "name", "status", "planned_revenue", "planned_cost", "planned_margin", "currency"],
        filter_fields=["project_id", "status"], search_fields=["name"], required_fields=["project_id"],
        # P0 INTEGRITY HARDENING: контракт статуса (модель finance.py; BASELINE канона = ACTIVE)
        allowed_statuses=("DRAFT", "ACTIVE", "SUPERSEDED"),
        # GAP-082 (W2-6): проект — org-владельческая цель
        org_foreign_keys={"project_id": Project},
    ),
    "costs": ResourceSpec(
        model=Cost, permission="finance",
        write_fields=["project_id", "category", "amount", "currency", "source_type", "source_id", "date", "status", "description"],
        filter_fields=["project_id", "category", "status"], search_fields=["description"],
        required_fields=["project_id"],
        # D-3/D-7: правила ручных финансовых записей (обязательное основание,
        # amount>0 / CORRECTION<0 со ссылкой, дедуп по первичному событию,
        # запрет ручных COMMITTED/производных источников); производные записи
        # (PURCHASE_ORDER/DELIVERY) не изменяются/не удаляются через API
        validate_create=_validate_cost_create,
        validate_update=_validate_cost_update,
        guard_derived_write=_guard_financial_derived,
        # GAP-082 (W2-6): проект — org-цель (source_id полиморфен; CORRECTION-ссылка
        # org-валидируется в _validate_cost_correction)
        org_foreign_keys={"project_id": Project},
    ),
    "revenues": ResourceSpec(
        model=Revenue, permission="finance",
        write_fields=["project_id", "amount", "currency", "source_type", "source_id", "date", "status", "description"],
        filter_fields=["project_id", "status"], search_fields=["description"], required_fields=["project_id"],
        # D-3/D-7: симметрично costs; производные ACT-записи управляются актом
        validate_create=_validate_revenue_create,
        validate_update=_validate_revenue_update,
        guard_derived_write=_guard_financial_derived,
        # GAP-082 (W2-6): проект — org-цель (source_id полиморфен; CORRECTION-ссылка
        # org-валидируется в _validate_revenue_correction)
        org_foreign_keys={"project_id": Project},
    ),
    "risks": ResourceSpec(
        model=Risk, permission="risk",
        # P0-8: PATCH статуса = статус-машина RISK (DETECTED→CLOSED запрещён;
        # ASSESSED/MONITORED→CLOSED требует risk.update; оценка — /risks/{id}/assess)
        workflow_entity="RISK",
        write_fields=["project_id", "title", "description", "category", "probability", "impact",
                      "impact_kind", "financial_impact", "status", "source_type", "source_id",
                      "mitigation", "owner_user_id", "created_by"],
        filter_fields=["project_id", "status", "category", "risk_level"], search_fields=["title"],
        required_fields=["title"],
        # GAP-082 (W2-6): проект — org-владельческая цель (source_id полиморфный,
        # owner/created_by — платформенные пользователи)
        org_foreign_keys={"project_id": Project},
    ),
    "comments": ResourceSpec(
        model=Comment, permission="issue",
        write_fields=["entity_type", "entity_id", "author_id", "text", "mentions"],
        filter_fields=["entity_type", "entity_id"], search_fields=["text"],
        required_fields=["entity_type", "entity_id", "text"],
    ),
    "supplier-offers": ResourceSpec(
        model=SupplierOffer, permission="supplier",
        write_fields=["supplier_id", "equipment_id", "external_article", "price", "currency",
                      "availability", "lead_time_days", "minimum_quantity", "valid_from", "valid_to", "source"],
        filter_fields=["supplier_id", "equipment_id", "availability"], search_fields=["external_article"],
        required_fields=["supplier_id", "equipment_id"],
        # GAP-082 (W2-6): поставщик/оборудование — org-владельческие цели
        org_foreign_keys={"supplier_id": Supplier, "equipment_id": Equipment},
    ),
    "manufacturers": ResourceSpec(
        model=Manufacturer, permission="equipment",
        # P0 INTEGRITY HARDENING: organization_id убран из контракта записи —
        # глобальный справочник не перепривязывается клиентом (org-transplant)
        write_fields=["name", "country", "website"],
        search_fields=["name"],
    ),
    "webhooks": ResourceSpec(
        model=WebhookEndpoint, permission="webhook",
        write_fields=["url", "status", "events", "description"],
        search_fields=["url"], required_fields=["url"],
        # NOTE: набор статусов webhooks в модели не документирован (только default
        # ACTIVE) — allowed_statuses НЕ задаётся (вопрос владельцу), тип/пустота
        # проверяются общим контрактом crud.py
    ),
    "emails": ResourceSpec(
        model=EmailMessage, permission="integration",
        write_fields=["direction", "sender", "subject", "body_text", "status", "draft_text"],
        filter_fields=["direction", "status"], search_fields=["subject", "sender"],
        # P0 INTEGRITY HARDENING: контракт статуса (модель integrations.py, ТЗ 8.27/12.15)
        allowed_statuses=("RECEIVED", "PROCESSED", "DRAFT", "APPROVAL", "SENT", "FAILED"),
    ),
}

RESOURCE_SPECS["documents"] = ResourceSpec(
    model=Document, permission="document", soft_delete=True, limit_key="documents",
    write_fields=["entity_type", "entity_id", "document_type", "name", "language", "source"],
    filter_fields=["entity_type", "entity_id", "document_type", "status"],
    search_fields=["name"], required_fields=["name"],
    # W9 W1 (G1, 2026-11-02): provenance текущей версии в списке и карточке
    # (additive ключи; Addendum R2 §2) — реестр/карточка показывают бейджи
    # происхождения и file_state без отдельных запросов.
    provenance_enrich=True,
    # GAP-083 (W2-8, путь D-3): полиморфная цель (entity_type/entity_id) валидируется
    # по организации для известных типов — единая карта с /documents/upload;
    # документ больше не может «закрыть» missing-требование чужого проекта
    # в handover/closure gate (_missing_documents ищет по entity_id без org-фильтра)
    validate_create=_validate_document_link,
    validate_update=_validate_document_link_update,
)
RESOURCE_SPECS["projects"] = ResourceSpec(
    model=Project, permission="project", soft_delete=True, create_event="PROJECT_CREATED",
    limit_key="projects", number_field="number", number_prefix="PRJ-",
    workflow_entity="PROJECT",  # PATCH статуса = статус-машина PROJECT (ворота завершения — те же)
    # C-3 (решение В7/Q11, default-off): org.settings["project_require_signed_contract"]
    # =true → проект с привязкой договора только от договора ≥SIGNED (409)
    validate_create=_validate_project_create,
    write_fields=["client_id", "contract_id", "quote_id", "rfq_id", "number", "name", "description",
                  "status", "project_manager_id", "visibility", "planned_start_date", "planned_end_date",
                  "actual_start_date", "actual_end_date", "planned_revenue", "planned_cost",
                  "planned_margin", "currency"],
    filter_fields=["status", "client_id", "project_manager_id"],
    search_fields=["number", "name", "description"], required_fields=["name"],
    # W14 Block F (R-09-084/085): теги + пользовательские поля
    tag_filterable=True, tag_enrich=True, custom_fields_enrich=True,
    # GAP-082 (W2-6): client/contract/quote/rfq — org-владельческие цели (ТЗ 10.29);
    # project_manager_id — платформенный пользователь: не объявляется
    org_foreign_keys={"client_id": Client, "contract_id": Contract,
                      "quote_id": Quote, "rfq_id": Rfq},
)
RESOURCE_SPECS["leads"] = ResourceSpec(
    model=Lead, permission="lead", soft_delete=True, before_delete=_lead_before_delete, limit_key="leads",
    # P0-8: PATCH статуса = статус-машина LEAD; WON (легальный только из NEGOTIATION)
    # в ОБОИХ путях (PATCH и POST /leads/{id}/transition) исполняет ЕДИНУЮ конверсию
    # в клиента (lead_conversion_service) — «лид WON без клиента» невозможен
    workflow_entity="LEAD",
    write_fields=["client_id", "name", "description", "source", "owner_user_id", "status", "priority",
                  "estimated_value", "currency", "probability", "expected_close_date"],
    filter_fields=["status", "client_id"], search_fields=["name", "description"], required_fields=["name"],
    # GAP-082 (W2-6): клиент — org-владельческая цель (owner_user_id — платформенный)
    org_foreign_keys={"client_id": Client},
)
RESOURCE_SPECS["rfqs"] = ResourceSpec(
    model=Rfq, permission="rfq", number_field="number", number_prefix="RFQ-",
    soft_delete=True, before_delete=_rfq_before_delete, limit_key="rfqs",
    create_event="RFQ_CREATED",  # подписчик правил зарегистрирован (rule_runner) — правила RFQ запускаются созданием
    # W15-A2 (R-10-088, ТЗ 10.88): пиннинг версии RFQ-workflow при создании
    # (идемпотентно; NEW_ONLY — существующие RFQ не прыгают на новую версию)
    after_write=_rfq_after_write,
    # P0-8: PATCH статуса = статус-машина RFQ (NEW→WON запрещён; NEGOTIATION→WON
    # требует quote.approve — то же требование, что и у POST /rfqs/{id}/transition)
    workflow_entity="RFQ",
    write_fields=["lead_id", "client_id", "project_id", "number", "title", "description", "status",
                  "priority", "source_channel", "deadline", "owner_user_id", "currency"],
    filter_fields=["status", "client_id"], search_fields=["number", "title"], required_fields=["title"],
    # GAP-082 (W2-6): lead/client/project — org-владельческие цели (owner_user_id — платформенный)
    org_foreign_keys={"lead_id": Lead, "client_id": Client, "project_id": Project},
)
async def _quote_chain_after_write(session, quote) -> None:
    """D-1 (ТЗ 10.20/§16): RFQ → QUOTATION при подготовке КП (POST /quotes с rfq_id).

    Единая точка синхронизации (generic CRUD — единственный путь создания КП);
    повторные вызовы идемпотентны (RFQ уже в QUOTATION/дальше — skip). Гейт
    квалификации W2-2 соблюдается (BLOCK-режим → skip без ошибки). События/
    аудит — в commercial_chain_service (паттерн lead_conversion_service).
    """
    from app.services.commercial_chain_service import advance_rfq_on_quote_change

    try:
        await advance_rfq_on_quote_change(session, quote)
    except Exception:  # noqa: BLE001 — связность не роняет основную операцию с КП
        import logging

        logging.getLogger("modulcontrol.commercial_chain").exception(
            "commercial_chain_advance_failed",
            extra={"props": {"quote_id": getattr(quote, "id", None),
                             "rfq_id": getattr(quote, "rfq_id", None)}})


RESOURCE_SPECS["quotes"] = ResourceSpec(
    model=Quote, permission="quote", number_field="number", number_prefix="KP-",
    soft_delete=True, before_delete=_quote_before_delete, limit_key="quotes",
    # P0-2 (починка CONFLICT): PATCH статуса КП проходит ту же статус-машину QUOTE
    # и тот же Margin Guard, что POST /quotes/{id}/transition — обхода больше нет
    workflow_entity="QUOTE",
    # События КП (гэп Task 31: правила по КП жили только на control-run):
    # QUOTE_CREATED/QUOTE_UPDATED запускают правила (Margin Guard) сразу при создании/правке
    create_event="QUOTE_CREATED", update_event="QUOTE_UPDATED",
    # D-1 (W2-5): синхронизация статуса RFQ при подготовке КП (ТЗ 10.20: …→QUOTATION)
    after_write=_quote_chain_after_write,
    write_fields=["rfq_id", "client_id", "number", "title", "status", "currency", "valid_until",
                  "owner_user_id", "loss_reason"],
    filter_fields=["status", "client_id", "rfq_id"], search_fields=["number", "title"],
    required_fields=["title"],
    # GAP-082 (W2-6): rfq/client — org-владельческие цели (owner_user_id — платформенный).
    # Проверка выполняется ДО after_write-синхронизации D-1 (центральная валидация —
    # до flush): чужой RFQ не только не продвигается, но и не допускается в ссылку
    org_foreign_keys={"rfq_id": Rfq, "client_id": Client},
)

# Спец-маршруты issues/quotes/rfqs/projects в отдельных модулях; здесь KnowledgeEntry:
RESOURCE_SPECS["knowledge"] = ResourceSpec(
    model=KE, permission="knowledge",
    write_fields=["type", "title", "content", "status", "source_type", "source_id",
                  "entity_type", "entity_id", "created_by"],
    filter_fields=["type", "status", "entity_type"], search_fields=["title", "content"],
    required_fields=["title"],
    # P0 INTEGRITY HARDENING: контракт статуса (модель ai.py, ТЗ 11.41)
    allowed_statuses=("RAW", "CANDIDATE", "APPROVED", "ARCHIVED"),
)

router.include_router(build_crud_router(RESOURCE_SPECS))

# Вложенные контакты клиента/поставщика (ТЗ 5.10-5.11)
contacts_router = APIRouter()


async def _contact_duplicate(session: AsyncSession, model, scope_col, scope_id: str,
                             name: str, email: str | None, phone: str | None):
    """Точный дубль контакта внутри одной карточки (E2E-аудит, пункт 3).

    Дубликат = тот же email (непустой) ИЛИ та же пара имя+телефон (оба непустые).
    Возвращает существующий контакт или None. Разные контакты с частичным
    пересечением (одно имя без телефона) не считаются дублем — решение
    остаётся за пользователем (философия suggest-not-block, GAP-007).
    """
    base = select(model).where(scope_col == scope_id)
    if email:
        found = (await session.execute(
            base.where(func.lower(model.email) == email.lower()).limit(1))).scalars().first()
        if found:
            return found
    if name and phone:
        found = (await session.execute(
            base.where(func.lower(model.name) == name.lower(),
                       model.phone == phone).limit(1))).scalars().first()
        if found:
            return found
    return None


@contacts_router.post("/clients/{client_id}/contacts")
async def add_client_contact(client_id: str, payload: dict,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    auth.require("client.update")
    client = (await session.execute(select(Client).where(
        Client.id == client_id, Client.organization_id == auth.organization_id))).scalars().first()
    if not client:
        raise NotFound("Клиент не найден")
    from app.models.commercial import ClientContact

    # E2E-аудит (08.12.2026, пункты 3-4): валидация имени, дедуп точных дублей,
    # единственность primary, полный объект в ответе (как у всех create-эндпоинтов).
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValidationFailed("Имя контакта не может быть пустым")
    email = (str(payload.get("email")).strip() or None) if payload.get("email") else None
    phone = (str(payload.get("phone")).strip() or None) if payload.get("phone") else None
    existing = await _contact_duplicate(
        session, ClientContact, ClientContact.client_id, client_id, name, email, phone)
    if existing:
        raise ConflictError(
            "Такой контакт у клиента уже есть — повторное создание не создаёт дубликат",
            details={"contact_id": existing.id, "contact_name": existing.name,
                     "matched_by": "email" if existing.email and email
                     and existing.email.lower() == email.lower() else "name+phone",
                     "hint": "используйте PATCH /clients/{client_id}/contacts/{contact_id} "
                             "для правки существующего контакта"})
    is_primary = bool(payload.get("is_primary", False))
    contact = ClientContact(organization_id=auth.organization_id, client_id=client_id,
                            name=name, position=payload.get("position"),
                            email=email, phone=phone,
                            messenger=payload.get("messenger"), is_primary=is_primary,
                            notes=payload.get("notes"))
    session.add(contact)
    if is_primary:
        # Единственность primary: прежние primary-контакты снимаются (переключение).
        # ВАЖНО: сначала flush — иначе autoflush покажет в выборке и сам новый
        # контакт, и он снимет флаг с себя (баг демо-прогона 08.12.2026).
        await session.flush()
        others = (await session.execute(select(ClientContact).where(
            ClientContact.client_id == client_id,
            ClientContact.is_primary.is_(True),
            ClientContact.id != contact.id))).scalars().all()
        for c in others:
            c.is_primary = False
    await session.commit()
    return ok({"id": contact.id, "name": contact.name, "position": contact.position,
               "email": contact.email, "phone": contact.phone,
               "is_primary": contact.is_primary, "notes": contact.notes})


@contacts_router.post("/suppliers/{supplier_id}/contacts")
async def add_supplier_contact(supplier_id: str, payload: dict,
                               session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    auth.require("supplier.update")
    supplier = (await session.execute(select(Supplier).where(
        Supplier.id == supplier_id, Supplier.organization_id == auth.organization_id))).scalars().first()
    if not supplier:
        raise NotFound("Поставщик не найден")
    from app.models.commercial import SupplierContact

    # E2E-аудит (08.12.2026, пункты 3-4): дедуп + валидация + полный объект в ответе
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValidationFailed("Имя контакта не может быть пустым")
    email = (str(payload.get("email")).strip() or None) if payload.get("email") else None
    phone = (str(payload.get("phone")).strip() or None) if payload.get("phone") else None
    existing = await _contact_duplicate(
        session, SupplierContact, SupplierContact.supplier_id, supplier_id, name, email, phone)
    if existing:
        raise ConflictError(
            "Такой контакт у поставщика уже есть — повторное создание не создаёт дубликат",
            details={"contact_id": existing.id, "contact_name": existing.name,
                     "matched_by": "email" if existing.email and email
                     and existing.email.lower() == email.lower() else "name+phone",
                     "hint": "используйте PATCH /suppliers/{supplier_id}/contacts/{contact_id} "
                             "для правки существующего контакта"})
    contact = SupplierContact(organization_id=auth.organization_id, supplier_id=supplier_id,
                              name=name, position=payload.get("position"),
                              email=email, phone=phone)
    session.add(contact)
    await session.commit()
    return ok({"id": contact.id, "name": contact.name, "position": contact.position,
               "email": contact.email, "phone": contact.phone})


router.include_router(contacts_router)
