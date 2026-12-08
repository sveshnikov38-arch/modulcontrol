"""SLA Engine (W15-A2, R-10-076/077/078, ТЗ 10.77-10.78).

Первисточники — ТЗ §10.77 «SLA Engine» и §10.78 «SLA Violation»:

    Для некоторых операций (RFQ clarification | supplier response |
    issue resolution | approval) может быть SLA.
    Пример: «Clarification response SLA = 2 working days».

    Если срок превышен: CREATE ISSUE + ESCALATION + NOTIFICATION.

Контракт:
- конфигурация — Organization.settings['sla'] (ТЗ 10.89: org customization);
  БЕЗОПАСНЫЙ ДЕФОЛТ — ВЫКЛЮЧЕНО ({"enabled": false}): скан без явного включения
  не создаёт ничего. Вид SLA сканируется только при ЯВНОМ ключе «*_days» в
  конфиге (нет ключа → нет выдуманного порога → вид не сканируется);
- due = N РАБОЧИХ дней от фактического старта (sent_at/created_at) по бизнес-
  календарю организации (rule_engine: пн-пт, записи BusinessCalendarDay
  переопределяют день) — ТЗ 10.76 «нельзя просто считать календарные дни»;
- 4 вида сканирования (все — СУЩЕСТВУЮЩИЕ модели):
    rfq_clarification_response_days — ClarificationRequest в SENT без ответа
                                      (старт sent_at);
    supplier_quote_response_days    — procurement-запрос (APPROVED/ORDERED) без
                                      ни одного КП поставщика (старт created_at —
                                      момент передачи в закупку; честная
                                      нижняя граница, т.к. дата отправки
                                      поставщику в модели не хранится);
    issue_resolution_days           — открытые Issue (старт created_at);
    approval_decision_days          — PENDING ApprovalRequest (старт created_at);
- нарушение → ЕДИНЫЙ файринг: Issue (source_type="SLA",
  source_id="sla:<kind>:<entity_id>"; идемпотентность — штатный fingerprint-дедуп
  issue_service) + ESCALATION-задача (Task source_type="SLA", дедуп по source_id)
  + уведомление роли (дедуп 24ч). Повторный скан по тем же нарушениям — 0 новых
  записей (issue дедуплицируется по fingerprint, задача по source_id,
  уведомление по окну);
- run_sla_scan(session, org_id) — точка входа тестов/планировщика; МОДУЛЬ НЕ
  КОММИТИТ (транзакцию контролирует вызывающая сторона — как rule_engine);
  run_sla_scan_all(session) — scheduler-хук по всем организациям (коммитит).
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import notify
from app.events.subscribers import _users_with_role
from app.models.commercial import ClarificationRequest, Rfq
from app.models.execution import Task
from app.models.finance import ApprovalRequest, Issue
from app.models.integrations import Notification
from app.models.procurement import ProcurementRequest, SupplierQuote
from app.services.issue_service import create_issue

logger = logging.getLogger("modulcontrol.sla")

SETTING_KEY = "sla"
# Дедуп уведомлений SLA — тот же принцип, что эскалации правил (ТЗ 10.75)
SLA_NOTIFY_DEDUP_HOURS = 24
# Максимальный горизонт поиска N-го рабочего дня (защита от битого календаря)
_MAX_LOOKAHEAD_DAYS = 800
_WEEKEND = {5, 6}

# Виды SLA: ключ конфига (N рабочих дней) → сканер. Порядок = порядок файринга.
KIND_KEYS = (
    "rfq_clarification_response_days",
    "supplier_quote_response_days",
    "issue_resolution_days",
    "approval_decision_days",
)


def sla_config_from_settings(org_settings: dict | None) -> dict:
    """Конфиг SLA из Organization.settings['sla'].

    - нет/пустой dict → {"enabled": False} (безопасный дефолт);
    - enabled ≠ true → выключено (различимо: state=DISABLED);
    - вид сканируется только при ЯВНОМ числовом ключе «*_days» >= 1;
      неверное значение ключа → вид не сканируется (порог не выдумывается);
    - notify_role (дефолт PM) — адресат уведомления; severity — важность
      Issue/уведомления (дефолт MEDIUM).
    """
    raw = (org_settings or {}).get(SETTING_KEY) or {}
    if not isinstance(raw, dict):
        return {"enabled": False, "state": "INVALID", "kinds": {}}
    if not raw:
        return {"enabled": False, "state": "NOT_CONFIGURED", "kinds": {}}
    kinds: dict[str, int] = {}
    for key in KIND_KEYS:
        value = raw.get(key)
        if value is None:
            continue
        try:
            days = int(value)
        except (TypeError, ValueError):
            continue
        if days >= 1:
            kinds[key] = days
    enabled = bool(raw.get("enabled")) and bool(kinds)
    return {
        "enabled": enabled,
        "state": "VALID" if enabled else ("NO_KINDS" if raw.get("enabled") else "DISABLED"),
        "kinds": kinds,
        "notify_role": str(raw.get("notify_role") or "PM"),
        "severity": str(raw.get("severity") or "MEDIUM").upper(),
    }


async def sla_config(session: AsyncSession, organization_id: str) -> dict:
    from app.models.tenancy import Organization

    org = (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()
    return sla_config_from_settings((org.settings or {}) if org else {})


def add_working_days(start: date, n: int, overrides: dict[date, bool] | None = None) -> date | None:
    """due = N-й рабочий день ПОСЛЕ start (чистая функция — юнит-тестируема).

    Семантика календаря rule_engine (ТЗ 10.76): пн-пт рабочие; запись
    overrides[день] главнее (True — рабочая суббота, False — праздник).
    start сам не считается (отсчёт «от» даты). n < 1 → None.
    """
    if start is None or n is None or n < 1:
        return None
    overrides = overrides or {}
    cur, count, steps = start, 0, 0
    while steps < _MAX_LOOKAHEAD_DAYS:
        cur += timedelta(days=1)
        steps += 1
        if cur in overrides:
            working = overrides[cur]
        else:
            working = cur.weekday() not in _WEEKEND
        if working:
            count += 1
            if count >= n:
                return cur
    return None


async def _calendar_overrides(session: AsyncSession, organization_id: str,
                              start: date, end: date) -> dict[date, bool]:
    from app.services.rule_engine import _calendar_overrides as _overrides

    return await _overrides(session, organization_id, start, end)


def _days_overdue(due: date | None, today: date) -> int | None:
    if due is None:
        return None
    return max(0, (today - due).days)


def _as_date(v: datetime | date | None) -> date | None:
    if v is None:
        return None
    return v.date() if isinstance(v, datetime) else v


async def scan_violations(session: AsyncSession, organization_id: str,
                          config: dict) -> list[dict]:
    """Собрать нарушения SLA по включённым видам (без файринга).

    Каждый элемент: {kind, days, entity_type, entity_id, project_id, start_date,
    due_date, days_overdue, title}. Честность: без даты старта → строка
    пропускается (нарушение не утверждается).
    """
    kinds: dict[str, int] = config.get("kinds") or {}
    if not kinds:
        return []
    today = datetime.now(timezone.utc).date()
    horizon_start = today - timedelta(days=_MAX_LOOKAHEAD_DAYS)
    overrides = await _calendar_overrides(session, organization_id,
                                          horizon_start, today + timedelta(days=60))
    violations: list[dict] = []

    async def _check(kind: str, entity_type: str, entity_id: str, start: date | None,
                     project_id: str | None, title: str) -> None:
        if start is None:
            return  # нет фактического старта — срок не утверждается (честно)
        due = add_working_days(start, kinds[kind], overrides)
        if due is None or today <= due:
            return
        violations.append({
            "kind": kind, "days": kinds[kind], "entity_type": entity_type,
            "entity_id": entity_id, "project_id": project_id,
            "start_date": start.isoformat(), "due_date": due.isoformat(),
            "days_overdue": _days_overdue(due, today), "title": title,
        })

    # 1. Уточнения клиенту без ответа (ClarificationRequest SENT, старт sent_at)
    n1 = kinds.get("rfq_clarification_response_days")
    if n1:
        rows = (await session.execute(
            select(ClarificationRequest, Rfq.number, Rfq.project_id)
            .join(Rfq, Rfq.id == ClarificationRequest.rfq_id)
            .where(ClarificationRequest.organization_id == organization_id,
                   ClarificationRequest.status == "SENT",
                   ClarificationRequest.sent_at.is_not(None)))).all()
        for cr, rfq_number, rfq_project_id in rows:
            await _check(
                "rfq_clarification_response_days", "clarification_request", cr.id,
                _as_date(cr.sent_at), rfq_project_id,
                f"SLA: ответ клиента на уточнение не получен за {n1} раб. дн. "
                f"(RFQ {rfq_number or cr.rfq_id})")

    # 2. procurement-запрос без КП поставщика (APPROVED/ORDERED, ни одного КП)
    n2 = kinds.get("supplier_quote_response_days")
    if n2:
        prs = (await session.execute(
            select(ProcurementRequest).where(
                ProcurementRequest.organization_id == organization_id,
                ProcurementRequest.status.in_(["APPROVED", "ORDERED"])))).scalars().all()
        pr_ids = [p.id for p in prs]
        if pr_ids:
            quoted = set((await session.execute(
                select(SupplierQuote.procurement_request_id).where(
                    SupplierQuote.procurement_request_id.in_(pr_ids)))).scalars().all())
            for pr in prs:
                if pr.id in quoted:
                    continue
                await _check(
                    "supplier_quote_response_days", "procurement_request", pr.id,
                    _as_date(pr.created_at), pr.project_id,
                    f"SLA: КП поставщика не получено за {n2} раб. дн. "
                    f"(заявка {pr.number or pr.id})")

    # 3. Открытые Issue без решения (старт created_at)
    n3 = kinds.get("issue_resolution_days")
    if n3:
        issues = (await session.execute(
            select(Issue).where(
                Issue.organization_id == organization_id,
                Issue.status.in_(["NEW", "UNDER_REVIEW", "CONFIRMED", "IN_PROGRESS"])))).scalars().all()
        for issue in issues:
            await _check(
                "issue_resolution_days", "issue", issue.id,
                _as_date(issue.created_at), issue.project_id,
                f"SLA: проблема {issue.number or issue.id} не решена за {n3} раб. дн.")

    # 4. Согласования без решения (ApprovalRequest PENDING, старт created_at)
    n4 = kinds.get("approval_decision_days")
    if n4:
        approvals = (await session.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.organization_id == organization_id,
                ApprovalRequest.status == "PENDING"))).scalars().all()
        for approval in approvals:
            await _check(
                "approval_decision_days", "approval_request", approval.id,
                _as_date(approval.created_at), None,
                f"SLA: согласование «{approval.title or approval.approval_type}» "
                f"не решено за {n4} раб. дн.")
    return violations


async def _open_sla_task_exists(session: AsyncSession, organization_id: str,
                                source_id: str) -> bool:
    row = (await session.execute(select(Task.id).where(
        Task.organization_id == organization_id,
        Task.source_type == "SLA",
        Task.source_id == source_id,
        Task.status.notin_(["DONE", "CANCELLED"]),
    ).limit(1))).scalars().first()
    return row is not None


async def _recent_notification_exists(session: AsyncSession, organization_id: str,
                                      user_id: str, ntype: str, entity_id: str,
                                      hours: int = SLA_NOTIFY_DEDUP_HOURS) -> bool:
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=hours)
    row = (await session.execute(select(Notification.id).where(
        Notification.organization_id == organization_id,
        Notification.user_id == user_id,
        Notification.type == ntype,
        Notification.entity_id == entity_id,
        Notification.created_at >= cutoff,
    ).limit(1))).scalars().first()
    return row is not None


async def fire_violation(session: AsyncSession, organization_id: str,
                         violation: dict, config: dict) -> dict:
    """ЕДИНЫЙ файринг нарушения (ТЗ 10.78): Issue + ESCALATION-задача + уведомление.

    Идемпотентность: Issue — fingerprint-дедуп issue_service (source_type="SLA",
    source_id="sla:<kind>:<entity_id>"); задача — открытая Task с тем же
    source_id; уведомление — окно 24ч на (роль-получатель, тип, сущность).
    Повторный скан того же нарушения новых записей не создаёт.
    """
    kind, entity_type, entity_id = violation["kind"], violation["entity_type"], violation["entity_id"]
    source_id = f"sla:{kind}:{entity_id}"
    severity = config.get("severity") or "MEDIUM"
    result: dict[str, Any] = {**violation, "source_id": source_id}

    issue, created = await create_issue(
        session,
        organization_id=organization_id,
        title=violation["title"],
        issue_type="SLA_VIOLATION",
        description=(f"Нарушение SLA «{kind}»: due {violation['due_date']} "
                     f"({violation['days']} рабочих дней от {violation['start_date']}), "
                     f"просрочка {violation['days_overdue']} дн."),
        severity=severity,
        project_id=violation.get("project_id"),
        source_type="SLA",
        source_id=source_id,
        entity_type=entity_type,
        entity_id=entity_id,
        expected_value={"due_date": violation["due_date"], "days": violation["days"]},
        actual_value={"days_overdue": violation["days_overdue"]},
    )
    result["issue_id"], result["issue_created"] = issue.id, created

    if not await _open_sla_task_exists(session, organization_id, source_id):
        assignee = None
        users = await _users_with_role(session, organization_id, config.get("notify_role") or "PM")
        assignee = users[0] if users else None
        from app.services.rule_engine import next_working_day

        due_d = await next_working_day(
            session, organization_id, datetime.now(timezone.utc).date() + timedelta(days=1))
        task = Task(
            organization_id=organization_id,
            project_id=violation.get("project_id"),
            title=f"ESCALATION: {violation['title']}",
            description=(f"Эскалация нарушения SLA {source_id}. Требуется решение "
                         f"или явное изменение сроков."),
            assignee_id=assignee,
            status="NEW", priority="HIGH",
            source_type="SLA", source_id=source_id,
            due_date=datetime.combine(due_d, datetime.min.time()).replace(hour=18) if due_d else None,
        )
        session.add(task)
        await session.flush()
        result["task_id"], result["task_created"] = task.id, True
    else:
        result["task_created"] = False

    notified = 0
    recipients = await _users_with_role(session, organization_id, config.get("notify_role") or "PM")
    for user_id in recipients:
        if await _recent_notification_exists(session, organization_id, user_id,
                                             "SLA_VIOLATION", entity_id):
            continue
        await notify(session, user_id=user_id, type="SLA_VIOLATION",
                     title=violation["title"],
                     message=(f"SLA «{kind}» нарушено на {violation['days_overdue']} дн. "
                              f"(due {violation['due_date']}). Создана проблема и "
                              f"эскалационная задача."),
                     severity=severity, entity_type=entity_type, entity_id=entity_id,
                     organization_id=organization_id)
        notified += 1
    result["notified"] = notified
    return result


async def run_sla_scan(session: AsyncSession, organization_id: str) -> list[dict]:
    """Точка входа: скан нарушений SLA организации + единый файринг (ТЗ 10.78).

    SLA выключен (безопасный дефолт) → [] без каких-либо действий. МОДУЛЬ НЕ
    КОММИТИТ — транзакцию контролирует вызывающая сторона (тесты явно,
    scheduler-хук — run_sla_scan_all).
    """
    config = await sla_config(session, organization_id)
    if not config.get("enabled"):
        return []
    violations = await scan_violations(session, organization_id, config)
    results: list[dict] = []
    for violation in violations:
        results.append(await fire_violation(session, organization_id, violation, config))
    if results:
        logger.info("sla_violations_fired", extra={"props": {
            "organization_id": organization_id, "violations": len(results),
            "issues_created": sum(1 for r in results if r.get("issue_created")),
            "tasks_created": sum(1 for r in results if r.get("task_created")),
            "notified": sum(int(r.get("notified") or 0) for r in results)}})
    return results


async def run_sla_scan_all(session: AsyncSession) -> int:
    """Scheduler-хук: прогон SLA-скана по всем организациям (коммитит сам)."""
    from app.models.tenancy import Organization

    orgs = (await session.execute(select(Organization))).scalars().all()
    fired = 0
    for org in orgs:
        try:
            results = await run_sla_scan(session, org.id)
            fired += len(results)
            await session.commit()
        except Exception:  # noqa: BLE001 — сбой одной org не ломает остальные
            logger.exception("sla_scan_org_failed",
                             extra={"props": {"organization_id": org.id}})
            await session.rollback()
    return fired
