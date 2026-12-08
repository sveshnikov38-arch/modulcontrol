"""W16-C (R-13-067, ТЗ 13.83-13.84): org-настраиваемые retention-политики.

Privacy domains (физическое доменное разделение таблиц существует): business
(OrgMixin-таблицы), personal (users), security (audit_logs/security_logs),
AI (ai_runs), technical (notifications/email_messages/jobs). W16 добавляет
org-настраиваемую РЕТЕНЦИЮ по доменам: organizations.settings["retention"] =
{domain: {"days": N, "enabled": true}} — удаление записей старше N дней.
Без явной политики домена — данные не удаляются (fail-safe, ТЗ: политики
задаются организацией). Каждая чистка — аудит + счётчики.
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.models.ai import AiRun
from app.models.documents import Document, DocumentPage, DocumentVersion
from app.models.integrations import EmailMessage, Notification, NotificationDelivery
from app.models.system import AuditLog
from app.models.tenancy import Organization

RETENTION_DOMAINS = {
    "notifications": Notification,
    "email_messages": EmailMessage,
    "ai_runs": AiRun,
    "audit_logs": AuditLog,
    "documents": None,  # каскад: versions → pages → files → документ
}
DEFAULT_SETTINGS = {
    domain: {"days": None, "enabled": False} for domain in RETENTION_DOMAINS
}


def normalize_retention_settings(raw) -> dict:
    """Валидация org.settings["retention"] (мусор в JSON → отклонение)."""
    raw = raw if isinstance(raw, dict) else {}
    out: dict = {}
    for domain, policy in raw.items():
        if domain not in RETENTION_DOMAINS:
            raise ValueError(f"Неизвестный домен ретенции: {domain}")
        policy = policy if isinstance(policy, dict) else {}
        days = policy.get("days")
        if days is not None and (not isinstance(days, int) or days < 1 or days > 3650):
            raise ValueError(f"retention.{domain}.days: целое 1..3650")
        out[domain] = {"days": days, "enabled": bool(policy.get("enabled"))}
    return out


async def apply_retention_for_org(session: AsyncSession, org: Organization,
                                  *, now: dt.datetime | None = None) -> dict:
    """Чистка доменов организации по её политикам. Возвращает счётчики."""
    now = now or dt.datetime.utcnow()
    raw = (org.settings or {}).get("retention") or {}
    try:
        policies = normalize_retention_settings(raw)
    except ValueError as exc:
        return {"organization_id": org.id, "skipped": f"invalid policy: {exc}"}
    report: dict = {"organization_id": org.id, "purged": {}}
    cutoff_for = {d: (now - dt.timedelta(days=p["days"])) for d, p in policies.items()
                  if p.get("enabled") and p.get("days")}
    for domain, cutoff in cutoff_for.items():
        model = RETENTION_DOMAINS[domain]
        if domain == "documents":
            deleted = await _purge_documents(session, org.id, cutoff)
        else:
            stmt = delete(model).where(model.organization_id == org.id,
                                       model.created_at < cutoff)
            deleted = (await session.execute(stmt)).rowcount or 0
        if deleted:
            report["purged"][domain] = deleted
    if report["purged"]:
        await audit_service.audit(session, entity_type="organization", entity_id=org.id,
                                  action="RETENTION_APPLIED",
                                  new_value={"purged": report["purged"]},
                                  organization_id=org.id, source="SCHEDULER")
    await session.commit()
    return report


async def _purge_documents(session: AsyncSession, org_id: str, cutoff) -> int:
    """Каскадная чистка документов старше cutoff (versions → pages → doc).

    Физические файлы хранилища не удаляются (storage reconciliation W12D
    пометит их orphan-ами; физическая чистка — отдельная процедура владельца).
    """
    docs = (await session.execute(select(Document).where(
        Document.organization_id == org_id, Document.created_at < cutoff))).scalars().all()
    count = 0
    for doc in docs:
        versions = (await session.execute(select(DocumentVersion.id).where(
            DocumentVersion.document_id == doc.id))).scalars().all()
        if versions:
            await session.execute(delete(DocumentPage).where(
                DocumentPage.document_version_id.in_(versions)))
            await session.execute(delete(DocumentVersion).where(
                DocumentVersion.id.in_(versions)))
        await session.execute(delete(Document).where(Document.id == doc.id))
        count += 1
    return count


async def apply_all_orgs(session: AsyncSession) -> list[dict]:
    orgs = (await session.execute(select(Organization))).scalars().all()
    return [await apply_retention_for_org(session, org) for org in orgs]
