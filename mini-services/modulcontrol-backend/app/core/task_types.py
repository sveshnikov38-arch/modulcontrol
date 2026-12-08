"""Реестр типов задач/заданий (ТЗ ч.8 §8.15; W14 R-08-015).

Канонические типы задач из ТЗ сопоставлены с фактическими job_type системы
(таблица jobs + HANDLERS) и синхронными процессами. Реестр — единая точка
правды для governance/дашбордов: тип из ТЗ → фактическая реализация →
где выполняется (job-handler / sync) → честный статус.

Новые job-типы НЕ создаются без обработчика: HANDLERS в app/core/jobs.py —
источник истины по исполняемым типам; реестр ниже сверяется с ним тестом
(W14 Block D, D10).
"""
from __future__ import annotations

# Канонические типы задач из ТЗ 8.15 → фактическая реализация.
TASK_TYPES: list[dict] = [
    {"type": "DOCUMENT_PROCESSING", "job_types": ["document.ocr", "document.extract", "document.classify"],
     "execution": "JOB", "status": "IMPLEMENTED",
     "note": "пайплайн документов (app/workers/handlers/documents.py)"},
    {"type": "AI_ANALYSIS", "job_types": ["AI_ANALYSIS"],
     "execution": "JOB", "status": "IMPLEMENTED",
     "note": "прогон агента через Orchestrator (app/workers/handlers/ai_analysis.py)"},
    {"type": "PROJECT_AUDIT", "job_types": ["PROJECT_AUDIT"],
     "execution": "JOB", "status": "IMPLEMENTED",
     "note": "комплексный аудит проекта (PROJECT_AUDITOR)"},
    {"type": "IMPORT", "job_types": ["import.confirm"],
     "execution": "JOB", "status": "IMPLEMENTED",
     "note": "staging→validation→preview→confirm (bulk.py, W14 Block B)"},
    {"type": "EXPORT", "job_types": [],
     "execution": "SYNC", "status": "IMPLEMENTED",
     "note": "синхронный GET /export (CSV/XLSX) — job не требуется; поток < порога 202"},
    {"type": "REPORT_GENERATION", "job_types": ["REPORT_GENERATION"],
     "execution": "JOB", "status": "IMPLEMENTED",
     "note": "W14 Block D: Reporting Agent — отчёт из structured data + evidence"},
    {"type": "EMBEDDING", "job_types": [],
     "execution": "SYNC_PIPELINE", "status": "IMPLEMENTED",
     "note": "embedding выполняется синхронно в пайплайне документов (mock/pgvector-ready)"},
    {"type": "RECALCULATION", "job_types": ["DEMAND_RECALC"],
     "execution": "JOB", "status": "IMPLEMENTED",
     "note": "событийный пересчёт потребности (GAP-016)"},
    {"type": "SYNC", "job_types": ["integration.sync"],
     "execution": "JOB", "status": "IMPLEMENTED",
     "note": "коннекторы/интеграции (MASTER SPEC W8)"},
    {"type": "NOTIFICATION", "job_types": ["notification.deliver", "webhook.deliver"],
     "execution": "JOB", "status": "IMPLEMENTED",
     "note": "доставка уведомлений/webhook (W2/W8)"},
    {"type": "EVALUATION", "job_types": [],
     "execution": "SYNC", "status": "IMPLEMENTED",
     "note": "прогон golden dataset — синхронный POST /ai/evaluation/run (аудит tracability)"},
]


def task_type_catalog() -> list[dict]:
    """Реестр с живой проверкой наличия обработчика (HANDLERS)."""
    from app.core.jobs import HANDLERS

    out = []
    for entry in TASK_TYPES:
        out.append({**entry,
                    "handlers_registered": [jt for jt in entry["job_types"] if jt in HANDLERS]})
    return out


# Именованные уровни приоритета (ТЗ 11.44; R-11-040) — маппинг на числовой
# priority jobs/ai_tasks (меньше = выше; claim_next сортирует priority asc).
PRIORITY_LEVELS: dict[str, int] = {
    "CRITICAL": 10,
    "HIGH": 30,
    "NORMAL": 50,
    "LOW": 70,
    "BATCH": 90,
}


def priority_value(priority: int | str | None, default: int = 50) -> int:
    """Именованный уровень → числовой приоритет (CRITICAL..BATCH); int проходит как есть."""
    if priority is None:
        return default
    if isinstance(priority, bool):
        return default
    if isinstance(priority, int):
        return priority
    return PRIORITY_LEVELS.get(str(priority).strip().upper(), default)


# --- Bulkhead (ТЗ 14.47, R-14-039): разделение очередей по классам ------------
# Очередь jobs.queue: high_priority | default | document | ai | low (ТЗ 3.69).
# Класс CRITICAL не должен ждать рядом с аналитикой: в едином воркере семантика
# разделения = приоритет claim + лимиты параллелизма per-queue + «голодный
# вентиль» (defer ANALYTICS при backlog в CRITICAL — см. app/workers/runner).
BULKHEADS: dict[str, dict] = {
    "high_priority": {"class": "CRITICAL", "concurrency": 4},
    "default": {"class": "GENERAL", "concurrency": 2},
    "document": {"class": "GENERAL", "concurrency": 1},
    "ai": {"class": "GENERAL", "concurrency": 1},
    "low": {"class": "ANALYTICS", "concurrency": 1},
}
