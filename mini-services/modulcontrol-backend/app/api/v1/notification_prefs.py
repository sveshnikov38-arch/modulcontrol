"""Notification Preferences API (ТЗ 6.43; задача 26-g).

GET  /notifications/preferences → свои префы (нет записи — дефолт).
PATCH /notifications/preferences → upsert merge: muted_types (replace),
channels (merge по ключам), digest. mute уважается в app.core.audit.notify.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok
from app.core.errors import ValidationFailed
from app.models.notifications import NotificationPreference

router = APIRouter()

DIGEST_OPTIONS = ("NONE", "DAILY")
DEFAULT_CHANNELS: dict = {"in_app": True, "email": False}


def _payload(pref: NotificationPreference | None) -> dict:
    if pref is None:
        return {"muted_types": [], "channels": dict(DEFAULT_CHANNELS), "digest": "NONE"}
    channels = dict(DEFAULT_CHANNELS)
    channels.update(pref.channels or {})
    return {
        "muted_types": list(pref.muted_types or []),
        "channels": channels,
        "digest": pref.digest or "NONE",
    }


class PreferencePatchIn(BaseModel):
    muted_types: list[str] | None = None
    channels: dict | None = None
    digest: str | None = None


@router.get("/notifications/preferences")
async def get_preferences(session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    pref = (await session.execute(select(NotificationPreference).where(
        NotificationPreference.user_id == auth.user_id))).scalars().first()
    return ok(_payload(pref))


@router.patch("/notifications/preferences")
async def patch_preferences(body: PreferencePatchIn,
                            session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    if body.digest is not None and body.digest not in DIGEST_OPTIONS:
        raise ValidationFailed(f"Недопустимый digest: {body.digest}", details={"allowed": list(DIGEST_OPTIONS)})
    if body.muted_types is not None and any(not t or len(t) > 48 for t in body.muted_types):
        raise ValidationFailed("Недопустимые коды типов в muted_types")

    pref = (await session.execute(select(NotificationPreference).where(
        NotificationPreference.user_id == auth.user_id))).scalars().first()

    # W1-3/GAP-035: прежнее состояние для аудита (до мутаций)
    old_muted = list(pref.muted_types) if pref and pref.muted_types else []
    old_digest = pref.digest if pref else None
    old_channels = dict(pref.channels) if pref and pref.channels else None

    if pref is None:
        pref = NotificationPreference(
            organization_id=auth.organization_id,
            user_id=auth.user_id,
            muted_types=list(body.muted_types or []),
            channels=dict(DEFAULT_CHANNELS),
            digest=body.digest or "NONE",
        )
        session.add(pref)
    else:
        if body.muted_types is not None:
            pref.muted_types = list(dict.fromkeys(t for t in body.muted_types if t))
        if body.digest is not None:
            pref.digest = body.digest

    # channels — merge по ключам (in_app/email), чтобы PATCH одного канала не затирал другой
    if body.channels is not None:
        merged = dict(pref.channels or DEFAULT_CHANNELS)
        for key in ("in_app", "email"):
            if key in body.channels:
                merged[key] = bool(body.channels[key])
        pref.channels = merged

    # W1-3/GAP-035: смена предпочтений уведомлений аудируется (REQ-153/206 — след)
    from app.core import audit as audit_service

    await audit_service.audit(
        session, entity_type="notification_preference", entity_id=pref.user_id, action="UPDATE",
        old_value={"muted_types": old_muted, "digest": old_digest, "channels": old_channels},
        new_value={"muted_types": pref.muted_types, "digest": pref.digest, "channels": pref.channels},
        organization_id=auth.organization_id)
    await session.commit()
    return ok(_payload(pref))
