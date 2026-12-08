"""Управляемая политика готовности КП (HARDENING II §5).

Разделение «оценка готовности» / «режим политики» БЕЗ изменения текущего
поведения: до отдельного подтверждения владельца действует WARN.

Оценка готовности (readiness assessment) — агрегат по СУЩЕСТВУЮЩИМ источникам:
  - обязательные требования, не покрытые версией (доказанные связи, ТЗ §4);
  - частично покрытые требования;
  - открытые уточнения;
  - неподтверждённые связи после повторного извлечения (NEEDS_MANUAL_MATCH);
  - конфликтующие требования;
  - явные допущения и исключения.
Каждое замечание несёт источник (source) и основание (basis) — никаких
«замечаний ниоткуда».

Режим политики — ЕДИНАЯ точка: настройка организации `quote_readiness_policy`
(Organization.settings; шаблон — как пороги Margin Guard, без параллельного
механизма конфигурации):
  WARN                 — предупреждение без блокировки (режим по умолчанию и
                         ТЕКУЩЕЕ поведение; отсутствие настройки = WARN);
  BLOCK                — отправка недопустима при невыполнении утверждённых
                         условий (блокирует существующие ворота отправки:
                         enforce_send_checklist → 409 BUSINESS_RULE_BLOCKED);
  CONTROLLED_OVERRIDE  — как BLOCK + управляемое исключение: reason + право
                         margin.override + явное подтверждение + аудит
                         (OverrideRecord, привязан к КОНКРЕТНОЙ версии КП —
                         новая версия аннулирует действие override старой:
                         пере-проверка обязательна, прежние подтверждения не
                         наследуются, как и согласования версий P1-5).

Условие блокировки (утверждённое) — только непокрытые обязательные требования
(BLOCKING_CODES). Расширение перечня — отдельное решение владельца.
Override НЕ «стирает» нарушение: оценка всегда пересчитывается из данных,
исключение видно в аудите (override_records) навсегда.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.quotes import OverrideRecord, Quote, QuoteVersion
from app.models.tenancy import Organization
from app.services.requirement_coverage_service import (
    ASSUMPTION,
    CONFLICT_UNRESOLVED,
    EXCLUSION,
    NEEDS_MANUAL_MATCH,
    NOT_COVERED,
    PARTIAL,
    PENDING_CLARIFICATION,
    coverage_for_version,
)

POLICY_WARN = "WARN"
POLICY_BLOCK = "BLOCK"
POLICY_CONTROLLED_OVERRIDE = "CONTROLLED_OVERRIDE"
POLICY_VALUES = (POLICY_WARN, POLICY_BLOCK, POLICY_CONTROLLED_OVERRIDE)

SETTING_KEY = "quote_readiness_policy"

# violation_type управляемого исключения готовности (OverrideRecord, entity=quote);
# не пересекается с VIOLATION_MARGIN_BELOW_CRITICAL — Margin Guard не затрагивается
VIOLATION_REQUIREMENT_COVERAGE = "REQUIREMENT_COVERAGE_INCOMPLETE"

# коды замечаний, блокирующих отправку в режиме BLOCK/CONTROLLED_OVERRIDE
BLOCKING_CODES = ("uncovered_mandatory",)


async def get_readiness_policy(session: AsyncSession, organization_id: str) -> dict:
    """Режим политики готовности: настройка организации, по умолчанию WARN."""
    org = (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()
    configured = (org.settings or {}).get(SETTING_KEY) if org else None
    if configured is None:
        return {"mode": POLICY_WARN, "source": "default", "configured": None, "valid": True}
    if configured not in POLICY_VALUES:
        # незнакомое значение не активирует блокировку молча — WARN + явная пометка
        return {"mode": POLICY_WARN, "source": "default", "configured": configured, "valid": False}
    return {"mode": configured, "source": "org_settings", "configured": configured, "valid": True}


def _remark(code: str, severity: str, title: str, source: str, basis: str,
            items: list[dict]) -> dict:
    return {"code": code, "severity": severity, "title": title,
            "source": source, "basis": basis, "count": len(items), "items": items}


async def assess_quote_readiness(
    session: AsyncSession, organization_id: str, quote: Quote, version: QuoteVersion | None,
) -> dict:
    """Оценка готовности версии КП к отправке + режим политики (read-only).

    Никаких записей (снимки пишет только enforce_send_checklist при попытке
    отправки). would_block вычисляется, но НЕ блокирует сам по себе —
    блокировка происходит только в существующих воротах отправки.
    """
    policy = await get_readiness_policy(session, organization_id)
    coverage = await coverage_for_version(session, organization_id, version.id) if version else None
    s = (coverage or {}).get("summary") or {}
    requirements = (coverage or {}).get("requirements") or []

    uncovered = list(s.get("uncovered_mandatory") or [])
    partial = [{"requirement_id": r["requirement_id"], "name": r["name"],
                "coverage": r["coverage"], "explanation": r["explanation"]}
               for r in requirements if r["coverage"] == PARTIAL]
    open_clars = [{"requirement_id": r["requirement_id"], "name": r["name"],
                   "open_clarifications": r["open_clarifications"]}
                  for r in requirements if r["open_clarifications"]]
    needs_match = [{"requirement_id": r["requirement_id"], "name": r["name"],
                    "links": r.get("unresolved_extract_links") or []}
                   for r in requirements if r.get("unresolved_extract_links")]
    conflicts = [{"requirement_id": r["requirement_id"], "name": r["name"],
                  "explanation": r["explanation"]}
                 for r in requirements if r["coverage"] == CONFLICT_UNRESOLVED]
    assumptions = [{"requirement_id": r["requirement_id"], "name": r["name"],
                    "note": r["class_note"]}
                   for r in requirements if r["coverage"] == ASSUMPTION]
    exclusions = [{"requirement_id": r["requirement_id"], "name": r["name"],
                   "note": r["class_note"]}
                  for r in requirements if r["coverage"] == EXCLUSION]

    remarks = [
        _remark("uncovered_mandatory", "warning",
                "Обязательные требования не покрыты позициями КП",
                "requirement_coverage_service.coverage_for_version (QuoteItem.requirement_id)",
                "только доказанные связи позиция↔требование; NEEDS_MANUAL_MATCH тоже не покрытие",
                uncovered),
        _remark("partial_covered", "info", "Требования покрыты частично (объём не добран)",
                "requirement_coverage_service.coverage_for_version (количества позиций)",
                "сумма количеств связанных позиций < объёма требования", partial),
        _remark("open_clarifications", "info", "Открытые уточнения клиенту",
                "clarification_requests (статусы DRAFT/APPROVED/SENT)",
                "ответ клиента не получен — покрытие может измениться", open_clars),
        _remark("unconfirmed_extract_links", "warning",
                "Неподтверждённые связи после повторного извлечения",
                "requirement_extract_links (status=NEEDS_REVIEW)",
                "связь прежнее↔новое требование не подтверждена человеком", needs_match),
        _remark("conflicts", "warning", "Конфликтующие требования",
                "requirement_classifications (class=CONFLICT)",
                "решение по конфликту не зафиксировано", conflicts),
        _remark("assumptions", "info", "Явные допущения",
                "requirement_classifications (class=ASSUMPTION)",
                "принято человеком с основанием (note)", assumptions),
        _remark("exclusions", "info", "Исключения из объёма",
                "requirement_classifications (class=EXCLUSION)",
                "исключено человеком с основанием (note)", exclusions),
    ]

    blocking = [r for r in remarks if r["code"] in BLOCKING_CODES and r["count"] > 0]
    override = await active_readiness_override(session, organization_id, quote.id, version.id) \
        if version else None
    blocking_now = bool(blocking) and policy["mode"] in (POLICY_BLOCK, POLICY_CONTROLLED_OVERRIDE)
    overridden = bool(blocking_now and override and policy["mode"] == POLICY_CONTROLLED_OVERRIDE)
    would_block = blocking_now and not overridden

    if would_block:
        result = "BLOCKED"
    elif overridden or (override and blocking):
        result = "OVERRIDDEN"
    elif blocking:
        result = policy["mode"] if policy["mode"] != POLICY_WARN else "WARN"
    else:
        result = "OK"

    return {
        "quote_id": quote.id,
        "version_id": version.id if version else None,
        "version_number": version.version_number if version else None,
        "policy": policy,
        "mode": policy["mode"],
        "result": result,
        "would_block": would_block,
        "blocking_conditions": [r["code"] for r in blocking],
        "override": _override_brief(override) if override else None,
        "summary": {
            "mandatory_total": s.get("mandatory_total", 0),
            "mandatory_covered": s.get("mandatory_covered", 0),
            "mandatory_uncovered": len(uncovered),
            "mandatory_pending_clarification": s.get("mandatory_pending_clarification", 0),
            "partial_covered": len(partial),
            "open_clarifications": len(open_clars),
            "unconfirmed_extract_links": len(needs_match),
            "conflicts": len(conflicts),
            "assumptions": len(assumptions),
            "exclusions": len(exclusions),
        },
        "remarks": remarks,
    }


def _override_brief(r: OverrideRecord) -> dict:
    return {"id": r.id, "violation_type": r.violation_type, "result": r.result,
            "reason": r.reason, "actor": r.actor, "created_at": r.created_at,
            "entity_version_id": r.entity_version_id,
            "entity_version_number": r.entity_version_number}


async def active_readiness_override(
    session: AsyncSession, organization_id: str, quote_id: str, version_id: str | None,
) -> OverrideRecord | None:
    """Действующее исключение готовности для КОНКРЕТНОЙ версии КП.

    Привязка к версии обязательна (HARDENING II §5): override другой/старой
    версии не действует — новая версия пере-проверяется полностью.
    """
    if not version_id:
        return None
    return (await session.execute(select(OverrideRecord).where(
        OverrideRecord.organization_id == organization_id,
        OverrideRecord.entity == "quote",
        OverrideRecord.entity_id == quote_id,
        OverrideRecord.violation_type == VIOLATION_REQUIREMENT_COVERAGE,
        OverrideRecord.entity_version_id == version_id,
        OverrideRecord.result == "EXECUTED",
    ).order_by(OverrideRecord.created_at.desc()).limit(1))).scalars().first()
