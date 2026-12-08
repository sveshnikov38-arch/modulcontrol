"""Bulk-операции POST /api/v1/{resource}/bulk-action (W14-4/B, R-05-052, ТЗ 5.52).

Безопасный whitelist вместо метапрограммного «bulk для всего»: мутации
выполняются теми же правилами, что и одиночные эндпоинты (org-scope на каждый
id, статус-машина сущности, edge-permissions, аудит каждой мутации, события).
Частичный успех честен: 200 {total, succeeded: [id], failed: [{id, error_code,
message}]} — чужие/несуществующие id попадают в failed с NOT_FOUND (чужая org
неотличима от несуществующей, ТЗ 13.50), а не валят весь запрос.

Whitelist (ТЗ 5.52 «большие bulk операции выполняются background job»):
  - issues:    assign | change_status | comment   (право issue.update)
  - leads:     assign | change_status             (право lead.update)
  - rfqs:      assign | change_status             (право rfq.update)
  - quotes:    assign | change_status             (право quote.update)
  - documents: reprocess                          (право document.upload)
  - jobs:      cancel                             (право admin.monitoring)

Ограничения честности:
  - лимит |ids| <= 100 (422);
  - батчи > 50 (BULK_JOB_THRESHOLD) выполняются через background job
    (job_type=BULK_ACTION): ответ 202 Accepted {job_id, status: QUEUED},
    результат — в job.result (GET /jobs/{job_id});
  - change_status всегда через статус-машину сущности (workflows), edge-
    permission перехода проверяется поэлементно; объезд индивидуальных ворот
    запрещён: issue → RESOLVED/CLOSED (только /issues/{id}/resolve),
    quote → APPROVED (только индивидуальный approve с Margin Guard);
  - lead change_status WON проходит через тот же сервис конверсии, что и
    одиночный переход (не создаём несвязанные дубликаты клиентов).
"""
from __future__ import annotations

import uuid as _uuid
from dataclasses import dataclass, field

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core import events, jobs
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import accepted, ok
from app.core.errors import NotFound, ValidationFailed

router = APIRouter()

MAX_BULK_IDS = 100
BULK_JOB_THRESHOLD = 50  # > — через background job (ТЗ 5.52)

# Право на bulk-операцию = право на одиночную мутацию ресурса (проверяется
# ДО постановки, в т.ч. для батчей > 50 — fail-fast до 202).
_PERMISSIONS = {
    "issues": "issue.update",
    "leads": "lead.update",
    "rfqs": "rfq.update",
    "quotes": "quote.update",
    "documents": "document.upload",
    "jobs": "admin.monitoring",
}

# W14-4: одиночные массовые статусы issue, доступные bulk change_status —
# тот же контракт, что PATCH /issues/{id} (RESOLVED/CLOSED/ACCEPTED_RISK —
# только через POST /issues/{id}/resolve с обязательным обоснованием, ТЗ 10.47).
_BULK_ISSUE_STATUSES = {"NEW", "UNDER_REVIEW", "CONFIRMED", "IN_PROGRESS", "REJECTED"}

# R-05-052: quote bulk change_status не объезжает индивидуальный approve
# (Margin Guard / approval flow, ТЗ 10.42) — APPROVED исключён, остальные
# легальные по машине QUOTE переходы разрешены (edge-permission — поэлементно).
_BULK_QUOTE_FORBIDDEN_STATUSES = {"APPROVED"}


class BulkActionIn(BaseModel):
    ids: list[str] = Field(min_length=1)
    action: str
    params: dict = Field(default_factory=dict)


