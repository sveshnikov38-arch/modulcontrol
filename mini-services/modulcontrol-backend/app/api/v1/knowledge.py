"""Knowledge Engine: версии, отклонение, отзыв, гибридный поиск, аудит
использования (MASTER SPEC W7; ТЗ 57 ч.1, 56 ч.1, 9.79, 11.33, 32 ч.2).

Принципы:
  - Неподтверждённый AI-вывод (CANDIDATE) не становится корпоративным знанием:
    переход CANDIDATE→APPROVED выполняет человек (permission knowledge);
  - Отклонение (REJECTED) и отзыв/устаревание (ARCHIVED с причиной) —
    управляемые операции с ревизиями и аудитом; REJECTED знание исключается
    из поиска (как RAW/ARCHIVED);
  - Каждая управляемая мутация пишет ревизию (append-only) и аудит;
  - Гибридный поиск: ключевые слова (LIKE по title/content) + метаданные
    (type/status/entity) — реальный механизм; семантический слой честно
    недоступен при mock-эмбеддингах (отмечается в meta ответа, не имитируется);
  - Использование записей аудируется: AGENT (инструмент search_knowledge)
    и USER (чтение карточки).
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok
from app.core.errors import NotFound, ValidationFailed
from app.models.ai import KnowledgeEntry, KnowledgeRevision, KnowledgeUsageLog

logger = logging.getLogger("modulcontrol.api.knowledge")

router = APIRouter()

# Статусы, участвующие в поиске: подтверждённые знания + кандидаты на
# рассмотрение (кандидаты помечаются в ответе — они НЕ подтверждены).
SEARCHABLE_STATUSES = ("APPROVED", "CANDIDATE")


async def _entry_or_404(session: AsyncSession, entry_id: str, org_id: str) -> KnowledgeEntry:
    entry = (await session.execute(select(KnowledgeEntry).where(
        KnowledgeEntry.id == entry_id,
        KnowledgeEntry.organization_id == org_id))).scalars().first()
    if entry is None:
        raise NotFound("Запись знаний не найдена")
    return entry


async def _last_version(session: AsyncSession, entry_id: str) -> int:
    rows = (await session.execute(select(KnowledgeRevision.version_number).where(
        KnowledgeRevision.entry_id == entry_id))).scalars().all()
    return max(rows, default=0)


async def _write_revision(session: AsyncSession, entry: KnowledgeEntry, action: str,
                          reason: str | None, changed_by: str | None) -> None:
    session.add(KnowledgeRevision(
        organization_id=entry.organization_id, entry_id=entry.id,
        version_number=await _last_version(session, entry.id) + 1,
        action=action, title=entry.title, content=entry.content,
        status=entry.status, reason=(reason or None), changed_by=changed_by))


@router.get("/knowledge/search")
async def knowledge_search(q: str = "", type: str | None = None,
                           status: str | None = None,
                           entity_type: str | None = None, entity_id: str | None = None,
                           limit: int = 20,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Гибридный поиск знаний: keyword + метаданные (ТЗ 32 ч.2).

    tenant isolation: только записи организации. Семантический слой честно
    недоступен при mock-эмбеддингах (meta.semantic="unavailable_mock_embeddings").
    """
    auth.require("knowledge.read")
    stmt = select(KnowledgeEntry).where(
        KnowledgeEntry.organization_id == auth.organization_id,
        KnowledgeEntry.status.in_(SEARCHABLE_STATUSES if not status else [status]))
    if type:
        stmt = stmt.where(KnowledgeEntry.type == type.upper())
    if entity_type:
        stmt = stmt.where(KnowledgeEntry.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(KnowledgeEntry.entity_id == entity_id)
    if q.strip():
        ql = f"%{q.strip().lower()}%"
        from sqlalchemy import func

        stmt = stmt.where(or_(
            func.lower(KnowledgeEntry.title).like(ql),
            func.lower(KnowledgeEntry.content).like(ql)))
    rows = (await session.execute(stmt.limit(min(limit, 100)))).scalars().all()
    return ok({
        "items": [{
            "id": k.id, "type": k.type, "title": k.title,
            "content_preview": (k.content or "")[:300], "status": k.status,
            "entity_type": k.entity_type, "entity_id": k.entity_id,
            "confidence": float(k.confidence) if k.confidence is not None else None,
            "is_confirmed": k.status == "APPROVED",
        } for k in rows],
        "meta": {"mode": "keyword+metadata", "total": len(rows),
                 "semantic": "unavailable_mock_embeddings" if _mock_embeddings() else "keyword+metadata"},
    })


def _mock_embeddings() -> bool:
    from app.core.config import settings

    return (settings.ai_provider or "mock") == "mock"


@router.get("/knowledge/{entry_id}")
async def knowledge_detail(entry_id: str, session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Карточка знания + аудит использования человеком (used_by_type=USER)."""
    auth.require("knowledge.read")
    entry = await _entry_or_404(session, entry_id, auth.organization_id)
    session.add(KnowledgeUsageLog(
        organization_id=entry.organization_id, entry_id=entry.id,
        used_by_type="USER", user_id=auth.user_id))
    await session.commit()
    return ok({
        "id": entry.id, "type": entry.type, "title": entry.title,
        "content": entry.content, "status": entry.status,
        "source_document_id": entry.source_document_id,
        "source_type": entry.source_type, "source_id": entry.source_id,
        "entity_type": entry.entity_type, "entity_id": entry.entity_id,
        "confidence": float(entry.confidence) if entry.confidence is not None else None,
        "created_at": str(entry.created_at or ""),
    })


@router.get("/knowledge/{entry_id}/revisions")
async def knowledge_revisions(entry_id: str, session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    auth.require("knowledge.read")
    await _entry_or_404(session, entry_id, auth.organization_id)
    rows = (await session.execute(select(KnowledgeRevision).where(
        KnowledgeRevision.entry_id == entry_id,
        KnowledgeRevision.organization_id == auth.organization_id)
        .order_by(KnowledgeRevision.version_number))).scalars().all()
    return ok([{
        "version_number": r.version_number, "action": r.action, "title": r.title,
        "content": r.content, "status": r.status, "reason": r.reason,
        "changed_by": r.changed_by, "created_at": str(r.created_at or ""),
    } for r in rows])


@router.get("/knowledge/{entry_id}/usage")
async def knowledge_usage(entry_id: str, session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """История использования: кто (USER/AGENT), где (контекст), какой запрос."""
    auth.require("knowledge.read")
    await _entry_or_404(session, entry_id, auth.organization_id)
    rows = (await session.execute(select(KnowledgeUsageLog).where(
        KnowledgeUsageLog.entry_id == entry_id,
        KnowledgeUsageLog.organization_id == auth.organization_id)
        .order_by(KnowledgeUsageLog.created_at.desc()).limit(100))).scalars().all()
    return ok([{
        "id": r.id, "used_by_type": r.used_by_type, "user_id": r.user_id,
        "agent_code": r.agent_code, "context_entity_type": r.context_entity_type,
        "context_entity_id": r.context_entity_id, "query": r.query,
        "created_at": str(r.created_at or ""),
    } for r in rows])


@router.patch("/knowledge/{entry_id}")
async def knowledge_update(entry_id: str, payload: dict,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Управляемая правка знания: ревизия + аудит (перезапись без истории
    через generic PATCH перекрывается этим маршрутом)."""
    auth.require("knowledge.create")  # Z-1: lifecycle знаний = «пополнение базы знаний»
    entry = await _entry_or_404(session, entry_id, auth.organization_id)
    old = {"title": entry.title, "status": entry.status}
    changed = False
    if "title" in payload and str(payload["title"]).strip():
        entry.title = str(payload["title"]).strip()[:255]
        changed = True
    if "content" in payload:
        entry.content = str(payload["content"])[:20000]
        changed = True
    if "type" in payload:
        entry.type = str(payload["type"]).upper()[:32]
        changed = True
    if "entity_type" in payload:
        entry.entity_type = payload.get("entity_type") or None
        changed = True
    if "entity_id" in payload:
        entry.entity_id = payload.get("entity_id") or None
        changed = True
    if not changed and "status" not in payload:
        raise ValidationFailed("Нет полей для изменения (title/content/type/entity_*)")
    await _write_revision(session, entry, "UPDATED", payload.get("reason"), auth.user_id)
    await audit_service.audit(session, entity_type="knowledge_entry", entity_id=entry.id,
                              action="UPDATE", old_value=old,
                              new_value={"title": entry.title, "status": entry.status},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": entry.id, "title": entry.title, "status": entry.status})


@router.post("/knowledge/{entry_id}/approve")
async def knowledge_approve(entry_id: str, payload: dict,
                            session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Подтверждение знания уполномоченным (CANDIDATE/RAW→APPROVED; ТЗ 57 ч.1)."""
    auth.require("knowledge.create")  # Z-1: lifecycle знаний = «пополнение базы знаний»
    entry = await _entry_or_404(session, entry_id, auth.organization_id)
    if entry.status not in ("CANDIDATE", "RAW"):
        raise ValidationFailed(
            f"Подтвердить можно RAW/CANDIDATE запись; текущий статус: {entry.status}")
    entry.status = "APPROVED"
    await _write_revision(session, entry, "APPROVED", payload.get("reason"), auth.user_id)
    await audit_service.audit(session, entity_type="knowledge_entry", entity_id=entry.id,
                              action="APPROVE", old_value={"status": "CANDIDATE" if entry.status else None},
                              new_value={"status": "APPROVED"},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": entry.id, "status": "APPROVED"})


@router.post("/knowledge/{entry_id}/reject")
async def knowledge_reject(entry_id: str, payload: dict,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Отклонение знания (не подтверждено человеком — в поиск не попадает)."""
    auth.require("knowledge.create")  # Z-1: lifecycle знаний = «пополнение базы знаний»
    entry = await _entry_or_404(session, entry_id, auth.organization_id)
    if entry.status not in ("RAW", "CANDIDATE"):
        raise ValidationFailed(
            f"Отклонить можно RAW/CANDIDATE запись; текущий статус: {entry.status}")
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise ValidationFailed("Причина отклонения обязательна (аудит решения)")
    old_status = entry.status
    entry.status = "REJECTED"
    await _write_revision(session, entry, "REJECTED", reason, auth.user_id)
    await audit_service.audit(session, entity_type="knowledge_entry", entity_id=entry.id,
                              action="REJECT", old_value={"status": old_status},
                              new_value={"status": "REJECTED", "reason": reason[:500]},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": entry.id, "status": "REJECTED"})


@router.post("/knowledge/{entry_id}/archive")
async def knowledge_archive(entry_id: str, payload: dict,
                            session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Отзыв/устаревание знания (APPROVED→ARCHIVED с причиной; из поиска уходит)."""
    auth.require("knowledge.create")  # Z-1: lifecycle знаний = «пополнение базы знаний»
    entry = await _entry_or_404(session, entry_id, auth.organization_id)
    if entry.status not in ("APPROVED", "CANDIDATE", "RAW"):
        raise ValidationFailed(
            f"Отозвать можно активную запись; текущий статус: {entry.status}")
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise ValidationFailed("Причина отзыва обязательна (аудит решения)")
    old_status = entry.status
    entry.status = "ARCHIVED"
    await _write_revision(session, entry, "ARCHIVED", reason, auth.user_id)
    await audit_service.audit(session, entity_type="knowledge_entry", entity_id=entry.id,
                              action="ARCHIVE", old_value={"status": old_status},
                              new_value={"status": "ARCHIVED", "reason": reason[:500]},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": entry.id, "status": "ARCHIVED"})
