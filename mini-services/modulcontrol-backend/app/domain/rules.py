"""Rules Engine — детерминированные правила, независимые от LLM (ТЗ 12 ч.1, 10 ч.2, 10.3-10.17).

Структурированные условия (никакого произвольного кода), операторы из ТЗ 10.8,
действия CREATE_ISSUE/CREATE_APPROVAL/... с приоритетами и dry-run.
"""
from __future__ import annotations

import operator
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

# --- Операторы (ТЗ 10.8) ---
_OPS = {
    "eq": operator.eq, "neq": operator.ne, "gt": operator.gt, "gte": operator.ge,
    "lt": operator.lt, "lte": operator.le,
    "in": lambda a, b: a in (b or []), "not_in": lambda a, b: a not in (b or []),
    "contains": lambda a, b: str(b).lower() in str(a or "").lower(),
    "starts_with": lambda a, b: str(a or "").lower().startswith(str(b).lower()),
    "exists": lambda a, _b: a is not None, "not_exists": lambda a, _b: a is None,
    "between": lambda a, b: b[0] <= a <= b[1],
    "changed": lambda a, b: True,  # требует old/new контекста — см. evaluate_condition
    "decreased": lambda a, b: True,
    "increased": lambda a, b: True,
    "before": lambda a, b: _to_date(a) is not None and _to_date(a) < _to_date(b),
    "after": lambda a, b: _to_date(a) is not None and _to_date(a) > _to_date(b),
    # ТЗ 10.8 ч.10: within_days — ДАТНЫЙ оператор (группа before/after/within_days/
    # overdue): «значение даты наступает в пределах N дней ОТ СЕГОДНЯ». b = N (число
    # дней, не дата). Прошлые даты не «в пределах» (0 <= delta) — просрочка ловится
    # оператором overdue. R-10-008: раньше сравнивали с _to_date(b) (датой из числа)
    # → TypeError → всегда False.
    "within_days": lambda a, b: _to_date(a) is not None and 0 <= (_to_date(a) - date.today()).days <= int(b),
    "overdue": lambda a, _b: _to_date(a) is not None and _to_date(a) < date.today(),
}


def _to_date(v: Any) -> date | None:
    if v is None:
        return None
    if isinstance(v, date):
        return v
    if isinstance(v, datetime):
        return v.date()
    try:
        return datetime.fromisoformat(str(v)).date()
    except ValueError:
        return None


def resolve_field(facts: dict, dotted: str) -> Any:
    """'quote.margin_percent' → facts['quote']['margin_percent']; поддержка prev. значений 'old.xxx'."""
    node: Any = facts
    for part in dotted.split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return None
    return node


def evaluate_condition(cond: dict, facts: dict) -> bool:
    """{all:[]}|{any:[]}|{not:{}}|{field,operator,value} — рекурсивно (ТЗ 10.7, 10.9)."""
    if "all" in cond:
        return all(evaluate_condition(c, facts) for c in cond["all"])
    if "any" in cond:
        return any(evaluate_condition(c, facts) for c in cond["any"])
    if "not" in cond:
        return not evaluate_condition(cond["not"], facts)
    field, op, expected = cond.get("field"), cond.get("operator", "eq"), cond.get("value")
    if op in ("changed", "increased", "decreased"):
        old_v = resolve_field(facts, "old." + field)
        new_v = resolve_field(facts, "new." + field) if field else None
        if old_v is None or new_v is None:
            return False
        if op == "changed":
            return old_v != new_v
        return (new_v > old_v) if op == "increased" else (new_v < old_v)
    actual = resolve_field(facts, field)
    fn = _OPS.get(op)
    if fn is None:
        return False
    try:
        return bool(fn(actual, expected))
    except (TypeError, ValueError):
        return False


# --- Результат выполнения правила ---

@dataclass
class RuleOutcome:
    rule_id: str
    rule_name: str
    matched: bool
    action: dict = field(default_factory=dict)
    explain: list[str] = field(default_factory=list)  # почему сработало (ТЗ 10.82)
    severity_override: str | None = None


def run_rule(rule: dict, facts: dict) -> RuleOutcome:
    """rule = {id, name, condition, action, priority, status, dry_run}."""
    matched = evaluate_condition(rule.get("condition") or {}, facts)
    explain: list[str] = []
    if matched:
        explain = _humanize(rule.get("condition") or {}, facts)
    return RuleOutcome(
        rule_id=rule.get("id", ""),
        rule_name=rule.get("name", "?"),
        matched=matched,
        action=rule.get("action") or {},
        explain=explain,
    )