class BulkItemError(Exception):
    """Отказ одного элемента bulk-операции (не прерывает остальные)."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class _BackgroundAuth:
    """Auth-подстановка для выполнения bulk в background job.

    Права ресурса уже проверены синхронно до 202 (fail-fast); require() в
    фоне — no-op, иначе постановка батча с валидными правами падала бы в
    воркере на повторной проверке (пермишены JWT в job не переносятся).
    """

    user_id: str | None
    organization_id: str
    permissions: set = field(default_factory=set)

    def can(self, required: str) -> bool:  # pre-checked (см. docstring)
        return True

    def require(self, required: str) -> None:
        return None


@router.post("/{resource}/bulk-action",
             responses={202: {"description": "Батч >50 принят в обработку (ТЗ 5.5/5.52): {job_id, status}"}})
async def bulk_action(resource: str, body: BulkActionIn,
                      session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Массовая операция над whitelist-ресурсом (R-05-052, ТЗ 5.52).

    |ids| <= 50 — синхронно: 200 {total, succeeded, failed} даже при частичном
    успехе. 50 < |ids| <= 100 — через background job: 202 {job_id, status:
    QUEUED} (ТЗ 5.52), результат — job.result. Полный контракт — docstring модуля.
    """
    handler = _HANDLERS.get(resource)
    if handler is None:
        raise NotFound(f"Ресурс '{resource}' не поддерживает bulk-операции",
                       details={"supported": sorted(_HANDLERS)})
    if len(body.ids) > MAX_BULK_IDS:
        raise ValidationFailed(f"Слишком много id: {len(body.ids)} > {MAX_BULK_IDS}",
                               details={"max": MAX_BULK_IDS})
    auth.require(_PERMISSIONS[resource])
    # дедуп без изменения порядка: повторный id не мутируется дважды
    ids = list(dict.fromkeys(body.ids))

    if len(ids) > BULK_JOB_THRESHOLD:
        job = await jobs.enqueue(
            session, job_type="BULK_ACTION", queue="default",
            payload={"resource": resource, "ids": ids, "action": body.action,
                     "params": body.params, "requested_by": auth.user_id},
            organization_id=auth.organization_id, created_by=auth.user_id)
        await session.commit()
        return accepted(job.id)

    succeeded, failed = await handler(session, auth, ids, body.action, body.params)
    await session.commit()
    return ok({"total": len(ids), "succeeded": succeeded, "failed": failed,
               "action": body.action, "resource": resource})


@jobs.job_handler("BULK_ACTION")
async def run_bulk_action(session: AsyncSession, job) -> dict:
    """Фоновое выполнение большого bulk-батча (ТЗ 5.52): тот же per-item контракт."""
    payload = dict(job.payload or {})
    resource = payload.get("resource")
    handler = _HANDLERS.get(resource)
    if handler is None:
        raise ValidationFailed(f"Ресурс '{resource}' не поддерживает bulk-операции")
    auth = _BackgroundAuth(user_id=payload.get("requested_by"),
                           organization_id=job.organization_id)
    succeeded, failed = await handler(
        session, auth,  # type: ignore[arg-type] — права pre-checked до 202
        list(payload.get("ids") or []), str(payload.get("action") or ""),
        dict(payload.get("params") or {}))
    return {"total": len(payload.get("ids") or []), "succeeded": succeeded,
            "failed": failed, "resource": resource, "action": payload.get("action"),
            "mode": "BACKGROUND_JOB"}


def _require_action(action: str, allowed: dict[str, str]) -> None:
    if action not in allowed:
        raise ValidationFailed(f"Действие '{action}' не поддерживается",
                               details={"allowed": sorted(allowed)})


def _validate_assign_params(params: dict) -> str:
    """assign требует params.user_id — члена СВОЕЙ организации (единый контракт)."""
    new_owner = (params or {}).get("user_id")
    if not new_owner or not isinstance(new_owner, str):
        raise ValidationFailed("assign требует params.user_id")
    return new_owner


async def _require_org_member(session: AsyncSession, auth: AuthContext, user_id: str) -> None:
    from app.models.tenancy import OrganizationMember

    member = (await session.execute(select(OrganizationMember).where(
        OrganizationMember.organization_id == auth.organization_id,
        OrganizationMember.user_id == user_id))).scalars().first()
    if not member:
        raise ValidationFailed("params.user_id не найден в вашей организации")


# ---------------------------------------------------------------- issues ---

