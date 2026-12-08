"""Prompt Registry — реестр промптов, влияющий на выполнение (ТЗ 19 ч.2:
AI Layer включает Prompt Registry; ТЗ 20 ч.2: все LLM-запросы через Model
Gateway — resolve выполняется в gateway.generate()).

Механика: активная версия промпта (AiPrompt.status=ACTIVE → AiPromptVersion
со статусом ACTIVE, максимальный version_number) подставляется вместо
hardcoded system_prompt РАННЕРа, если раннер явно передал prompt_vars.
Переменные — {{name}}-подстановка. Отсутствие промпта в реестре → fallback
на hardcoded текст (раннеры продолжают работать без реестра).

Версионирование: новая версия добавляется POST /ai/prompts/{id}/versions;
активация — POST /ai/prompts/{id}/versions/{v}/activate (иначе DRAFT/TESTING
не влияют на выполнение). Всё журналируется и доступно admin'у (admin.ai).
"""
from __future__ import annotations

import logging
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai import AiPrompt, AiPromptVersion

logger = logging.getLogger("modulcontrol.ai.prompt_registry")

_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


async def resolve_prompt(session: AsyncSession, *, name: str,
                         variables: dict | None = None) -> tuple[str, int] | None:
    """Активная версия промпта по имени с подстановкой переменных.

    Возвращает (text, version_number) или None (промпта/активной версии нет —
    вызывающий использует fallback). Сбой чтения реестра не должен ломать
    вызов модели — обрабатывается вызывающим.
    """
    row = (await session.execute(
        select(AiPromptVersion)
        .join(AiPrompt, AiPrompt.id == AiPromptVersion.prompt_id)
        .where(AiPrompt.name == name, AiPrompt.status == "ACTIVE",
               AiPromptVersion.status == "ACTIVE")
        .order_by(AiPromptVersion.version_number.desc())
        .limit(1))).scalars().first()
    if row is None:
        return None
    text = row.system_prompt or ""

    def _sub(match: re.Match) -> str:
        key = match.group(1)
        value = (variables or {}).get(key)
        return "" if value is None else str(value)

    rendered = _VAR_RE.sub(_sub, text)
    return rendered, row.version_number
