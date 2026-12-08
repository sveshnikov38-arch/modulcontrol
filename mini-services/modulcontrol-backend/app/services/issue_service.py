"""Issue Engine: создание проблем с дедупликацией по fingerprint (ТЗ 13 ч.1, 10.47-10.49)."""
from __future__ import annotations

import hashlib
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit, events
from app.core.db import utcnow
from app.models.finance import Issue

OPEN_STATUSES = ["NEW", "UNDER_REVIEW", "CONFIRMED", "IN_PROGRESS", "RESOLVED"]

# Статусы для ДЕДУПЛИКАЦИИ при повторном обнаружении условия: RESOLVED исключён.
# RESOLVED — закрытая глава: то же условие после решения создаёт НОВЫЙ экземпляр
# Issue (P0-5 lifecycle: GAP>0 → открытая проблема обязана существовать; повтор
# после resolve с прежним инкрементом occurrence_count оставлял бы активный
# дефицит вообще без открытого Issue). История прежнего цикла остаётся в
# RESOLVED-записи (resolution/resolved_at/occurrence_count/audit).
DEDUP_OPEN_STATUSES = ["NEW", "UNDER_REVIEW", "CONFIRMED", "IN_PROGRESS"]
# Статусы, из которых движок может автоматически закрыть СОБСТВЕННО созданную
# проблему (P0-5 lifecycle). Финальные решения человека (RESOLVED/CLOSED/
# ACCEPTED_RISK/REJECTED) никогда не перезаписываются автоматически.
AUTO_RESOLVABLE_STATUSES = ["NEW", "UNDER_REVIEW", "CONFIRMED", "IN_PROGRESS"]


def make_fingerprint(project_id: str | None, issue_type: str, entity_type: str | None, entity_id: str | None, field: str | None = None) -> str:
    material = f"{project_id}|{issue_type}|{entity_type}|{entity_id}|{field}"
    return hashlib.sha256(material.encode()).hexdigest()[:32]


async def next_issue_number(session: AsyncSession, organization_id: str) -> str:
    """Следующий номер = MAX(числового хвоста существующих) + 1.

    Прежний вариант count+1 выдавал занятый номер после удаления любого issue
    (дырки в последовательности) → вечный UNIQUE-конфликт и 409 на POST /issues.
    Номера вида ISS-2025-0091 (нечисловой хвост) пропускаются.
    """
    rows = (await session.execute(
        select(Issue.number).where(Issue.organization_id == organization_id))).scalars().all()
    max_seq = 0
    for num in rows:
        tail = num[4:] if num and num.startswith("ISS-") else ""
        if tail.isdigit():
            max_seq = max(max_seq, int(tail))
    return f"ISS-{max_seq + 1:05d}"


