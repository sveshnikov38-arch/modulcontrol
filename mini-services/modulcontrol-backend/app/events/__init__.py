"""Событийные подписчики (ТЗ 24 ч.1, Part 8 §16-20).

Импорт модуля подписчиков регистрирует обработчики в реестре app.core.events.HANDLERS
(side-effect). Импортируется воркером: app.workers.runner.

    import app.events.subscribers  # noqa: F401
"""
from app.events import subscribers  # noqa: F401