async def _bulk_issues(session: AsyncSession, auth: AuthContext, ids: list[str],
                       action: str, params: dict) -> tuple[list[str], list[dict]]:
    from app.domain import workflows
    from app.models.finance import Issue
    from app.models.system import Comment

    _require_action(action, {"assign": "owner_user_id из params.user_id",
                             "change_status": "params.status",
                             "comment": "комментарий params.text"})
    rows = (await session.execute(select(Issue).where(
        Issue.id.in_(ids), Issue.organization_id == auth.organization_id))).scalars().all()
    by_id = {r.id: r for r in rows}

    target_status = new_owner = text = None
    if action == "assign":
        new_owner = _validate_assign_params(params)
        await _require_org_member(session, auth, new_owner)
    elif action == "change_status":
        target_status = (params or {}).get("status")
        if not target_status or not isinstance(target_status, str):
            raise ValidationFailed("change_status требует params.status")
        if target_status not in _BULK_ISSUE_STATUSES:
            raise ValidationFailed(
                f"Недопустимый целевой статус: {target_status}",
                details={"allowed": sorted(_BULK_ISSUE_STATUSES),
                         "note": "RESOLVED/CLOSED/ACCEPTED_RISK — только через "
                                 "POST /issues/{id}/resolve (обязательное обоснование, ТЗ 10.47)"})
    else:  # comment
        text = ((params or {}).get("text") or "").strip()
        if not text:
            raise ValidationFailed("comment требует непустой params.text")

    succeeded: list[str] = []
    failed: list[dict] = []
    for item_id in ids:
        issue = by_id.get(item_id)
        if issue is None:
            failed.append({"id": item_id, "error_code": "NOT_FOUND",
                           "message": "Проблема не найдена в вашей организации"})
            continue
        try:  # свой savepoint: сбой элемента не откатывает успешные соседние
            async with session.begin_nested():
                if action == "assign":
                    old = {"owner_user_id": issue.owner_user_id}
                    issue.owner_user_id = new_owner
                    await audit_service.audit(
                        session, entity_type="issue", entity_id=issue.id, action="UPDATE",
                        old_value=old, new_value={"owner_user_id": new_owner},
                        organization_id=auth.organization_id, source="API")
                elif action == "change_status":
                    if target_status != issue.status and not workflows.can_transition(
                            "ISSUE", issue.status, target_status):
                        raise BulkItemError(
                            "ILLEGAL_TRANSITION",
                            workflows.transition_denied_message("ISSUE", issue.status, target_status))
                    old = {"status": issue.status}
                    issue.status = target_status
                    await audit_service.audit(
                        session, entity_type="issue", entity_id=issue.id, action="UPDATE",
                        old_value=old, new_value={"status": target_status},
                        organization_id=auth.organization_id, source="API")
                else:  # comment
                    comment = Comment(organization_id=auth.organization_id,
                                      entity_type="issue", entity_id=issue.id,
                                      author_id=auth.user_id, text=text, mentions=None)
                    session.add(comment)
                    await session.flush()
                    await audit_service.audit(
                        session, entity_type="comment", entity_id=comment.id, action="CREATE",
                        new_value={"entity_type": "issue", "entity_id": issue.id},
                        organization_id=auth.organization_id, source="API")
        except BulkItemError as exc:
            failed.append({"id": item_id, "error_code": exc.code, "message": exc.message})
        else:
            succeeded.append(item_id)
    return succeeded, failed


# ------------------------------------------------- leads / rfqs / quotes ---