def _humanize(cond: dict, facts: dict) -> list[str]:
    out: list[str] = []
    if "all" in cond:
        for c in cond["all"]:
            out.extend(_humanize(c, facts))
    elif "any" in cond:
        for c in cond["any"]:
            out.extend(_humanize(c, facts))
    elif "field" in cond:
        out.append(f"{cond['field']} = {resolve_field(facts, cond['field'])!r} {cond.get('operator')} {cond.get('value')!r}")
    return out


def merge_outcomes(outcomes: list[RuleOutcome]) -> dict[str, list[RuleOutcome]]:
    """Приоритет действий при конфликте: BLOCK > REQUIRE_APPROVAL > WARNING > INFO (ТЗ 10.86)."""
    by_strength: dict[str, list[RuleOutcome]] = {"BLOCK": [], "REQUIRE_APPROVAL": [], "WARNING": [], "INFO": []}
    for o in outcomes:
        if not o.matched:
            continue
        action_type = (o.action.get("type") or "").upper()
        if action_type in ("BLOCK_ACTION", "BLOCK"):
            by_strength["BLOCK"].append(o)
        elif action_type in ("CREATE_APPROVAL", "REQUIRE_APPROVAL"):
            by_strength["REQUIRE_APPROVAL"].append(o)
        elif action_type == "CREATE_ISSUE" and (o.action.get("params", {}).get("severity") or "").upper() in ("HIGH", "CRITICAL"):
            by_strength["REQUIRE_APPROVAL"].append(o)
        else:
            by_strength["INFO"].append(o)
    return by_strength


# --- Встроенные системные правила (ТЗ 12 ч.1, 10.11-10.14, Margin Guard) ---

