"""W14 Block F (R-09-095, ТЗ 9.103): org-level retention-политика и очистка.

Политика хранится в organization.settings["retention_policy"] (JSON):
  {"notifications_days": 180, "webhook_deliveries_days": 90,
   "outbox_processed_days": 30, "jobs_completed_days": 30}
NULL/отсутствие ключа = срок не задан → НИЧЕГО не удаляется (default-deny).

ОБЛАСТЬ ОЧИСТКИ (whitelist, mark-and-purge):
  notifications            — in-app уведомления (не аудит);
  webhook_deliveries       — журнал доставок webhook (воспроизводим);
  outbox_events (PROCESSED)— обработанные события (FAILED сохраняются — DLQ);
  jobs (COMPLETED/CANCELLED, с result) — завершённые jobs.

НИКОГДА не удаляется (финансы/аудит/история — ТЗ 9.103): audit_logs,
security_logs, events, inbox_events, costs/revenues/quotes/acts/approvals,
ProjectTruthSnapshot, документные версии.
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import delete as sa_delete, select, update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.db import SessionLocal, utcnow
from app.core.errors import ValidationFailed
from app.models.integrations import Notification, WebhookDelivery
from app.models.system import Job, OutboxEvent
from app.models.tenancy import Organization as Org

RETENTION_SETTINGS_KEY = "retention_policy"

# ключ политики → (таблица-описание, допустимые статусы или None)
POLICY_KEYS: dict[str, dict] = {
    "notifications_days": {"target": "notifications", "statuses": None},
    "webhook_deliveries_days": {"target": "webhook_deliveries",
                                "statuses": ("SENT", "DELIVERED", "FAILED", "DEAD")},
    "outbox_processed_days": {"target": "outbox_events", "statuses": ("PROCESSED",)},
    "jobs_completed_days": {"target": "jobs",
                            "statuses": ("COMPLETED", "CANCELLED")},
}


def _valid_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def normalize_policy(policy: dict) -> dict:
    """Валидация политики: только whitelist-ключи, int >= 1 или None."""
    if not isinstance(policy, dict):
        raise ValidationFailed("retention_policy — объект {key: days|None}")
    unknown = [k for k in policy if k not in POLICY_KEYS]
    if unknown:
        raise ValidationFailed(
            f"Неизвестные ключи политики: {', '.join(sorted(unknown))}. "
            f"Допустимо: {', '.join(sorted(POLICY_KEYS))}")
    out: dict = {}
    for key, value in policy.items():
        if value in (None, "", 0):
            out[key] = None
            continue
        if not _valid_int(value):
            raise ValidationFailed(f"{key}: целое число дней >= 1 или null")
        out[key] = int(value)
    return out


async def get_policy(session: AsyncSession, org_id: str) -> dict:
    org = (await session.execute(select(Org).where(Org.id == org_id))).scalars().first()
    stored = ((org.settings or {}).get(RETENTION_SETTINGS_KEY) if org else None) or {}
    return {"policy": {k: stored.get(k) for k in POLICY_KEYS}, "keys": sorted(POLICY_KEYS)}


async def set_policy(session: AsyncSession, org_id: str, policy: dict,
                     user_id: str | None) -> dict:
    clean = normalize_policy(policy)
    org = (await session.execute(select(Org).where(Org.id == org_id))).scalars().first()
    if not org:
        from app.core.errors import NotFound

        raise NotFound("Организация не найдена")
    merged = {**(org.settings or {})}
    stored = {k: clean.get(k) for k in POLICY_KEYS}
    old = merged.get(RETENTION_SETTINGS_KEY)
    merged[RETENTION_SETTINGS_KEY] = stored
    org.settings = merged
    await audit(session, entity_type="organization", entity_id=org_id,
                action="RETENTION_POLICY_UPDATED", old_value=old, new_value=stored,
                organization_id=org_id)
    return {"policy": stored, "keys": sorted(POLICY_KEYS)}


async def purge_by_policy(session: AsyncSession | None = None,
                          org_ids: list[str] | None = None) -> dict:
    """Очистка по политикам всех организаций (или перечисленных).

    Возвращает статистику {org_id: {key: deleted}}; удаление ограничено
    whitelist (см. docstring модуля). Изолированные сбои per-org не прерывают
    остальных (воркер-контракт scheduler'а)."""
    own = session is None
    if own:
        session = SessionLocal()
    try:
        orgs = (await session.execute(select(Org.id))).scalars().all()
        if org_ids:
            orgs = [o for o in orgs if o in set(orgs)]
        stats: dict[str, dict] = {}
        for org_id in orgs:
            try:
                stats[org_id] = await _purge_org(session, org_id)
            except Exception as exc:  # noqa: BLE001 — per-org изоляция
                stats[org_id] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
        await session.commit()
        return stats
    finally:
        if own:
            await session.close()


async def _purge_org(session: AsyncSession, org_id: str) -> dict:
    org = (await session.execute(select(Org).where(Org.id == org_id))).scalars().first()
    policy = ((org.settings or {}).get(RETENTION_SETTINGS_KEY) if org else None) or {}
    deleted: dict[str, int] = {}
    now = utcnow()
    for key, meta in POLICY_KEYS.items():
        days = policy.get(key)
        if not _valid_int(days):
            deleted[key] = 0  # политика не задана — ничего не удаляем
            continue
        cutoff = now - dt.timedelta(days=int(days))
        statuses = meta["statuses"]
        if meta["target"] == "notifications":
            query = sa_delete(Notification).where(
                Notification.organization_id == org_id,
                Notification.created_at < cutoff)
        elif meta["target"] == "webhook_deliveries":
            query = sa_delete(WebhookDelivery).where(
                WebhookDelivery.organization_id == org_id,
                WebhookDelivery.created_at < cutoff)
            if statuses:
                query = query.where(WebhookDelivery.status.in_(statuses))
        elif meta["target"] == "outbox_events":
            query = sa_delete(OutboxEvent).where(
                OutboxEvent.organization_id == org_id,
                OutboxEvent.created_at < cutoff,
                OutboxEvent.status.in_(statuses))
        elif meta["target"] == "jobs":
            query = sa_delete(Job).where(
                Job.organization_id == org_id,
                Job.created_at < cutoff,
                Job.status.in_(statuses))
        else:  # pragma: no cover — whitelist замкнут
            continue
        result = await session.execute(query.execution_options(synchronize_session=False))
        deleted[key] = int(result.rowcount or 0)
    total = sum(deleted.values())
    if total:
        await audit(session, entity_type="organization", entity_id=org_id,
                    action="RETENTION_PURGE", new_value=deleted,
                    organization_id=org_id)
    return deleted
