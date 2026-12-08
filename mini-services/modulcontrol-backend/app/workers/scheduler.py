"""Планировщик периодических задач воркера — in-process, без внешнего cron (ТЗ Part 8 §16-20, Part 14).

Вызывается из app.workers.runner.run_forever раз в SCHEDULER_EVERY_SECONDS секунд
в отдельной сессии db.SessionLocal.

Задачи:
1. revive_zombie_jobs — Job в RUNNING дольше ZOMBIE_JOB_MINUTES (воркер умер посреди
   задачи) → вернуть в QUEUED на повторный запуск (надёжность воркера, ТЗ 14.x);
2. fail_stale_ai_tasks — AiTask в RUNNING дольше STALE_AI_MINUTES → FAILED
   (зависший AI-прогон не должен блокировать контур, ТЗ 11.x/14.53);
3. deadline_reminders — Issue с due_date в ближайшие DEADLINE_WINDOW_DAYS дней и
   открытым статусом → DEADLINE-уведомление владельцу (дедуп 24ч, ТЗ 6.42);
4. approval_sla_check — ApprovalRequest в PENDING дольше APPROVAL_SLA_HOURS →
   CRITICAL-уведомление роли эскалации (org.settings.approval_escalation_role,
   по умолчанию ADMIN) — раз в сутки (ТЗ 25 ч.2/10.52-10.56, 10.75);
5. overdue_task_escalation — просроченные Task → эскалация исполнителю (или PM),
   дедуп 24ч (ТЗ 10.75: T+0 → responsible, далее по лестнице);
6. rule_control_run — ежедневный прогон правил Rules Engine по активным PROJECT
   и открытым QUOTE (scheduled rules, ТЗ 10.67-10.68): scheduled-прогон закрывает
   правила, по которым нет доменных событий (например Margin Guard для КП);
   действия дедуплицируются (issues — fingerprint, задачи/риски — открытая запись
   по (rule_id, entity_id), эскалации — дедуп уведомлений 24ч), поэтому повторные
   прогоны не плодят сущности.

Side-effect импорт app.events.rule_runner — регистрация подписчиков Rules Engine
на доменные события (автозапуск правил, ТЗ 10.57-10.58): воркер импортирует
scheduler, поэтому подписчики зарегистрированы в любом режиме запуска.

Каждая задача изолирована в try/except внутри run_periodic: частичный сбой
не мешает остальным; результат — счётчики обработанных записей (-1 = сбой задачи).
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import db
from app.core.audit import notify
from app.core.db import utcnow
from app.events.subscribers import _users_with_role  # единая адресация по ролям
import app.events.rule_runner  # noqa: F401 — side-effect: подписчики Rules Engine (ТЗ 10.57)
from app.models.ai import AiTask
from app.models.execution import Task
from app.models.finance import ApprovalRequest, Budget, Cost, Issue
from app.models.integrations import Notification
from app.models.projects import Project
from app.models.procurement import SupplierQuote
from app.models.quotes import Quote
from app.models.system import Job
from app.models.tenancy import Organization
from app.services import storage_guard  # noqa: E402 — stdlib-only (SIH-1/G-1)

logger = logging.getLogger("modulcontrol.scheduler")

ZOMBIE_JOB_MINUTES = 15
STALE_AI_MINUTES = 15
DEADLINE_WINDOW_DAYS = 3
DEADLINE_DEDUP_HOURS = 24
APPROVAL_SLA_HOURS = 48  # резервный SLA, когда у заявки нет собственного поля
APPROVAL_NOTIFY_DEDUP_HOURS = 24
DEADLINE_CLOSED_STATUSES = ("RESOLVED", "CLOSED", "ACCEPTED_RISK", "REJECTED")
TASK_OVERDUE_DEDUP_HOURS = 24
# Ежедневный scheduled-прогон правил (ТЗ 10.67-10.68); в памяти — ок для
# одно-процессного воркера: после рестарта просто прогонится раньше, действия дедуплицируются.
RULE_CONTROL_RUN_INTERVAL_HOURS = 24
RULE_CONTROL_RUN_INTERVAL_SECONDS = RULE_CONTROL_RUN_INTERVAL_HOURS * 3600
_last_rule_control_run: float | None = None  # None = ещё не прогонялся → первый тик после старта
DAILY_MAINTENANCE_INTERVAL_SECONDS = 24 * 3600
_last_daily_maintenance: float | None = None  # None = первый тик после старта воркера
PROJECT_TERMINAL_STATUSES = ("COMPLETED", "CANCELLED", "ARCHIVED")
QUOTE_TERMINAL_STATUSES = ("WON", "LOST", "REJECTED", "CANCELLED")
# W2-3 (roadmap C-5): решённые состояния КП поставщика — scheduled-прогон правил
# закупок по ним не нужен (истечение срока актуально только для «живых» КП)
SUPPLIER_QUOTE_RULE_STATUSES = ("REQUESTED", "RECEIVED", "COMPARING")


async def _notify_once(session: AsyncSession, *, user_id: str, organization_id: str,
                       type: str, title: str, message: str | None, severity: str,
                       entity_type: str, entity_id: str, dedup_hours: int) -> bool:
    """Уведомление без дублей: то же (user, type, entity) за последние dedup_hours уже создано — пропустить.

    Планировщик запускается каждые ~60 секунд, без дедупа дедлайны/SLA спамили бы владельца.
    """
    cutoff = utcnow() - timedelta(hours=dedup_hours)
    existing = await session.execute(
        select(Notification.id).where(
            Notification.organization_id == organization_id,
            Notification.user_id == user_id,
            Notification.type == type,
            Notification.entity_id == entity_id,
            Notification.created_at >= cutoff,
        ).limit(1)
    )
    if existing.scalars().first():
        return False
    await notify(session, user_id=user_id, type=type, title=title, message=message,
                 severity=severity, entity_type=entity_type, entity_id=entity_id,
                 organization_id=organization_id)
    return True


# ------------------------------------------------------------------ 1. Zombie jobs

async def revive_zombie_jobs(session: AsyncSession) -> int:
    """Job завис в RUNNING (процесс воркера умер) → обратно в очередь на повтор."""
    cutoff = utcnow() - timedelta(minutes=ZOMBIE_JOB_MINUTES)
    result = await session.execute(
        update(Job)
        .where(Job.status == "RUNNING", Job.started_at.is_not(None), Job.started_at < cutoff)
        .values(status="QUEUED", started_at=None, progress=0)
    )
    await session.commit()
    return result.rowcount or 0


# --------------------------------------------------------------- 2. Stale AI tasks

async def fail_stale_ai_tasks(session: AsyncSession) -> int:
    """AiTask зависла в RUNNING → FAILED с ошибкой таймаута (orchestrator уже умер бы)."""
    cutoff = utcnow() - timedelta(minutes=STALE_AI_MINUTES)
    result = await session.execute(
        update(AiTask)
        .where(AiTask.status == "RUNNING", AiTask.started_at.is_not(None), AiTask.started_at < cutoff)
        .values(status="FAILED", error="Stale task timeout", completed_at=utcnow())
    )
    await session.commit()
    return result.rowcount or 0


# -------------------------------------------------------------- 3. Deadline reminders

async def deadline_reminders(session: AsyncSession) -> int:
    """Открытые Issue с дедлайном в ближайшие N дней (и просроченные) → напоминание владельцу."""
    today = utcnow().date()
    horizon = today + timedelta(days=DEADLINE_WINDOW_DAYS)
    rows = await session.execute(
        select(Issue).where(
            Issue.due_date.is_not(None),
            Issue.due_date <= horizon,
            Issue.status.notin_(list(DEADLINE_CLOSED_STATUSES)),
        )
    )
    created = 0
    for issue in rows.scalars().all():
        if not issue.owner_user_id:
            continue
        days_left = (issue.due_date - today).days
        when = "просрочен" if days_left < 0 else f"через {days_left} дн."
        if await _notify_once(
            session,
            user_id=issue.owner_user_id, organization_id=issue.organization_id,
            type="DEADLINE", severity="WARNING",
            title=f"Дедлайн по issue {issue.number} {when}",
            message=issue.title,
            entity_type="issue", entity_id=issue.id,
            dedup_hours=DEADLINE_DEDUP_HOURS,
        ):
            created += 1
    await session.commit()
    return created


# ------------------------------------------------------------------- 4. Approval SLA

async def _escalation_roles_by_org(session: AsyncSession) -> dict[str, str]:
    """Роль эскалации согласований из настроек организации (ТЗ 10.89: org customization).

    Ключ settings.approval_escalation_role; по умолчанию ADMIN. _users_with_role
    сама делает fallback на ADMIN, если носителей роли нет.
    """
    rows = (await session.execute(select(Organization))).scalars().all()
    return {o.id: str((o.settings or {}).get("approval_escalation_role") or "ADMIN") for o in rows}


def _org_sla_hours(raw) -> float:
    """SLA-часы организации: approval_sla_hours (W2-4); неверное/отсутствующее
    значение → константа APPROVAL_SLA_HOURS (fallback-поведение сохранено)."""
    try:
        hours = float(raw) if raw is not None else None
    except (TypeError, ValueError):
        hours = None
    if hours is None or hours < 0:
        return float(APPROVAL_SLA_HOURS)
    return hours


async def approval_sla_check(session: AsyncSession) -> int:
    """PENDING-согласования с истёкшим SLA → CRITICAL-уведомление роли эскалации (дедуп 24ч).

    W2-4 (C-4, ТЗ 14.95 approval timeout): у заявок есть собственный дедлайн due_at
    (заполняется при создании из org-настройки approval_sla_hours) — эскалация по
    фактическому дедлайну заявки. Legacy-заявки без due_at — по прежнему правилу:
    created_at старше SLA-часов организации (или константы).
    """
    now = utcnow()
    rows = await session.execute(
        select(ApprovalRequest).where(ApprovalRequest.status == "PENDING")
    )
    org_rows = (await session.execute(select(Organization))).scalars().all()
    sla_by_org = {o.id: _org_sla_hours((o.settings or {}).get("approval_sla_hours")) for o in org_rows}
    escalation_roles = await _escalation_roles_by_org(session)
    created = 0
    overdue_hours: dict[str, float] = {}
    for approval in rows.scalars().all():
        if approval.due_at is not None:
            if approval.due_at > now:
                continue
            overdue_hours[approval.id] = max(0.0, (now - approval.due_at).total_seconds() / 3600.0)
        else:
            # legacy (без due_at): прежнее правило — created_at старше SLA организации
            cutoff = now - timedelta(hours=sla_by_org.get(approval.organization_id,
                                                           float(APPROVAL_SLA_HOURS)))
            if approval.created_at >= cutoff:
                continue
            overdue_hours[approval.id] = max(0.0, (now - approval.created_at).total_seconds() / 3600.0)
        escalation = await _users_with_role(
            session, approval.organization_id,
            escalation_roles.get(approval.organization_id, "ADMIN"))
        for admin_id in escalation:
            if await _notify_once(
                session,
                user_id=admin_id, organization_id=approval.organization_id,
                type="APPROVAL", severity="CRITICAL",
                title=f"SLA согласования истёк: {approval.title or approval.approval_type}",
                message=f"Заявка {approval.entity_type} {approval.entity_id} ожидает решения "
                        f"более {overdue_hours[approval.id]:.0f} ч.",
                entity_type="approval_request", entity_id=approval.id,
                dedup_hours=APPROVAL_NOTIFY_DEDUP_HOURS,
            ):
                created += 1
    await session.commit()
    return created


# ------------------------------------------------- 5. Overdue task escalation (10.75)

# W15-A2 (R-10-075, ТЗ 10.75): лестница эскалации по умолчанию. Параметры
# конфигурируются организацией (Organization.settings['task_escalation_ladder'] —
# список ступеней {days, role}); роль "assignee" — ответственный исполнитель.
DEFAULT_TASK_ESCALATION_LADDER: tuple[dict, ...] = (
    {"days": 0, "role": "assignee"},
    {"days": 1, "role": "MANAGER"},
    {"days": 3, "role": "PM"},
    {"days": 5, "role": "DIRECTOR"},
)


def _task_escalation_ladder(org_settings: dict | None) -> list[dict]:
    """Лестница эскалации org (ТЗ 10.75 «параметры конфигурируются»).

    Некорректные ступени (не dict / days не число / отрицательные / пустая роль)
    отбрасываются; пустой/битый итог → безопасный дефолт (лестница не исчезает).
    """
    raw = (org_settings or {}).get("task_escalation_ladder")
    ladder: list[dict] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            try:
                days = int(item.get("days"))
            except (TypeError, ValueError):
                continue
            role = str(item.get("role") or "").strip()
            if not role or days < 0:
                continue
            ladder.append({"days": days, "role": role})
    return ladder or [dict(step) for step in DEFAULT_TASK_ESCALATION_LADDER]


async def overdue_task_escalation(session: AsyncSession) -> int:
    """Просроченные задачи → эскалация по ЛЕСТНИЦЕ организации (ТЗ 10.75).

    W15-A2 (R-10-075): overdue_days задачи определяет текущую ступень —
    уведомления отправляются всем ступеням с days <= overdue_days (тип
    ESCALATION_LADDER_T{индекс ступени}), дедуп 24ч на (task, step) — ступень
    не спамит повторно. Уведомление ответственному на T+0 (ступень days=0,
    role=assignee) сохранено; при отсутствии исполнителя — прежний fallback
    на PM. Новые задачи-эскалации не создаются — только уведомления.
    """
    now = utcnow()
    org_rows = (await session.execute(select(Organization))).scalars().all()
    ladder_by_org = {o.id: _task_escalation_ladder(o.settings) for o in org_rows}
    rows = await session.execute(
        select(Task).where(
            Task.due_date.is_not(None),
            Task.due_date < now,
            Task.status.notin_(["DONE", "CANCELLED"]),
        )
    )
    created = 0
    for task in rows.scalars().all():
        overdue_days = max(0, (now - task.due_date).days)
        ladder = ladder_by_org.get(task.organization_id) or _task_escalation_ladder(None)
        for step_idx, step in enumerate(ladder):
            if step["days"] > overdue_days:
                break  # ступени отсортированы по дням — дальние ещё не наступили
            if str(step["role"]).lower() == "assignee":
                recipients = [task.assignee_id] if task.assignee_id else \
                    await _users_with_role(session, task.organization_id, "PM")
            else:
                recipients = await _users_with_role(session, task.organization_id, step["role"])
            for user_id in recipients:
                if not user_id:
                    continue
                if await _notify_once(
                    session,
                    user_id=user_id, organization_id=task.organization_id,
                    type=f"ESCALATION_LADDER_T{step_idx}",
                    severity="WARNING" if step_idx == 0 else "CRITICAL",
                    title=f"Задача просрочена на {overdue_days} дн. (ступень T+{step['days']}): "
                          f"{task.title}",
                    message=f"Эскалация просроченной задачи по лестнице (ТЗ 10.75): "
                            f"(ступень T+{step['days']}, роль {step['role']}). "
                            f"Требуется исполнение или перенос срока.",
                    entity_type="task", entity_id=task.id,
                    dedup_hours=TASK_OVERDUE_DEDUP_HOURS,
                ):
                    created += 1
    await session.commit()
    return created


# ------------------------------------------------- 5b. Issue age escalation (MASTER SPEC S5)

# Порог эскалации открытой проблемы по возрасту, дней (новый промпт §11, ТЗ 43 ч.2):
# чем серьёзнее проблема, тем раньше она эскалируется.
ISSUE_AGE_ESCALATION_DAYS = {"CRITICAL": 2, "HIGH": 5, "MEDIUM": 10, "LOW": 20}
ISSUE_AGE_ESCALATION_DEDUP_HOURS = 24
# открытые статусы проблемы (эскалируются только не-терминальные и не-решённые)
ISSUE_AGE_OPEN_STATUSES = ("NEW", "UNDER_REVIEW", "CONFIRMED", "IN_PROGRESS")


async def issue_age_escalation(session: AsyncSession) -> int:
    """Эскалация открытых проблем по возрасту и серьёзности (новый промпт §11).

    Открытая проблема старше порога своей критичности (ISSUE_AGE_ESCALATION_DAYS):
      - CRITICAL-уведомление владельцу проблемы + всем PM организации (дедуп 24ч);
      - ESCALATION-задача по проблеме (Task source=ESCALATION, issue_id) — одна
        открытая задача на проблему (дедуп: существующая NEW/IN_PROGRESS);
    первичная семантика проблемы не меняется (эскалация не закрывает и не
    разрешает проблему, только поднимает видимость).
    """
    now = utcnow()
    rows = await session.execute(
        select(Issue).where(Issue.status.in_(ISSUE_AGE_OPEN_STATUSES)))
    notified = 0
    for issue in rows.scalars().all():
        threshold_days = ISSUE_AGE_ESCALATION_DAYS.get(issue.severity, 20)
        created_at = issue.created_at
        if created_at is None:
            continue
        if created_at.tzinfo is not None:  # защита от aware/naive-смешения (imports)
            created_at = created_at.replace(tzinfo=None)
        age_days = (now - created_at).days
        if age_days < threshold_days:
            continue
        recipients: list[str | None] = [issue.owner_user_id]
        recipients.extend(await _users_with_role(session, issue.organization_id, "PM"))
        for user_id in recipients:
            if not user_id:
                continue
            if await _notify_once(
                session,
                user_id=user_id, organization_id=issue.organization_id,
                type="ESCALATION", severity="CRITICAL" if issue.severity == "CRITICAL" else "WARNING",
                title=f"Проблема {issue.number} не решена {age_days} дн. ({issue.severity})",
                message=f"Эскалация по возрасту: порог {threshold_days} дн. для {issue.severity}. "
                        f"{issue.title}",
                entity_type="issue", entity_id=issue.id,
                dedup_hours=ISSUE_AGE_ESCALATION_DEDUP_HOURS,
            ):
                notified += 1
        # ESCALATION-задача: одна открытая на проблему (дедуп по issue+source)
        open_task = (await session.execute(
            select(Task).where(
                Task.organization_id == issue.organization_id,
                Task.issue_id == issue.id,
                Task.source_type == "ESCALATION",
                Task.status.in_(["NEW", "IN_PROGRESS"]),
            ).limit(1))).scalars().first()
        if open_task is None:
            session.add(Task(
                organization_id=issue.organization_id,
                project_id=issue.project_id,
                issue_id=issue.id,
                title=f"Эскалация: проблема {issue.number} открыта {age_days} дн.",
                description=f"Порог {threshold_days} дн. для критичности {issue.severity}. "
                            f"Требуется решение или принятие риска.",
                status="NEW",
                priority="HIGH" if issue.severity in ("CRITICAL", "HIGH") else "NORMAL",
                source_type="ESCALATION",
                source_id=issue.id,
                assignee_id=issue.owner_user_id,
            ))
    await session.commit()
    return notified


# -------------------------------------------- 6. Scheduled rules control run (10.67-10.68)

async def rule_control_run(session: AsyncSession) -> int:
    """Ежедневный прогон правил по активным PROJECT и открытым QUOTE (ТЗ 10.67-10.68).

    По событиям правила исполняются мгновенно (app/events/rule_runner.py), но у
    QUOTE/PROJECT нет полного покрытия событиями (PATCH КП не эмитит QUOTE_UPDATED);
    scheduled-прогон гарантирует, что Margin Guard и deadline/budget-правила
    сработают не позднее суток. Повторы безопасны: действия дедуплицируются.
    """
    global _last_rule_control_run
    now_mono = time.monotonic()
    if _last_rule_control_run is not None and \
            now_mono - _last_rule_control_run < RULE_CONTROL_RUN_INTERVAL_SECONDS:
        return 0
    _last_rule_control_run = now_mono

    from app.services.rule_engine import run_rules_for_entity

    matched_total = 0
    project_rows = (await session.execute(
        select(Project).where(Project.status.notin_(list(PROJECT_TERMINAL_STATUSES))))).scalars().all()
    quote_rows = (await session.execute(
        select(Quote).where(Quote.status.notin_(list(QUOTE_TERMINAL_STATUSES))))).scalars().all()
    # W2-3 (roadmap C-5): КП поставщика — истечение срока действия должно
    # срабатывать не позднее суток (ТЗ 10.67-10.68), даже без событий PATCH
    sq_rows = (await session.execute(
        select(SupplierQuote).where(SupplierQuote.status.in_(SUPPLIER_QUOTE_RULE_STATUSES)))).scalars().all()
    by_org: dict[str, list] = {}
    for row in project_rows:
        by_org.setdefault(("project", row.organization_id), []).append(row.id)
    for row in quote_rows:
        by_org.setdefault(("quote", row.organization_id), []).append(row.id)
    for row in sq_rows:
        by_org.setdefault(("supplier_quote", row.organization_id), []).append(row.id)
    for (et, org_id), entity_ids in by_org.items():
        token = db.current_organization_id.set(org_id)  # tenant guard на время прогона
        try:
            for entity_id in entity_ids:
                try:
                    outcomes = await run_rules_for_entity(
                        session, org_id, et, entity_id, trigger="SCHEDULED")
                    matched_total += sum(1 for o in outcomes if o["matched"])
                    # P1.6: коммит по каждой сущности — длинная write-транзакция на всю
                    # org держала SQLite write-lock секундами (HTTP-записи голодали →
                    # «database is locked» > busy_timeout 15s). Короткие транзакции.
                    await session.commit()
                except Exception:
                    await session.rollback()  # P1.6: сбой одной сущности/org не травит следующие
                    logger.exception("rule_control_entity_failed",
                                     extra={"props": {"entity_type": et, "entity_id": entity_id}})
        finally:
            db.current_organization_id.reset(token)
    return matched_total


# ------------------------------------------- 7. Daily maintenance: backup/retention/offsite/logs (P1-10)

async def _record_maintenance_status(session: AsyncSession | None, status: str,
                                     error: str | None = None,
                                     extra: dict | None = None) -> None:
    """G-1 (15.10.2026): persistent-статус обслуживания в system_status['maintenance'].

    Отказ обслуживания (в т.ч. REFUSED_NO_LIVE_PERMISSION — отсутствие разрешения
    live storage) НЕ является тихим пропуском: статус виден в /health и в БД до
    следующего успешного прогона. Запись best-effort: собственный сбой записи
    логируется и НЕ маскирует исходную ошибку обслуживания.
    PERSISTENCE R2 (Этап 3): extra добавляет детали (offsite/kit-статусы) —
    полный kit ≠ DB-only backup, статусы раздельны.
    """
    if session is None:
        return
    try:
        from app.models.system import SystemStatus

        payload: dict = {"status": status, "checked_at": utcnow().isoformat()}
        if error:
            payload["error"] = error[:300]
        if extra:
            payload.update(extra)
        await session.merge(SystemStatus(key="maintenance", value=payload))
        await session.commit()
    except Exception:  # noqa: BLE001 — best-effort, не маскирует исходную ошибку
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001
            pass
        logger.exception("maintenance_status_record_failed",
                         extra={"props": {"status": status}})


def daily_maintenance():
    """P1-10: wrapper ежедневного обслуживания (вызывается из run_periodic через адаптер ниже)."""
    from app.services import maintenance_service

    return maintenance_service.run_daily_maintenance()


_DAILY_MAINTENANCE_LOCK = False


async def daily_maintenance_scheduled(session: AsyncSession | None = None) -> int:
    """Ежедневная задача воркера (P1-10): раз в сутки; возвращает 1/0 (контракт run_periodic).

    Первый тик после старта воркера гарантирует свежий бэкап сразу после развёртывания;
    далее — не чаще DAILY_MAINTENANCE_INTERVAL_SECONDS. Сбой изолируется run_periodic.
    """
    global _last_daily_maintenance, _DAILY_MAINTENANCE_LOCK
    # W17-FINAL S5: изолированные тестовые контуры отключают ЗАПЛАНИРОВАННОЕ
    # обслуживание (first-tick full backup сталкивается со стартовым outbox на
    # tempdir-SQLite). Явные вызовы через API не затрагиваются.
    from app.core.config import settings as _settings
    if getattr(_settings, "maintenance_scheduler_disabled", False):
        return 0
    now = time.monotonic()
    if _last_daily_maintenance is not None and \
            now - _last_daily_maintenance < DAILY_MAINTENANCE_INTERVAL_SECONDS:
        return 0
    if _DAILY_MAINTENANCE_LOCK:
        return 0
    _DAILY_MAINTENANCE_LOCK = True
    try:
        try:
            # PERSISTENCE R2 (Этап 3 §5.2): тяжёлая синхронная работа (full backup +
            # offsite + полный recovery-kit, минуты) выполняется ВНЕ event loop —
            # asyncio.to_thread; HTTP-запросы и воркер-цикл не блокируются.
            result = await asyncio.to_thread(daily_maintenance)
        except storage_guard.StorageIsolationViolation as exc:
            # G-1: отказ обслуживания из-за отсутствия разрешения live storage —
            # persistent REFUSED_NO_LIVE_PERMISSION + re-raise (traceback каждый
            # тик в run_periodic). _last_daily_maintenance НЕ обновляется — ретрай
            # при следующем тике; ложного статуса успеха нет.
            await _record_maintenance_status(session, "REFUSED_NO_LIVE_PERMISSION",
                                             f"{type(exc).__name__}: {exc}")
            raise
        except Exception as exc:  # noqa: BLE001 — прочий сбой обслуживания
            await _record_maintenance_status(session, "FAILED",
                                             f"{type(exc).__name__}: {exc}")
            raise
        _last_daily_maintenance = now  # только при успехе (G-1)
        auto_kit = result.get("auto_kit") or {}
        await _record_maintenance_status(session, "OK", extra={
            "backup_file": result.get("backup", {}).get("file"),
            "backup_integrity": result.get("backup", {}).get("integrity"),
            "offsite": result.get("offsite", {}).get("copied"),
            "offsite_status": result.get("offsite", {}).get("status"),
            "auto_kit_status": auto_kit.get("status"),
            "auto_kit_dir": auto_kit.get("kit_dir"),
            "auto_kit_reason": auto_kit.get("reason"),
            "logs_rotated": result.get("logs", {}).get("rotated")})
        # W14 Block F (R-09-095, ТЗ 9.103): org-level retention-политика —
        # mark-and-purge по whitelist (notifications/webhook_deliveries/
        # outbox PROCESSED/jobs COMPLETED); финансы/аудит не затрагиваются.
        # СВОЯ сессия (не общая scheduler-сессия — purge делает commit);
        # сбой изолируется, обслуживание не «падает» из-за ретенции.
        try:
            from app.services import retention_policy_service

            purge_stats = await retention_policy_service.purge_by_policy()
            logger.info("retention_policy_purged", extra={"props": purge_stats})
        except Exception:  # noqa: BLE001 — ретенция не ломает maintenance
            logger.exception("retention_policy_purge_failed")
        logger.info("daily_maintenance_done", extra={"props": {
            "backup": result.get("backup", {}).get("file"),
            "integrity": result.get("backup", {}).get("integrity"),
            "offsite": result.get("offsite", {}).get("copied"),
            "offsite_status": result.get("offsite", {}).get("status"),
            "auto_kit_status": auto_kit.get("status"),
            "logs_rotated": result.get("logs", {}).get("rotated")}})
        return 1
    finally:
        _DAILY_MAINTENANCE_LOCK = False


# ----------------------------------------------------------------------- Entry point

# ---------------------------------------------------------------------------
# MASTER SPEC W8: инбокс (обработка внешних событий) и авто-синхронизация
# интеграций по расписанию (ТЗ 8 ч.1 — Email/CRM/ERP; 12.86 — свежесть данных).
async def inbox_process(session: AsyncSession) -> int:
    """PENDING inbox_events → бизнес-эффект (письма/лиды), батч за тик.

    Одна транзакция на событие внутри process_pending_inbox; FAILED получает
    точную причину (inbox_events.error). Возвращает число обработанных.
    """
    from app.services.inbox_service import process_pending_inbox

    result = await process_pending_inbox(session, batch_size=50)
    return result["processed"] + result["failed"]


async def integration_auto_sync(session: AsyncSession) -> int:
    """Интеграции с auto_sync_minutes: stale-данные → Job integration.sync.

    Дедуп: idempotency_key с минутным бакетом — один запуск на интервал;
    ручной sync остаётся доступным; ошибки коннектора не рушат планировщик
    (Job выполняет handler с честным IntegrationEvent FAILED).
    """
    from app.core import jobs
    from app.core.db import utcnow
    from app.models.integrations import Integration

    # без фильтра статуса: никогда не синхронизировавшаяся интеграция имеет
    # исходный DISCONNECTED — её тоже нужно опрашивать (иначе catch-22)
    rows = (await session.execute(select(Integration).where(
        Integration.auto_sync_minutes.isnot(None)))).scalars().all()
    now = utcnow()
    enqueued = 0
    for integ in rows:
        interval = max(5, int(integ.auto_sync_minutes or 0))
        stale = (integ.last_sync_at is None
                 or (now - integ.last_sync_at).total_seconds() >= interval * 60)
        if not stale:
            continue
        bucket = int(now.timestamp()) // (interval * 60)
        await jobs.enqueue(
            session, job_type="integration.sync", queue="default",
            payload={"integration_id": integ.id},
            organization_id=integ.organization_id,
            idempotency_key=f"integration.sync:{integ.id}:{bucket}")
        enqueued += 1
    await session.commit()
    return enqueued


# ---------------------------------------------------------------------------
# W15-A2 (R-10-076/077/078, ТЗ 10.77-10.78): SLA Engine — скан нарушений
# (ClarificationRequest/procurement без КП/открытые issues/approvals) с единым
# файрингом Issue+ESCALATION+NOTIFICATION. Безопасный дефолт: SLA выключен,
# пока организация явно не включит его в settings['sla'] → 0 действий.
async def sla_scan(session: AsyncSession) -> int:
    """SLA-скан по всем организациям; возвращает число нарушений с файрингом."""
    from app.services.sla_service import run_sla_scan_all

    return await run_sla_scan_all(session)


# ----------------------- 6c. Budget overrun watchdog (Wave-3 D4, W17-FINAL S5)

async def budget_overrun_watchdog(session: AsyncSession) -> int:
    """Превышение бюджета → BUDGET_EXCEEDED руководителю проекта (воркер, дедуп).

    Wave-3 D4 (восстановлено W17-FINAL S5): проект с ACTIVE-бюджетом, где
    фактические затраты (Cost ACTUAL, MANUAL+производные) превысили
    planned_cost базиса, уведомляет project_manager_id (fallback OWNER) ОДИН раз
    на (org, project) за дедуп-окно (_notify_once). Честная лёгкая проверка
    по агрегатам Cost — канонический current_cost в контуре не пересчитывается
    (полный канон — в /projects/{id}/finance-summary и Margin Guard правилах).
    """
    budgets = (await session.execute(
        select(Budget).where(Budget.status == "ACTIVE"))).scalars().all()
    created = 0
    if not budgets:
        return 0
    for b in budgets:
        planned = float(b.planned_cost or 0)
        if planned <= 0:
            continue
        from sqlalchemy import func as _func

        actual = (await session.execute(
            select(_func.coalesce(_func.sum(Cost.amount), 0.0)).where(
                Cost.project_id == b.project_id,
                Cost.status == "ACTUAL"))).scalar() or 0.0
        if float(actual) <= planned:
            continue
        proj = (await session.execute(
            select(Project).where(Project.id == b.project_id))).scalars().first()
        if proj is None:
            continue
        recipients: list[str | None] = [proj.project_manager_id]
        if not recipients[0]:
            recipients = await _users_with_role(session, proj.organization_id, "OWNER")
        overrun_pct = round((float(actual) - planned) / planned * 100, 1)
        for user_id in recipients:
            if not user_id:
                continue
            if await _notify_once(
                session,
                user_id=user_id, organization_id=proj.organization_id,
                type="BUDGET_EXCEEDED",
                severity="CRITICAL",
                title=f"Превышение бюджета проекта {proj.number}: "
                      f"{float(actual):,.0f} при плане {planned:,.0f} (+{overrun_pct}%)",
                message="Фактические затраты проекта превысили плановую стоимость "
                        "активного бюджета. Требуется проверка обязательств и "
                        "корректировка плана.",
                entity_type="project", entity_id=proj.id,
                dedup_hours=24,
            ):
                created += 1
    await session.commit()
    return created


async def run_periodic(session: AsyncSession) -> dict:
    """Выполнить все периодические задачи; вернуть счётчики по каждой."""
    results: dict[str, int] = {
        "zombie_jobs": 0,
        "deadline_reminders": 0,
        "stale_ai_tasks": 0,
        "approval_sla": 0,
        "overdue_tasks": 0,
        "issue_age_escalation": 0,
        "sla_scan": 0,
        "budget_overrun_watchdog": 0,
        "rule_control_run": 0,
        "daily_maintenance": 0,
        "disk_check": 0,
        "synthetic_monitoring": 0,
    }
    # P1.6-2: heartbeat планировщика (system_status['scheduler']) — /health видит живость
    try:
        from app.workers.runner import write_beat

        await write_beat("scheduler")
    except Exception:
        logger.exception("scheduler_heartbeat_failed")
    tasks = (
        ("zombie_jobs", revive_zombie_jobs),
        ("stale_ai_tasks", fail_stale_ai_tasks),
        ("deadline_reminders", deadline_reminders),
        ("approval_sla", approval_sla_check),
        ("overdue_tasks", overdue_task_escalation),
        ("issue_age_escalation", issue_age_escalation),
        ("sla_scan", sla_scan),
        ("inbox_process", inbox_process),
        ("integration_auto_sync", integration_auto_sync),
        ("budget_overrun_watchdog", budget_overrun_watchdog),
        ("rule_control_run", rule_control_run),
        ("daily_maintenance", daily_maintenance_scheduled),
        ("synthetic_monitoring", synthetic_monitoring),
    )
    for name, fn in tasks:
        try:
            results[name] = await fn(session)
        except Exception:
            logger.exception("periodic_task_failed", extra={"props": {"task": name}})
            results[name] = -1  # -1 = задача упала, остальные продолжили работу
    # P1.6-5: disk check каждый тик (~60с) — заранее сигнализировать о заполнении диска
    try:
        from app.services import storage_monitor

        await session.rollback()  # предыдущая задача могла оставить сессию в failed-flush
        disk = await storage_monitor.check_and_record()
        # 0 = OK (тихо), 1 = порог пересечён (уровень записан в system_status), -1 = сбой замера
        results["disk_check"] = 0 if disk["level"] == "OK" else 1
        results["disk_level"] = disk["level"]
        notified = await storage_monitor.notify_threshold(session)
        if notified:
            results["disk_notifications"] = notified
    except Exception:
        logger.exception("disk_check_failed")
        results["disk_check"] = -1
    if any(count for count in results.values()):
        logger.info("periodic_tasks_done", extra={"props": dict(results)})
    return results


# ---------------------------------------------------------------------------
# W14 Block H: synthetic monitoring (ТЗ 14.76, R-14-065)
# ---------------------------------------------------------------------------

async def synthetic_monitoring(session: AsyncSession) -> int:
    """Внутренний smoke-пробник: DB/auth/read-only/queue раз в SYNTHETIC_EVERY_MINUTES.

    Честно: in-process проверки (не HTTP-вызов самого себя — процесс один);
    результат — system_status['synthetic_monitoring'] (last + история до 20).
    Гейт по времени — в самом system_status (кросс-процессно).
    """
    from datetime import datetime, timedelta
    from datetime import timezone as _tz

    from sqlalchemy import select

    from app.core import observability as obs
    from app.models.system import SystemStatus

    row = (await session.execute(
        select(SystemStatus).where(SystemStatus.key == obs.SYNTHETIC_KEY))).scalars().first()
    last_at = ((row.value or {}).get("last") or {}).get("at") if row else None
    if last_at:
        try:
            last_dt = datetime.fromisoformat(str(last_at).replace("Z", "+00:00"))
            if datetime.now(_tz.utc) - last_dt < timedelta(minutes=obs.SYNTHETIC_EVERY_MINUTES):
                return 0
        except ValueError:
            pass
    await session.rollback()  # предыдущая задача могла оставить сессию dirty
    probe = await obs.run_synthetic_probe(session)
    return 1 if probe.get("ok") else -1
