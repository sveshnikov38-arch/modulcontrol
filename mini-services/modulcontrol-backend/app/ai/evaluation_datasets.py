"""W15 Block C: Golden Dataset — детерминированные шаблоны эталонов по категориям
(ТЗ 11.48: RFQ / Specification / Contract / Delivery / Equipment / Supplier quote;
R-03-049, R-11-044).

Шаблон = эталонный кейс с детерминированным expected: проверки формулируются
над фактическим выводом раннера (ТЗ: «эталоны на реальных данных» — entity_id
подставляется при сидировании). Структурные проверки (exists/len_gte 0) верны
для ЛЮБОГО содержимого сущности — их можно сидировать без знания данных.
Контентные проверки (eq/len_eq) фиксируются вызывающим через POST
/ai/evaluation/datasets (полный контроль эталона) — так тесты MODULCONTROL
закрепляют поведение детерминированных раннеров.

Версионирование датасета (без миграций — честная дельта для W15-D): тег версии
хранится в input_context.dataset = {"name", "version"} каждого кейса; отпечаток
содержимого — content_hash (sha256 отсортированного списка кейсов).
"""
from __future__ import annotations

import hashlib
import json

GOLDEN_CATEGORIES = ["RFQ", "Specification", "Contract", "Delivery", "Equipment", "Quote"]

# entity_kind — тип сущности, id которой подставляется в input_context.entity_id при сидировании.
GOLDEN_TEMPLATES: list[dict] = [
    # --- RFQ ---
    {"category": "RFQ", "entity_kind": "rfq", "agent_code": "RFQ_ANALYZER",
     "task_type": "RFQ_ANALYSIS",
     "expected": [{"path": "recommendation", "op": "exists"},
                  {"path": "gaps", "op": "len_gte", "value": 0}],
     "notes": "RFQ: рекомендация перехода вычисляется по факту, gaps — список пробелов"},
    {"category": "RFQ", "entity_kind": "rfq", "agent_code": "REQUIREMENT_ANALYST",
     "task_type": "REQUIREMENT_ANALYSIS",
     "expected": [{"path": "requirements_total", "op": "gte", "value": 0},
                  {"path": "completeness_percent", "op": "exists"}],
     "notes": "RFQ: полнота требований (доля позиций без пробелов) — детерминированно"},
    # --- Specification ---
    {"category": "Specification", "entity_kind": "specification", "agent_code": "SPECIFICATION_ANALYST",
     "task_type": "SPECIFICATION_COMPARISON",
     "expected": [{"path": "diff", "op": "exists"}],
     "notes": "Спецификация: diff версий вычислен (пуст при отсутствии from/to)"},
    # --- Contract ---
    {"category": "Contract", "entity_kind": "contract", "agent_code": "CONTRACT_AUDITOR",
     "task_type": "CONTRACT_ANALYSIS",
     "expected": [{"path": "deviations", "op": "exists"},
                  {"path": "checked_positions", "op": "gte", "value": 0}],
     "notes": "Договор: построчная сверка с КП; без связи с КП — пустой честный вывод"},
    # --- Delivery ---
    {"category": "Delivery", "entity_kind": "delivery", "agent_code": "DELIVERY_AUDITOR",
     "task_type": "DELIVERY_ANALYSIS",
     "expected": [{"path": "status", "op": "exists"},
                  {"path": "deviations", "op": "len_gte", "value": 0}],
     "notes": "Поставка: аудит vs заказ; статус OK/DEVIATIONS, отклонения — журнал"},
    # --- Equipment ---
    {"category": "Equipment", "entity_kind": "requirement", "agent_code": "EQUIPMENT_MATCHER",
     "task_type": "EQUIPMENT_MATCHING",
     "expected": [{"path": "matches", "op": "exists"}],
     "notes": "Оборудование: подбор кандидатов из каталога по требованию"},
    {"category": "Equipment", "entity_kind": "equipment", "agent_code": "SUBSTITUTION_ANALYST",
     "task_type": "EQUIPMENT_COMPATIBILITY",
     "expected": [{"path": "compatibility", "op": "exists"}],
     "notes": "Оборудование: совместимость альтернатив (UNKNOWN/NO_ALTERNATIVES без замен)"},
    # --- Quote (supplier quote, ТЗ 11.48) ---
    {"category": "Quote", "entity_kind": "quote", "agent_code": "QUOTE_ANALYST",
     "task_type": "QUOTE_ANALYSIS",
     "expected": [{"path": "anomalies", "op": "exists"}],
     "notes": "КП поставщика: аномалии количеств/цен/поставщиков — детерминированный список"},
    {"category": "Quote", "entity_kind": "quote", "agent_code": "QUOTE_ASSISTANT",
     "task_type": "QUOTE_ASSISTANCE",
     "expected": [{"path": "items_total", "op": "gte", "value": 0},
                  {"path": "questions", "op": "exists"}],
     "notes": "КП: пробелы перед отправкой (draft-only вопросы менеджеру)"},
]