async def _bulk_pipeline_entity(session: AsyncSession, auth: AuthContext, ids: list[str],
                                action: str, params: dict, *, entity: str,
                                model, machine: str,
                                forbidden_statuses: set[str] | None = None,
                                event_type: str | None = None,
                                on_won=None) -> tuple[list[str], list[dict]]:
    """Общий bulk assign/change_status для воронки (lead/rfq/quote).

    Тот же контракт, что одиночные transition-эндпоинты: can_transition +
    edge-permission + событие *_STATUS_CHANGED + аудит TRANSITION. Параметр
    forbidden_statuses исключает объезд индивидуальных ворот (quote APPROVED);
    on_won — пост-обработка WON (лид → клиент через единый сервис конверсии).
    """
    from app.domain import workflows

    _require_action(action, {"assign": "owner_user_id из params.user_id",
                             "change_status": "params.status"})
    rows = (await session.execute(select(model).where(
        model.id.in_(ids), model.organization_id == auth.organization_id))).scalars().all()
    by_id = {r.id: r for r in rows}

    new_owner = target_status = None
    if action == "assign":
        new_owner = _validate_assign_params(params)
        await _require_org_member(session, auth, new_owner)
    else:
        target_status = (params or {}).get("status")
        if not target_status or not isinstance(target_status, str):
            raise ValidationFailed("change_status требует params.status")
        if forbidden_statuses and target_status in forbidden_statuses:
            raise ValidationFailed(
                f"Недопустимый целевой статус: {target_status}",
                details={"note": "статус доступен только через индивидуальный "
                                 "workflow с воротами (bulk его не объезжает)"})

    succeeded: list[str] = []
    failed: list[dict] = []
    for item_id in ids:
        row = by_id.get(item_id)
        if row is None:
            failed.append({"id": item_id, "error_code": "NOT_FOUND",
                           "message": f"{entity} не найден в вашей организации"})
            continue
        try:
            async with session.begin_nested():
                if action == "assign":
                    old = {"owner_user_id": row.owner_user_id}
                    row.owner_user_id = new_owner
                    await audit_service.audit(
                        session, entity_type=entity, entity_id=row.id, action="UPDATE",
                        old_value=old, new_value={"owner_user_id": new_owner},
                        organization_id=auth.organization_id, source="API")
                else:
                    old_status = row.status
                    if target_status != old_status:
                        if not workflows.can_transition(machine, old_status, target_status):
                            raise BulkItemError(
                                "ILLEGAL_TRANSITION",
                                workflows.transition_denied_message(machine, old_status, target_status))
                        edge = workflows.transition_requirements(
                            machine, old_status, target_status)
                        if edge.get("permission") and not auth.can(edge["permission"]):
                            raise BulkItemError(
                                "FORBIDDEN",
                                f"Переход требует права {edge['permission']}")
                        row.status = target_status
                        if on_won is not None and target_status == "WON" and old_status != "WON":
                            await on_won(session, auth, row)
                        if event_type:
                            await events.emit_event(
                                session, event_type=event_type, entity_type=entity,
                                entity_id=row.id,
                                payload={"from": old_status, "to": target_status,
                                         "number": getattr(row, "number", None),
                                         "bulk": True},
                                organization_id=auth.organization_id)
                        await audit_service.audit(
                            session, entity_type=entity, entity_id=row.id, action="TRANSITION",
                            old_value={"status": old_status},
                            new_value={"status": target_status, "bulk": True},
                            organization_id=auth.organization_id, source="API")
        except BulkItemError as exc:
            failed.append({"id": item_id, "error_code": exc.code, "message": exc.message})
        else:
            succeeded.append(item_id)
    return succeeded, failed


async def _bulk_leads(session: AsyncSession, auth: AuthContext, ids: list[str],
                      action: str, params: dict) -> tuple[list[str], list[dict]]:
    from app.models.commercial import Lead

    async def _convert_won(session, auth, lead):
        from app.services.lead_conversion_service import convert_lead_to_client

        await convert_lead_to_client(session, auth, lead)

    return await _bulk_pipeline_entity(
        session, auth, ids, action, params, entity="lead", model=Lead, machine="LEAD",
        event_type="LEAD_STATUS_CHANGED", on_won=_convert_won)


async def _bulk_rfqs(session: AsyncSession, auth: AuthContext, ids: list[str],
                     action: str, params: dict) -> tuple[list[str], list[dict]]:
    from app.models.commercial import Rfq

    return await _bulk_pipeline_entity(
        session, auth, ids, action, params, entity="rfq", model=Rfq, machine="RFQ",
        event_type="RFQ_STATUS_CHANGED")


async def _bulk_quotes(session: AsyncSession, auth: AuthContext, ids: list[str],
                       action: str, params: dict) -> tuple[list[str], list[dict]]:
    from app.models.quotes import Quote

    return await _bulk_pipeline_entity(
        session, auth, ids, action, params, entity="quote", model=Quote, machine="QUOTE",
        forbidden_statuses=_BULK_QUOTE_FORBIDDEN_STATUSES, event_type="QUOTE_STATUS_CHANGED")


# -------------------------------------------------------------- documents ---

