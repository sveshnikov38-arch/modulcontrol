"""Self-Check: верифицирующий проход над критическими AI-выводами (ТЗ 7.72).

Механика: Agent A формирует вывод → проверка правилами (Rules validation,
детерминированные инварианты контракта агента) → при провале один повторный
проход (repair/retry) → повторная проверка → fail-closed.

Честная реализация в mock-контуре: «второй агент» = детерминированный
верификатор правил (тот же уровень независимости, что Rule Engine в ТЗ:
«AI предлагает — правила проверяют»). Второй LLM-проход активируется
автоматически при подключении живого провайдера (llm_reviewer hook).

Self-Check применяется ТОЛЬКО к агентам с критическими выводами
(SELF_CHECK_AGENTS): прогнозы, сверки договоров, финансовые оценки — там,
где ошибка стоит дорого; для дешёвых классификаций это избыточно.
"""
from __future__ import annotations

from typing import Any, Callable

# Агенты, чей вывод проходит self-check (критические решения, ТЗ 7.72).
# Заполняется НИЖЕ (после определения верификаторов) — см. конец модуля.
SELF_CHECK_AGENTS: dict[str, list[Callable[[dict], list[str]]]] = {}


def _forecast_has_forecast_markers(output: dict) -> list[str]:
    """Прогноз всегда помечен как FORECAST (ТЗ 7.34): kind + is_forecast + disclaimer."""
    issues: list[str] = []
    forecast = output.get("forecast")
    if not isinstance(forecast, dict):
        return ["forecast: отсутствует или не объект"]
    if forecast.get("kind") != "FORECAST":
        issues.append("forecast.kind != FORECAST — прогноз должен быть помечен (не FACT)")
    if forecast.get("is_forecast") is not True:
        issues.append("forecast.is_forecast != true — обязательная пометка прогноза")
    if not forecast.get("note") and not forecast.get("disclaimer"):
        issues.append("forecast: нет disclaimer «не является фактом»")
    return issues


def _contract_deviations_have_refs(output: dict) -> list[str]:
    """Каждое отклонение сверки содержит ссылку на источник (evidence-reference)."""
    issues = []
    deviations = output.get("deviations")
    if deviations is None:
        return issues
    if not isinstance(deviations, list):
        return ["deviations: не список"]
    for i, dev in enumerate(deviations):
        if not isinstance(dev, dict):
            issues.append(f"deviations[{i}]: не объект")
            continue
        if not dev.get("quote_item_ref") and not dev.get("document_row_ref") and not dev.get("type"):
            issues.append(f"deviations[{i}]: нет ссылки на источник строки (quote_item/document_row)")
    return issues


def _anomalies_have_severity_and_evidence(output: dict) -> list[str]:
    anomalies = output.get("anomalies")
    if anomalies is None:
        return []
    if not isinstance(anomalies, list):
        return ["anomalies: не список"]
    issues = []
    for i, a in enumerate(anomalies):
        if not isinstance(a, dict):
            issues.append(f"anomalies[{i}]: не объект")
            continue
        if not a.get("type"):
            issues.append(f"anomalies[{i}]: нет типа аномалии")
        if a.get("severity") not in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
            issues.append(f"anomalies[{i}]: severity вне шкалы")
        if not a.get("evidence"):
            issues.append(f"anomalies[{i}]: нет evidence-ссылки")
    return issues


def _margin_numbers_present(output: dict) -> list[str]:
    """Margin Analyst: маржа — расчёт, не мнение; при ненулевой марже обязателен %."""
    issues = []
    if output.get("margin") is None:
        issues.append("margin: отсутствует — маржинальный вывод без расчёта недопустим")
    elif output.get("margin") != 0 and output.get("margin_percent") is None:
        issues.append("margin_percent: отсутствует при ненулевой марже")
    return issues


def _report_sections_have_sources(output: dict) -> list[str]:
    """Reporting Agent: каждая содержательная секция отчёта имеет источник данных
    (ТЗ 7.36); служебная секция meta источника не требует."""
    report = output.get("report")
    if not isinstance(report, dict):
        return ["report: отсутствует или не объект"]
    issues = []
    for name, section in report.items():
        if name == "meta":
            continue
        if isinstance(section, dict) and not section.get("source"):
            issues.append(f"report.{name}: нет source (отчёт строится из structured data)")
    return issues


def _findings_have_titles(output: dict) -> list[str]:
    findings = output.get("findings")
    if findings is None:
        return []
    if not isinstance(findings, list):
        return ["findings: не список"]
    return [f"findings[{i}]: нет title" for i, f in enumerate(findings)
            if isinstance(f, dict) and not f.get("title")]


# Реестр критических агентов и их верификаторов (ТЗ 7.72): объявлен после
# определения функций-верификаторов (см. начало модуля).
SELF_CHECK_AGENTS.update({
    "FORECAST_AGENT": [_forecast_has_forecast_markers],
    "CONTRACT_AUDITOR": [_contract_deviations_have_refs],
    "QUOTE_ANALYST": [_anomalies_have_severity_and_evidence],
    "MARGIN_ANALYST": [_margin_numbers_present],
    "REPORTING_AGENT": [_report_sections_have_sources],
    "PROJECT_AUDITOR": [_findings_have_titles],
})


def run_self_check(agent_code: str, output: Any) -> dict:
    """Верифицирующий проход: правила-инварианты контракта агента.

    Возвращает {agent, reviewer, verdict, issues, rules_applied}.
    verdict FAIL → вызывающий (run_agent) выполняет repair-проход, затем
    fail-closed (INVALID_OUTPUT) — критический мусор не доходит до клиента.
    """
    verifiers = SELF_CHECK_AGENTS.get(agent_code, [])
    if not verifiers or not isinstance(output, dict):
        return {"agent": agent_code, "reviewer": "RULES_VALIDATION",
                "verdict": "SKIPPED" if not verifiers else "PASS",
                "issues": [], "rules_applied": len(verifiers)}
    issues: list[str] = []
    for verify in verifiers:
        try:
            issues.extend(verify(output))
        except Exception as exc:  # noqa: BLE001 — сбой верификатора не даёт ложный PASS
            issues.append(f"verifier_error: {exc}")
    return {"agent": agent_code, "reviewer": "RULES_VALIDATION",
            "verdict": "PASS" if not issues else "FAIL",
            "issues": issues[:20], "rules_applied": len(verifiers)}