_TEMPLATES_BY_KIND: dict[str, list[dict]] = {}
for _t in GOLDEN_TEMPLATES:
    _TEMPLATES_BY_KIND.setdefault(_t["entity_kind"], []).append(_t)


def templates_for_categories(categories: list[str] | None = None) -> list[dict]:
    """Шаблоны выбранных категорий (по умолчанию все 6, ТЗ 11.48)."""
    wanted = {c.strip().lower() for c in (categories or GOLDEN_CATEGORIES)}
    return [t for t in GOLDEN_TEMPLATES if t["category"].lower() in wanted]


def expand_seed(entities: dict[str, list[str]], categories: list[str] | None = None) -> tuple[list[dict], list[dict]]:
    """Привязка шаблонов к фактическим entity_id организации.

    entities: {entity_kind: [id, …]}; каждый ШАБЛОН получает следующий id своего
    entity_kind по кругу (2 шаблона RFQ + 2 RFQ-сущности → первый эталон на
    первой сущности, второй — на второй; при нехватке id — цикл). Возвращает
    (cases, skipped): case = {category, agent_code, task_type, entity_id, expected, notes};
    skipped — честный журнал, почему категория не сидирована (нет entity_id).
    """
    cases, skipped = [], []
    per_kind_seen: dict[str, int] = {}
    for tpl in templates_for_categories(categories):
        ids = [str(x) for x in (entities or {}).get(tpl["entity_kind"]) or [] if str(x).strip()]
        if not ids:
            skipped.append({"category": tpl["category"], "agent_code": tpl["agent_code"],
                            "reason": f"нет entity_id для entity_kind='{tpl['entity_kind']}'"})
            continue
        seen = per_kind_seen.get(tpl["entity_kind"], 0)
        per_kind_seen[tpl["entity_kind"]] = seen + 1
        cases.append({"category": tpl["category"], "agent_code": tpl["agent_code"],
                      "task_type": tpl["task_type"], "entity_id": ids[seen % len(ids)],
                      "expected": [dict(e) for e in tpl["expected"]],
                      "notes": tpl["notes"]})
    return cases, skipped


def dataset_content_hash(cases: list[dict]) -> str:
    """Детерминированный отпечаток версии датасета: sha256 отсортированных кейсов
    (agent_code/task_type/entity_id/expected) — одинаковый состав → одинаковый хеш."""
    payload = sorted(json.dumps({
        "agent_code": c.get("agent_code"), "task_type": c.get("task_type"),
        "entity_id": str(c.get("entity_id") or ""),
        "expected": c.get("expected") or []}, ensure_ascii=False, sort_keys=True)
        for c in (cases or []))
    return hashlib.sha256("\n".join(payload).encode("utf-8")).hexdigest()[:32]
