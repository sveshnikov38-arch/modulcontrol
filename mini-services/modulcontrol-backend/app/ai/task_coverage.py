"""Реестр 19 AI Task Types из ТЗ §11.4 → фактические агенты (W15 Block C, R-11-004).

Единая точка правды для проверки покрытия: каждый канонический тип ТЗ
сопоставлен агенту (AGENT_SPECS) и фактическому task_type раннера. Покрытие
проверяется тестом (tests/w15_block_ai_eval.py): тип считается IMPLEMENTED,
если у сопоставленного агента зарегистрирован раннер (@runner) в AGENT_RUNNERS.

W15 Block C добавляет недостающие детерминированные runner'ы
(app/ai/summary_agents.py): PROJECT_SUMMARY, REQUIREMENT_ANALYSIS,
QUOTE_ASSISTANCE, LOSS_ANALYSIS, WIN_ANALYSIS — функции над фактами проекта/
КП/требований, без свободного LLM-текста (вывод честный, Evidence-first).
"""
from __future__ import annotations

# Порядок и состав — точно §11.4 ТЗ (19 типов).
TZ_AI_TASK_TYPES: list[dict] = [
    {"type": "DOCUMENT_CLASSIFICATION", "agent": "DOCUMENT_CLASSIFIER", "task_type": "DOCUMENT_CLASSIFICATION"},
    {"type": "DOCUMENT_EXTRACTION", "agent": "DOCUMENT_ANALYZER", "task_type": "DOCUMENT_EXTRACTION"},
    {"type": "REQUIREMENT_EXTRACTION", "agent": "DOCUMENT_ANALYZER", "task_type": "REQUIREMENT_EXTRACTION"},
    {"type": "REQUIREMENT_ANALYSIS", "agent": "REQUIREMENT_ANALYST", "task_type": "REQUIREMENT_ANALYSIS",
     "note": "W15-C: детерминированный анализ полноты требований (app/ai/summary_agents.py)"},
    {"type": "EQUIPMENT_MATCHING", "agent": "EQUIPMENT_MATCHER", "task_type": "EQUIPMENT_MATCHING"},
    {"type": "EQUIPMENT_COMPATIBILITY", "agent": "SUBSTITUTION_ANALYST", "task_type": "EQUIPMENT_COMPATIBILITY"},
    {"type": "SPECIFICATION_COMPARISON", "agent": "SPECIFICATION_ANALYST", "task_type": "SPECIFICATION_COMPARISON"},
    {"type": "CONTRACT_ANALYSIS", "agent": "CONTRACT_AUDITOR", "task_type": "CONTRACT_ANALYSIS"},
    {"type": "SUPPLIER_ANALYSIS", "agent": "SUPPLIER_ANALYST", "task_type": "SUPPLIER_ANALYSIS"},
    {"type": "DELIVERY_ANALYSIS", "agent": "DELIVERY_AUDITOR", "task_type": "DELIVERY_ANALYSIS"},
    {"type": "PROJECT_ANALYSIS", "agent": "PROJECT_AUDITOR", "task_type": "PROJECT_ANALYSIS"},
    {"type": "RISK_ANALYSIS", "agent": "RISK_ANALYST", "task_type": "RISK_ANALYSIS"},
    {"type": "MARGIN_ANALYSIS", "agent": "FINANCIAL_ANALYST", "task_type": "MARGIN_ANALYSIS"},
    {"type": "CLARIFICATION_GENERATION", "agent": "CLARIFICATION_AGENT", "task_type": "CLARIFICATION_GENERATION"},
    {"type": "QUOTE_ASSISTANCE", "agent": "QUOTE_ASSISTANT", "task_type": "QUOTE_ASSISTANCE",
     "note": "W15-C: детерминированная подготовка КП (пробелы поставщиков/цен) — draft-only"},
    {"type": "HANDOVER_ANALYSIS", "agent": "HANDOVER_AUDITOR", "task_type": "HANDOVER_ANALYSIS"},
    {"type": "LOSS_ANALYSIS", "agent": "LOSS_ANALYST", "task_type": "LOSS_ANALYSIS",
     "note": "W15-C: разбор проигранной сделки по фактам (статус КП/маржа/поставки)"},
    {"type": "WIN_ANALYSIS", "agent": "WIN_ANALYST", "task_type": "WIN_ANALYSIS",
     "note": "W15-C: разбор выигранной сделки по фактам"},
    {"type": "PROJECT_SUMMARY", "agent": "PROJECT_SUMMARIZER", "task_type": "PROJECT_SUMMARY",
     "note": "W15-C: сводка проекта из Project Truth (детерминированно)"},
]


def task_type_coverage() -> dict:
    """Живое покрытие: тип ТЗ → агент → наличие зарегистрированного раннера."""
    from app.ai.agents import AGENT_RUNNERS, AGENTS

    rows = []
    for entry in TZ_AI_TASK_TYPES:
        agent = entry["agent"]
        rows.append({**entry,
                     "agent_registered": agent in AGENTS,
                     "runner_registered": agent in AGENT_RUNNERS,
                     "status": "IMPLEMENTED" if agent in AGENT_RUNNERS else "NOT_IMPLEMENTED"})
    missing = [r["type"] for r in rows if r["status"] != "IMPLEMENTED"]
    return {"total": len(rows), "implemented": len(rows) - len(missing),
            "missing": missing, "rows": rows}