async def create_issue(
    session: AsyncSession,
    *,
    organization_id: str,
    title: str,
    issue_type: str,
    description: str | None = None,
    severity: str = "MEDIUM",
    project_id: str | None = None,
    source_type: str = "RULE",
    source_id: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    expected_value: dict | None = None,
    actual_value: dict | None = None,
    difference: dict | None = None,
    financial_impact: float | None = None,
    schedule_impact_days: int | None = None,
    owner_user_id: str | None = None,
    ai_run_id: str | None = None,
    notify_users: list[str] | None = None,
    deduplicate: bool = True,
    refresh: dict | None = None,
) -> tuple[Issue, bool]:
    """Создание Issue; повторное обнаружение той же проблемы не создаёт дубль (ТЗ 10.48).

    refresh (P0-5): снимки/атрибуты, которыми существующий открытый Issue
    ОБНОВЛЯЕТСЯ при переобнаружении (условие изменилось → Issue отражает
    актуальное состояние). Ключи — имена колонок Issue (title/description/
    severity/expected_value/actual_value/difference/schedule_impact_days/…);
    реально изменившиеся поля попадают в audit OCCURRENCE (история сохраняется).
    """
    fingerprint = make_fingerprint(project_id, issue_type, entity_type, entity_id)
    if deduplicate:
        existing = (await session.execute(
            select(Issue).where(
                Issue.organization_id == organization_id,
                Issue.fingerprint == fingerprint,
                Issue.status.in_(DEDUP_OPEN_STATUSES),
            )
        )).scalars().first()
        if existing:
            existing.occurrence_count += 1
            # P0-5: условие переобнаружено и могло измениться → Issue обновляется
            # актуальными снимками (GAP уменьшился/вырос и т.п.); delta — в audit.
            refreshed: dict = {}
            if refresh:
                for field_name, value in refresh.items():
                    if getattr(existing, field_name, None) != value:
                        refreshed[field_name] = value
                    setattr(existing, field_name, value)
            await session.flush()
            # История повторных обнаружений (P0-5: occurrence history сохраняется):
            # каждое переобнаружение остаётся в audit trail с текущим occurrence.
            await audit.audit(session, entity_type="issue", entity_id=existing.id,
                              action="OCCURRENCE",
                              old_value={"occurrence_count": existing.occurrence_count - 1},
                              new_value={"occurrence_count": existing.occurrence_count,
                                         **({"refreshed": refreshed} if refreshed else {})},
                              source="RULE" if source_type == "RULE" else "AI",
                              organization_id=organization_id)
            return existing, False

    number = await next_issue_number(session, organization_id)
    issue = Issue(
        organization_id=organization_id,
        project_id=project_id,
        number=number,
        type=issue_type,
        severity=severity,
        status="NEW",
        title=title,
        description=description,
        source_type=source_type,
        source_id=source_id,
        entity_type=entity_type,
        entity_id=entity_id,
        fingerprint=fingerprint,
        expected_value=expected_value,
        actual_value=actual_value,
        difference=difference,
        financial_impact=financial_impact,
        schedule_impact_days=schedule_impact_days,
        owner_user_id=owner_user_id,
        ai_run_id=ai_run_id,
    )
    session.add(issue)
    await session.flush()
    await events.emit_event(session, event_type="ISSUE_CREATED", entity_type="issue", entity_id=issue.id,
                            payload={"type": issue_type, "severity": severity, "title": title}, organization_id=organization_id)
    await audit.audit(session, entity_type="issue", entity_id=issue.id, action="CREATE",
                      new_value={"type": issue_type, "severity": severity, "title": title},
                      source="RULE" if source_type == "RULE" else "AI", organization_id=organization_id)
    if notify_users:
        from app.core.audit import notify

        for uid in notify_users:
            await notify(session, user_id=uid, type="CRITICAL_ISSUE" if severity == "CRITICAL" else "ISSUE",
                         title=f"[{severity}] {title}", message=description, severity="CRITICAL" if severity in ("CRITICAL", "HIGH") else "WARNING",
                         entity_type="issue", entity_id=issue.id, organization_id=organization_id)
    return issue, True


async def resolve_issue(session: AsyncSession, issue: Issue, *, resolution: str,
                        resolved_by: str | None = None, auto: bool = False,
                        source: str | None = None) -> None:
    """Закрытие критического Issue требует решения-обоснования (ТЗ 10.47).

    P0-5 lifecycle: auto=True — закрытие системой собственного автогенерированного
    Issue при устранении причины (GAP=0 / недопоставка покрыта). Запись НЕ удаляется:
    status=RESOLVED + resolution + resolved_at + audit + событие — «кто/когда»
    видно (система, source DEMAND_COVERAGE) и вся evidence сохраняется.
    Ручные Issues (source_type=USER) auto-resolve не вызывает — защита на стороне
    вызывающего (demand_service выбирает только source_type=DEMAND_COVERAGE /
    связку Shortage→DELIVERY_AUDIT) и по статусам (AUTO_RESOLVABLE_STATUSES).

    P0-6: source — источник автозакрытия для audit trail (DEMAND_COVERAGE /
    DELIVERY_AUDIT); None → прежнее поведение (DEMAND_COVERAGE при auto).
    """
    old_status = issue.status
    issue.status = "RESOLVED"
    issue.resolution = resolution
    issue.resolved_at = utcnow()
    await events.emit_event(session, event_type="ISSUE_RESOLVED", entity_type="issue", entity_id=issue.id,
                            payload={"resolution": resolution, "auto": auto},
                            organization_id=issue.organization_id)
    await audit.audit(session, entity_type="issue", entity_id=issue.id, action="RESOLVE",
                      old_value={"status": old_status},
                      new_value={"status": "RESOLVED", "resolution": resolution, "auto": auto},
                      user_id=None if auto else resolved_by,
                      actor_type="SYSTEM" if auto else None,
                      source=source or ("DEMAND_COVERAGE" if auto else "WEB_UI"),
                      organization_id=issue.organization_id)
