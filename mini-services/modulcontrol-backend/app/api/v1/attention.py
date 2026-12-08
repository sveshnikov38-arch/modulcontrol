"""Attention Center API — единый операционный центр внимания (READ-ONLY).

GET /api/v1/attention/center — серверная агрегация подтверждённых проблем из
существующих источников (issues, Project Truth, Delivery Audit/Shortages,
Margin Guard, approvals, Closure Gate, Change Impact, /health) с дедупликацией,
фильтрами и пагинацией. Приложение «Attention Center» (ТЗ §5-8):

  - GET без побочных эффектов: не создаёт снимков, audit-записей, событий или
    любых других записей (тот же принцип чистоты, что GET /projects/{id}/truth);
  - tenant isolation: все выборки по organization_id из JWT/API-key контекста;
  - права: базовое project.read + по категориям — существующие права чтения
    модулей (issue.read/supply.read/quote.read/change.read);
  - никаких копий финансовых расчётов (канон не пересчитывается);
  - никаких фиктивных действий: next_action содержит только реально
    существующие эндпоинты и их фактические права.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.services.attention_service import build_attention_center

router = APIRouter()


@router.get("/attention/center")
async def attention_center(
    session: AsyncSession = Depends(get_session),
    auth: AuthContext = Depends(get_auth),
    category: str | None = None,
    project_id: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = 50,
):
    """Единый набор внимания: подтверждённые проблемы из существующих модулей.

    Фильтры: category (CSV из ключей категорий), project_id, severity (CSV),
    status (точное значение статуса источника), page/page_size (пагинация).
    Ответ: {data: [карточки], meta: {counts, totals, coverage, excluded_categories}}.
    Каждая карточка объясняет происхождение, серьёзность, причину приоритета,
    что заблокировано/под риском и следующее допустимое действие.
    """
    auth.require("project.read")
    page = max(1, page)
    page_size = min(200, max(1, page_size))
    return await build_attention_center(
        session, auth,
        category=category, project_id=project_id,
        severity=severity, status=status,
        page=page, page_size=page_size,
    )
