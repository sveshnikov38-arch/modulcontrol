"""Comments API (ТЗ 6.59 Comment System; задача 26-g).

Комментарии к любой сущности (project/issue/rfq/quote/change/...) с mentions:
@<username> из текста резолвится в users организации → список user_id +
in-app уведомление каждому упомянутому (app.core.audit.notify).
Модель Comment — реэкспорт из app.models.system.py (таблица `comments` общая с
generic-CRUD; колонки "is_deleted" в ней нет — см. worklog задачи 26-g),
поэтому удаление физическое. Права: специфичных permission-кодов для комментариев
в RBAC нет — достаточно аутентификации (get_auth), tenant-изоляция через organization_id.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok, paginated
from app.core.errors import NotFound, ValidationFailed
from app.models.collaboration import Comment
from app.models.tenancy import OrganizationMember, User

router = APIRouter()

_MENTION_RE = re.compile(r"@([a-zA-Z0-9_.-]+)")


def _display_name(user: User | None) -> str:
    """username/full_name — как в ТЗ 6.59 (автор рядом с текстом комментария)."""
    if not user:
        return ""
    full = f"{(user.first_name or '').strip()} {(user.last_name or '').strip()}".strip()
    return full or user.username or user.email


def _payload(comment: Comment, author_name: str) -> dict:
    return {
        "id": comment.id,
        "entity_type": comment.entity_type,
        "entity_id": comment.entity_id,
        "author_id": comment.author_id,
        "author_name": author_name,
        "text": comment.text,
        "mentions": comment.mentions or [],
        "created_at": comment.created_at,
    }


async def _author_names(session: AsyncSession, author_ids: set[str]) -> dict[str, str]:
    if not author_ids:
        return {}
    rows = await session.execute(select(User).where(User.id.in_(author_ids)))
    return {u.id: _display_name(u) for u in rows.scalars().all()}


class CommentCreateIn(BaseModel):
    entity_type: str = Field(min_length=1, max_length=32)
    entity_id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=5000)


@router.get("/comments")
async def list_comments(entity_type: str, entity_id: str, page: int = 1, page_size: int = 100,
                        session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Комментарии (org, entity) — created_at asc (лента переписки).

    Фильтр is_deleted не применяется: у существующей модели system.Comment такой
    колонки нет (см. докстринг модели) — удаление физическое.
    """
    if not entity_type.strip() or not entity_id.strip():
        raise ValidationFailed("Требуются entity_type и entity_id")
    query = select(Comment).where(
        Comment.organization_id == auth.organization_id,
        Comment.entity_type == entity_type,
        Comment.entity_id == entity_id,
    )
    total = (await session.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    rows = (await session.execute(
        query.order_by(Comment.created_at.asc()).offset((page - 1) * page_size).limit(page_size)
    )).scalars().all()
    names = await _author_names(session, {c.author_id for c in rows})
    return paginated([_payload(c, names.get(c.author_id, "")) for c in rows], page, page_size, total)


@router.post("/comments")
async def create_comment(body: CommentCreateIn,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Создать комментарий; @username → mentions (users организации) + notify каждому."""
    text = body.text.strip()
    if not text:
        raise ValidationFailed("Текст комментария не может быть пустым")

    # Упоминания: уникальные username из текста → пользователи, состоящие в этой организации
    usernames = list(dict.fromkeys(_MENTION_RE.findall(text)))
    mention_ids: list[str] = []
    if usernames:
        rows = await session.execute(
            select(User.id)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(User.username.in_(usernames), OrganizationMember.organization_id == auth.organization_id)
        )
        mention_ids = [r[0] for r in rows.all()]

    comment = Comment(
        organization_id=auth.organization_id,
        entity_type=body.entity_type,
        entity_id=body.entity_id,
        author_id=auth.user_id,
        text=text,
        mentions=mention_ids,
    )
    session.add(comment)
    await session.flush()

    # Уведомления упомянутым (кроме автора самого себя); сбой одного не мешает остальным
    for user_id in mention_ids:
        if user_id == auth.user_id:
            continue
        try:
            await audit_service.notify(
                session, user_id=user_id, type="COMMENT", severity="INFO",
                title=f"Вас упомянули в комментарии: {body.entity_type}",
                message=text[:300],
                entity_type=body.entity_type, entity_id=body.entity_id,
                organization_id=auth.organization_id,
            )
        except Exception:  # noqa: BLE001 — уведомление не должно ломать создание
            pass

    await audit_service.audit(session, entity_type="comment", entity_id=comment.id, action="CREATE",
                              new_value={"entity_type": body.entity_type, "entity_id": body.entity_id,
                                         "mentions": mention_ids},
                              organization_id=auth.organization_id, source="API")
    await session.commit()

    author = (await session.execute(select(User).where(User.id == auth.user_id))).scalars().first()
    return ok(_payload(comment, _display_name(author)))


@router.delete("/comments/{comment_id}")
async def delete_comment(comment_id: str,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Удаление комментария: только автор или ADMIN/OWNER организации.

    Модель system.Comment без is_deleted (мягкое удаление потребовало бы колонки —
    вне файлов задачи 26-g), поэтому удаление физическое; аудит DELETE пишется.
    """
    comment = (await session.execute(select(Comment).where(
        Comment.id == comment_id, Comment.organization_id == auth.organization_id))).scalars().first()
    if not comment:
        raise NotFound("Комментарий не найден")
    if comment.author_id != auth.user_id and not ({"ADMIN", "OWNER"} & set(auth.roles)):
        raise NotFound("Комментарий не найден")  # не раскрываем чужие записи
    await audit_service.audit(session, entity_type="comment", entity_id=comment.id, action="DELETE",
                              old_value={"text": comment.text[:300]},
                              organization_id=auth.organization_id, source="API")
    await session.delete(comment)
    await session.commit()
    return ok({"id": comment_id, "deleted": True})
