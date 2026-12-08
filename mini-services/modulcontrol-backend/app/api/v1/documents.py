"""Documents API: загрузка, обработка, скачивание, evidence, сравнение, подтверждение классификации (ТЗ 5.26-5.29, 54-56 ч.2; roadmap §C-9)."""
from __future__ import annotations

import hashlib
import hmac
import time

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service, events, jobs
from app.core.config import settings
from app.core.context import AuthContext, get_auth
from app.core.db import get_session, utcnow
from app.core.envelope import ok, paginated
from app.core.errors import NotFound, ValidationFailed
from app.models.documents import Document, DocumentExtractedRow, DocumentLink, DocumentPage, DocumentVersion, Evidence

router = APIRouter()


@router.post("/documents/upload")
async def upload_document(file: UploadFile = File(...), document_type: str = Form("OTHER"),
                          entity_type: str | None = Form(None), entity_id: str | None = Form(None),
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Загрузка: multipart (file + метаданные form-полями) → валидация → сохранение →
    очередь обработки → 202 (ТЗ 5.26, 3.65)."""
    auth.require("document.upload")
    from app.core.billing import enforce_limit_by_org_id

    await enforce_limit_by_org_id(session, auth.organization_id, "documents")
    # P0 INTEGRITY HARDENING: документ привязывается только к объекту СВОЕЙ
    # организации (ТЗ 13.50 — существование чужого объекта не раскрывается).
    # Известные типы валидируются по org; неизвестные типы — вопрос владельцу
    # (не блокируем экзотические привязки, но и не подтверждаем чужие id).
    if entity_type and entity_id:
        from app.models.commercial import Client, Rfq, Supplier
        from app.models.execution import Act
        from app.models.procurement import PurchaseOrder
        from app.models.projects import Contract, Project, Specification
        from app.models.quotes import Quote
        from app.models.supply import Delivery

        entity_models = {
            "project": Project, "contract": Contract, "quote": Quote, "rfq": Rfq,
            "client": Client, "supplier": Supplier, "purchase_order": PurchaseOrder,
            "delivery": Delivery, "act": Act, "specification": Specification,
        }
        model = entity_models.get(entity_type.strip().lower())
        if model is not None:
            target = (await session.execute(select(model).where(
                model.id == entity_id,
                model.organization_id == auth.organization_id))).scalars().first()
            if not target:
                raise ValidationFailed(
                    "Связанный объект не найден в вашей организации: entity_id недействителен",
                    details={"entity_type": entity_type})
    data = await file.read()
    from app.services.document_service import create_document

    doc = await create_document(session, organization_id=auth.organization_id,
                                uploaded_by=auth.actor_db_id, file_name=file.filename or "document",
                                data=data, document_type=document_type, entity_type=entity_type,
                                entity_id=entity_id)
    await session.commit()
    # W15-F (ТЗ 13.27/R-08-043): malware scan — честный статус в метаданных ответа
    # (SKIPPED при не настроенном/недоступном сканере, PASSED/FAILED при вердикте)
    scan = (getattr(doc, "_upload_meta", None) or {}).get("malware_scan")
    return ok({"id": doc.id, "status": doc.status, "name": doc.name,
               "note": "Документ обрабатывается. Статус: GET /documents/{id}/processing-status"},
              meta={"malware_scan": scan} if scan else None)


@router.get("/documents")
async def list_documents(page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100),
                         q: str | None = Query(None), sort: str | None = Query(None),
                         document_type: str | None = Query(None), status: str | None = Query(None),
                         entity_type: str | None = Query(None), entity_id: str | None = Query(None),
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Список документов организации с Document ACL (W15-F, R-13-017, ТЗ 13.23-13.24).

    Перекрывает generic GET /documents (роутер documents включён РАНЬШЕ generic
    CRUD — app/api/v1/__init__.py), добавляя ACL-фильтр: документ без собственных
    ограничений наследует ACL проекта; явный ACL документа сужает; владелец
    всегда видит свой документ. Формат ответа совместим с generic-списком
    (envelope paginated + provenance-enrichment + mask_sensitive).
    Пагинация ПОСЛЕ ACL-фильтра: ACL хранится в JSON org.settings (миграции в
    этом блоке запрещены), SQL-фильтрация невозможна; объём org-scoped и
    ограничен биллинг-лимитом организации.
    """
    auth.require("document.read")
    query = select(Document).where(Document.organization_id == auth.organization_id,
                                   Document.deleted_at.is_(None))
    if document_type:
        query = query.where(Document.document_type == document_type)
    if status:
        query = query.where(Document.status == status)
    if entity_type:
        query = query.where(Document.entity_type == entity_type)
    if entity_id:
        query = query.where(Document.entity_id == entity_id)
    if q:
        query = query.where(func.lower(Document.name).like(f"%{q.lower()}%"))
    sort_col, desc = Document.created_at, True
    if sort:
        col = {"created_at": Document.created_at, "name": Document.name, "status": Document.status,
               "document_type": Document.document_type}.get(sort.lstrip("-"))
        if col is not None:
            sort_col, desc = col, sort.startswith("-")
    rows = (await session.execute(
        query.order_by(sort_col.desc() if desc else sort_col.asc()))).scalars().all()
    from app.services.document_service import filter_documents_by_acl, load_acl_map

    acl_map = await load_acl_map(session, auth.organization_id)
    rows = filter_documents_by_acl(acl_map, list(rows), user_id=auth.user_id, roles=auth.roles)
    total = len(rows)
    page, page_size = max(1, page), min(max(1, page_size), 100)
    page_rows = rows[(page - 1) * page_size: page * page_size]
    from app.api.v1.crud import _attach_provenance, _serialize
    from app.api.v1.resources import RESOURCE_SPECS
    from app.services.security_service import mask_sensitive

    spec = RESOURCE_SPECS["documents"]
    serialized = [mask_sensitive("documents", _serialize(r, spec), auth) for r in page_rows]
    await _attach_provenance(session, Document, page_rows, serialized)
    return paginated(serialized, page, page_size, total)


# ----------------------- W15-F (R-13-017): Document ACL — управление и просмотр -----------------------

class DocumentAclIn(BaseModel):
    allowed_roles: list[str] | None = None
    allowed_users: list[str] | None = None


@router.get("/documents/acl/project/{project_id}")
async def get_project_acl(project_id: str, session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """ACL проекта — источник наследования для его документов (ТЗ 13.24)."""
    auth.require("document.read")
    from app.models.projects import Project
    from app.services.document_service import load_acl_map

    project = (await session.execute(select(Project).where(
        Project.id == project_id, Project.organization_id == auth.organization_id))).scalars().first()
    if not project:
        raise NotFound("Проект не найден")
    acl_map = await load_acl_map(session, auth.organization_id)
    entry = (acl_map.get("projects") or {}).get(project_id) or {}
    return ok({"scope": "project", "entity_id": project_id, "acl": entry,
               "note": "Документы проекта без собственного ACL ограничены этим ACL; "
                       "явный ACL документа сужает его (ТЗ 13.23-13.24)"})


@router.put("/documents/acl/project/{project_id}")
async def put_project_acl(project_id: str, body: DocumentAclIn,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """ACL проекта (наследование документами). Право admin.settings — ACL это
    security-конфигурация организации (fail-closed; матрица прав не расширяется)."""
    auth.require("admin.settings")
    from app.models.projects import Project
    from app.services.document_service import set_document_acl

    project = (await session.execute(select(Project).where(
        Project.id == project_id, Project.organization_id == auth.organization_id))).scalars().first()
    if not project:
        raise NotFound("Проект не найден")
    old_entry, new_entry = await set_document_acl(
        session, organization_id=auth.organization_id, scope="project", entity_id=project_id,
        allowed_roles=body.allowed_roles, allowed_users=body.allowed_users)
    await audit_service.audit(
        session, entity_type="project", entity_id=project_id, action="PROJECT_ACL_SET",
        old_value={"acl": old_entry}, new_value={"acl": new_entry},
        organization_id=auth.organization_id, user_id=auth.user_id)
    await events.emit_event(session, event_type="DOCUMENT_ACL_CHANGED", entity_type="project",
                            entity_id=project_id,
                            payload={"scope": "project", "acl": new_entry},
                            organization_id=auth.organization_id)
    await session.commit()
    return ok({"scope": "project", "entity_id": project_id, "acl": new_entry,
               "note": "Пустые списки = ACL снят (документы наследуют поведение по умолчанию)"})


@router.get("/documents/{document_id}/acl")
async def get_document_acl(document_id: str, session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Эффективный ACL документа: собственный + унаследованный от проекта."""
    auth.require("document.read")
    doc = await _document_or_404(session, auth, document_id)
    from app.services.document_service import load_acl_map

    acl_map = await load_acl_map(session, auth.organization_id)
    doc_entry = (acl_map.get("documents") or {}).get(doc.id) or {}
    project_id = doc.entity_id if (doc.entity_type or "").strip().lower() == "project" else None
    project_entry = (acl_map.get("projects") or {}).get(project_id or "") or {}
    return ok({"scope": "document", "entity_id": doc.id, "acl": doc_entry,
               "project": {"entity_id": project_id, "acl": project_entry} if project_id else None,
               "mode": ("restricted" if doc_entry else
                        ("inherit_project" if project_entry else "unrestricted")),
               "owner_bypass": "владелец документа (uploaded_by) имеет доступ всегда (ТЗ 13.23)"})


@router.put("/documents/{document_id}/acl")
async def put_document_acl(document_id: str, body: DocumentAclIn,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """ACL документа (ужесточение унаследованного, ТЗ 13.23-13.24).

    Право admin.settings; пустые списки = ACL снят. Владелец документа сохраняет
    доступ всегда (owner-bypass). Изменение — с аудитом old→new и событием."""
    auth.require("admin.settings")
    doc = await _document_or_404(session, auth, document_id)
    from app.services.document_service import set_document_acl

    old_entry, new_entry = await set_document_acl(
        session, organization_id=auth.organization_id, scope="document", entity_id=doc.id,
        allowed_roles=body.allowed_roles, allowed_users=body.allowed_users)
    await audit_service.audit(
        session, entity_type="document", entity_id=doc.id, action="DOCUMENT_ACL_SET",
        old_value={"acl": old_entry}, new_value={"acl": new_entry},
        organization_id=auth.organization_id, user_id=auth.user_id)
    await events.emit_event(session, event_type="DOCUMENT_ACL_CHANGED", entity_type="document",
                            entity_id=doc.id,
                            payload={"scope": "document", "acl": new_entry},
                            organization_id=auth.organization_id)
    await session.commit()
    return ok({"scope": "document", "entity_id": doc.id, "acl": new_entry,
               "note": "Явный ACL документа сужает (не расширяет) унаследованный от проекта; "
                       "владелец документа имеет доступ всегда"})


@router.post("/documents/{document_id}/reprocess")
async def reprocess_document(document_id: str, session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Повторная обработка ТЕКУЩЕЙ версии документа (MASTER SPEC W5).

    Единственный легальный путь переобработки без новой версии (исправление
    OCR-провайдера/настроек пайплайна, повторная сверка). Идемпотентность
    пайплайна сохраняется: повторная обработка не дублирует extracted rows,
    подтверждённая человеком классификация переживает переобработку.
    Новая idempotency-ключ с nonce — намеренная операция, а не повтор.
    """
    import uuid as _uuid

    from app.core import jobs as _jobs

    auth.require("document.upload")
    doc = (await session.execute(select(Document).where(
        Document.id == document_id, Document.organization_id == auth.organization_id))).scalars().first()
    if not doc:
        raise NotFound("Документ не найден")
    from app.services.document_service import assert_document_readable

    await assert_document_readable(session, auth, doc)  # W15-F R-13-017: ACL-ворота
    version = (await session.execute(select(DocumentVersion).where(
        DocumentVersion.id == doc.current_version_id))).scalars().first()
    if version is None:
        raise ValidationFailed("У документа нет текущей версии для обработки")
    job = await _jobs.enqueue(
        session, job_type="DOCUMENT_PROCESSING", queue="document",
        payload={"document_id": doc.id}, organization_id=auth.organization_id,
        idempotency_key=f"doc-process:{doc.id}:v{version.version_number}:reprocess:{_uuid.uuid4().hex[:8]}")
    from app.core import audit as audit_service

    await audit_service.audit(
        session, entity_type="document", entity_id=doc.id, action="REPROCESS",
        new_value={"version": version.version_number, "job_id": job.id},
        organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": doc.id, "job_id": job.id, "status": "QUEUED",
               "note": "Повторная обработка поставлена. Статус: GET /documents/{id}/processing-status"})


@router.get("/documents/review/queue")
async def review_queue(session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    """Очередь ручной проверки документов (MASTER SPEC W5, ТЗ 9.30/ч.2 19).

    Документы, требующие человека: status=REVIEW_REQUIRED либо
    review_required=true (в т.ч. сканы с невыполненным OCR — причина видна
    в classification.ocr). Первый класс: счётчики + причины, не только фильтр.
    """
    auth.require("document.read")
    rows = (await session.execute(select(Document).where(
        Document.organization_id == auth.organization_id))).scalars().all()
    queue = [d for d in rows if d.status == "REVIEW_REQUIRED" or d.review_required]
    items = []
    for d in queue[:200]:
        classification = d.classification if isinstance(d.classification, dict) else {}
        items.append({
            "id": d.id, "name": d.name, "status": d.status,
            "document_type": d.document_type,
            "classification_type": classification.get("type"),
            "classification_confidence": d.classification_confidence,
            "review_required": bool(d.review_required),
            "entity_type": d.entity_type, "entity_id": d.entity_id,
            "ocr": classification.get("ocr"),
        })
    from app.core.envelope import ok as _ok

    return _ok({"items": items, "total": len(queue),
                "note": "Причины проверки — в classification.ocr / classification.basis; "
                        "подтверждение/исправление: POST /documents/{id}/classification/review"})


@router.get("/documents/{document_id}/processing-status")
async def processing_status(document_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    from app.models.system import Job

    auth.require("document.read")
    doc = (await session.execute(select(Document).where(
        Document.id == document_id, Document.organization_id == auth.organization_id))).scalars().first()
    if not doc:
        raise NotFound("Документ не найден")
    from app.services.document_service import assert_document_readable

    await assert_document_readable(session, auth, doc)  # W15-F R-13-017: ACL-ворота
    # прогресс отражает реальные этапы pipeline (ТЗ 5.28); job ищется ТОЛЬКО
    # в своей организации (P0 INTEGRITY HARDENING: чужие job не раскрываются)
    job = (await session.execute(select(Job).where(
        Job.job_type == "DOCUMENT_PROCESSING",
        Job.organization_id == auth.organization_id).order_by(Job.created_at.desc()).limit(1))).scalars().first()
    return ok({"id": doc.id, "status": doc.status, "classification": doc.classification,
               "review_required": doc.review_required,
               "job": {"id": job.id, "status": job.status, "progress": job.progress,
                       "stage": job.progress_stage} if job else None})


@router.post("/documents/{document_id}/versions")
async def upload_document_version(document_id: str, request: Request,
                                  file: UploadFile = File(...),
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """Загрузка НОВОЙ версии существующего логического документа (roadmap §C-9-R1, REQ-008;
    идемпотентность — REBUILD W2-12D Этап A, RECREATED).

    Право document.upload (участники документного контура; новых прав нет —
    матрица ролей не расширяется). Контракт:
    - исходный документ и предыдущие версии не изменяются; новая immutable
      версия получает номер MAX+1 (уникальность пары защищена БД — конфликт
      нумерации при гонке → 409 VERSION_NUMBER_CONFLICT без частичной записи);
    - связи (entity_type/entity_id), организация и имя логического документа
      наследуются от исходного документа — параметров подмены нет;
    - ИДЕМПОТЕНТНОСТЬ (опциональный заголовок Idempotency-Key, REBUILD W2-12D):
        * один ключ = одна логическая пользовательская операция; область
          уникальности — организация + документ; повтор ключа не может вернуть
          объект из другого документа/организации;
        * тот же ключ + то же содержимое → ТА ЖЕ версия без создания файла
          (meta.idempotent_replay=true);
        * тот же ключ + другое содержимое → 409 IDEMPOTENCY_KEY_CONFLICT;
        * новый ключ → новая намеренная версия, даже если байты совпадают;
        * конкурентные запросы с тем же ключом → одна версия (гонка вставки
          разрешается уникальным индексом; проигравший переигрывает победителя
          или получает retryable 409 IDEMPOTENCY_REQUEST_IN_PROGRESS);
        * путь исключён из generic IdempotencyMiddleware (тот не сверяет
          содержимое и привязан к строке Authorization);
    - legacy-запросы БЕЗ ключа сохраняют прежний контракт: каждый POST —
      новое действие (дедупликации по sha256 нет); гарантии безопасного
      повтора для запросов без ключа НЕ заявляются (повтор = новая версия);
    - повторный pipeline обработки запускается для новой версии; подтверждённая
      человеком классификация переживает переобработку (W2-11, REQ-A040);
    - частичный отказ: валидация P1-7 до записи; сбой хранения/БД до коммита
      откатывает транзакцию; файл, записанный до сбоя последующих шагов,
      компенсируется идемпотентно (ошибки компенсации — в details/логах);
      предыдущая версия остаётся текущей и доступной;
    - НЕОПРЕДЕЛЁННЫЙ ИСХОД COMMIT (REBUILD W2-12D Этап B, F1-1): исключение
      из commit() не означает rollback. Исход классифицируется проверкой в
      новой сессии: записи найдены → 200 (коммит применился, подтверждение
      потерялось); достоверный rollback (SQLite-контур: отсутствие строк +
      завершённая транзакция) → 500 с компенсацией файла; иначе
      503 VERSION_OUTCOME_INDETERMINATE — файл СОХРАНЯЕТСЯ (удаление
      потенциально действующего файла запрещено), успех не заявляется,
      повтор того же ключа безопасно разрешает состояние (без дублей).

    Чужой документ (другая организация) — 404 (существование не раскрывается).
    """
    auth.require("document.upload")
    doc = await _document_or_404(session, auth, document_id)
    from app.services.document_service import assert_document_readable

    await assert_document_readable(session, auth, doc)  # W15-F R-13-017: ACL-ворота записи
    data = await file.read()
    from app.services.document_version_idempotency import (
        compensate_orphan_storage,
        upload_version_idempotent,
    )

    raw_key = request.headers.get("Idempotency-Key")
    # доменные ошибки сервиса (409/422/500 c кодами) откатывают сессию и
    # отдаются глобальным обработчиком в общем формате {error:{code,...}}
    result = await upload_version_idempotent(
        session, document=doc, uploaded_by=auth.actor_db_id,
        file_name=file.filename or "document", data=data, idempotency_key=raw_key)
    # снимок ответа ДО коммита: после сбоя/неопределённого исхода доступ к ORM
    # не гарантируется (REBUILD W2-12D Этап B)
    snapshot = {"id": doc.id, "status": doc.status, "name": doc.name,
                "version": {"id": result.version.id, "version_number": result.version.version_number,
                            "sha256": result.version.sha256, "file_name": result.version.file_name},
                "note": "Версия обрабатывается. Статус: GET /documents/{id}/processing-status"}
    # Этап B (F1-1): исключение commit() не означает rollback — исход классифицируется
    from app.services.commit_outcome import CommitOutcome, commit_with_outcome
    from app.services.document_version_idempotency import verify_version_committed

    outcome = await commit_with_outcome(
        session,
        verify_committed=lambda: verify_version_committed(
            doc.organization_id, doc.id, result.version.id))
    if outcome is CommitOutcome.CONFIRMED_COMMIT:
        # W15-F: malware scan — честный статус в метаданных версии (ТЗ 13.27)
        scan = (getattr(result.version, "_upload_meta", None) or {}).get("malware_scan")
        meta: dict | None = {}
        if result.replayed:
            meta["idempotent_replay"] = True
        if scan:
            meta["malware_scan"] = scan
        return ok(snapshot, meta=meta or None)
    if outcome is CommitOutcome.CONFIRMED_ROLLBACK:
        # транзакция достоверно завершилась без фиксации → файл-сирота компенсируется
        compensation_error = await compensate_orphan_storage(result.storage_key)
        import logging

        logging.getLogger("modulcontrol.document_version_idempotency").error(
            "version_upload_commit_rolled_back",
            extra={"props": {"storage_key": (result.storage_key or "")[:128],
                             "compensation_error": compensation_error or "none"}})
        from app.core.errors import AppError

        raise AppError(
            "Не удалось зафиксировать загрузку версии; состояние согласовано",
            code="VERSION_UPLOAD_FAILED", status_code=500,
            details={"compensation_error": compensation_error})
    # INDETERMINATE (F1-1): файл сохраняется (потенциально действующий — удаление
    # запрещено), успех не заявляется, повтор с тем же ключом безопасно разрешает
    import logging

    logging.getLogger("modulcontrol.document_version_idempotency").error(
        "version_upload_outcome_indeterminate",
        extra={"props": {"document_id": doc.id,
                         "storage_key": (result.storage_key or "")[:128]}})
    from app.services.commit_outcome import VersionOutcomeIndeterminate
    from app.services.storage import sha256_hex

    raise VersionOutcomeIndeterminate(
        "Исход фиксации версии не установлен: файл сохранён, успешная загрузка не подтверждена",
        details={
            "document_id": doc.id,
            "storage_key": result.storage_key,
            "content_sha256": sha256_hex(data),
            "idempotent": raw_key is not None and raw_key.strip() != "",
            "resolution": ("Повторите ТОТ ЖЕ запрос с тем же Idempotency-Key: запись "
                           "идемпотентности и версия коммитятся атомарно — повтор вернёт "
                           "созданную версию либо безопасно создаст единственную; новый "
                           "файл/версия-дубль не создаются"),
            "manual_check": "document_version_idempotency по (organization_id, document_id, key_hash); "
                            "document_versions по content_sha256",
        })


@router.get("/documents/{document_id}/versions")
async def document_versions(document_id: str, page: int = 1, page_size: int = 100,
                            session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    auth.require("document.read")
    doc = (await session.execute(select(Document).where(
        Document.id == document_id, Document.organization_id == auth.organization_id))).scalars().first()
    if not doc:
        raise NotFound("Документ не найден")
    from app.services.document_service import assert_document_readable

    await assert_document_readable(session, auth, doc)  # W15-F R-13-017: ACL-ворота
    from sqlalchemy import func as _func

    total = (await session.execute(select(_func.count()).select_from(DocumentVersion).where(
        DocumentVersion.document_id == document_id))).scalar_one()
    page, page_size = max(1, page), min(max(1, page_size), 200)
    rows = (await session.execute(select(DocumentVersion).where(
        DocumentVersion.document_id == document_id).order_by(DocumentVersion.version_number)
        .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return paginated([{"id": v.id, "version_number": v.version_number, "file_name": v.file_name,
                "file_size": v.file_size, "sha256": v.sha256, "page_count": v.page_count,
                "ocr_status": v.ocr_status, "created_at": v.created_at,
                # W9 W1 (additive): provenance-поля версии для UI (R2 §2.1)
                "provenance": v.provenance, "file_state": v.file_state,
                "verified_at": v.verified_at.isoformat() if v.verified_at else None,
                "verified_sha256": v.verified_sha256, "verified_source": v.verified_source,
                "provenance_basis": v.provenance_basis} for v in rows], page, page_size, total)


@router.get("/documents/provenance-summary")
async def provenance_summary(session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Организационная сводка provenance (W9 W1, Addendum R2; GET /documents/provenance-summary).

    Counts по effective_classification и матрица provenance × file_state.
    Tenant isolation — только версии своей организации (R2 §3.10).
    Read-only: записей не выполняет.
    """
    auth.require("document.read")
    from app.services.provenance import provenance_summary as _summary

    return ok(await _summary(session, organization_id=auth.organization_id))


class UploadUrlIn(BaseModel):
    name: str
    file_name: str
    size: int | None = None
    sha256: str | None = None
    mime_type: str | None = None
    document_type: str | None = None
    entity_type: str | None = None
    entity_id: str | None = None
    source: str = "API"  # UPLOAD|EMAIL|IMPORT|API|INTEGRATION


def _upload_link_signature(org: str, uid: str, key: str, expires: int) -> str:
    """HMAC подписи presigned-загрузки (отдельный payload-домен от download)."""
    payload = f"upload:{org}:{uid}:{key}:{expires}"
    return hmac.new(settings.document_link_key.encode(), payload.encode(),
                    hashlib.sha256).hexdigest()[:32]


@router.post("/documents/upload-url")
async def create_upload_url(body: UploadUrlIn,
                            session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Presigned загрузка (ТЗ 5.26 / R-05-026): создаёт документ в статусе
    PENDING_UPLOAD + версию и отдаёт подписанный upload_url (TTL 5-15 мин).

    Двухфазный контракт: upload-url → PUT/POST байтов → confirm-upload.
    Незавершённые загрузки не попадают в бизнес-контуры (статус PENDING_UPLOAD
    не проходит ворота READ-путей документов).
    """
    auth.require("document.upload")
    from app.core.billing import enforce_limit_by_org_id
    from app.services.storage import get_storage, guess_mime

    await enforce_limit_by_org_id(session, auth.organization_id, "documents")
    if not (body.file_name or "").strip():
        raise ValidationFailed("Укажите имя файла")
    storage = get_storage()
    doc = Document(organization_id=auth.organization_id, entity_type=body.entity_type,
                   entity_id=body.entity_id, document_type=(body.document_type or "OTHER"),
                   name=body.name.strip(), status="PENDING_UPLOAD", source=body.source,
                   uploaded_by=auth.actor_db_id)
    session.add(doc)
    await session.flush()
    version = DocumentVersion(document_id=doc.id, version_number=1, storage_key="",
                              file_name=body.file_name.strip(),
                              mime_type=body.mime_type or guess_mime(body.file_name),
                              file_size=body.size or 0, sha256=body.sha256)
    session.add(version)
    await session.flush()
    version.storage_key = f"org-{auth.organization_id}/doc-{doc.id}/v1-{body.file_name.strip()}"
    doc.current_version_id = version.id
    presign = storage.presign_upload_url(version.storage_key)
    ttl = settings.signed_url_ttl_seconds
    expires = int(time.time()) + ttl
    if presign.get("url"):
        upload_url, method = presign["url"], presign.get("method", "PUT")
    else:
        sig = _upload_link_signature(auth.organization_id, auth.user_id, version.storage_key, expires)
        from urllib.parse import quote
        upload_url = (f"/api/v1/documents/upload-file/{version.id}?expires={expires}"
                      f"&signature={sig}&org={quote(auth.organization_id)}&uid={quote(auth.user_id)}")
        method = "POST"
    await audit_service.audit(session, entity_type="document", entity_id=doc.id,
                              action="UPLOAD_URL_ISSUED",
                              new_value={"file_name": body.file_name, "version_id": version.id},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"document_id": doc.id, "version_id": version.id, "upload_url": upload_url,
               "method": method, "expires_at": expires, "expires_in": ttl,
               "storage_backend": (settings.storage_backend or "local")})


@router.post("/documents/upload-file/{version_id}")
async def upload_file_presigned(version_id: str, request: Request,
                                expires: int = 0, signature: str = "",
                                org: str = "", uid: str = "",
                                session: AsyncSession = Depends(get_session)):
    """Приём байтов по подписанной ссылке (без Bearer: подпись = полномочие).

    Верификация как serve_file: TTL, HMAC (payload-домен upload:), org-принадлежность
    версии; повторная загрузка → 409; sha-контроль заявленного hash; запись через
    storage-адаптер; перевод документа в UPLOADED + очередь обработки.
    """
    from app.core.audit import security_event
    from app.core.db import current_organization_id

    async def _deny(status: int, detail: str, code: str) -> HTTPException:
        try:
            await security_event(session, event_type="UPLOAD_LINK_DENIED",
                                 details={"version_id": version_id[:64], "reason": detail,
                                          "code": code, "attempted_org": org or ""},
                                 organization_id=None)
            await session.commit()
        except Exception:  # noqa: BLE001
            pass
        return HTTPException(status_code=status, detail=detail)

    if not expires or not signature or not org or not uid:
        raise await _deny(403, "Требуется подписанная ссылка", "UPLOAD_LINK_BAD_FORMAT")
    if time.time() > expires:
        raise await _deny(410, "Ссылка загрузки истекла", "UPLOAD_LINK_EXPIRED")
    version = (await session.execute(select(DocumentVersion).where(
        DocumentVersion.id == version_id))).scalars().first()
    doc = None
    if version is not None:
        doc = (await session.execute(select(Document).where(
            Document.id == version.document_id, Document.organization_id == org))).scalars().first()
    if not version or not doc:
        raise await _deny(404, "Версия загрузки не найдена", "UPLOAD_VERSION_UNKNOWN")
    expected = _upload_link_signature(org, uid, version.storage_key, expires)
    if not hmac.compare_digest(expected, signature):
        raise await _deny(403, "Неверная подпись ссылки загрузки", "UPLOAD_LINK_BAD_SIGNATURE")
    if doc.status != "PENDING_UPLOAD":
        raise await _deny(409, "Загрузка уже завершена", "UPLOAD_ALREADY_CONFIRMED")
    data = await request.body()
    from app.services.document_service import validate_upload
    from app.services.storage import get_storage, sha256_hex

    mime = validate_upload(version.file_name, data)
    actual_sha = sha256_hex(data)
    if version.sha256 and actual_sha != version.sha256:
        raise await _deny(422, "SHA-256 файла не совпадает с заявленным", "UPLOAD_SHA_MISMATCH")
    storage = get_storage()
    await storage.save(version.storage_key, data)
    version.mime_type = mime
    version.file_size = len(data)
    version.sha256 = actual_sha
    doc.status = "UPLOADED"
    current_organization_id.set(org)
    # W9 W2 / W17-FINAL S5 (§9): presigned-путь — та же фиксация provenance
    # ORIGINAL/VERIFIED (verified_source=UPLOAD) для реальных байтов загрузчика.
    from app.services.document_service import _record_upload_provenance
    await _record_upload_provenance(session, version, data, uid)
    await audit_service.audit(session, entity_type="document", entity_id=doc.id,
                              action="UPLOAD", source="PRESIGNED",
                              new_value={"version_id": version.id, "file_size": len(data)},
                              organization_id=org)
    await events.emit_event(session, organization_id=org, event_type="DOCUMENT_UPLOADED",
                            entity_type="document", entity_id=doc.id,
                            payload={"document_id": doc.id, "presigned": True})
    await jobs.enqueue(session, job_type="DOCUMENT_PROCESSING", queue="document",
                       payload={"document_id": doc.id}, organization_id=org,
                       idempotency_key=f"doc-process:{doc.id}:v{version.version_number}")
    await session.commit()
    return ok({"document_id": doc.id, "version_id": version.id, "status": doc.status,
               "file_size": len(data), "sha256": actual_sha})


class ConfirmUploadIn(BaseModel):
    sha256: str | None = None


@router.post("/documents/{document_id}/confirm-upload")
async def confirm_upload(document_id: str, body: ConfirmUploadIn | None = None,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Подтверждение завершённой presigned-загрузки (idемпотентно).

    Проверяет фактическое наличие файла в хранилище; переводит PENDING_UPLOAD →
    UPLOADED и ставит DOCUMENT_PROCESSING (idempotency per version). Повторный
    вызов для UPLOADED — no-op (тот же ответ).
    """
    auth.require("document.upload")
    doc = (await session.execute(select(Document).where(
        Document.id == document_id, Document.organization_id == auth.organization_id))).scalars().first()
    if not doc:
        raise NotFound("Документ не найден")
    if doc.status == "PENDING_UPLOAD":
        version = (await session.execute(select(DocumentVersion).where(
            DocumentVersion.id == doc.current_version_id))).scalars().first()
        if version is None:
            raise ValidationFailed("Версия загрузки не найдена")
        from app.services.storage import get_storage

        if not await get_storage().exists(version.storage_key):
            raise ValidationFailed("Файл ещё не загружен по подписанной ссылке",
                                   details={"code": "UPLOAD_NOT_COMPLETED"})
        if body and body.sha256 and version.sha256 and body.sha256 != version.sha256:
            raise ValidationFailed("SHA-256 не совпадает с загруженным файлом")
        doc.status = "UPLOADED"
        await audit_service.audit(session, entity_type="document", entity_id=doc.id,
                                  action="UPLOAD_CONFIRMED",
                                  new_value={"version_id": version.id},
                                  organization_id=auth.organization_id)
        await jobs.enqueue(session, job_type="DOCUMENT_PROCESSING", queue="document",
                           payload={"document_id": doc.id}, organization_id=auth.organization_id,
                           idempotency_key=f"doc-process:{doc.id}:v{version.version_number}")
        await session.commit()
    return ok({"document_id": doc.id, "status": doc.status, "confirmed": True})


@router.get("/documents/{document_id}/provenance-history")
async def provenance_history(document_id: str, session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Append-only история provenance версий документа (W9 W1, R2 §3.1/§3.10).

    Сначала — стандартный tenant-guard документа (кросс-org → 404 без утечки
    существования), затем события audit_logs (action=PROVENANCE_TRANSITION)
    по версиям документа, organization_id событий = org сущности.
    """
    auth.require("document.read")
    doc = (await session.execute(select(Document).where(
        Document.id == document_id, Document.organization_id == auth.organization_id))).scalars().first()
    if not doc:
        raise NotFound("Документ не найден")
    from app.services.document_service import assert_document_readable

    await assert_document_readable(session, auth, doc)  # W15-F R-13-017: ACL-ворота
    versions = (await session.execute(select(DocumentVersion).where(
        DocumentVersion.document_id == doc.id).order_by(DocumentVersion.version_number))).scalars().all()
    from app.services.provenance import provenance_history as _history

    events = await _history(session, organization_id=doc.organization_id,
                            version_ids=[v.id for v in versions])
    return ok({
        "document_id": doc.id,
        "versions": [{
            "id": v.id, "version_number": v.version_number,
            "provenance": v.provenance, "file_state": v.file_state,
            "verified_at": v.verified_at.isoformat() if v.verified_at else None,
            "verified_sha256": v.verified_sha256, "verified_source": v.verified_source,
            "provenance_basis": v.provenance_basis,
        } for v in versions],
        "events": events,
        "note": "История append-only (audit_logs, PROVENANCE_TRANSITION); "
                "запись — только через provenance.record_transition()",
    })


class VerifyIn(BaseModel):
    version_id: str | None = None  # по умолчанию — текущая версия документа


@router.post("/documents/{document_id}/verify")
async def verify_document(document_id: str, body: VerifyIn | None = None,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """On-demand верификация версии документа (W9 W1, R2 §2.2/§3.2/§3.9).

    Право document.verify — ОТДЕЛЬНОЕ (по умолчанию только OWNER/ADMIN; другим
    ролям — явным назначением). Верификация выполняет физическую SHA-сверку
    read_verified() и фиксирует исход через record_transition():
      - успех → file_state=VERIFIED, verified_source=ON_DEMAND (SYSTEM+USER);
      - файл отсутствует → FILE_MISSING (первая потеря фиксируется честно);
      - SHA/размер не совпали → FILE_CORRUPTED + security_event
        FILE_INTEGRITY_VIOLATION (байты не выдаются).
    Повтор с тем же исходом — no-op (R2 §3.5.1/§3.9). provenance verify НЕ
    меняет (ось происхождения — SEED/REMEDIATION/OWNER, R2 §3.3).
    """
    auth.require("document.verify")
    doc = await _document_or_404(session, auth, document_id)
    version_id = (body.version_id if body else None) or doc.current_version_id
    version = (await session.execute(select(DocumentVersion).where(
        DocumentVersion.id == version_id, DocumentVersion.document_id == doc.id))).scalars().first()
    if not version:
        raise NotFound("Версия документа не найдена")
    from app.services import provenance as prov
    from app.services.storage import StorageFileNotFound, StorageIntegrityError, read_verified

    try:
        from app.services.storage import get_storage as _gs

        _adapter = _gs()
        if _adapter.is_local():
            data = await read_verified(version.storage_key, version.sha256, version.file_size)
        else:  # удалённые backend'ы (R-12-035): чтение через адаптер + честная SHA-сверка
            import hashlib as _hl

            _raw = await _adapter.read(version.storage_key)
            _actual = _hl.sha256(_raw).hexdigest()
            if version.sha256 and _actual != version.sha256:
                raise StorageIntegrityError(key=version.storage_key,
                                            expected_sha256=version.sha256,
                                            actual_sha256=_actual,
                                            expected_size=version.file_size,
                                            actual_size=len(_raw))
            data = _raw
    except StorageFileNotFound:
        result = await prov.record_transition(
            session, version=version, new_provenance=version.provenance,
            new_file_state=prov.FILE_STATE_FILE_MISSING,
            basis_kind="RECONCILIATION",
            basis_summary="On-demand verify: физический файл отсутствует в storage",
            evidence_refs=[{"kind": "STORAGE_KEY", "value": version.storage_key}],
            actor_type="SYSTEM", actor_user_id=auth.user_id,
            verified_sha256=None, verified_source=None,
            provenance_basis={"kind": "RECONCILIATION", "summary": "verify: файл отсутствует"},
            source="WEB_UI")
        await session.commit()
        return ok({"document_id": doc.id, "version_id": version.id, **result,
                   "provenance_history": f"/api/v1/documents/{doc.id}/provenance-history"})
    except StorageIntegrityError as exc:
        await prov.record_transition(
            session, version=version, new_provenance=version.provenance,
            new_file_state=prov.FILE_STATE_FILE_CORRUPTED,
            basis_kind="SHA_MISMATCH",
            basis_summary="On-demand verify: фактические байты не соответствуют заявленным",
            evidence_refs=[{"kind": "EXPECTED_SHA256", "value": exc.expected_sha256},
                           {"kind": "ACTUAL_SHA256", "value": exc.actual_sha256}],
            actor_type="SYSTEM", actor_user_id=auth.user_id,
            verified_sha256=exc.actual_sha256, verified_source=prov.VERIFIED_SOURCE_ON_DEMAND,
            provenance_basis={"kind": "SHA_MISMATCH",
                              "summary": "verify: SHA mismatch",
                              "actual_sha256": exc.actual_sha256,
                              "actual_size": exc.actual_size},
            source="WEB_UI")
        await prov.record_integrity_violation(
            session, version=version, expected_sha256=exc.expected_sha256,
            actual_sha256=exc.actual_sha256, actual_size=exc.actual_size,
            context="documents.verify")
        await session.commit()
        return ok({"document_id": doc.id, "version_id": version.id,
                   "transitioned": True, "file_state": prov.FILE_STATE_FILE_CORRUPTED,
                   "security_event": "FILE_INTEGRITY_VIOLATION",
                   "provenance_history": f"/api/v1/documents/{doc.id}/provenance-history"})
    # успех: VERIFIED, verified_source=ON_DEMAND (момент сверки — сейчас)
    result = await prov.record_transition(
        session, version=version, new_provenance=version.provenance,
        new_file_state=prov.FILE_STATE_VERIFIED,
        basis_kind="SHA_VERIFICATION",
        basis_summary="On-demand verify: SHA-256 и размер совпадают с заявленными",
        evidence_refs=[{"kind": "ACTUAL_SHA256", "value": version.sha256}],
        actor_type="SYSTEM", actor_user_id=auth.user_id,
        verified_sha256=version.sha256, verified_source=prov.VERIFIED_SOURCE_ON_DEMAND,
        verified_at=utcnow(),
        provenance_basis={"kind": "SHA_VERIFICATION", "summary": "verify: SHA+size match"},
        source="WEB_UI")
    await session.commit()
    return ok({"document_id": doc.id, "version_id": version.id, **result,
               "provenance_history": f"/api/v1/documents/{doc.id}/provenance-history"})


@router.get("/documents/{document_id}/download")
async def download_document(document_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Подписанный URL с коротким TTL (ТЗ 8.47, 13.25-13.26).

    W9 W2 hardening (Addendum R2 §2.2, §6 задания): выдача ссылки на файл,
    provenance которого SYNTHETIC_DEMO (заглушка) или file_state которого
    исключает выдачу, ЗАПРЕЩЕНА:
      - provenance=SYNTHETIC_DEMO → 409 DOCUMENT_FILE_CORRUPTED (заглушку
        никогда не выдаём; R2 случай B);
      - provenance=UNKNOWN → 403 DOCUMENT_PROVENANCE_UNKNOWN (решение владельца
        W2: происхождение не доказано — файл не раздаётся);
      - file_state=FILE_MISSING → 404 DOCUMENT_FILE_MISSING;
      - file_state=FILE_CORRUPTED → 409 DOCUMENT_FILE_CORRUPTED.
    """
    auth.require("document.read")
    doc = (await session.execute(select(Document).where(
        Document.id == document_id, Document.organization_id == auth.organization_id))).scalars().first()
    if not doc:
        raise NotFound("Документ не найден")
    from app.services.document_service import assert_document_readable

    await assert_document_readable(session, auth, doc)  # W15-F R-13-017: ACL-ворота скачивания
    version = (await session.execute(select(DocumentVersion).where(
        DocumentVersion.id == doc.current_version_id))).scalars().first()
    if not version:
        raise NotFound("Версия документа не найдена")
    from app.core.errors import BusinessRuleBlocked, Forbidden
    from app.services.provenance import (
        FILE_STATE_FILE_CORRUPTED, FILE_STATE_FILE_MISSING, PROVENANCE_SYNTHETIC_DEMO,
        PROVENANCE_UNKNOWN, normalize_provenance,
    )

    prov_label = normalize_provenance(version.provenance)
    if prov_label == PROVENANCE_SYNTHETIC_DEMO:
        raise BusinessRuleBlocked(
            "Синтетическая seed-заглушка не выдаётся: физические байты не являются "
            "оригинальным документом", code="DOCUMENT_FILE_CORRUPTED")
    if prov_label == PROVENANCE_UNKNOWN:
        raise Forbidden("Происхождение файла не доказано — выдача запрещена",
                        code="DOCUMENT_PROVENANCE_UNKNOWN")
    if version.file_state == FILE_STATE_FILE_MISSING:
        raise NotFound("Файл документа отсутствует", code="DOCUMENT_FILE_MISSING")
    if version.file_state == FILE_STATE_FILE_CORRUPTED:
        raise BusinessRuleBlocked(
            "Целостность файла нарушена — выдача заблокирована",
            code="DOCUMENT_FILE_CORRUPTED")
    from app.services.storage import get_storage

    url = await get_storage().signed_url(version.storage_key, org_id=auth.organization_id,
                                         user_id=auth.user_id)
    return ok({"url": url, "expires_in": settings.signed_url_ttl_seconds, "file_name": version.file_name,
               "provenance": {"provenance": prov_label, "file_state": version.file_state,
                              "verified_sha256": version.verified_sha256,
                              "verified_source": version.verified_source,
                              "verified_at": version.verified_at.isoformat() if version.verified_at else None}})


@router.get("/documents/files/{key:path}")
async def serve_file(key: str, expires: int = 0, signature: str = "",
                     org: str = "", uid: str = "",
                     session: AsyncSession = Depends(get_session),
                     request: Request = None):
    """Выдача файла по подписанной ссылке (HMAC + TTL).

    W1-2/DEF-015 (GAP-043) — изоляция доступа к файлам:
    - подпись отдельным ключом (settings.document_link_key, не jwt_secret) и
      обязательная привязка org+uid в payload — держатель похищенной ссылки
      чужой организации/пользователя не получает файл;
    - файл проверяется в БД: принадлежность к org из payload (иначе 404);
    - истечение → 410 Gone; подмена/старый формат → 403;
    - все отказы — в security_logs (ТЗ 13.48).

    W9 W2 hardening (Addendum R2 §2.2, §6 задания) — выдача ТОЛЬКО через
    read_verified() (потоковая SHA-сверка ДО отдачи байтов):
      - provenance=SYNTHETIC_DEMO → 409 DOCUMENT_FILE_CORRUPTED + security_event
        FILE_INTEGRITY_VIOLATION (заглушка никогда не отдаётся — R2 случай B);
      - provenance=UNKNOWN → 403 DOCUMENT_PROVENANCE_UNKNOWN (решение владельца);
      - FILE_MISSING/файла нет → 404 DOCUMENT_FILE_MISSING (без traceback);
        первая потеря фиксируется переходом → FILE_MISSING (R2 случай C);
      - SHA/размер не совпали → 409 DOCUMENT_FILE_CORRUPTED + FILE_INTEGRITY_VIOLATION
        + переход → FILE_CORRUPTED (R2 случай E); байты НЕ отдаются;
      - NOT_VERIFIED + успешная сверка → 200 + переход NOT_VERIFIED→VERIFIED,
        verified_source=DOWNLOAD (R2 §2.2 случай F — файловая ось);
      - успех → 200 + аудит FILE_SERVED (успешная выдача, §6 задания).
    GET-download НЕ выполняет side effects файловой системы: чтение идёт по
    read-only пути (каталоги не создаются).
    """
    from app.core.audit import security_event
    from app.core.db import current_organization_id
    from app.models.documents import Document, DocumentVersion

    client_ip = request.client.host if (request and request.client) else None

    async def _deny(event: str, status: int, detail: str, attempted_org: str | None,
                    code: str | None = None) -> HTTPException:
        try:
            # W1-2: attempted_org может быть несуществующей (подмена/перебор) —
            # journalируем без FK-контекста организации (organization_id=None),
            # сам attempted_org — в details (иначе tenant-guard отрежет вставку
            # с несуществующей org и событие будет потеряно)
            await security_event(session, event_type=event,
                                 details={"key": key[:128], "reason": detail,
                                          "code": code,
                                          "attempted_org": attempted_org or ""},
                                 user_id=uid or None, organization_id=None,
                                 ip_address=client_ip)
            await session.commit()
        except Exception:  # noqa: BLE001 — сбой журналирования не меняет вердикт
            pass
        return HTTPException(status_code=status, detail=detail)

    if not expires or not signature:
        raise await _deny("FILE_LINK_DENIED", 403, "Требуется подписанная ссылка", org or None)
    if not org or not uid:
        # старый формат ссылок (до W1-2) без org/uid — плановая инвалидация
        raise await _deny("FILE_LINK_LEGACY_REJECTED", 403, "Ссылка устаревшего формата", None)
    if time.time() > expires:
        raise await _deny("FILE_LINK_EXPIRED", 410, "Ссылка истекла", org)
    payload = f"{org}:{uid}:{key}:{expires}"
    expected = hmac.new(settings.document_link_key.encode(), payload.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(expected, signature):
        raise await _deny("FILE_LINK_BAD_SIGNATURE", 403, "Неверная подпись", org)
    # Файл должен существовать и принадлежать org из payload (защита от
    # перебора ключей storage даже при валидной подписи)
    version = (await session.execute(select(DocumentVersion).where(
        DocumentVersion.storage_key == key))).scalars().first()
    doc = None
    if version is not None:
        doc = (await session.execute(select(Document).where(
            Document.id == version.document_id, Document.organization_id == org))).scalar_one_or_none()
    if not doc:
        raise await _deny("FILE_LINK_FOREIGN_ORG", 404, "Файл не найден", org)
    current_organization_id.set(org)  # tenant-контекст для аудита чтения файла
    from app.core.errors import BusinessRuleBlocked, Forbidden
    from app.services import provenance as prov
    from app.services.storage import (
        StorageFileNotFound, StorageIntegrityError, get_storage, read_verified,
    )

    prov_label = prov.normalize_provenance(version.provenance)
    # --- W9 W2: provenance/file_state ворота ДО чтения байтов ---
    if prov_label == prov.PROVENANCE_SYNTHETIC_DEMO:
        # R2 §2.2 случай B: заглушка не отдаётся; состояние известно — переход
        # в FILE_CORRUPTED уже выполнен классификацией; повтор не нужен.
        raise await _deny("FILE_INTEGRITY_VIOLATION", 409,
                          "Синтетическая заглушка не выдаётся", org, "DOCUMENT_FILE_CORRUPTED")
    if prov_label == prov.PROVENANCE_UNKNOWN:
        raise await _deny("FILE_SERVED_DENIED", 403,
                          "Происхождение файла не доказано — выдача запрещена", org,
                          "DOCUMENT_PROVENANCE_UNKNOWN")
    if version.file_state == prov.FILE_STATE_FILE_MISSING:
        raise await _deny("FILE_SERVED_DENIED", 404, "Файл документа отсутствует", org,
                          "DOCUMENT_FILE_MISSING")
    try:
        from app.services.storage import get_storage as _gs

        _adapter = _gs()
        if _adapter.is_local():
            data = await read_verified(version.storage_key, version.sha256, version.file_size)
        else:  # удалённые backend'ы (R-12-035): чтение через адаптер + честная SHA-сверка
            import hashlib as _hl

            _raw = await _adapter.read(version.storage_key)
            _actual = _hl.sha256(_raw).hexdigest()
            if version.sha256 and _actual != version.sha256:
                raise StorageIntegrityError(key=version.storage_key,
                                            expected_sha256=version.sha256,
                                            actual_sha256=_actual,
                                            expected_size=version.file_size,
                                            actual_size=len(_raw))
            data = _raw
    except StorageFileNotFound:
        # R2 §2.2 случай C: первая потеря фиксируется честно (VERIFIED/NOT_VERIFIED → FILE_MISSING)
        try:
            await prov.record_transition(
                session, version=version, new_provenance=version.provenance,
                new_file_state=prov.FILE_STATE_FILE_MISSING,
                basis_kind="VERIFIED_LOST",
                basis_summary="Download: физический файл отсутствует в storage",
                evidence_refs=[{"kind": "STORAGE_KEY", "value": version.storage_key}],
                actor_type="SYSTEM", actor_user_id=uid,
                source="WEB_UI")
            await session.commit()
        except Exception:  # noqa: BLE001 — сбой перехода не раскрывает детали
            pass
        raise await _deny("FILE_SERVED_DENIED", 404, "Файл документа отсутствует", org,
                          "DOCUMENT_FILE_MISSING")
    except StorageIntegrityError as exc:
        # R2 §2.2 случай E: mismatch → FILE_CORRUPTED + FILE_INTEGRITY_VIOLATION;
        # байты НЕ отдаются (fail-closed)
        try:
            await prov.record_transition(
                session, version=version, new_provenance=version.provenance,
                new_file_state=prov.FILE_STATE_FILE_CORRUPTED,
                basis_kind="SHA_MISMATCH",
                basis_summary="Download: фактические байты не соответствуют заявленным",
                evidence_refs=[{"kind": "EXPECTED_SHA256", "value": exc.expected_sha256},
                               {"kind": "ACTUAL_SHA256", "value": exc.actual_sha256}],
                actor_type="SYSTEM", actor_user_id=uid,
                verified_sha256=exc.actual_sha256,
                verified_source=prov.VERIFIED_SOURCE_DOWNLOAD,
                provenance_basis={"kind": "SHA_MISMATCH", "summary": "download: SHA mismatch",
                                  "actual_sha256": exc.actual_sha256,
                                  "actual_size": exc.actual_size},
                source="WEB_UI")
            await prov.record_integrity_violation(
                session, version=version, expected_sha256=exc.expected_sha256,
                actual_sha256=exc.actual_sha256, actual_size=exc.actual_size,
                context="documents.serve_file", ip_address=client_ip)
            await session.commit()
        except Exception:  # noqa: BLE001
            pass
        raise await _deny("FILE_INTEGRITY_VIOLATION", 409,
                          "Целостность файла нарушена — выдача заблокирована", org,
                          "DOCUMENT_FILE_CORRUPTED")
    except StorageReadError:
        # OSError: наружу 500 без деталей файловой системы
        raise await _deny("FILE_SERVED_DENIED", 500, "Внутренняя ошибка выдачи файла", org)
    # NOT_VERIFIED + успешная сверка → VERIFIED, verified_source=DOWNLOAD (R2 случай F)
    if version.file_state == prov.FILE_STATE_NOT_VERIFIED:
        try:
            await prov.record_transition(
                session, version=version, new_provenance=version.provenance,
                new_file_state=prov.FILE_STATE_VERIFIED,
                basis_kind="SHA_VERIFICATION",
                basis_summary="Download: сверка на выдаче пройдена (NOT_VERIFIED → VERIFIED)",
                evidence_refs=[{"kind": "ACTUAL_SHA256", "value": version.sha256}],
                actor_type="SYSTEM", actor_user_id=uid,
                verified_sha256=version.sha256,
                verified_source=prov.VERIFIED_SOURCE_DOWNLOAD,
                verified_at=utcnow(),
                provenance_basis={"kind": "SHA_VERIFICATION", "summary": "download verify"},
                source="WEB_UI")
            await session.commit()
        except Exception:  # noqa: BLE001 — сбой перехода не отменяет верифицированную выдачу
            pass
    # аудит успешной выдачи FILE_SERVED (§6 задания)
    try:
        await security_event(
            session, event_type="FILE_SERVED",
            details={"key": key[:128], "document_id": doc.id,
                     "version_id": version.id, "bytes": len(data)},
            user_id=uid, organization_id=org, ip_address=client_ip)
        await session.commit()
    except Exception:  # noqa: BLE001 — аудит не блокирует выдачу верифицированного файла
        pass
    return Response(content=data, media_type="application/octet-stream")


@router.get("/documents/{document_id}/evidence")
async def document_evidence(document_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    auth.require("document.read")
    doc = await _document_or_404(session, auth, document_id)
    from app.services.document_service import assert_document_readable

    await assert_document_readable(session, auth, doc)  # W15-F R-13-017: ACL-ворота
    rows = (await session.execute(select(Evidence).where(
        Evidence.organization_id == auth.organization_id, Evidence.document_id == document_id))).scalars().all()
    return ok([{"id": e.id, "page_number": e.page_number, "quoted_text": e.quoted_text,
                "source_type": e.source_type, "entity_type": e.entity_type} for e in rows])


@router.get("/documents/{document_id}/pages")
async def document_pages(document_id: str, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Document Viewer: оригинал + извлечённые данные (ТЗ 54 ч.2)."""
    auth.require("document.read")
    doc = (await session.execute(select(Document).where(
        Document.id == document_id, Document.organization_id == auth.organization_id))).scalars().first()
    if not doc:
        raise NotFound("Документ не найден")
    from app.services.document_service import assert_document_readable

    await assert_document_readable(session, auth, doc)  # W15-F R-13-017: ACL-ворота чтения контента
    version = (await session.execute(select(DocumentVersion).where(
        DocumentVersion.id == doc.current_version_id))).scalars().first()
    if not version:
        return ok([])
    rows = (await session.execute(select(DocumentPage).where(
        DocumentPage.document_version_id == version.id).order_by(DocumentPage.page_number))).scalars().all()
    return ok([{"page_number": p.page_number, "text": (p.text or "")[:5000]} for p in rows])


# ---------- C-9 (roadmap §C-9): извлечённые строки, подтверждение классификации, Compare View ----------

async def _document_or_404(session: AsyncSession, auth: AuthContext, document_id: str) -> Document:
    doc = (await session.execute(select(Document).where(
        Document.id == document_id, Document.organization_id == auth.organization_id))).scalars().first()
    if not doc:
        raise NotFound("Документ не найден")
    return doc


@router.get("/documents/{document_id}/extracted-rows")
async def document_extracted_rows(document_id: str, version_id: str | None = None,
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """Извлечённые строки документа (типизированные позиции pipeline) — ТЗ 54, 12.35.

    Viewer показывает извлечённые данные; Compare View сравнивает по ним.
    version_id опционален (по умолчанию текущая версия). Чужой документ — 404;
    ACL-restricted документ — 403 (W15-F R-13-017).
    """
    auth.require("document.read")
    doc = await _document_or_404(session, auth, document_id)
    from app.services.document_service import assert_document_readable

    await assert_document_readable(session, auth, doc)  # W15-F R-13-017: ACL-ворота
    v_id = version_id or doc.current_version_id
    if not v_id:
        return ok({"document_id": doc.id, "version": None, "rows": []})
    version = (await session.execute(select(DocumentVersion).where(
        DocumentVersion.id == v_id, DocumentVersion.document_id == doc.id))).scalars().first()
    if not version:
        raise NotFound("Версия документа не найдена")
    rows = (await session.execute(select(DocumentExtractedRow).where(
        DocumentExtractedRow.document_version_id == version.id).order_by(
        DocumentExtractedRow.row_index))).scalars().all()
    return ok({
        "document_id": doc.id,
        "version": {"id": version.id, "version_number": version.version_number,
                    "extraction_status": version.extraction_status},
        "rows": [{"id": r.id, "row_index": r.row_index, "sheet": r.sheet,
                  "page_number": r.page_number, "article": r.article, "name": r.name,
                  "quantity": float(r.quantity) if r.quantity is not None else None,
                  "unit": r.unit,
                  "unit_price": float(r.unit_price) if r.unit_price is not None else None,
                  "origin": r.origin} for r in rows],
    })


class ClassificationReviewIn(BaseModel):
    action: str  # CONFIRM | CORRECT
    corrected_type: str | None = None
    note: str | None = None


@router.post("/documents/{document_id}/classification/review")
async def review_classification(document_id: str, body: ClassificationReviewIn,
                                session: AsyncSession = Depends(get_session),
                                auth: AuthContext = Depends(get_auth)):
    """Подтверждение/исправление классификации документа человеком (ТЗ 54, 56; REQ-A040;
    roadmap §C-9 кр.1 и 4).

    Право document.upload — участники документного контура; новое право не вводится,
    матрица ролей не расширяется; generic PATCH /documents остаётся закрыт (W2-8).

    CONFIRM — человек подтверждает автоматическую классификацию:
      classification.confirmed={action, by, at, note}; REVIEW_REQUIRED → READY.
    CORRECT — человек исправляет тип (corrected_type из валидного списка, note
      обязательна как основание): document_type и classification.type обновляются,
      предыдущий тип сохраняется в confirmed.previous_type; пишется Evidence
      (источник подтверждения) и аудит old→new; исходный файл/версии/страницы
      не изменяются. Project Truth и финансовый канон не затрагиваются.

    Идемпотентность: повторный CONFIRM и CORRECT тем же типом — no-op без новых
    записей (аудит/evidence не дублируются).
    """
    auth.require("document.upload")
    doc = await _document_or_404(session, auth, document_id)
    from app.services.document_service import assert_document_readable

    await assert_document_readable(session, auth, doc)  # W15-F R-13-017: ACL-ворота
    if body.action not in ("CONFIRM", "CORRECT"):
        raise ValidationFailed("action: допустимо CONFIRM | CORRECT")

    classification: dict = dict(doc.classification) if isinstance(doc.classification, dict) else {}
    if classification.get("confirmed"):
        # подтверждение уже есть — no-op (идемпотентность повторного подтверждения)
        return ok({"id": doc.id, "classification": doc.classification,
                   "review_required": doc.review_required, "idempotent": True})

    if body.action == "CORRECT":
        corrected = (body.corrected_type or "").strip().upper()
        from app.services.document_service import DOCUMENT_CLASSIFICATION_TYPES

        if corrected not in DOCUMENT_CLASSIFICATION_TYPES:
            raise ValidationFailed(
                f"corrected_type: допустимые значения {sorted(DOCUMENT_CLASSIFICATION_TYPES)}")
        if not (body.note or "").strip():
            raise ValidationFailed("note (основание исправления) обязательна")
        previous_type = classification.get("type") or doc.document_type
        old_state = {"document_type": doc.document_type, "classification_type": classification.get("type")}
        classification["type"] = corrected
        classification["confirmed"] = {"action": "CORRECTED", "by": auth.user_id, "at": utcnow().isoformat(),
                                       "note": body.note.strip(), "previous_type": previous_type}
        doc.document_type = corrected
        doc.classification = classification
        doc.classification_confidence = classification.get("confidence", doc.classification_confidence)
        doc.review_required = False
        if doc.status == "REVIEW_REQUIRED":
            doc.status = "READY"
        # C-9 кр.4: подтверждение/исправление пишет evidence и источник
        session.add(Evidence(
            organization_id=doc.organization_id, document_id=doc.id,
            document_version_id=doc.current_version_id,
            entity_type="document", entity_id=doc.id, source_type="DIRECT",
            source_reference={"review": {"action": "CORRECTED", "by": auth.user_id,
                                         "previous_type": previous_type, "corrected_type": corrected,
                                         "note": body.note.strip()}}))
        await audit_service.audit(
            session, entity_type="document", entity_id=doc.id, action="CLASSIFICATION_CORRECTED",
            old_value=old_state, new_value={"corrected_type": corrected, "note": body.note.strip(),
                                            "by": auth.user_id},
            organization_id=doc.organization_id, user_id=auth.user_id)
        await events.emit_event(session, event_type="DOCUMENT_CLASSIFICATION_REVIEWED",
                                entity_type="document", entity_id=doc.id,
                                payload={"action": "CORRECTED", "corrected_type": corrected},
                                organization_id=doc.organization_id)
    else:  # CONFIRM
        old_type = classification.get("type") or doc.document_type
        classification["confirmed"] = {"action": "CONFIRMED", "by": auth.user_id,
                                       "at": utcnow().isoformat(), "note": (body.note or "").strip() or None}
        doc.classification = classification
        doc.review_required = False
        if doc.status == "REVIEW_REQUIRED":
            doc.status = "READY"
        session.add(Evidence(
            organization_id=doc.organization_id, document_id=doc.id,
            document_version_id=doc.current_version_id,
            entity_type="document", entity_id=doc.id, source_type="DIRECT",
            source_reference={"review": {"action": "CONFIRMED", "by": auth.user_id,
                                         "confirmed_type": old_type}}))
        await audit_service.audit(
            session, entity_type="document", entity_id=doc.id, action="CLASSIFICATION_CONFIRMED",
            old_value={"classification_type": old_type},
            new_value={"confirmed_by": auth.user_id},
            organization_id=doc.organization_id, user_id=auth.user_id)
        await events.emit_event(session, event_type="DOCUMENT_CLASSIFICATION_REVIEWED",
                                entity_type="document", entity_id=doc.id,
                                payload={"action": "CONFIRMED"},
                                organization_id=doc.organization_id)
    await session.commit()
    return ok({"id": doc.id, "status": doc.status, "classification": doc.classification,
               "review_required": doc.review_required})


@router.get("/documents/compare")
async def compare_documents(left_document_id: str, right_document_id: str,
                            left_version_id: str | None = None,
                            right_version_id: str | None = None,
                            session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Document Compare View — A/B сравнение извлечённых строк (ТЗ 55; roadmap §C-9 кр.2).

    Сравниваются два документа ИЛИ две версии одного документа (дважды указать
    один document_id с разными version_id). Типизированные поля
    (артикул/количество/единица/цена/наименование); отсутствующее значение —
    MISSING, не различие. Read-only: исходные документы не изменяются;
    аудит COMPARE — согласованно с /specifications/compare. Чужие документы — 404.
    """
    auth.require("document.read")
    from app.services.document_compare_service import compare_documents as run_compare

    result = await run_compare(
        session, auth.organization_id,
        left_document_id=left_document_id, right_document_id=right_document_id,
        left_version_id=left_version_id, right_version_id=right_version_id)
    await audit_service.audit(
        session, entity_type="document", entity_id=left_document_id, action="COMPARE",
        new_value={"left": left_document_id, "right": right_document_id,
                   "differences": result["summary"]["differences"]},
        organization_id=auth.organization_id, user_id=auth.user_id)
    await session.commit()
    return ok(result)
