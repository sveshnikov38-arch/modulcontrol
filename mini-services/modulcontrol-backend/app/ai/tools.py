"""Инструменты AI (Tool Registry, ТЗ 7.54-7.55, 5.41-5.42) — каждый с permission-уровнем и risk level.

AI НЕ имеет execute_sql. Все вызовы логируются в ai_tool_calls.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

PERMISSION_LEVELS = ["READ", "CALCULATE", "RECOMMEND", "CREATE_DRAFT", "WRITE", "APPROVAL_REQUIRED"]
RISK_LEVELS = ["READ", "LOW_WRITE", "HIGH_WRITE", "EXTERNAL_ACTION"]


from contextvars import ContextVar

# Код агента, выполняющего текущий инструмент (заполняется invoke_tool) —
# для аудита использования знаний (used_by_type=AGENT, ТЗ 11.33).
current_agent_code: ContextVar[str | None] = ContextVar("current_agent_code", default=None)


def _current_agent() -> str | None:
    return current_agent_code.get()


def _current_org() -> str | None:
    """Org-изоляция read-инструментов (ТЗ Part 13; Task 26-e): org из tenant-контекста.

    Контекст выставляется ContextMiddleware для API-запросов и воркером для jobs;
    если контекста нет (старые фоновые сценарии) — фильтр не применяется,
    поведение идентично прежнему.
    """
    from app.core.db import current_organization_id

    return current_organization_id.get()


@dataclass
class ToolSpec:
    name: str
    description: str
    permission_level: str
    risk_level: str
    allowed_agents: list[str]
    handler: Callable[..., Awaitable[Any]]
    # W14-Block B (R-05-041, ТЗ 5.41): input_schema инструмента (JSON Schema) —
    # контракт аргументов, по которому агент строит вызов; output_schema задан
    # на уровне агента (AgentSpec.output_schema). None — только для легаси-
    # вызовов до регистрации схемы (все встроенные инструменты схему имеют).
    input_schema: dict | None = None
    # W14 Block D (R-07-054, ТЗ 7.54): полный контракт реестра — каждый tool
    # имеет name/description/input_schema/output_schema/permissions/risk_level.
    output_schema: dict | None = None
    permissions: list[str] = field(default_factory=list)


TOOLS: dict[str, ToolSpec] = {}


def tool(name: str, description: str, permission_level: str, risk_level: str,
         allowed_agents: list[str], input_schema: dict | None = None,
         output_schema: dict | None = None, permissions: list[str] | None = None):
    def decorator(fn):
        TOOLS[name] = ToolSpec(name, description, permission_level, risk_level,
                               allowed_agents, fn, input_schema=input_schema,
                               output_schema=output_schema, permissions=permissions or [])
        return fn

    return decorator


def tools_registry() -> list[dict]:
    """Полный реестр инструментов для /admin/ai/tools (ТЗ 7.54: контракт каждого tool)."""
    return [{"name": t.name, "description": t.description,
             "permission_level": t.permission_level, "risk_level": t.risk_level,
             "allowed_agents": t.allowed_agents, "input_schema": t.input_schema,
             "output_schema": t.output_schema, "permissions": t.permissions}
            for t in sorted(TOOLS.values(), key=lambda s: s.name)]


def _schema(description: str, required: list[str], **props) -> dict:
    """Мини-хелпер JSON Schema для инструментов (ТЗ 5.41)."""
    return {"type": "object", "description": description,
            "properties": {k: v for k, v in props.items()}, "required": required,
            "additionalProperties": False}


_S_STR = {"type": "string"}
_S_INT = {"type": "integer"}
# W14 Block D (R-07-054): типовые output-схемы read-инструментов (контракт
# результата; консервативный валидатор проверяет только присутствующие поля).
_O_LIST = {"type": "array", "description": "список записей"}
_O_OBJ = {"type": "object", "description": "объект с полями записи"}
_O_STR = {"type": "string", "description": "текст"}


async def invoke_tool(session: AsyncSession, *, agent_code: str, tool_name: str, arguments: dict,
                      ai_task_id: str | None = None, ai_run_id: str | None = None) -> Any:
    """Вызов инструмента с проверкой прав агента + журналирование (ТЗ 11.31-11.33)."""
    spec = TOOLS.get(tool_name)
    if not spec:
        raise ValueError(f"Инструмент не зарегистрирован: {tool_name}")
    if agent_code not in spec.allowed_agents and "*" not in spec.allowed_agents:
        raise PermissionError(f"Агенту {agent_code} запрещён инструмент {tool_name}")

    from app.models.ai import AiToolCall

    _agent_token = current_agent_code.set(agent_code)
    try:
        return await _invoke_tool_inner(session, agent_code=agent_code, spec=spec,
                                        tool_name=tool_name, arguments=arguments,
                                        ai_task_id=ai_task_id, ai_run_id=ai_run_id)
    finally:
        current_agent_code.reset(_agent_token)


async def _invoke_tool_inner(session: AsyncSession, *, agent_code: str, spec: ToolSpec,
                             tool_name: str, arguments: dict,
                             ai_task_id: str | None, ai_run_id: str | None) -> Any:
    from app.models.ai import AiToolCall

    call = AiToolCall(ai_task_id=ai_task_id, ai_run_id=ai_run_id, tool_name=tool_name,
                      arguments=arguments, status="RUNNING", risk_level=spec.risk_level)
    session.add(call)
    await session.flush()
    try:
        result = await spec.handler(session, **arguments)
        call.result = result if isinstance(result, (dict, list)) else {"value": str(result)}
        call.status = "COMPLETED"
    except Exception as exc:
        call.status = "FAILED"
        call.result = {"error": str(exc)}
        raise
    finally:
        from app.core.db import utcnow

        call.completed_at = utcnow()
        await session.flush()
    return call.result


# --- READ-инструменты (обёртки над сервисами) ---

@tool("get_project_truth", "Получить Project Truth проекта", "READ", "READ", ["*"],
      input_schema=_schema("Project Truth проекта", ["project_id"],
                           project_id={**_S_STR, "description": "id проекта"}),
      output_schema={"type": "object", "description": "сводка Project Truth: статусы линий, health, issues"},
      permissions=["project.read"])
async def get_project_truth(session: AsyncSession, project_id: str) -> dict:
    from app.models.projects import Project
    from app.services.truth_service import build_project_truth

    org = _current_org()
    if org:
        owner = (await session.execute(select(Project.organization_id).where(
            Project.id == project_id))).scalar_one_or_none()
        if owner is None or owner != org:
            return {}  # чужой/несуществующий проект — не раскрываем данные (ТЗ 13.50)
    truth = await build_project_truth(session, project_id)
    return truth.summary()


@tool("get_issues", "Открытые проблемы", "READ", "READ", ["*"],
      input_schema=_schema("Открытые проблемы (опц. по проекту)", [],
                           project_id={**_S_STR, "description": "id проекта (опц.)"},
                           limit={**_S_INT, "description": "макс. количество (default 20)"}),
      output_schema=_O_LIST, permissions=["issue.read"])
async def get_issues(session: AsyncSession, project_id: str | None = None, limit: int = 20) -> list:
    from sqlalchemy import select

    from app.models.finance import Issue

    q = select(Issue).where(Issue.status.notin_(["CLOSED", "REJECTED"]))
    org = _current_org()
    if org:
        q = q.where(Issue.organization_id == org)
    if project_id:
        q = q.where(Issue.project_id == project_id)
    rows = (await session.execute(q.limit(limit))).scalars().all()
    return [{"id": i.id, "number": i.number, "type": i.type, "severity": i.severity, "title": i.title} for i in rows]


@tool("search_equipment", "Поиск оборудования в каталоге", "READ", "READ", ["*"],
      input_schema=_schema("Поиск по каталогу оборудования", ["query"],
                           query=_S_STR, limit={**_S_INT, "description": "макс. количество (default 10)"}),
      output_schema=_O_LIST, permissions=["equipment.read"])
async def search_equipment(session: AsyncSession, query: str, limit: int = 10) -> list:
    from app.models.equipment import Equipment

    ql = f"%{query.lower()}%"
    q = select(Equipment).where(
        or_(func.lower(Equipment.name).like(ql),
            func.lower(func.coalesce(Equipment.part_number, "")).like(ql)))
    org = _current_org()
    if org:
        q = q.where(Equipment.organization_id == org)
    rows = (await session.execute(q.limit(limit))).scalars().all()
    return [{"id": e.id, "name": e.name, "part_number": e.part_number} for e in rows]


@tool("get_rfq", "Данные RFQ по id", "READ", "READ", ["*"],
      input_schema=_schema("RFQ по id", ["rfq_id"], rfq_id=_S_STR),
      output_schema=_O_OBJ, permissions=["rfq.read"])
async def get_rfq(session: AsyncSession, rfq_id: str) -> dict:
    from app.models.commercial import Rfq

    q = select(Rfq).where(Rfq.id == rfq_id)
    org = _current_org()
    if org:
        q = q.where(Rfq.organization_id == org, Rfq.deleted_at.is_(None))
    rfq = (await session.execute(q)).scalar_one_or_none()
    if not rfq:
        return {}
    return {"id": rfq.id, "number": rfq.number, "title": rfq.title, "status": rfq.status,
            "description": rfq.description, "currency": rfq.currency, "deadline": str(rfq.deadline) if rfq.deadline else None}


@tool("get_requirements", "Требования RFQ с параметрами", "READ", "READ", ["*"],
      input_schema=_schema("Требования RFQ", ["rfq_id"], rfq_id=_S_STR,
                           limit={**_S_INT, "description": "макс. количество (default 100)"}),
      output_schema=_O_LIST, permissions=["rfq.read"])
async def get_requirements(session: AsyncSession, rfq_id: str, limit: int = 100) -> list:
    from app.models.commercial import Requirement, RequirementParameter

    q = select(Requirement).where(Requirement.rfq_id == rfq_id)
    org = _current_org()
    if org:
        q = q.where(Requirement.organization_id == org)
    reqs = (await session.execute(q.limit(limit))).scalars().all()
    result = []
    for req in reqs:
        params = (await session.execute(select(RequirementParameter).where(
            RequirementParameter.requirement_id == req.id))).scalars().all()
        result.append({"id": req.id, "name": req.name, "article": req.article, "model": req.model,
                       "manufacturer": req.manufacturer, "quantity": float(req.quantity or 0),
                       "status": req.status, "confidence": float(req.confidence) if req.confidence is not None else None,
                       "parameters": {p.parameter_name: (p.value_numeric if p.value_numeric is not None else p.value_text) for p in params}})
    return result


@tool("get_document_text", "Полный текст документа (страницы OCR/чанки RAG)", "READ", "READ", ["*"],
      input_schema=_schema("Текст документа", ["document_id"], document_id=_S_STR),
      output_schema=_O_STR, permissions=["document.read"])
async def get_document_text(session: AsyncSession, document_id: str) -> str:
    from app.models.documents import Document, DocumentChunk, DocumentPage

    q = select(Document).where(Document.id == document_id)
    org = _current_org()
    if org:
        q = q.where(Document.organization_id == org, Document.deleted_at.is_(None))
    doc = (await session.execute(q)).scalar_one_or_none()
    if not doc or not doc.current_version_id:
        return ""
    pages = (await session.execute(select(DocumentPage).where(
        DocumentPage.document_version_id == doc.current_version_id).order_by(DocumentPage.page_number))).scalars().all()
    if pages:
        return "\n\n".join(p.text or "" for p in pages)
    chunks = (await session.execute(select(DocumentChunk).where(
        DocumentChunk.document_version_id == doc.current_version_id).order_by(DocumentChunk.chunk_index))).scalars().all()
    return "\n".join(c.text for c in chunks)


@tool("get_document_tables", "Таблицы документа (пере-извлечение из исходного файла)", "READ", "READ", ["*"],
      input_schema=_schema("Таблицы документа", ["document_id"], document_id=_S_STR),
      output_schema=_O_LIST, permissions=["document.read"])
async def get_document_tables(session: AsyncSession, document_id: str) -> list:
    from app.models.documents import Document, DocumentVersion
    from app.services.document_service import extract_text_and_pages
    from app.services.storage import get_storage

    q = select(Document).where(Document.id == document_id)
    org = _current_org()
    if org:
        q = q.where(Document.organization_id == org, Document.deleted_at.is_(None))
    doc = (await session.execute(q)).scalar_one_or_none()
    if not doc or not doc.current_version_id:
        return []
    version = (await session.execute(select(DocumentVersion).where(
        DocumentVersion.id == doc.current_version_id))).scalar_one_or_none()
    if not version:
        return []
    try:
        data = await get_storage().read(version.storage_key)
        _, tables = extract_text_and_pages(version.file_name, data)
        return tables
    except Exception:
        return []


@tool("get_equipment", "Карточка оборудования каталога", "READ", "READ", ["*"],
      input_schema=_schema("Карточка оборудования", ["equipment_id"], equipment_id=_S_STR),
      output_schema=_O_OBJ, permissions=["equipment.read"])
async def get_equipment(session: AsyncSession, equipment_id: str) -> dict:
    from app.models.equipment import Equipment

    q = select(Equipment).where(Equipment.id == equipment_id)
    org = _current_org()
    if org:
        q = q.where(Equipment.organization_id == org)
    eq = (await session.execute(q)).scalar_one_or_none()
    if not eq:
        return {}
    return {"id": eq.id, "name": eq.name, "model": eq.model, "part_number": eq.part_number,
            "description": eq.description, "status": eq.status, "default_price": float(eq.default_price or 0),
            "technical_attributes": eq.technical_attributes or {}}


@tool("get_alternatives", "Аналоги оборудования из каталога", "READ", "READ", ["*"],
      input_schema=_schema("Аналоги оборудования", ["equipment_id"], equipment_id=_S_STR),
      output_schema=_O_LIST, permissions=["equipment.read"])
async def get_alternatives(session: AsyncSession, equipment_id: str) -> list:
    from app.models.equipment import Equipment, EquipmentAlternative

    q = (select(EquipmentAlternative, Equipment)
         .join(Equipment, Equipment.id == EquipmentAlternative.alternative_equipment_id)
         .where(EquipmentAlternative.source_equipment_id == equipment_id))
    org = _current_org()
    if org:
        q = q.where(Equipment.organization_id == org)
    rows = (await session.execute(q)).all()
    return [{"alternative_equipment_id": alt.alternative_equipment_id, "name": eq.name,
             "part_number": eq.part_number, "classification": alt.classification,
             "approved": bool(alt.approved),
             "compatibility_score": float(alt.compatibility_score) if alt.compatibility_score is not None else None,
             "reason": alt.reason,
             "technical_attributes": eq.technical_attributes or {}}
            for alt, eq in rows]


@tool("search_knowledge", "Поиск по базе знаний (подтверждённые записи)", "READ", "READ", ["*"],
      input_schema=_schema("Поиск по базе знаний", [],
                           query={**_S_STR, "description": "текст запроса"},
                           limit={**_S_INT, "description": "макс. количество (default 10)"},
                           entity_type=_S_STR, entity_id=_S_STR),
      output_schema=_O_LIST, permissions=["knowledge.read"])
async def search_knowledge(session: AsyncSession, query: str = "", limit: int = 10,
                           entity_type: str | None = None, entity_id: str | None = None) -> list:
    from app.models.ai import KnowledgeEntry

    q = select(KnowledgeEntry).where(KnowledgeEntry.status.in_(["APPROVED", "CANDIDATE"]))
    org = _current_org()
    if org:
        q = q.where(KnowledgeEntry.organization_id == org)
    if query:
        ql = f"%{query.lower()}%"
        q = q.where(or_(func.lower(KnowledgeEntry.title).like(ql),
                        func.lower(KnowledgeEntry.content).like(ql)))
    if entity_type and entity_id:
        q = q.where(KnowledgeEntry.entity_type == entity_type, KnowledgeEntry.entity_id == entity_id)
    rows = (await session.execute(q.limit(limit))).scalars().all()
    # W7: аудит использования знаний агентом (used_by_type=AGENT; ТЗ 11.33,
    # 57 ч.1) — сбой журналирования не ломает выдачу.
    from app.models.ai import KnowledgeUsageLog

    agent = _current_agent()
    for k in rows:
        try:
            session.add(KnowledgeUsageLog(
                organization_id=k.organization_id, entry_id=k.id,
                used_by_type="AGENT", agent_code=agent, query=(query or "")[:512]))
        except Exception:  # noqa: BLE001
            pass
    return [{"id": k.id, "type": k.type, "title": k.title, "content": k.content, "status": k.status,
             "entity_type": k.entity_type, "entity_id": k.entity_id,
             "confidence": float(k.confidence) if k.confidence is not None else None} for k in rows]


@tool("get_financials", "Финансы проекта: выручка/затраты/маржа + затраты по категориям", "READ", "READ", ["*"],
      input_schema=_schema("Финансы проекта", ["project_id"], project_id=_S_STR),
      output_schema={"type": "object", "description": "выручка/затраты/маржа/категории (финансовый канон)"},
      permissions=["finance.read"])
async def get_financials(session: AsyncSession, project_id: str) -> dict:
    """ФИНАНСОВЫЙ КАНОН: расчёт из единого слоя finance_canon.

    Признанная выручка (акты APPROVED) отделена от авансов; затраты = факт +
    незакрытая часть заказов (нетто по поставкам); ручные ACTUAL не теряются.
    """
    from app.services.finance_canon import compute_project_financials

    canon = await compute_project_financials(session, project_id)
    if canon is None:
        return {"revenue": 0.0, "cost": 0.0, "margin": 0.0, "costs_by_category": {},
                "kind": "PROJECT_CURRENT_MARGIN", "note": "проект не найден"}
    rev, cost, mg = canon.revenue, canon.cost, canon.margins
    return {"revenue": rev["recognized"], "cost": cost["current_cost"],
            "margin": mg["current"]["amount"],
            "margin_percent": mg["current"]["percent"],
            "actual_margin": mg["actual"]["amount"],
            "costs_by_category": cost["by_category"],
            "revenue_breakdown": {"recognized": rev["recognized"],
                                  "prepayments": rev["prepayments"],
                                  "other_inflows": rev["other_inflows"]},
            "committed_open": cost["committed_open"],
            "kind": "PROJECT_CURRENT_MARGIN"}


# --- W14 Block D (R-07-007/054): доведение реестра инструментов — каждый tool,
# заявленный в AgentSpec.tools, реально зарегистрирован здесь с полным
# контрактом (name/description/input_schema/output_schema/permissions/risk).


@tool("match_requirement", "Подбор оборудования под требование (matching pipeline)", "READ", "READ", ["*"],
      input_schema=_schema("Подбор кандидатов под требование", ["requirement_id"], requirement_id=_S_STR),
      output_schema=_O_LIST, permissions=["rfq.read", "equipment.read"])
async def match_requirement_tool(session: AsyncSession, requirement_id: str) -> list:
    from app.models.commercial import Requirement
    from app.services.matching_service import candidate_to_dict, match_requirement

    q = select(Requirement).where(Requirement.id == requirement_id)
    org = _current_org()
    if org:
        q = q.where(Requirement.organization_id == org)
    req = (await session.execute(q)).scalar_one_or_none()
    if not req:
        return []
    candidates = await match_requirement(session, req.organization_id or org or "", req)
    return [candidate_to_dict(c) for c in candidates]


@tool("get_quote", "КП с позициями", "READ", "READ", ["*"],
      input_schema=_schema("КП по id", ["quote_id"], quote_id=_S_STR),
      output_schema=_O_OBJ, permissions=["quote.read"])
async def get_quote(session: AsyncSession, quote_id: str) -> dict:
    from app.models.quotes import Quote, QuoteItem, QuoteVersion

    q = select(Quote).where(Quote.id == quote_id)
    org = _current_org()
    if org:
        q = q.where(Quote.organization_id == org)
    quote = (await session.execute(q)).scalar_one_or_none()
    if not quote:
        return {}
    latest_version = (await session.execute(select(QuoteVersion).where(
        QuoteVersion.quote_id == quote.id).order_by(QuoteVersion.version_number.desc()).limit(1))).scalars().first()
    items: list = []
    if latest_version:
        items = (await session.execute(select(QuoteItem).where(
            QuoteItem.quote_version_id == latest_version.id))).scalars().all()
    return {"id": quote.id, "number": quote.number, "status": quote.status,
            "total": float(quote.total or 0), "currency": quote.currency,
            "margin_percent": float(quote.margin_percent) if quote.margin_percent is not None else None,
            "items": [{"id": i.id, "name": i.description, "quantity": float(i.quantity or 0),
                       "unit_price": float(i.unit_price or 0), "total": float(i.total or 0),
                       "supplier_id": i.supplier_id, "cost": float(i.cost_price or 0)}
                      for i in items]}


@tool("get_contract", "Карточка договора", "READ", "READ", ["*"],
      input_schema=_schema("Договор по id", ["contract_id"], contract_id=_S_STR),
      output_schema=_O_OBJ, permissions=["contract.read"])
async def get_contract(session: AsyncSession, contract_id: str) -> dict:
    from app.models.projects import Contract

    q = select(Contract).where(Contract.id == contract_id)
    org = _current_org()
    if org:
        q = q.where(Contract.organization_id == org)
    c = (await session.execute(q)).scalar_one_or_none()
    if not c:
        return {}
    return {"id": c.id, "number": c.number, "name": c.name, "status": c.status,
            "amount": float(c.contract_value or 0), "currency": c.currency,
            "document_id": c.document_id, "project_id": c.project_id}


@tool("get_delivery", "Поставка с позициями", "READ", "READ", ["*"],
      input_schema=_schema("Поставка по id", ["delivery_id"], delivery_id=_S_STR),
      output_schema=_O_OBJ, permissions=["delivery.read"])
async def get_delivery(session: AsyncSession, delivery_id: str) -> dict:
    from app.models.supply import Delivery, DeliveryItem

    q = select(Delivery).where(Delivery.id == delivery_id)
    org = _current_org()
    if org:
        q = q.where(Delivery.organization_id == org)
    d = (await session.execute(q)).scalar_one_or_none()
    if not d:
        return {}
    items = (await session.execute(select(DeliveryItem).where(DeliveryItem.delivery_id == d.id))).scalars().all()
    return {"id": d.id, "number": d.number, "status": d.status, "purchase_order_id": d.purchase_order_id,
            "items": [{"id": i.id, "name": i.description, "ordered_quantity": float(i.ordered_quantity or 0),
                       "delivered_quantity": float(i.delivered_quantity or 0)} for i in items]}


@tool("get_specification", "Текущая версия спецификации проекта с позициями", "READ", "READ", ["*"],
      input_schema=_schema("Спецификация проекта", ["project_id"], project_id=_S_STR),
      output_schema=_O_OBJ, permissions=["specification.read"])
async def get_specification(session: AsyncSession, project_id: str) -> dict:
    from app.models.projects import Specification, SpecificationItem, SpecificationVersion

    q = select(Specification).where(Specification.project_id == project_id)
    org = _current_org()
    if org:
        q = q.where(Specification.organization_id == org)
    spec = (await session.execute(q)).scalars().first()
    if not spec or not spec.current_version_id:
        return {}
    version = (await session.execute(select(SpecificationVersion).where(
        SpecificationVersion.id == spec.current_version_id))).scalar_one_or_none()
    items = (await session.execute(select(SpecificationItem).where(
        SpecificationItem.specification_version_id == spec.current_version_id))).scalars().all()
    return {"id": spec.id, "version": version.version_number if version else None,
            "status": version.status if version else spec.status,
            "items": [{"id": i.id, "name": i.name, "quantity": float(i.quantity or 0),
                       "article": i.part_number, "price": float(i.unit_price) if i.unit_price is not None else None}
                      for i in items]}


@tool("get_installed_equipment", "Установленное оборудование проекта", "READ", "READ", ["*"],
      input_schema=_schema("Установленное оборудование", ["project_id"], project_id=_S_STR),
      output_schema=_O_LIST, permissions=["execution.read"])
async def get_installed_equipment(session: AsyncSession, project_id: str) -> list:
    from app.models.execution import InstalledEquipment

    q = select(InstalledEquipment).where(InstalledEquipment.project_id == project_id)
    org = _current_org()
    if org:
        q = q.where(InstalledEquipment.organization_id == org)
    rows = (await session.execute(q)).scalars().all()
    return [{"id": i.id, "model": i.model, "serial_number": i.serial_number,
             "quantity": float(i.quantity or 0), "equipment_id": i.equipment_id,
             "specification_item_id": i.specification_item_id}
            for i in rows]


@tool("get_risks", "Открытые риски (опц. по проекту)", "READ", "READ", ["*"],
      input_schema=_schema("Риски", [], project_id=_S_STR, limit=_S_INT),
      output_schema=_O_LIST, permissions=["risk.read"])
async def get_risks(session: AsyncSession, project_id: str | None = None, limit: int = 20) -> list:
    from app.models.finance import Risk

    q = select(Risk).where(Risk.status.notin_(["CLOSED", "MITIGATED", "REJECTED"]))
    org = _current_org()
    if org:
        q = q.where(Risk.organization_id == org)
    if project_id:
        q = q.where(Risk.project_id == project_id)
    rows = (await session.execute(q.limit(limit))).scalars().all()
    return [{"id": r.id, "title": r.title, "severity": r.severity, "status": r.status,
             "probability": float(r.probability) if r.probability is not None else None,
             "impact": float(r.impact) if r.impact is not None else None} for r in rows]


@tool("get_issue", "Проблема по id", "READ", "READ", ["*"],
      input_schema=_schema("Проблема по id", ["issue_id"], issue_id=_S_STR),
      output_schema=_O_OBJ, permissions=["issue.read"])
async def get_issue(session: AsyncSession, issue_id: str) -> dict:
    from app.models.finance import Issue

    q = select(Issue).where(Issue.id == issue_id)
    org = _current_org()
    if org:
        q = q.where(Issue.organization_id == org)
    i = (await session.execute(q)).scalar_one_or_none()
    if not i:
        return {}
    return {"id": i.id, "number": i.number, "type": i.type, "severity": i.severity,
            "status": i.status, "title": i.title, "description": i.description,
            "project_id": i.project_id, "expected_value": i.expected_value,
            "actual_value": i.actual_value}


@tool("get_timeline", "Хронология событий сущности (аудит)", "READ", "READ", ["*"],
      input_schema=_schema("Хронология сущности", ["entity_type", "entity_id"],
                           entity_type=_S_STR, entity_id=_S_STR, limit=_S_INT),
      output_schema=_O_LIST, permissions=["audit.read"])
async def get_timeline(session: AsyncSession, entity_type: str, entity_id: str, limit: int = 20) -> list:
    from app.models.system import AuditLog

    q = select(AuditLog).where(AuditLog.entity_type == entity_type, AuditLog.entity_id == entity_id)
    org = _current_org()
    if org:
        q = q.where(AuditLog.organization_id == org)
    rows = (await session.execute(q.order_by(AuditLog.created_at.desc()).limit(limit))).scalars().all()
    return [{"action": r.action, "entity_type": r.entity_type, "entity_id": r.entity_id,
             "created_at": str(r.created_at or ""), "actor": r.user_id} for r in rows]


@tool("get_handover_scores", "Оценки готовности проекта к сдаче", "READ", "READ", ["*"],
      input_schema=_schema("Оценки готовности", ["project_id"], project_id=_S_STR),
      output_schema=_O_OBJ, permissions=["project.read"])
async def get_handover_scores(session: AsyncSession, project_id: str) -> dict:
    from app.services.truth_service import run_handover_check

    check = await run_handover_check(session, project_id)
    return {"readiness": check.readiness_status, "scores": check.scores, "reasons": check.reasons or []}


@tool("compare_specifications", "Сравнение двух версий спецификации", "READ", "READ", ["*"],
      input_schema=_schema("Сравнение версий", ["from_version_id", "to_version_id"],
                           from_version_id=_S_STR, to_version_id=_S_STR),
      output_schema=_O_LIST, permissions=["specification.read"])
async def compare_specifications_tool(session: AsyncSession, from_version_id: str, to_version_id: str) -> list:
    from app.services.specification_service import compare_versions

    org = _current_org()
    return await compare_versions(session, org or "", from_version_id, to_version_id)


@tool("global_search", "Кросс-сущностный поиск по названию (проект/клиент/поставщик/оборудование)", "READ", "READ", ["*"],
      input_schema=_schema("Глобальный поиск", ["query"], query=_S_STR, limit=_S_INT),
      output_schema=_O_LIST, permissions=["project.read", "equipment.read"])
async def global_search(session: AsyncSession, query: str, limit: int = 10) -> list:
    from app.models.commercial import Client, Supplier
    from app.models.equipment import Equipment
    from app.models.projects import Project

    ql = f"%{(query or '').lower()}%"
    out: list[dict] = []
    for model, etype in ((Project, "project"), (Client, "client"),
                         (Supplier, "supplier"), (Equipment, "equipment")):
        q = select(model).where(func.lower(model.name).like(ql))
        org = _current_org()
        if org:
            q = q.where(model.organization_id == org)
        for row in (await session.execute(q.limit(limit))).scalars().all():
            out.append({"entity_type": etype, "entity_id": row.id, "name": row.name})
    return out[:limit]
