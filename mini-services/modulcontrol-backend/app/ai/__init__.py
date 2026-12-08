"""AI-слой MODULCONTROL: Model Gateway, агенты, runner'ы, инструменты, ассистент.

Side-effect импорт: регистрация AGENT_RUNNERS (декораторы @runner в app/ai/runners.py
и app/ai/analysts.py). Без него реестр обработчиков пуст — любые AI-задачи падают
«не зарегистрирован обработчик» (Orchestrator, ТЗ 11.8-11.9). Подобный паттерн уже
используется в app/workers/runner.py для подписчиков событий и job-обработчиков.
"""
from app.ai import analysts  # noqa: F401  # W14 Block D: детерминированные Analyst-агенты
from app.ai import runners  # noqa: F401
from app.ai import summary_agents  # noqa: F401  # W15 Block C: недостающие типы ТЗ §11.4