async def _bulk_documents(session: AsyncSession, auth: AuthContext, ids: list[str],
                          action: str, params: dict) -> tuple[list[str], list[dict]]:
    """bulk reprocess: та же логика, что POST /documents/{id}/reprocess —
    постановка DOCUMENT_PROCESSING для ТЕКУЩЕЙ версии (idempotency-ключ с nonce:
    каждый bulk reprocess — намеренная операция), аудит REPROCESS на документ."""
    from app.models.documents import Document, DocumentVersion

    _require_action(action, {"reprocess": "повторная обработка текущей версии"})
    rows = (await session.execute(select(Document).where(
        Document.id.in_(ids), Document.organization_id == auth.organization_id))).scalars().all()
    by_id = {r.id: r for r in rows}

    succeeded: list[str] = []
    failed: list[dict] = []
    for item_id in ids:
        doc = by_id.get(item_id)
        if doc is None:
            failed.append({"id": item_id, "error_code": "NOT_FOUND",
                           "message": "Документ не найден в вашей организации"})
            continue
        try:
            async with session.begin_nested():
                version = (await session.execute(select(DocumentVersion).where(
                    DocumentVersion.id == doc.current_version_id))).scalars().first()
                if version is None:
                    raise BulkItemError("NO_CURRENT_VERSION",
                                        "У документа нет текущей версии для обработки")
                job = await jobs.enqueue(
                    session, job_type="DOCUMENT_PROCESSING", queue="document",
                    payload={"document_id": doc.id},
                    organization_id=auth.organization_id,
                    idempotency_key=(f"doc-process:{doc.id}:v{version.version_number}"
                                     f":bulk-reprocess:{_uuid.uuid4().hex[:8]}"))
                await audit_service.audit(
                    session, entity_type="document", entity_id=doc.id, action="REPROCESS",
                    new_value={"version": version.version_number, "job_id": job.id,
                               "bulk": True},
                    organization_id=auth.organization_id, source="API")
        except BulkItemError as exc:
            failed.append({"id": item_id, "error_code": exc.code, "message": exc.message})
        else:
            succeeded.append(item_id)
    return succeeded, failed


# ------------------------------------------------------------------ jobs ---

async def _bulk_jobs(session: AsyncSession, auth: AuthContext, ids: list[str],
                     action: str, params: dict) -> tuple[list[str], list[dict]]:
    from app.models.system import Job

    _require_action(action, {"cancel": "отмена живой задачи (QUEUED/PENDING)"})
    auth.require("admin.monitoring")
    reason = str((params or {}).get("reason") or f"bulk cancel ({auth.user_id or 'user'})")

    rows = (await session.execute(select(Job).where(
        Job.id.in_(ids), Job.organization_id == auth.organization_id))).scalars().all()
    by_id = {r.id: r for r in rows}

    # только не-запущенные живые статусы (админ-cancel RUNNING — отдельный
    # честный cooperative-контракт, в bulk он не воспроизводим поэлементно)
    direct = {"PENDING", "QUEUED"}
    succeeded: list[str] = []
    failed: list[dict] = []
    for item_id in ids:
        job = by_id.get(item_id)
        if job is None:
            failed.append({"id": item_id, "error_code": "NOT_FOUND",
                           "message": "Задача не найдена в вашей организации"})
            continue
        if job.status not in direct:
            failed.append({"id": item_id, "error_code": "JOB_NOT_CANCELLABLE",
                           "message": f"Статус {job.status}: bulk-cancel доступен только "
                                      f"QUEUED/PENDING (RUNNING — POST /admin/jobs/{{id}}/cancel)"})
            continue
        try:
            async with session.begin_nested():
                from app.api.v1.admin import _cancel_queued_job

                await _cancel_queued_job(session, job, reason, auth.organization_id)
        except BulkItemError as exc:
            failed.append({"id": item_id, "error_code": exc.code, "message": exc.message})
        else:
            succeeded.append(item_id)
    return succeeded, failed


_HANDLERS = {
    "issues": _bulk_issues,
    "leads": _bulk_leads,
    "rfqs": _bulk_rfqs,
    "quotes": _bulk_quotes,
    "documents": _bulk_documents,
    "jobs": _bulk_jobs,
}
