"""Поиск, нотификации-хелперы, Dashboard/Attention Center, аналитика."""
from __future__ import annotations

import logging
from datetime import date, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.commercial import Client, Rfq
from app.models.equipment import Equipment
from app.models.execution import Task
from app.models.finance import Issue, Risk
from app.models.projects import Contract, Project
from app.models.procurement import PurchaseOrder
from app.models.supply import Delivery, Shortage
from app.models.documents import Document, DocumentChunk, DocumentVersion
from app.services.demand_service import SHORTAGE_OPEN_STATUSES

logger = logging.getLogger("modulcontrol.search")

VECTOR_SEARCH_THRESHOLD = 0.2  # косинусная близость (ТЗ Part 7: векторный поиск по чанкам)


async def vector_search(session: AsyncSession, organization_id: str, q: str, limit: int = 6) -> list[dict]:
    """Семантический поиск по документам: косинусная близость query ↔ DocumentChunk.embedding_json
    (ТЗ Part 7, Part 9 9.29; Task 26-e — чтение записанных векторов).

    Эмбеддинг запроса считается той же детерминированной функцией, что и при записи
    (workers/handlers/documents.py пишет через mock_provider.embed — хеш-мешок 64 dim,
    L2-нормировка; реальный провайдер подключается тем же интерфейсом). Чанки с векторами
    другой размерности (например, записанные реальным провайдером) пропускаются без ошибки.
    """
    if not q or not q.strip():
        return []
    # W17-FINAL (S5/product-fix): семантический поиск по ОДНОМУ токену не даёт
    # смысла — хеш-мешок одного токена живёт в одной размерности, и косинусная
    # близость вырождается в долю веса этой размерности в чанке: любой токен
    # корпуса, коллидирующий в bucket (md5 mod 64), при коротком чанке даёт
    # score > порога → мусорная выдача для несуществующих запросов (C14 S4).
    # Требуем >=2 токенов запроса: однотоковые запросы честно обслуживаются
    # лексическим поиском (типы-поверхности выше), векторный блок не шумит.
    if len(q.strip().split()) < 2:
        return []
    from app.ai.gateway import mock_provider

    query_vec = await mock_provider.embed(q.strip().lower()[:2000])
    rows = (await session.execute(
        select(DocumentChunk, DocumentVersion.document_id, Document.name)
        .join(DocumentVersion, DocumentVersion.id == DocumentChunk.document_version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(DocumentChunk.organization_id == organization_id,
               DocumentChunk.embedding_json.is_not(None),
               Document.organization_id == organization_id,
               Document.deleted_at.is_(None)))).all()

    def _cosine(a: list[float], b: list[float]) -> float:
        if len(a) != len(b):
            return 0.0
        dot = sum(x * y for x, y in zip(a, b))
        na = sum(x * x for x in a) ** 0.5
        nb = sum(y * y for y in b) ** 0.5
        return dot / (na * nb) if na and nb else 0.0

    scored: list[dict] = []
    for chunk, document_id, doc_name in rows:
        try:
            vec = list(chunk.embedding_json or [])
        except (TypeError, ValueError):
            continue
        score = _cosine(query_vec, vec)
        if score <= VECTOR_SEARCH_THRESHOLD:
            continue
        scored.append({"document_id": document_id, "document_name": doc_name,
                       "chunk_id": chunk.id, "text": chunk.text or "",
                       "page_number": chunk.page_number, "score": round(float(score), 4)})
    scored.sort(key=lambda r: r["score"], reverse=True)
    return scored[:limit]


# C-14 (roadmap кр.2, ТЗ 6.4): поиск по 10 типам сущностей. Серверная фильтрация прав
# обязательна (§6 задания): пользователь с search.read может не иметь права на раздел —
# сущности без права не попадают в выдачу (UI-скрытие не является изоляцией).
# Системные контуры (AI-ассистент) зовут global_search без auth — per-entity фильтр отключён.
SEARCH_ENTITY_PERMISSIONS: dict[str, str] = {
    "project": "project.read",
    "rfq": "rfq.read",
    "client": "client.read",
    "equipment": "equipment.read",
    "document": "document.read",
    "document_chunk": "document.read",
    "issue": "issue.read",
    "purchase_order": "procurement.read",
    "delivery": "supply.read",
    "contract": "contract.read",
    "task": "execution.read",
}


async def global_search(session: AsyncSession, organization_id: str, q: str, limit: int = 8,
                        entity_type: str | None = None,
                        auth=None) -> list[dict]:
    """Глобальный поиск: точное/частичное совпадение по номерам, названиям, артикулам
    (ТЗ 53 ч.2, 6.4; roadmap C-14 кр.2 — 10 типов сущностей).

    - entity_type: фильтрация по типу объекта (ТЗ 6.4 «фильтрацию по типу объекта»);
      None — искать по всем разрешённым типам.
    - auth: AuthContext или None. Для каждого типа выдача формируется только если у
      пользователя есть право раздела (SEARCH_ENTITY_PERMISSIONS). None — системный
      контур (AI-ассистент): per-entity фильтр не применяется.
    """
    if not q or not q.strip():
        return []
    ql = f"%{q.strip().lower()}%"
    results: list[dict] = []

    def permitted(entity: str) -> bool:
        perm = SEARCH_ENTITY_PERMISSIONS.get(entity)
        if perm is None:
            return True
        return auth is None or auth.can(perm)

    if entity_type is not None and entity_type not in SEARCH_ENTITY_PERMISSIONS:
        from app.core.errors import ValidationFailed

        raise ValidationFailed(
            f"entity_type должен быть одним из {sorted(set(SEARCH_ENTITY_PERMISSIONS))}")

    def wanted(entity: str) -> bool:
        return (entity_type is None or entity_type == entity) and permitted(entity)

    async def add(entity_type_: str, rows, title_field, subtitle_field="name", url=None):
        for row in rows:
            title = getattr(row, title_field, None) or ""
            subtitle = getattr(row, subtitle_field, None) if isinstance(subtitle_field, str) else None
            results.append({
                "entity_type": entity_type_,
                "entity_id": row.id,
                "title": title,
                "subtitle": subtitle,
                "number": getattr(row, "number", None),
                "matched_by": "text",
                # E2E-аудит (08.12.2026, пункт 8): url — реальный путь, а не шаблон {id}
                "url": (url.replace("{id}", str(row.id)) if url else None),
            })

    if wanted("project"):
        proj = (await session.execute(
            select(Project).where(Project.organization_id == organization_id, Project.deleted_at.is_(None),
                                  or_(func.lower(Project.name).like(ql), func.lower(Project.number).like(ql))
                                  ).limit(limit))).scalars().all()
        await add("project", proj, "name", "number", "/projects/{id}")

    if wanted("rfq"):
        rfqs = (await session.execute(
            select(Rfq).where(Rfq.organization_id == organization_id, Rfq.deleted_at.is_(None),
                              or_(func.lower(Rfq.title).like(ql), func.lower(Rfq.number).like(ql))).limit(limit))).scalars().all()
        await add("rfq", rfqs, "title", "number")

    if wanted("client"):
        clients = (await session.execute(
            select(Client).where(Client.organization_id == organization_id, Client.deleted_at.is_(None),
                                 func.lower(Client.name).like(ql)).limit(limit))).scalars().all()
        await add("client", clients, "name", "legal_name")

    if wanted("equipment"):
        equipment_rows = (await session.execute(
            select(Equipment).where(Equipment.organization_id == organization_id, Equipment.deleted_at.is_(None),
                                    or_(func.lower(Equipment.name).like(ql),
                                        func.lower(func.coalesce(Equipment.part_number, "")).like(ql),
                                        func.lower(func.coalesce(Equipment.model, "")).like(ql))).limit(limit))).scalars().all()
        await add("equipment", equipment_rows, "name", "part_number")

    if wanted("document"):
        docs = (await session.execute(
            select(Document).where(Document.organization_id == organization_id, Document.deleted_at.is_(None),
                                   func.lower(Document.name).like(ql)).limit(limit))).scalars().all()
        await add("document", docs, "name", "document_type", "/documents/{id}")

    if wanted("issue"):
        issues = (await session.execute(
            select(Issue).where(Issue.organization_id == organization_id,
                                or_(func.lower(Issue.title).like(ql), func.lower(Issue.number).like(ql))).limit(limit))).scalars().all()
        await add("issue", issues, "title", "number")

    if wanted("purchase_order"):
        pos = (await session.execute(
            select(PurchaseOrder).where(PurchaseOrder.organization_id == organization_id,
                                        func.lower(PurchaseOrder.number).like(ql)).limit(limit))).scalars().all()
        await add("purchase_order", pos, "number", "status")

    if wanted("delivery"):
        deliveries = (await session.execute(
            select(Delivery).where(Delivery.organization_id == organization_id,
                                   func.lower(Delivery.number).like(ql)).limit(limit))).scalars().all()
        await add("delivery", deliveries, "number", "status")

    # C-14 (roadmap кр.2, ТЗ 6.4): договоры и задачи — 9-й и 10-й типы поиска
    if wanted("contract"):
        contracts = (await session.execute(
            select(Contract).where(Contract.organization_id == organization_id, Contract.deleted_at.is_(None),
                                   or_(func.lower(Contract.number).like(ql),
                                       func.lower(Contract.name).like(ql))).limit(limit))).scalars().all()
        await add("contract", contracts, "number", "name")

    if wanted("task"):
        tasks = (await session.execute(
            select(Task).where(Task.organization_id == organization_id,
                               func.lower(Task.title).like(ql)).limit(limit))).scalars().all()
        await add("task", tasks, "title", "status")

    # Документы по смыслу (векторный поиск, ТЗ Part 7; Task 26-e): дополнение к текстовому —
    # score > порога, максимум 4, без дублирования уже найденных текстом документов.
    # Право document.read проверяется тем же per-entity фильтром (§6: серверная изоляция).
    vector_hits: list[dict] = []
    if wanted("document_chunk"):
        try:
            vector_hits = await vector_search(session, organization_id, q, limit=6)
        except Exception:  # noqa: BLE001 — векторный блок не должен ломать глобальный поиск
            logger.exception("vector_search_failed")
            vector_hits = []
    text_doc_ids = {r["entity_id"] for r in results if r["entity_type"] == "document"}
    added_doc_ids: set[str] = set()
    for hit in vector_hits:
        if hit["document_id"] in text_doc_ids or hit["document_id"] in added_doc_ids:
            continue
        if len([r for r in results if r["matched_by"] == "vector"]) >= 4:
            break
        added_doc_ids.add(hit["document_id"])
        snippet = " ".join((hit["text"] or "").split())[:160]
        results.append({
            "entity_type": "document_chunk",
            "entity_id": hit["chunk_id"],
            "document_id": hit["document_id"],
            "title": hit["document_name"] or "Документ",
            "subtitle": snippet,
            "number": None,
            "matched_by": "vector",
            "score": hit["score"],
            "url": f"/documents/{hit['document_id']}",
        })

    return results


async def attention_center(session: AsyncSession, organization_id: str) -> dict:
    """«Требует внимания» — главный принцип дашборда (ТЗ 26 ч.1, 3 ч.2, 6.7)."""
    today = date.today()

    critical_issues = (await session.execute(select(func.count(Issue.id)).where(
        Issue.organization_id == organization_id, Issue.severity.in_(["CRITICAL", "HIGH"]),
        Issue.status.notin_(["CLOSED", "REJECTED", "RESOLVED", "ACCEPTED_RISK"])))).scalar() or 0

    financial_risk_projects = (await session.execute(select(func.count(func.distinct(Risk.project_id))).where(
        Risk.organization_id == organization_id, Risk.status != "CLOSED",
        Risk.risk_level.in_(["HIGH", "CRITICAL"])))).scalar() or 0

    # Открытая недопоставка — по единой семантике системы (SHORTAGE_OPEN_STATUSES):
    # OPEN и PARTIALLY_CLOSED (частично закрыта, дозаказ в ожидании) считаются открытыми,
    # CLOSED/CANCELLED — нет. Совпадает с demand_service.sync_shortage_lifecycle и
    # delivery_audit_service._SHORTAGE_SYNC_STATUSES (демо-триаж T-02).
    open_shortages = (await session.execute(select(func.count(Shortage.id)).where(
        Shortage.organization_id == organization_id,
        Shortage.status.in_(SHORTAGE_OPEN_STATUSES)))).scalar() or 0

    pending_approvals = (await session.execute(select(func.count(Issue.id)).where(
        Issue.organization_id == organization_id, Issue.status == "UNDER_REVIEW"))).scalar() or 0

    docs_review = (await session.execute(select(func.count(Document.id)).where(
        Document.organization_id == organization_id, Document.status == "REVIEW_REQUIRED"))).scalar() or 0

    deadline_risk = (await session.execute(select(func.count(Project.id)).where(
        Project.organization_id == organization_id, Project.deleted_at.is_(None),
        Project.status == "ACTIVE", Project.planned_end_date.is_not(None),
        Project.planned_end_date <= today + timedelta(days=30)))).scalar() or 0

    active_projects = (await session.execute(select(func.count(Project.id)).where(
        Project.organization_id == organization_id, Project.deleted_at.is_(None),
        Project.status.in_(["ACTIVE", "PLANNING"])))).scalar() or 0

    rfq_in_work = (await session.execute(select(func.count(Rfq.id)).where(
        Rfq.organization_id == organization_id, Rfq.deleted_at.is_(None),
        Rfq.status.in_(["NEW", "QUALIFICATION", "IN_PROGRESS", "CLARIFICATION", "QUOTATION"])))).scalar() or 0

    overdue_tasks = (await session.execute(select(func.count(Task.id)).where(
        Task.organization_id == organization_id, Task.status.notin_(["DONE", "CANCELLED"]),
        Task.due_date.is_not(None), Task.due_date < func.now()))).scalar() or 0

    risks_open = (await session.execute(select(func.count(Risk.id)).where(
        Risk.organization_id == organization_id, Risk.status != "CLOSED"))).scalar() or 0

    return {
        "critical_issues": int(critical_issues),
        "financial_risk_projects": int(financial_risk_projects),
        "shortages": int(open_shortages),
        "unapproved_changes": int(pending_approvals),
        "documents_review": int(docs_review),
        "deadline_risk_projects": int(deadline_risk),
        "active_projects": int(active_projects),
        "rfq_in_work": int(rfq_in_work),
        "overdue_tasks": int(overdue_tasks),
        "open_risks": int(risks_open),
    }