def builtin_rules(minimum_margin: float = 18.0, critical_margin: float = 10.0) -> list[dict]:
    return [
        {
            "id": "sys-margin-guard", "name": "Margin Guard: маржа ниже минимума",
            "entity_type": "QUOTE", "is_system": True, "status": "ACTIVE",
            "condition": {"all": [{"field": "quote.margin_percent", "operator": "lt", "value": minimum_margin}]},
            "action": {"type": "CREATE_APPROVAL", "params": {"approval_type": "LOW_MARGIN", "reason": f"Маржа ниже минимума {minimum_margin}%"}},
        },
        {
            "id": "sys-margin-critical", "name": "Margin Guard: критическая маржа",
            "entity_type": "QUOTE", "is_system": True, "status": "ACTIVE",
            "condition": {"all": [{"field": "quote.margin_percent", "operator": "lt", "value": critical_margin}]},
            "action": {"type": "BLOCK_ACTION", "params": {"reason": f"Маржа ниже критического порога {critical_margin}%"}},
        },
        {
            "id": "sys-shortage", "name": "Недопоставка: поставлено меньше заказанного",
            "entity_type": "DELIVERY_ITEM", "is_system": True, "status": "ACTIVE",
            "condition": {"all": [
                {"field": "item.shortage_quantity", "operator": "gt", "value": 0},
                {"field": "item.ordered_quantity", "operator": "gt", "value": 0},
            ]},
            "action": {"type": "CREATE_ISSUE", "params": {"type": "SHORTAGE", "severity": "HIGH"}},
        },
        {
            "id": "sys-wrong-item", "name": "Поставлена другая позиция",
            "entity_type": "DELIVERY_ITEM", "is_system": True, "status": "ACTIVE",
            "condition": {"field": "item.equipment_matches_order", "operator": "eq", "value": False},
            "action": {"type": "CREATE_ISSUE", "params": {"type": "WRONG_ITEM", "severity": "HIGH"},
                       "then": {"type": "TRIGGER_AI_ANALYSIS", "params": {"agent": "SUBSTITUTION_ANALYST"}}},
        },
        {
            "id": "sys-unauthorized-substitution", "name": "Несогласованная замена (ТЗ 12 ч.1)",
            "entity_type": "DELIVERY_ITEM", "is_system": True, "status": "ACTIVE",
            "condition": {"all": [
                {"field": "item.equipment_matches_spec", "operator": "eq", "value": False},
                {"field": "item.approved_substitution", "operator": "eq", "value": False},
            ]},
            "action": {"type": "CREATE_ISSUE", "params": {"type": "UNAUTHORIZED_SUBSTITUTION", "severity": "HIGH"}},
        },
        {
            "id": "sys-budget-overrun", "name": "Превышение бюджета",
            "entity_type": "PROJECT", "is_system": True, "status": "ACTIVE",
            "condition": {"field": "project.budget_overrun", "operator": "eq", "value": True},
            "action": {"type": "CREATE_RISK", "params": {"type": "BUDGET_OVERRUN"}},
        },
        {
            "id": "sys-deadline-risk", "name": "Риск нарушения срока",
            "entity_type": "PROJECT", "is_system": True, "status": "ACTIVE",
            "condition": {"all": [
                {"field": "project.days_to_deadline", "operator": "lt", "value": 14},
                {"field": "project.completion_percent", "operator": "lt", "value": 80},
            ]},
            "action": {"type": "CREATE_ISSUE", "params": {"type": "DEADLINE_RISK", "severity": "HIGH"}},
        },
        # --- W15-A2 (ТЗ 10.51/10.71/10.72; реестр W15 R-10-051/071/072) ---
        # Пороги (дедлайн-дни, порог просрочек поставщика, minimum_margin) живут
        # в ФАКТАХ (rule_engine пересчитывает их из Organization.settings на каждом
        # прогоне) — засеянное условие остаётся статичным, смена настройки org не
        # требует перезасева business_rules.
        {
            "id": "sys-critical-delivery-risk",
            "name": "Риск: критичное оборудование не поставлено к дедлайну (ТЗ 10.51)",
            "entity_type": "PROJECT", "is_system": True, "status": "ACTIVE",
            # ФАКТ critical_delivery_risk = критичное оборудование delivered<required
            # AND days_to_deadline < risk_escalation.deadline_days (дефолт 3);
            # нет критичных позиций → факт None → правило молчит.
            "condition": {"all": [
                {"field": "project.critical_delivery_risk", "operator": "eq", "value": True},
            ]},
            "action": {
                "type": "CREATE_RISK",
                "params": {"risk_level": "CRITICAL", "category": "SCHEDULE",
                           "probability": 5, "impact": 5,
                           "title": "Критичное оборудование не поставлено к дедлайну"},
                "then": {"type": "ESCALATE", "params": {
                    "role": "PM", "create_task": True,
                    "notification_type": "RISK_ESCALATION", "severity": "CRITICAL",
                    "title": "Критичные позиции не поставлены, дедлайн близок",
                    "task_days": 1}},
            },
        },
        {
            "id": "sys-margin-forecast-risk",
            "name": "Риск: прогнозная маржа проекта ниже минимума (ТЗ 10.71)",
            "entity_type": "PROJECT", "is_system": True, "status": "ACTIVE",
            # ФАКТ forecast_margin_percent = (planned_revenue − current_cost)/
            # planned_revenue·100; planned_revenue<=0 → None → правило молчит.
            "condition": {"all": [
                {"field": "project.forecast_margin_percent", "operator": "exists"},
                {"field": "project.forecast_margin_percent", "operator": "lt", "value": minimum_margin},
            ]},
            "action": {"type": "CREATE_RISK", "params": {
                "risk_level": "HIGH", "category": "FINANCIAL",
                "probability": 4, "impact": 4,
                "title": "MARGIN_RISK: прогнозная маржа проекта ниже минимума"}},
        },
        {
            "id": "sys-supplier-risk",
            "name": "Риск: систематические срывы поставок критичных позиций (ТЗ 10.72)",
            "entity_type": "DELIVERY", "is_system": True, "status": "ACTIVE",
            # ФАКТ supplier_delay_breach = supplier_delay_rate > порога org
            # (risk_escalation.supplier_delay_rate, дефолт 0.3; приёмок < 3 → rate
            # None → молчит); AND текущая поставка критична.
            "condition": {"all": [
                {"field": "delivery.supplier_delay_breach", "operator": "eq", "value": True},
                {"field": "delivery.is_critical", "operator": "eq", "value": True},
            ]},
            "action": {
                "type": "CREATE_RISK",
                "params": {"risk_level": "HIGH", "category": "SUPPLY",
                           "probability": 4, "impact": 4,
                           "title": "Поставщик систематически срывает поставки критичных позиций"},
                "then": {"type": "TRIGGER_AI_ANALYSIS", "params": {"agent": "DELIVERY_AUDITOR"}},
            },
        },
    ]
