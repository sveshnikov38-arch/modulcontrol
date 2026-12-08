"""Attention Center — единый операционный центр проблем, блокеров и действий.

READ-ONLY агрегация подтверждённых проблем из СУЩЕСТВУЮЩИХ источников:
  issues (Issue Engine) · Project Truth (Source Priority) · Delivery Audit /
  Shortages · Margin Guard (P0-2) · approvals (статус-машина согласований) ·
  Closure Gate (P0-4) · Change Impact · /health (технические сигналы).

Правила (ТЗ «Operational Attention Center»):
  1. Никаких новых бизнес-правил и скрытых рейтингов: используются существующие
     правила включения каждого источника (перечислены в priority_reason).
  2. GET без побочных эффектов: ни снимков, ни audit-записей, ни коммитов
     (тот же принцип чистоты, что у GET /projects/{id}/truth).
  3. Дедупликация: одна исходная проблема = одна карточка (dedup_key);
     категории источника сливаются в categories/also_seen_in, а разные проблемы
     одной сущности НЕ сливаются (у них разные dedup_key).
  4. Приоритет: существующие уровни severity источников + детерминированный
     порядок категорий из ТЗ §3; сортировка severity → категория → время.
  5. Ограничения объёма (caps) с честными флагами coverage: если источник
     просмотрен не полностью — это указано явно (неполное не выдаётся за полное).
  6. Tenant isolation: все запросы фильтрованы по organization_id из AuthContext;
     дополнительно работает tenant_guard на запись (здесь записей нет).
  7. Права: базовое project.read (как у GET /dashboard); категории дополнительно
     фильтруются по правам чтения соответствующих модулей.
  8. Финансовый канон не пересчитывается и не копируется: маржа берётся из
     closure_service.build_light_truth_margin → finance_canon (единая точка);
     денежная сверка Project Truth (CONTRACT vs APPROVED_SPECIFICATION) не
     расширяется на PO/поставки/ручные затраты/AI.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import AuthContext
from app.domain.finance import margin_guard_status
from app.models.finance import ApprovalRequest, ApprovalStep, Issue
from app.models.projects import ChangeImpactRun, ChangeRequest, Project, Specification
from app.models.quotes import OverrideRecord, Quote, QuoteVersion
from app.models.supply import Delivery, DeliveryAudit, Shortage
from app.services.demand_service import SHORTAGE_OPEN_STATUSES
from app.services.margin_guard_service import (
    VIOLATION_MARGIN_BELOW_CRITICAL, load_org_thresholds,
)
from app.services.truth_service import build_project_truth
from app.services.truth_snapshot_service import get_resolutions_map

# Порядок категорий = порядок ТЗ §3 (детерминированный, не «скрытый рейтинг»)
CATEGORY_ORDER = [
    "critical_issues",      # 1. Критические проблемы
    "truth_conflicts",      # 2. Конфликты данных (Project Truth)
    "supply_deviations",    # 3. Закупки и поставки (Delivery Audit / недопоставки)
    "margin_guard",         # 4. Коммерческие риски (Margin Guard BLOCKED)
    "approvals",            # 5. Согласования
    "closure_blockers",     # 6. Закрытие проекта (Closure Gate)
    "change_impact",        # 7. Изменения проекта (Change Impact)
    "tech_health",          # 8. Техническое состояние (/health)
]

CATEGORY_TITLES = {
    "critical_issues": "Критические проблемы",
    "truth_conflicts": "Конфликты данных (Project Truth)",
    "supply_deviations": "Закупки и поставки",
    "margin_guard": "Коммерческие риски (Margin Guard)",
    "approvals": "Согласования",
    "closure_blockers": "Закрытие проекта (Closure Gate)",
    "change_impact": "Изменения проекта (Change Impact)",
    "tech_health": "Техническое состояние",
}

# Право чтения, которым категория дополнительно guarded (существующие права)
CATEGORY_PERMISSIONS = {
    "critical_issues": "issue.read",
    "truth_conflicts": "project.read",
    "supply_deviations": "supply.read",
    "margin_guard": "quote.read",
    "approvals": "quote.read",
    "closure_blockers": "project.read",
    "change_impact": "change.read",
    "tech_health": "project.read",
}

SEVERITY_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}

# Существующее правило «открытой проблемы» (closure_service._ISSUE_OPEN_EXCLUDED —
# самый защитительный набор; RESOLVED не блокирует, решение зафиксировано)
ISSUE_OPEN_EXCLUDED = ("CLOSED", "REJECTED", "ACCEPTED_RISK", "RESOLVED")

# Существующее правило критичности дашборда (search_service.attention_center):
# severity CRITICAL/HIGH + открытый статус — переиспользуется как есть
ISSUE_CRITICAL_SEVERITIES = ("CRITICAL", "HIGH")

# Статусы КП, из которых достижим переход в APPROVED (по существующей статус-машине
# QUOTE в app/domain/workflows.py) — только для них Margin Guard реально блокирует
QUOTE_PRE_APPROVAL_STATUSES = ("CALCULATED", "MARGIN_CHECK", "APPROVAL_REQUIRED")

# Статусы проектов, для которых Closure Gate оценивается (переход в COMPLETED
# достижим из ACTIVE; ON_HOLD → ACTIVE → COMPLETED — тоже по статус-машине)
CLOSURE_PROJECT_STATUSES = ("ACTIVE", "ON_HOLD")

# Статусы изменений, требующие обработки/повторной проверки (статус-машина CHANGE_REQUEST)
CHANGE_ACTIONABLE_STATUSES = ("SUBMITTED", "ANALYSIS", "APPROVAL_REQUIRED", "APPROVED")

# Ограничения объёма выборок (честные флаги coverage при превышении)
CAP_ISSUES = 400
CAP_SHORTAGES = 400
CAP_AUDITS_SCAN = 600
CAP_AUDITS = 300
CAP_QUOTE_CANDIDATES = 200
CAP_APPROVALS = 300
CAP_TRUTH_PROJECTS = 40
CAP_CLOSURE_PROJECTS = 40
CAP_CHANGES = 200


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return value.isoformat()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _severity_rank(value: str | None) -> int:
    return SEVERITY_RANK.get((value or "").upper(), 3)


def _make_item(*, category: str, kind: str, severity: str, entity_type: str,
               entity_id: str, dedup_key: str, title: str, explanation: str,
               priority_reason: str, source: dict, last_confirmed_at,
               status: str | None = None, number: str | None = None,
               project: dict | None = None, blocked: bool | None = None,
               at_risk: str | None = None, next_action: dict | None = None,
               link: dict | None = None, evidence: dict | None = None) -> dict:
    """Карточка внимания: фиксированный контракт (ТЗ §3) — происхождение,
    серьёзность, причина приоритета, влияние, следующее допустимое действие."""
    return {
        "id": dedup_key,                # стабильный ID карточки
        "dedup_key": dedup_key,
        "categories": [category],
        "category": category,           # основная (наиболее специфичная) категория
        "kind": kind,                   # BLOCKER | WARNING | INFO
        "severity": severity,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "number": number,
        "title": title,
        "explanation": explanation,
        "project_id": (project or {}).get("id"),
        "project": project,
        "status": status,
        "source": source,
        "last_confirmed_at": _iso(last_confirmed_at),
        "priority_reason": priority_reason,
        "blocked": blocked,
        "at_risk": at_risk,
        "next_action": next_action,
        "link": link,
        "evidence": evidence or {},
        "also_seen_in": [],
    }


async def _project_map(session: AsyncSession, organization_id: str,
                       project_ids: list[str]) -> dict[str, dict]:
    """Пакетная загрузка проектов (без N+1 на карточку)."""
    ids = list({pid for pid in project_ids if pid})
    if not ids:
        return {}
    rows = (await session.execute(select(Project).where(
        Project.organization_id == organization_id, Project.id.in_(ids)))).scalars().all()
    return {p.id: {"id": p.id, "number": p.number, "name": p.name, "status": p.status}
            for p in rows}


def _severity_max(a: str, b: str) -> str:
    return a if _severity_rank(a) <= _severity_rank(b) else b


# ---------------------------------------------------------------- collectors


async def _collect_issues(session: AsyncSession, organization_id: str,
                          coverage: dict) -> list[dict]:
    """Категория 1: открытые issues с подтверждённой критичностью.

    Существующее правило (search_service.attention_center, дашборд «Требует
    внимания»): severity ∈ {CRITICAL, HIGH}, статус не в {CLOSED, REJECTED,
    RESOLVED, ACCEPTED_RISK}.
    """
    rows = (await session.execute(
        select(Issue).where(
            Issue.organization_id == organization_id,
            Issue.severity.in_(ISSUE_CRITICAL_SEVERITIES),
            Issue.status.notin_(ISSUE_OPEN_EXCLUDED),
        ).order_by(Issue.updated_at.desc(), Issue.created_at.desc())
        .limit(CAP_ISSUES + 1))).scalars().all()
    truncated = len(rows) > CAP_ISSUES
    rows = rows[:CAP_ISSUES]
    coverage["critical_issues"] = {"collected": len(rows), "cap": CAP_ISSUES,
                                   "truncated": truncated}
    if not rows:
        return []
    pmap = await _project_map(session, organization_id, [r.project_id for r in rows])
    items: list[dict] = []
    for i in rows:
        items.append(_make_item(
            category="critical_issues",
            kind="BLOCKER" if i.severity == "CRITICAL" else "WARNING",
            severity=i.severity,
            entity_type="issue",
            entity_id=i.id,
            dedup_key=f"issue:{i.id}",
            number=i.number,
            title=i.title or f"Проблема {i.number}",
            explanation=(i.description or "").strip()[:300] or
                        f"Открытая проблема {i.number} (тип {i.type}, статус {i.status}).",
            status=i.status,
            project=pmap.get(i.project_id),
            source={"module": "issues", "model": "Issue",
                    "endpoint": f"GET /api/v1/issues/{i.id}",
                    "entity_ref": i.number},
            last_confirmed_at=i.updated_at or i.created_at,
            priority_reason="Существующее правило критических проблем: severity "
                            f"{i.severity}, статус открыт (не CLOSED/REJECTED/RESOLVED/ACCEPTED_RISK)",
            at_risk=(f"Финансовое влияние: {float(i.financial_impact):g} ₽; "
                     f"срок: {i.schedule_impact_days or 0} дн.")
            if (i.financial_impact or i.schedule_impact_days) else None,
            next_action={"label": "Решить проблему", "method": "POST",
                         "endpoint": f"/api/v1/issues/{i.id}/resolve",
                         "permission": "issue.resolve"},
            link={"view": "control", "project_id": i.project_id, "tab": None},
            evidence={"issue_type": i.type, "financial_impact": i.financial_impact,
                      "schedule_impact_days": i.schedule_impact_days,
                      "expected_value": i.expected_value, "actual_value": i.actual_value,
                      "difference": i.difference, "due_date": _iso(i.due_date),
                      "origin_source_type": i.source_type, "occurrence_count": i.occurrence_count},
        ))
    return items


async def _collect_truth_conflicts(session: AsyncSession, organization_id: str,
                                   coverage: dict) -> list[dict]:
    """Категория 2: неразрешённые конфликты Project Truth (UNRESOLVED).

    Используется существующий движок build_project_truth (SELECT-only, чистота
    GET доказана regression_truth_persistence) БЕЗ изменений правил сверки:
    по-прежнему CONTRACT (подписанный) vs APPROVED_SPECIFICATION — денежная
    сверка НЕ расширяется на PO/поставки/ручные затраты/AI (решение владельца).
    """
    eligible_rows = (await session.execute(
        select(Project.id, Project.number, Project.name, Project.status, Project.updated_at)
        .where(
            Project.organization_id == organization_id,
            Project.deleted_at.is_(None),
            Project.contract_id.is_not(None),
            Project.id.in_(select(Specification.project_id).where(
                Specification.organization_id == organization_id,
                Specification.status == "APPROVED")),
        ).order_by(Project.updated_at.desc()))).all()
    eligible = len(eligible_rows)
    selected = eligible_rows[:CAP_TRUTH_PROJECTS]
    coverage["truth_conflicts"] = {
        "projects_eligible": eligible, "projects_evaluated": len(selected),
        "cap": CAP_TRUTH_PROJECTS, "truncated": eligible > len(selected),
        "note": "Конфликты считаются существующим движком Project Truth только для "
                "проектов с подписанным договором и утверждённой спецификацией",
    }
    items: list[dict] = []
    for pid, pnumber, pname, pstatus, pupdated in selected:
        truth = await build_project_truth(session, pid)
        if not truth.conflicts:
            continue
        resolutions = await get_resolutions_map(session, project_id=pid)
        for c in truth.conflicts:
            # Неразрешённый конфликт остаётся видимым; RESOLVED_BY_USER не повторяется
            if c.get("conflict_id") in resolutions:
                continue
            items.append(_make_item(
                category="truth_conflicts",
                kind="WARNING",
                severity="HIGH",
                entity_type="truth_conflict",
                entity_id=c["conflict_id"],
                dedup_key=f"truth_conflict:{c['conflict_id']}",
                number=None,
                title=f"Конфликт источников: {c.get('entity')} · {c.get('field')}",
                explanation=c.get("impact") or
                            "Источники дают разные значения; система не выбирает значение молча.",
                status=c.get("resolution_status") or "UNRESOLVED",
                project={"id": pid, "number": pnumber, "name": pname, "status": pstatus},
                source={"module": "project_truth", "model": "ProjectTruth",
                        "endpoint": f"GET /api/v1/projects/{pid}/truth",
                        "entity_ref": c["conflict_id"]},
                last_confirmed_at=pupdated,
                priority_reason="Неразрешённый конфликт авторитетных источников "
                                "(Source Priority, UNRESOLVED) — требуется явное решение "
                                "пользователя (RESOLVED_BY_USER)",
                at_risk=c.get("action_required") or
                        "Финансовая база проекта неоднозначна",
                next_action={"label": "Решить конфликт в Project Truth", "method": "POST",
                             "endpoint": f"/api/v1/projects/{pid}/truth/conflicts/"
                                         f"{c['conflict_id']}/resolve",
                             "permission": "project.update"},
                link={"view": "projects", "project_id": pid, "tab": "truth"},
                evidence={"conflict_id": c["conflict_id"],
                          "source_a": c.get("source_a"), "source_b": c.get("source_b"),
                          "priority": c.get("priority"),
                          "authoritative_value": c.get("authoritative_value")},
            ))
    return items


async def _collect_supply(session: AsyncSession, organization_id: str,
                          coverage: dict) -> tuple[list[dict], dict[str, str], dict[str, str]]:
    """Категория 3: подтверждённые отклонения поставок.

    Источники: (a) открытые недопоставки Shortage (существующий набор
    SHORTAGE_OPEN_STATUSES = OPEN/PARTIALLY_CLOSED); (b) последние аудиты
    DeliveryAudit со статусом DEVIATIONS/FAILED и открытыми находками.
    Связь с первичным Delivery Audit / issue сохраняется через evidence и
    dedup_key (недопоставка не дублирует свою issue-запись).
    """
    # (a) недопоставки
    sh_rows = (await session.execute(
        select(Shortage).where(
            Shortage.organization_id == organization_id,
            Shortage.status.in_(SHORTAGE_OPEN_STATUSES),
        ).order_by(Shortage.updated_at.desc(), Shortage.created_at.desc())
        .limit(CAP_SHORTAGES + 1))).scalars().all()
    sh_truncated = len(sh_rows) > CAP_SHORTAGES
    sh_rows = sh_rows[:CAP_SHORTAGES]

    pmap = await _project_map(session, organization_id, [s.project_id for s in sh_rows])
    equipment_names: dict[str, str | None] = {}
    if sh_rows:
        from app.models.equipment import Equipment

        eq_ids = list({s.equipment_id for s in sh_rows if s.equipment_id})
        if eq_ids:
            eq_rows = (await session.execute(select(Equipment.id, Equipment.name)
                        .where(Equipment.id.in_(eq_ids)))).all()
            equipment_names = {eid: name for eid, name in eq_rows}

    # ключ дедупликации недопоставки: связанная открытая issue поглощает карточку
    shortage_dedup: dict[str, str] = {}   # shortage_id -> dedup_key
    shortage_by_delivery: dict[str, str] = {}  # delivery_id -> dedup_key
    items: list[dict] = []
    for s in sh_rows:
        label = equipment_names.get(s.equipment_id) or f"позиция {(s.equipment_id or s.id)[:8]}"
        if s.issue_id:
            dedup = f"issue:{s.issue_id}"       # сольётся с карточкой issue
        else:
            dedup = f"shortage:{s.id}"
        shortage_dedup[s.id] = dedup
        if s.delivery_id:
            shortage_by_delivery.setdefault(s.delivery_id, dedup)
        items.append(_make_item(
            category="supply_deviations",
            kind="BLOCKER",
            severity="HIGH",
            entity_type="shortage",
            entity_id=s.id,
            dedup_key=dedup,
            number=None,
            title=f"Недопоставка: {label}",
            explanation=f"Заказано {float(s.ordered_quantity or 0):g}, поставлено "
                        f"{float(s.delivered_quantity or 0):g} — не хватает "
                        f"{float(s.shortage_quantity or 0):g} ед. (статус {s.status}).",
            status=s.status,
            project=pmap.get(s.project_id),
            source={"module": "supply", "model": "Shortage",
                    "endpoint": "GET /api/v1/shortages", "entity_ref": s.id},
            last_confirmed_at=s.updated_at or s.created_at,
            priority_reason="Открытая недопоставка (SHORTAGE_OPEN_STATUSES = "
                            "OPEN/PARTIALLY_CLOSED) — структурный блокер Closure Gate (P0-4)",
            blocked=True if s.status == "OPEN" else None,
            at_risk="Обязательства перед клиентом по поставке не выполнены; "
                    "закрытие проекта блокируется",
            next_action=None,   # дозаказ — через закупочный контур; карточка даёт ссылку
            link={"view": "supply", "project_id": s.project_id, "tab": None},
            evidence={"ordered_quantity": float(s.ordered_quantity or 0),
                      "delivered_quantity": float(s.delivered_quantity or 0),
                      "shortage_quantity": float(s.shortage_quantity or 0),
                      "purchase_order_id": s.purchase_order_id,
                      "delivery_id": s.delivery_id,
                      "equipment_id": s.equipment_id,
                      "linked_issue_id": s.issue_id,
                      "expected_delivery_date": _iso(s.expected_delivery_date)},
        ))

    # (b) последние аудиты поставок с отклонениями (последний аудит на поставку,
    #     отбор в Python — детерминированно по audited_at desc)
    audit_rows = (await session.execute(
        select(DeliveryAudit).where(
            DeliveryAudit.organization_id == organization_id,
            DeliveryAudit.status.in_(("DEVIATIONS", "FAILED")),
        ).order_by(DeliveryAudit.audited_at.desc())
        .limit(CAP_AUDITS_SCAN))).scalars().all()
    latest_by_delivery: dict[str, DeliveryAudit] = {}
    for a in audit_rows:
        latest_by_delivery.setdefault(a.delivery_id, a)   # первый = свежайший
    audits = list(latest_by_delivery.values())[:CAP_AUDITS]
    audit_truncated = len(latest_by_delivery) > CAP_AUDITS

    dl_rows: list[Delivery] = []
    if audits:
        dl_rows = (await session.execute(select(Delivery).where(
            Delivery.id.in_([a.delivery_id for a in audits])))).scalars().all()
    dl_map = {d.id: d for d in dl_rows}
    dl_pmap = await _project_map(session, organization_id,
                                 [dl_map[a.delivery_id].project_id for a in audits
                                  if a.delivery_id in dl_map])

    audits_collected = 0
    for a in audits:
        delivery = dl_map.get(a.delivery_id)
        if delivery is None:
            continue
        summary = a.summary or {}
        findings = summary.get("findings") or []
        open_findings = [f for f in findings if (f.get("status") or "OPEN") == "OPEN"]
        legacy = summary.get("deviations") or []
        if not open_findings and not legacy:
            continue   # отклонений, требующих внимания, нет (история решена)
        audits_collected += 1
        # дедуп: открытая issue находки / открытая недопоставка той же поставки
        dedup = f"delivery_audit:{a.id}"
        merge_reason = None
        linked_issue_ids = [f.get("issue", {}).get("id") for f in open_findings
                            if isinstance(f.get("issue"), dict) and f.get("issue", {}).get("id")]
        if linked_issue_ids:
            dedup = f"issue:{linked_issue_ids[0]}"
            merge_reason = "первичный Delivery Audit этой же проблемы"
        elif a.delivery_id in shortage_by_delivery:
            dedup = shortage_by_delivery[a.delivery_id]
            merge_reason = "открытая недопоставка этой же поставки"
        types = [f.get("type") for f in open_findings if f.get("type")] or \
                [d.get("type") for d in legacy if d.get("type")]
        items.append(_make_item(
            category="supply_deviations",
            kind="WARNING",
            severity="HIGH",
            entity_type="delivery_audit",
            entity_id=a.id,
            dedup_key=dedup,
            number=delivery.number,
            title=f"Отклонения поставки {delivery.number or a.delivery_id[:8]}",
            explanation=f"Подтверждённые отклонения аудита: {', '.join(t for t in types if t) or a.status}. "
                        f"Статус аудита: {a.status}.",
            status=a.status,
            project=dl_pmap.get(delivery.project_id),
            source={"module": "delivery_audit", "model": "DeliveryAudit",
                    "endpoint": f"GET /api/v1/deliveries/{a.delivery_id}/audit",
                    "entity_ref": a.id},
            last_confirmed_at=a.audited_at,
            priority_reason="Подтверждённые отклонения Delivery Audit "
                            "(существующие правила аудита поставок, P0-6)",
            at_risk="Поставка не соответствует заказу/спецификации",
            next_action={"label": "Открыть аудит поставки", "method": "GET",
                         "endpoint": f"/api/v1/deliveries/{a.delivery_id}/audit",
                         "permission": "supply.read"},
            link={"view": "supply", "project_id": delivery.project_id, "tab": None},
            evidence={"delivery_id": a.delivery_id, "audit_status": a.status,
                      "types": types,
                      "open_findings": [
                          {"type": f.get("type"), "item": f.get("item"),
                           "issue": f.get("issue"), "action": f.get("action")}
                          for f in open_findings[:5]],
                      "legacy_deviations": legacy[:5] if legacy else None,
                      "merge_reason": merge_reason},
        ))

    coverage["supply_deviations"] = {
        "shortages_collected": len(sh_rows), "shortages_cap": CAP_SHORTAGES,
        "shortages_truncated": sh_truncated,
        "audits_collected": audits_collected, "audits_cap": CAP_AUDITS,
        "audits_truncated": audit_truncated,
    }
    return items, shortage_dedup, shortage_by_delivery


async def _collect_margin_guard(session: AsyncSession, organization_id: str,
                                coverage: dict) -> list[dict]:
    """Категория 4: Margin Guard BLOCKED — только когда переход КП в APPROVED
    действительно заблокирован (P0-2) и нет действующего EXECUTED-override.

    Используются существующие оценка margin_guard_status и пороги организации;
    состояние guard'а пересчитывается из данных (guard состояние не хранит).
    """
    quotes = (await session.execute(
        select(Quote).where(
            Quote.organization_id == organization_id,
            Quote.deleted_at.is_(None),
            Quote.status.in_(QUOTE_PRE_APPROVAL_STATUSES),
        ).order_by(Quote.updated_at.desc())
        .limit(CAP_QUOTE_CANDIDATES + 1))).scalars().all()
    candidates_truncated = len(quotes) > CAP_QUOTE_CANDIDATES
    quotes = quotes[:CAP_QUOTE_CANDIDATES]
    if not quotes:
        coverage["margin_guard"] = {"quotes_checked": 0, "cap": CAP_QUOTE_CANDIDATES,
                                    "blocked": 0, "truncated": False}
        return []
    thresholds = await load_org_thresholds(session, organization_id)
    # последняя версия на каждое КП (пакетно, без N+1)
    versions = (await session.execute(
        select(QuoteVersion).where(
            QuoteVersion.quote_id.in_([q.id for q in quotes]))
        .order_by(QuoteVersion.quote_id, QuoteVersion.version_number.desc()))).scalars().all()
    latest_version: dict[str, QuoteVersion] = {}
    for v in versions:
        latest_version.setdefault(v.quote_id, v)
    # действующие override — КП с override НЕ блокировано (легальный путь утверждения)
    override_rows = (await session.execute(
        select(OverrideRecord.entity_id).where(
            OverrideRecord.organization_id == organization_id,
            OverrideRecord.entity == "quote",
            OverrideRecord.violation_type == VIOLATION_MARGIN_BELOW_CRITICAL,
            OverrideRecord.result == "EXECUTED",
            OverrideRecord.entity_id.in_([q.id for q in quotes]),
        ))).scalars().all()
    overridden = set(override_rows)
    items: list[dict] = []
    blocked = 0
    for q in quotes:
        if q.id in overridden:
            continue   # действие не заблокировано: override уже выдан (легальный путь)
        version = latest_version.get(q.id)
        margin = float(version.margin_percent or 0) if version else 0.0
        guard = margin_guard_status(margin, thresholds["minimum_margin"],
                                    thresholds["critical_margin"])
        if guard["status"] != "BLOCKED":
            continue   # ТЗ: только BLOCKED (действие действительно заблокировано)
        blocked += 1
        items.append(_make_item(
            category="margin_guard",
            kind="BLOCKER",
            severity="HIGH",
            entity_type="quote",
            entity_id=q.id,
            dedup_key=f"margin_guard:{q.id}",
            number=q.number,
            title=f"Margin Guard: утверждение КП {q.number} заблокировано",
            explanation=guard.get("message") or
                        f"Маржа {margin:g}% ниже критического порога "
                        f"{thresholds['critical_margin']:g}%.",
            status=q.status,
            project=None,   # КП — коммерческий объект, проект появляется после WIN
            source={"module": "margin_guard", "model": "Quote/QuoteVersion",
                    "endpoint": f"GET /api/v1/quotes/{q.id}/margin-override",
                    "entity_ref": q.number},
            last_confirmed_at=q.updated_at,
            priority_reason="Margin Guard (P0-2): маржа ниже критического порога — "
                            "переход КП в APPROVED заблокирован на всех путях "
                            "(transition, PATCH, approval); действующего override нет",
            blocked=True,
            at_risk="Сделка не может быть утверждена",
            next_action={"label": "Управляемый override Margin Guard", "method": "POST",
                         "endpoint": f"/api/v1/quotes/{q.id}/margin-override",
                         "permission": "margin.override"},
            link={"view": "commercial", "project_id": None, "tab": None},
            evidence={"margin_percent": margin,
                      "minimum_margin": thresholds["minimum_margin"],
                      "critical_margin": thresholds["critical_margin"],
                      "quote_version_id": version.id if version else None,
                      "quote_version_number": version.version_number if version else None,
                      "violation_type": VIOLATION_MARGIN_BELOW_CRITICAL},
        ))
    coverage["margin_guard"] = {"quotes_checked": len(quotes), "cap": CAP_QUOTE_CANDIDATES,
                                "blocked": blocked, "truncated": candidates_truncated}
    return items


async def _collect_approvals(session: AsyncSession, organization_id: str,
                             coverage: dict) -> list[dict]:
    """Категория 5: ожидающие согласования.

    Актуальность привязки к версии: QUOTE-согласования, у которых payload
    quote_version_id не совпадает с последней версией КП, помечаются stale —
    решение по ним невозможно (существующая защита approvals.py «Согласование
    устарело»). Устаревшее согласование не выдаётся за актуальное.
    """
    rows = (await session.execute(
        select(ApprovalRequest).where(
            ApprovalRequest.organization_id == organization_id,
            ApprovalRequest.status == "PENDING",
        ).order_by(ApprovalRequest.created_at.desc())
        .limit(CAP_APPROVALS + 1))).scalars().all()
    truncated = len(rows) > CAP_APPROVALS
    rows = rows[:CAP_APPROVALS]
    if not rows:
        coverage["approvals"] = {"collected": 0, "cap": CAP_APPROVALS, "stale": 0,
                                 "truncated": False}
        return []
    steps = (await session.execute(
        select(ApprovalStep).where(
            ApprovalStep.approval_request_id.in_([r.id for r in rows]))
            .order_by(ApprovalStep.approval_request_id, ApprovalStep.step_order))).scalars().all()
    steps_by_request: dict[str, list[ApprovalStep]] = {}
    for st in steps:
        steps_by_request.setdefault(st.approval_request_id, []).append(st)

    # актуальность для QUOTE: последняя версия КП (пакетно; entity_type в БД
    # хранится в нижнем регистре — сравниваем без учёта регистра)
    quote_ids = [r.entity_id for r in rows if (r.entity_type or "").upper() == "QUOTE"]
    latest_version_id: dict[str, str] = {}
    quote_info: dict[str, Quote] = {}
    if quote_ids:
        qv_rows = (await session.execute(
            select(QuoteVersion).where(QuoteVersion.quote_id.in_(list(set(quote_ids))))
            .order_by(QuoteVersion.quote_id, QuoteVersion.version_number.desc()))).scalars().all()
        for v in qv_rows:
            latest_version_id.setdefault(v.quote_id, v.id)
        q_rows = (await session.execute(
            select(Quote).where(Quote.id.in_(list(set(quote_ids)))))).scalars().all()
        quote_info = {q.id: q for q in q_rows}

    items: list[dict] = []
    stale_count = 0
    for r in rows:
        payload = r.payload or {}
        current_steps = steps_by_request.get(r.id, [])
        current_step = next((s for s in current_steps if s.status == "CURRENT"), None)
        stale = False
        entity_status = None
        entity_number = None
        if (r.entity_type or "").upper() == "QUOTE":
            q = quote_info.get(r.entity_id)
            if q is not None:
                entity_status = q.status
                entity_number = q.number
            pinned = payload.get("quote_version_id")
            actual = latest_version_id.get(r.entity_id)
            stale = bool(pinned and actual and pinned != actual)
        if stale:
            stale_count += 1
        explanation = (
            "Согласование привязано к версии КП, которая больше не актуальна — "
            "решение по нему невозможно (существующая защита: ValidationFailed "
            "«Согласование устарело»)."
        ) if stale else (
            f"Ожидает решения (шаг {current_step.step_order if current_step else '—'} из "
            f"{len(current_steps)}, режим {r.mode})."
        )
        items.append(_make_item(
            category="approvals",
            kind="WARNING",
            severity="HIGH" if stale else "MEDIUM",
            entity_type="approval_request",
            entity_id=r.id,
            dedup_key=f"approval:{r.id}",
            number=entity_number,
            title=r.title or f"Согласование {r.entity_type.lower()} ({r.approval_type})",
            explanation=explanation,
            status=r.status,
            project=None,
            source={"module": "approvals", "model": "ApprovalRequest",
                    "endpoint": "GET /api/v1/approval-requests", "entity_ref": r.id},
            last_confirmed_at=r.updated_at or r.created_at,
            priority_reason="Проверка актуальности привязки к версии: согласование "
                            "устарело" if stale else
                            "Ожидающее согласование (PENDING) существующей статус-машины",
            at_risk="Согласование зависло: решение невозможно, требуется повторная "
                    "отправка актуальной версии" if stale else
                    "Объект ждёт решения согласующего",
            next_action=({"label": "Повторно отправить актуальную версию на согласование",
                          "method": "POST",
                          "endpoint": f"/api/v1/quotes/{r.entity_id}/submit-approval",
                          "permission": "quote.update"} if stale else
                         {"label": "Решение согласования", "method": "POST",
                          "endpoint": f"/api/v1/approval-requests/{r.id}/approve",
                          "permission": None,
                          "note": "Доступно пользователю текущего шага согласования"}),
            link={"view": "commercial", "project_id": None, "tab": None},
            evidence={"entity_type": r.entity_type, "entity_id": r.entity_id,
                      "entity_number": entity_number, "entity_status": entity_status,
                      "approval_type": r.approval_type, "mode": r.mode,
                      "requested_at": _iso(r.created_at),
                      "pinned_version_id": payload.get("quote_version_id"),
                      "latest_version_id": latest_version_id.get(r.entity_id)
                      if (r.entity_type or "").upper() == "QUOTE" else None,
                      "current_step": {"step_order": current_step.step_order,
                                       "approver_user_id": current_step.approver_user_id,
                                       "approver_role": current_step.approver_role}
                      if current_step else None},
        ))
    coverage["approvals"] = {"collected": len(rows), "cap": CAP_APPROVALS,
                             "stale": stale_count, "truncated": truncated}
    return items


async def _collect_closure(session: AsyncSession, organization_id: str,
                           coverage: dict) -> list[dict]:
    """Категория 6: реальные блокеры Closure Gate (P0-4).

    Существующая детерминированная оценка evaluate_closure_gate(persist_check=False)
    — без побочных записей. Блокеры типов SHORTAGE/OPEN_ISSUE дедуплицируются с
    карточками недопоставок/проблем (dedup_key); документные/финансовые/gate —
    собственные карточки. Override НЕ скрывает блокеры (P0-4) — они остаются
    видимыми и здесь.
    """
    from app.services.closure_service import evaluate_closure_gate

    eligible_rows = (await session.execute(
        select(Project).where(
            Project.organization_id == organization_id,
            Project.deleted_at.is_(None),
            Project.status.in_(CLOSURE_PROJECT_STATUSES),
        ).order_by(Project.updated_at.desc()))).scalars().all()
    eligible = len(eligible_rows)
    selected = eligible_rows[:CAP_CLOSURE_PROJECTS]
    coverage["closure_blockers"] = {
        "projects_eligible": eligible, "projects_evaluated": len(selected),
        "cap": CAP_CLOSURE_PROJECTS, "truncated": eligible > len(selected),
    }
    items: list[dict] = []
    for project in selected:
        gate = await evaluate_closure_gate(session, project, persist_check=False)
        if gate.get("status") != "BLOCKED":
            continue
        pinfo = {"id": project.id, "number": project.number,
                 "name": project.name, "status": project.status}
        # дедуп SHORTAGE-блокеров совпадает с карточками недопоставок:
        # связанная открытая issue поглощает карточку (тот же ключ, что в supply)
        shortage_blocker_ids = [b["id"] for b in gate.get("blockers", [])
                                if b.get("type") == "SHORTAGE" and b.get("id")]
        shortage_issue_map: dict[str, str | None] = {}
        if shortage_blocker_ids:
            sh_rows = (await session.execute(select(Shortage.id, Shortage.issue_id).where(
                Shortage.id.in_(shortage_blocker_ids)))).all()
            shortage_issue_map = {sid: iid for sid, iid in sh_rows}
        for b in gate.get("blockers", []):
            btype = b.get("type")
            if btype == "SHORTAGE":
                linked_issue = shortage_issue_map.get(str(b.get("id")))
                dedup = f"issue:{linked_issue}" if linked_issue else f"shortage:{b['id']}"
                entity_type = "shortage"
            elif btype == "OPEN_ISSUE":
                dedup = f"issue:{b['id']}"
                entity_type = "issue"
            else:
                dedup = f"closure:{project.id}:{b.get('id', btype)}"
                entity_type = "closure_blocker"
            items.append(_make_item(
                category="closure_blockers",
                kind="BLOCKER",
                severity="CRITICAL",
                entity_type=entity_type,
                entity_id=str(b.get("id")),
                dedup_key=dedup,
                number=pinfo["number"],
                title=f"Закрытие проекта {pinfo['number']} блокировано",
                explanation=b.get("description") or str(b),
                status=project.status,
                project=pinfo,
                source={"module": "closure_gate", "model": "evaluate_closure_gate",
                        "endpoint": f"GET /api/v1/projects/{project.id}/dashboard",
                        "entity_ref": b.get("id")},
                last_confirmed_at=project.updated_at,
                priority_reason="Closure Gate (P0-4): структурный блокер закрытия — "
                                "проект не может быть переведён в COMPLETED",
                blocked=True,
                at_risk=b.get("impact") or "Завершение проекта заблокировано",
                next_action=None,
                link={"view": "projects", "project_id": project.id, "tab": "overview"},
                evidence={"blocker_type": btype, "gate_status": gate.get("status"),
                          "readiness": gate.get("readiness", {}).get("status"),
                          "open_shortages": gate.get("open_shortages")},
            ))
    return items


async def _collect_changes(session: AsyncSession, organization_id: str,
                           coverage: dict) -> list[dict]:
    """Категория 7: изменения проекта, требующие обработки или повторной проверки
    (существующая статус-машина CHANGE_REQUEST + Change Impact)."""
    rows = (await session.execute(
        select(ChangeRequest).where(
            ChangeRequest.organization_id == organization_id,
            ChangeRequest.status.in_(CHANGE_ACTIONABLE_STATUSES),
        ).order_by(ChangeRequest.updated_at.desc())
        .limit(CAP_CHANGES + 1))).scalars().all()
    truncated = len(rows) > CAP_CHANGES
    rows = rows[:CAP_CHANGES]
    if not rows:
        coverage["change_impact"] = {"collected": 0, "cap": CAP_CHANGES,
                                     "truncated": False}
        return []
    pmap = await _project_map(session, organization_id, [c.project_id for c in rows])
    # последние прогоны Change Impact (evidence) + ожидающие согласования изменений
    runs = (await session.execute(
        select(ChangeImpactRun).where(
            ChangeImpactRun.change_request_id.in_([c.id for c in rows]))
            .order_by(ChangeImpactRun.created_at.desc()))).scalars().all()
    latest_run: dict[str, ChangeImpactRun] = {}
    for run in runs:
        latest_run.setdefault(run.change_request_id, run)
    pending_change_approvals = (await session.execute(
        select(ApprovalRequest.entity_id).where(
            ApprovalRequest.organization_id == organization_id,
            ApprovalRequest.status == "PENDING",
            func.upper(ApprovalRequest.entity_type) == "CHANGE",
            ApprovalRequest.entity_id.in_([c.id for c in rows])))).scalars().all()
    # W2-4: с заявками движка у CR появился факт активного согласования — он
    # отражается в evidence (pending_approval). Дедуп-ключ СОХРАНЯЕТ прежний
    # контракт "change:{id}" (регрессия attention_center ожидает его): прежняя
    # ветка "approval:{...}" была недостижима (pending_set[c.id] на set —
    # TypeError) и контрактом не зафиксирована.
    pending_set = set(pending_change_approvals)

    status_meta = {
        "SUBMITTED": ("Изменение отправлено и ожидает анализа воздействия (Change Impact).",
                      {"label": "Запустить анализ воздействия", "method": "POST",
                       "endpoint": "/api/v1/changes/{cid}/analyze",
                       "permission": "change.read"}),
        "ANALYSIS": ("Изменение в анализе воздействия; результат требует проверки.",
                     {"label": "Запустить/повторить анализ воздействия", "method": "POST",
                      "endpoint": "/api/v1/changes/{cid}/analyze",
                      "permission": "change.read"}),
        "APPROVAL_REQUIRED": ("Изменение требует согласования.",
                              {"label": "Открыть проект (изменения)", "method": "GET",
                               "endpoint": None, "permission": "change.read"}),
        "APPROVED": ("Изменение согласовано, но ещё не применено — объём работ "
                     "не зафиксирован в документах.",
                     {"label": "Применить изменение", "method": "POST",
                      "endpoint": "/api/v1/changes/{cid}/apply",
                      "permission": "change.approve"}),
    }
    items: list[dict] = []
    for c in rows:
        explanation, action = status_meta.get(c.status, ("", None))
        if action and action.get("endpoint"):
            action = {**action, "endpoint": action["endpoint"].format(cid=c.id)}
        run = latest_run.get(c.id)
        dedup = f"change:{c.id}"
        items.append(_make_item(
            category="change_impact",
            kind="WARNING",
            severity="MEDIUM",
            entity_type="change_request",
            entity_id=c.id,
            dedup_key=dedup,
            number=c.number,
            title=f"Изменение {c.number} ({c.type}): {c.title}",
            explanation=explanation,
            status=c.status,
            project=pmap.get(c.project_id),
            source={"module": "change_impact", "model": "ChangeRequest/ChangeImpactRun",
                    "endpoint": f"GET /api/v1/changes/{c.id}/impact",
                    "entity_ref": c.id},
            last_confirmed_at=c.updated_at or c.created_at,
            priority_reason="Статус-машина CHANGE_REQUEST: изменение в actionable-статусе "
                            f"{c.status} требует обработки",
            at_risk="Объём работ/бюджет проекта не зафиксирован до завершения обработки",
            next_action=action,
            link={"view": "projects", "project_id": c.project_id, "tab": "timeline"},
            evidence={"change_type": c.type,
                      "last_run": {"status": run.status,
                                   "totals": run.totals,
                                   "created_at": _iso(run.created_at)} if run else None,
                      "pending_approval": c.id in pending_set},
        ))
    coverage["change_impact"] = {"collected": len(rows), "cap": CAP_CHANGES,
                                 "truncated": truncated}
    return items


async def _collect_health(coverage: dict) -> list[dict]:
    """Категория 8: технические сигналы /health.

    ЕДИНСТВЕННЫЙ источник — существующая глубокая проверка app.main.
    _health_components (без дублей проверок). Сигналы помечены как технические
    и НЕ маскируются под бизнес-проблемы (отдельная категория).
    """
    from app.main import _health_components   # deferred: избегаем цикла импорта

    components, details = await _health_components()
    degraded = {k: v for k, v in components.items() if v != "OK"}
    coverage["tech_health"] = {"components_checked": len(components),
                               "degraded": sorted(degraded), "truncated": False,
                               "note": "полный охват (существующая проверка /health)"}
    if not degraded:
        return []
    now = _now_iso()
    items: list[dict] = []
    for name in sorted(degraded):
        st = degraded[name]
        items.append(_make_item(
            category="tech_health",
            kind="WARNING",
            severity="CRITICAL" if st in ("DOWN", "CRITICAL") else "HIGH",
            entity_type="health_component",
            entity_id=name,
            dedup_key=f"health:{name}",
            number=None,
            title=f"Технический сигнал: {name} = {st}",
            explanation=(details.get(name) and
                         (details[name].get("reason") or str(details[name]))) or
                        f"Компонент платформы {name} в состоянии {st} (проверка /health).",
            status=st,
            project=None,
            source={"module": "system_health", "model": "_health_components",
                    "endpoint": "GET /health", "entity_ref": name},
            last_confirmed_at=now,
            priority_reason="Технический сигнал доступности платформы (/health), "
                            "влияет на доступность бизнес-функций; НЕ является "
                            "бизнес-проблемой",
            at_risk="Доступность соответствующего контура платформы",
            next_action=None,
            link=None,
            evidence={"component": name, "state": st, "details": details.get(name)},
        ))
    return items


# ------------------------------------------------------------------- merge


def _merge_dedup(items: list[dict]) -> list[dict]:
    """Дедупликация: одна исходная проблема = одна карточка.

    Основная категория — наиболее специфичный источник по порядку ТЗ §3;
    остальные категории фиксируются в categories/also_seen_in, берётся
    максимальная серьёзность, причины приоритета объединяются.
    Разные проблемы одной сущности имеют разные dedup_key и НЕ сливаются.
    """
    merged: dict[str, dict] = {}
    order: list[str] = []
    for item in items:
        key = item["dedup_key"]
        if key not in merged:
            merged[key] = item
            order.append(key)
            continue
        base = merged[key]
        for cat in item["categories"]:
            if cat not in base["categories"]:
                base["categories"].append(cat)
        base["also_seen_in"].append({
            "category": item["category"],
            "source": item["source"].get("module"),
            "priority_reason": item["priority_reason"],
            "evidence": {k: v for k, v in (item.get("evidence") or {}).items()
                         if v is not None},
        })
        if _severity_rank(item["severity"]) < _severity_rank(base["severity"]):
            base["severity"] = item["severity"]
        if base.get("blocked") is not True and item.get("blocked") is True:
            base["blocked"] = True
        if item.get("kind") == "BLOCKER":
            base["kind"] = "BLOCKER"
        if item.get("last_confirmed_at") and item["last_confirmed_at"] > (base.get("last_confirmed_at") or ""):
            base["last_confirmed_at"] = item["last_confirmed_at"]
    return [merged[k] for k in order]


def build_counts(items: list[dict]) -> tuple[dict, dict]:
    counts = {c: 0 for c in CATEGORY_ORDER}
    totals = {"all": len(items), "blocked": 0, "warnings": 0, "info": 0}
    for it in items:
        for cat in it["categories"]:
            counts[cat] = counts.get(cat, 0) + 1
        if it.get("blocked") is True or it.get("kind") == "BLOCKER":
            totals["blocked"] += 1
        elif it.get("kind") == "WARNING":
            totals["warnings"] += 1
        else:
            totals["info"] += 1
    return counts, totals


async def build_attention_center(session: AsyncSession, auth: AuthContext, *,
                                 category: str | None = None,
                                 project_id: str | None = None,
                                 severity: str | None = None,
                                 status: str | None = None,
                                 page: int = 1, page_size: int = 50) -> dict:
    """Сборка Attention Center (только чтение; без снимков, аудита и коммитов)."""
    organization_id = auth.organization_id
    coverage: dict = {}

    # фильтр категорий по правам (существующие права модулей сохраняются)
    allowed = [c for c in CATEGORY_ORDER if auth.can(CATEGORY_PERMISSIONS[c])]
    excluded = [{"category": c, "required_permission": CATEGORY_PERMISSIONS[c]}
                for c in CATEGORY_ORDER if c not in allowed]
    requested = [c.strip() for c in (category or "").split(",") if c.strip()]
    wanted = [c for c in requested if c in allowed] if requested else allowed

    items: list[dict] = []
    if "critical_issues" in wanted:
        items += await _collect_issues(session, organization_id, coverage)
    if "truth_conflicts" in wanted:
        items += await _collect_truth_conflicts(session, organization_id, coverage)
    if "supply_deviations" in wanted:
        supply_items, _, _ = await _collect_supply(session, organization_id, coverage)
        items += supply_items
    if "margin_guard" in wanted:
        items += await _collect_margin_guard(session, organization_id, coverage)
    if "approvals" in wanted:
        items += await _collect_approvals(session, organization_id, coverage)
    if "closure_blockers" in wanted:
        items += await _collect_closure(session, organization_id, coverage)
    if "change_impact" in wanted:
        items += await _collect_changes(session, organization_id, coverage)
    if "tech_health" in wanted:
        items += await _collect_health(coverage)

    merged = _merge_dedup(items)

    # фильтры (организация — неявно через auth.organization_id во всех выборках)
    if requested and wanted != requested:
        # запрошены категории без права/несуществующие — результат по доступным
        pass
    if project_id:
        merged = [it for it in merged if it.get("project_id") == project_id]
    if severity:
        sev = {s.strip().upper() for s in severity.split(",") if s.strip()}
        merged = [it for it in merged if it["severity"] in sev]
    if status:
        st = status.strip().upper()
        merged = [it for it in merged if (it.get("status") or "").upper() == st]

    # сортировка: severity → порядок категорий ТЗ §3 → время подтверждения → ID
    def _sort_key(it: dict):
        cat_idx = min((CATEGORY_ORDER.index(c) for c in it["categories"]
                       if c in CATEGORY_ORDER), default=len(CATEGORY_ORDER))
        ts = it.get("last_confirmed_at") or ""
        return (_severity_rank(it["severity"]), cat_idx,
                -_ts_sort(ts), it["id"])

    merged.sort(key=_sort_key)
    counts, totals = build_counts(merged)

    total = len(merged)
    start = (page - 1) * page_size
    page_items = merged[start:start + page_size]

    return {
        "data": page_items,
        "meta": {
            "page": page, "page_size": page_size, "total": total,
            "counts": counts,
            "totals": totals,
            "category_titles": CATEGORY_TITLES,
            "category_permissions": CATEGORY_PERMISSIONS,
            "coverage": coverage,
            "excluded_categories": excluded,
            "filters": {"category": category, "project_id": project_id,
                        "severity": severity, "status": status},
            "generated_at": _now_iso(),
            "read_only": True,
        },
    }


def _ts_sort(iso_str: str) -> float:
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:  # noqa: BLE001
        return 0.0
