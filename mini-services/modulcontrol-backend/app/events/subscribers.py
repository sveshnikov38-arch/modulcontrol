"""Подписчики доменных событий → in-app уведомления (ТЗ 24 ч.1, Part 8 §16-20, 5.61-5.62).

События пишутся в outbox в бизнес-транзакции операции (app.core.audit.emit_event),
воркер доставляет их через app.core.events.process_outbox и вызывает хендлеры,
зарегистрированные здесь декоратором @events.on(...) на этапе импорта модуля
(side-effect; импорт — в app.workers.runner, работает и in-process, и для
`python -m app.workers.runner`).

Гарантии:
- доставка at-least-once (повторы outbox, ТЗ 14.41-14.42);
- хендлер НЕ должен ломать разгребание outbox: каждое тело обёрнуто в try/except
  с logger.exception — ошибка подписчика не роняет обработку пачки;
- хендлеры не коммитят — process_outbox коммитит после обработки
  (session.flush для получения id допустим, здесь не требуется).
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import events
from app.core.audit import notify
from app.models.commercial import Client
from app.models.finance import Issue
from app.models.projects import Contract, Project
from app.models.procurement import ProcurementRequest, PurchaseOrder

logger = logging.getLogger("modulcontrol.events.subscribers")

# Канонические коды ролей — app/core/permissions.py SYSTEM_ROLES (+ алиасы из ТЗ/задачи).
ROLE_ALIASES: dict[str, str] = {
    "ADMIN": "ADMIN",
    "OWNER": "OWNER",
    "PM": "PROJECT_MANAGER",
    "PROJECT_MANAGER": "PROJECT_MANAGER",
    "COMMERCIAL": "COMMERCIAL_MANAGER",
    "COMMERCIAL_MANAGER": "COMMERCIAL_MANAGER",
    "SALES": "SALES_MANAGER",
    "SALES_MANAGER": "SALES_MANAGER",
    "PROCUREMENT": "PROCUREMENT_MANAGER",
    "PROCUREMENT_MANAGER": "PROCUREMENT_MANAGER",
    "FINANCE": "FINANCIAL_MANAGER",
    "FINANCIAL_MANAGER": "FINANCIAL_MANAGER",
    "ENGINEER": "ENGINEER",
    "WAREHOUSE": "WAREHOUSE_MANAGER",
    "WAREHOUSE_MANAGER": "WAREHOUSE_MANAGER",
}


async def _users_with_role(session: AsyncSession, organization_id: str, *role_codes: str) -> list[str]:
    """id активных пользователей организации с любой из указанных ролей.

    Если по указанным ролям никого не найдено — fallback на всех ADMIN (ТЗ 6.42:
    критичные уведомления не должны «исчезать в никуда»).
    """
    from app.models.tenancy import Role, User, UserRole

    codes = {ROLE_ALIASES.get(code.upper(), code.upper()) for code in role_codes}
    rows = await session.execute(
        select(User.id)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(UserRole.organization_id == organization_id, Role.name.in_(codes), User.status == "ACTIVE")
        .distinct()
    )
    user_ids = [row[0] for row in rows.all()]
    if not user_ids and "ADMIN" not in codes:
        user_ids = await _users_with_role(session, organization_id, "ADMIN")
    return user_ids


async def _load(session: AsyncSession, model, organization_id: str, entity_id: str | None):
    """Загрузить сущность события в рамках организации (или None)."""
    if not entity_id:
        return None
    rows = await session.execute(
        select(model).where(model.id == entity_id, model.organization_id == organization_id)
    )
    return rows.scalars().first()


async def _notify_many(session: AsyncSession, user_ids: list[str], **kwargs) -> int:
    """Разослать уведомления списку пользователей без дублей; сбой одного не мешает остальным."""
    sent = 0
    for user_id in dict.fromkeys(uid for uid in user_ids if uid):
        try:
            await notify(session, user_id=user_id, **kwargs)
            sent += 1
        except Exception:
            logger.exception("notify_failed",
                             extra={"props": {"user_id": user_id, "type": kwargs.get("type")}})
    return sent


# ---------------------------------------------------------------------- Issues

@events.on("ISSUE_CREATED")
async def on_issue_created(session: AsyncSession, organization_id, event_type, entity_type, entity_id, payload) -> None:
    """Issue → владельцу issue и PM проекта; CRITICAL → type CRITICAL_ISSUE (ТЗ 6.42, 13 ч.1).

    Событие также эмитится AI-раннером с entity_type="contract" (отклонения по договору) —
    в этом случае адресуем по роли PM.
    """
    try:
        payload = payload or {}
        issue = await _load(session, Issue, organization_id, entity_id) if entity_type == "issue" else None
        severity = payload.get("severity") or (issue.severity if issue else "MEDIUM")
        title = payload.get("title") or (issue.title if issue else "Обнаружено расхождение")

        recipients: list[str] = []
        if issue:
            if issue.owner_user_id:
                recipients.append(issue.owner_user_id)
            if issue.project_id:
                project = await _load(session, Project, organization_id, issue.project_id)
                if project and project.project_manager_id:
                    recipients.append(project.project_manager_id)
        if not recipients:
            recipients = await _users_with_role(session, organization_id, "PM")

        await _notify_many(
            session, recipients,
            type="CRITICAL_ISSUE" if severity == "CRITICAL" else "ISSUE",
            severity="CRITICAL" if severity in ("CRITICAL", "HIGH") else "WARNING",
            title=f"[{severity}] {title}",
            message=payload.get("description") or (issue.description if issue else None),
            entity_type="issue", entity_id=entity_id, organization_id=organization_id,
        )
    except Exception:
        logger.exception("subscriber_failed",
                         extra={"props": {"event": event_type, "entity_id": entity_id}})


# -------------------------------------------------------------------- Projects

@events.on("PROJECT_CREATED")
async def on_project_created(session: AsyncSession, organization_id, event_type, entity_type, entity_id, payload) -> None:
    """Новый проект → PM проекта (если назначен) и пользователям с ролями ADMIN/PM."""
    try:
        payload = payload or {}
        project = await _load(session, Project, organization_id, entity_id)
        number = (project.number if project else payload.get("number")) or ""
        name = (project.name if project else payload.get("name")) or ""
        label = f"{number}: {name}".strip(": ") or entity_id

        recipients = []
        if project and project.project_manager_id:
            recipients.append(project.project_manager_id)
        recipients += await _users_with_role(session, organization_id, "ADMIN", "PM")

        await _notify_many(
            session, recipients,
            type="PROJECT", severity="INFO",
            title=f"Создан проект {label}",
            message="Новый проект заведён в системе. Запланируйте спецификацию и базовый план.",
            entity_type="project", entity_id=entity_id, organization_id=organization_id,
        )
    except Exception:
        logger.exception("subscriber_failed",
                         extra={"props": {"event": event_type, "entity_id": entity_id}})


# -------------------------------------------------------------------- Contracts

@events.on("CONTRACT_CREATED")
async def on_contract_created(session: AsyncSession, organization_id, event_type, entity_type, entity_id, payload) -> None:
    """Новый договор → FINANCE-пользователям (финансовый контроль, ТЗ 20 ч.2)."""
    try:
        payload = payload or {}
        contract = await _load(session, Contract, organization_id, entity_id)
        number = (contract.number if contract else payload.get("number")) or ""
        name = (contract.name if contract else payload.get("name")) or ""
        value = contract.contract_value if contract else payload.get("contract_value")
        amount = f" на сумму {float(value):,.0f}".replace(",", " ") if value else ""

        recipients = await _users_with_role(session, organization_id, "FINANCE")
        await _notify_many(
            session, recipients,
            type="CONTRACT", severity="INFO",
            title=f"Новый договор {number}".strip(),
            message=f"«{name}»{amount} создан и ожидает финансового контроля.",
            entity_type="contract", entity_id=entity_id, organization_id=organization_id,
        )
    except Exception:
        logger.exception("subscriber_failed",
                         extra={"props": {"event": event_type, "entity_id": entity_id}})


# ------------------------------------------------------------------- Purchasing

@events.on("PURCHASE_REQUEST_CREATED", "PURCHASE_ORDER_CREATED")
async def on_purchase_created(session: AsyncSession, organization_id, event_type, entity_type, entity_id, payload) -> None:
    """Заявка на закупку / заказ → PROCUREMENT-пользователям."""
    try:
        payload = payload or {}
        is_request = event_type == "PURCHASE_REQUEST_CREATED"
        model = ProcurementRequest if is_request else PurchaseOrder
        entity = await _load(session, model, organization_id, entity_id)
        number = (entity.number if entity else payload.get("number")) or ""

        if is_request:
            title = f"Новая заявка на закупку {number}".strip()
            message = "Требуется обработать заявку: подобрать поставщиков и оформить заказ."
            severity = "ACTION"
            entity_type_out = "procurement_request"
        else:
            title = f"Создан заказ на закупку {number}".strip()
            message = "Заказ размещён. Отслеживайте подтверждение поставщика и поставку."
            severity = "INFO"
            entity_type_out = "purchase_order"

        recipients = await _users_with_role(session, organization_id, "PROCUREMENT")
        await _notify_many(
            session, recipients,
            type="PROCUREMENT", severity=severity, title=title, message=message,
            entity_type=entity_type_out, entity_id=entity_id, organization_id=organization_id,
        )
    except Exception:
        logger.exception("subscriber_failed",
                         extra={"props": {"event": event_type, "entity_id": entity_id}})


# --------------------------------------------------------------------- Clients

@events.on("CLIENT_CREATED")
async def on_client_created(session: AsyncSession, organization_id, event_type, entity_type, entity_id, payload) -> None:
    """Новый клиент → COMMERCIAL-пользователям (в стиле NEW_RFQ: контур коммерции)."""
    try:
        payload = payload or {}
        client = await _load(session, Client, organization_id, entity_id)
        name = (client.name if client else payload.get("name")) or "Клиент"

        recipients = await _users_with_role(session, organization_id, "COMMERCIAL")
        await _notify_many(
            session, recipients,
            type="NEW_RFQ", severity="INFO",
            title=f"Новый клиент: {name}",
            message="Карточка клиента создана. Проверьте данные и заведите лид/RFQ при необходимости.",
            entity_type="client", entity_id=entity_id, organization_id=organization_id,
        )
    except Exception:
        logger.exception("subscriber_failed",
                         extra={"props": {"event": event_type, "entity_id": entity_id}})


# ------------------------------------------------------------------ Approvals

@events.on("APPROVAL_REQUESTED", "APPROVAL_DECIDED")
async def on_approval(session: AsyncSession, organization_id, event_type, entity_type, entity_id, payload) -> None:
    """Согласования → аппруверам (type APPROVAL).

    Сейчас событие нигде не эмитится (проверено grep по emit_event) — подписчик
    зарегистрирован проактивно: заработает без правок при появлении
    emit_event(event_type="APPROVAL_REQUESTED"/"APPROVAL_DECIDED", ...).
    payload может содержать approver_ids — иначе адресуем FINANCE + ADMIN.
    """
    try:
        payload = payload or {}
        requested = event_type == "APPROVAL_REQUESTED"
        # W1-3/GAP-035: REQUESTED адресуется фактическим согласующим
        # (approver_ids из payload), DECIDED — подателю (requester_ids);
        # fallback — прежние роли (FINANCE/ADMIN)
        explicit = [uid for uid in (payload.get("approver_ids") or payload.get("requester_ids") or []) if uid]
        recipients = explicit or await _users_with_role(session, organization_id, "FINANCE", "ADMIN")

        if requested:
            title = f"Требуется согласование: {payload.get('title') or entity_type}"
            message = payload.get("reason") or "Заявка ожидает вашего решения."
            severity = "ACTION"
        else:
            title = f"Согласование завершено: {payload.get('title') or entity_type}"
            message = f"Решение: {payload.get('decision') or payload.get('status') or '—'}"
            severity = "INFO"

        await _notify_many(
            session, recipients,
            type="APPROVAL", severity=severity, title=title, message=message,
            entity_type=entity_type, entity_id=entity_id, organization_id=organization_id,
        )
    except Exception:
        logger.exception("subscriber_failed",
                         extra={"props": {"event": event_type, "entity_id": entity_id}})


# ------------------------------------------------------------ System / worker

@events.on("JOB_FAILED")
async def on_job_failed(session: AsyncSession, organization_id, event_type, entity_type, entity_id, payload) -> None:
    """Технический алерт ADMIN-пользователям: фоновая задача исчерпала повторы (ТЗ 10.65, 14.40).

    Событие эмитится из app.core.jobs.fail() при финальном статусе FAILED.
    """
    try:
        payload = payload or {}
        job_type = payload.get("job_type") or "unknown"
        recipients = await _users_with_role(session, organization_id, "ADMIN")
        await _notify_many(
            session, recipients,
            type="SYSTEM_ALERT", severity="CRITICAL",
            title=f"Фоновая задача провалена: {job_type}",
            message=str(payload.get("error") or "Исчерпаны попытки выполнения задачи")[:500],
            entity_type="job", entity_id=entity_id, organization_id=organization_id,
        )
    except Exception:
        logger.exception("subscriber_failed",
                         extra={"props": {"event": event_type, "entity_id": entity_id}})

# GAP-016: событийный пересчёт потребности — подписчик outbox-событий приёмки/закупки
# (регистрация side-effect импортом; хендлер в app/events/demand_recalc.py).
from app.events import demand_recalc  # noqa: F401,E402
# GAP-001/C-1: повторный RFQ-анализ после ответа на уточнение (ТЗ 10.23).
from app.events import rfq_qualification  # noqa: F401,E402


# ============================================================ MASTER SPEC S6 (группа H)
# Доменные события, которые раньше только записывались в аудит/outbox без
# подписчиков-исполнителей (новый промпт §12: «надёжное прохождение события от
# совершённого действия до связанных обработчиков и уведомлений»).

@events.on("SPECIFICATION_APPROVED")
async def on_specification_approved(session: AsyncSession, organization_id, event_type, entity_type, entity_id, payload) -> None:
    """Утверждена версия спецификации → PM проекта (и ADMIN): изменение согласованного состава."""
    try:
        payload = payload or {}
        from app.models.projects import Specification

        spec = await _load(session, Specification, organization_id, entity_id)
        project_id = spec.project_id if spec else payload.get("project_id")
        project = await _load(session, Project, organization_id, project_id)
        recipients = []
        if project and project.project_manager_id:
            recipients.append(project.project_manager_id)
        recipients += await _users_with_role(session, organization_id, "ADMIN")
        version = payload.get("version") or "?"
        await _notify_many(
            session, recipients,
            type="SPECIFICATION", severity="INFO",
            title=f"Спецификация утверждена (v{version})" + (f" — {project.name}" if project else ""),
            message=("Новая текущая версия спецификации проекта. Проверьте потребность, "
                     "закупку и базовый план." + (f" Источник: {payload.get('source') or 'ручное утверждение'}."
                     if payload.get("source") else "")),
            entity_type="specification", entity_id=entity_id, organization_id=organization_id,
        )
    except Exception:
        logger.exception("subscriber_failed",
                         extra={"props": {"event": event_type, "entity_id": entity_id}})


@events.on("BASELINE_APPROVED")
async def on_baseline_approved(session: AsyncSession, organization_id, event_type, entity_type, entity_id, payload) -> None:
    """Утверждён базовый план проекта → PM (точка отсчёта current vs baseline)."""
    try:
        payload = payload or {}
        project = await _load(session, Project, organization_id, entity_id)
        recipients = []
        if project and project.project_manager_id:
            recipients.append(project.project_manager_id)
        recipients += await _users_with_role(session, organization_id, "ADMIN", "PM")
        await _notify_many(
            session, recipients,
            type="PROJECT", severity="INFO",
            title=f"Базовый план утверждён — {project.name if project else entity_id}",
            message="Baseline зафиксирован. Дальнейшие изменения сравниваются с ним "
                    "(current vs baseline, Change Requests).",
            entity_type="project", entity_id=entity_id, organization_id=organization_id,
        )
    except Exception:
        logger.exception("subscriber_failed",
                         extra={"props": {"event": event_type, "entity_id": entity_id}})


@events.on("SHORTAGE_DETECTED")
async def on_shortage_detected(session: AsyncSession, organization_id, event_type, entity_type, entity_id, payload) -> None:
    """Недопоставка обнаружена аудитом поставки → закупки и PM проекта (ТЗ 34 ч.2, 52 ч.2)."""
    try:
        payload = payload or {}
        from app.models.supply import Delivery

        delivery = await _load(session, Delivery, organization_id, entity_id)
        project_id = (delivery.project_id if delivery else None) or payload.get("project_id")
        project = await _load(session, Project, organization_id, project_id)
        recipients = await _users_with_role(session, organization_id, "PROCUREMENT")
        if project and project.project_manager_id:
            recipients.append(project.project_manager_id)
        deviations = payload.get("deviations") or []
        shortage_qty = sum(float(d.get("shortage") or 0) for d in deviations
                           if isinstance(d, dict)) if deviations else None
        detail = f" Позиций с расхождениями: {len(deviations)}." if deviations else ""
        if shortage_qty:
            detail += f" Суммарная недопоставка: {shortage_qty:g}."
        await _notify_many(
            session, recipients,
            type="SHORTAGE", severity="CRITICAL" if deviations else "WARNING",
            title=f"Недопоставка по поставке — {project.name if project else (delivery.number if delivery else entity_id)}",
            message=("Аудит поставки выявил отклонения (shortage/замена/излишек/опоздание/цена)."
                     + detail + " Требуется решение: дозаказ, замена или принятие риска."),
            entity_type="delivery", entity_id=entity_id, organization_id=organization_id,
        )
    except Exception:
        logger.exception("subscriber_failed",
                         extra={"props": {"event": event_type, "entity_id": entity_id}})


@events.on("ACT_STATUS_CHANGED")
async def on_act_status_changed(session: AsyncSession, organization_id, event_type, entity_type, entity_id, payload) -> None:
    """Утверждение акта → финансовая служба и PM: формируется признанная выручка (ТЗ 44 ч.2)."""
    try:
        payload = payload or {}
        if payload.get("to") != "APPROVED":
            return  # уведомляем только о факте утверждения (выручка создаётся синхронно)
        from app.models.execution import Act

        act = await _load(session, Act, organization_id, entity_id)
        project_id = (act.project_id if act else None) or payload.get("project_id")
        project = await _load(session, Project, organization_id, project_id)
        recipients = await _users_with_role(session, organization_id, "FINANCE")
        if project and project.project_manager_id:
            recipients.append(project.project_manager_id)
        amount = float(act.amount or 0) if act else None
        await _notify_many(
            session, recipients,
            type="FINANCE", severity="INFO",
            title=f"Акт {payload.get('number') or (act.number if act else entity_id)} утверждён"
                  + (f" — {project.name}" if project else ""),
            message=("Утверждён закрывающий документ; признанная выручка проекта "
                     f"обновлена (акт APPROVED{', сумма ' + f'{amount:g}' if amount else ''})."),
            entity_type="act", entity_id=entity_id, organization_id=organization_id,
        )
    except Exception:
        logger.exception("subscriber_failed",
                         extra={"props": {"event": event_type, "entity_id": entity_id}})


@events.on("ISSUE_MERGED")
async def on_issue_merged(session: AsyncSession, organization_id, event_type, entity_type, entity_id, payload) -> None:
    """Объединение дублей → владельцу первичной проблемы (прозрачность dedup-операции)."""
    try:
        payload = payload or {}
        issue = await _load(session, Issue, organization_id, entity_id)
        recipients = []
        if issue and issue.owner_user_id:
            recipients.append(issue.owner_user_id)
        if issue and issue.project_id:
            project = await _load(session, Project, organization_id, issue.project_id)
            if project and project.project_manager_id:
                recipients.append(project.project_manager_id)
        if not recipients:
            recipients = await _users_with_role(session, organization_id, "PM")
        await _notify_many(
            session, recipients,
            type="ISSUE", severity="INFO",
            title=f"Дубль {payload.get('duplicate_number') or '?'} объединён с {issue.number if issue else entity_id}",
            message=("Ручной merge проблем: дубль закрыт со ссылкой на первичную "
                     "(первичная осталась активной, счётчик переобнаружений увеличен)."),
            entity_type="issue", entity_id=entity_id, organization_id=organization_id,
        )
    except Exception:
        logger.exception("subscriber_failed",
                         extra={"props": {"event": event_type, "entity_id": entity_id}})


# ============================================================ W14 Block D (R-08-018)
# Event-driven AI (ТЗ 8.20): событие SPECIFICATION_CHANGED/…APPROVED →
# автоматический запуск AI-анализа влияния через очередь (AI_ANALYSIS job,
# очередь 'ai'). AI создаёт ТОЛЬКО findings/анализ (draft-only, ТЗ 4.60) —
# бизнес-данные не меняются, Human-in-the-loop сохранён (Product Contract).
# Идемпотентность: idempotency_key = спецификация+версия+тип анализа.

@events.on("SPECIFICATION_CHANGED", "SPECIFICATION_APPROVED")
async def on_specification_ai_impact(session: AsyncSession, organization_id, event_type, entity_type, entity_id, payload) -> None:
    """Спецификация изменена/утверждена → AI-анализ влияния в фоне (ТЗ 8.20)."""
    try:
        from app.core import jobs

        payload = payload or {}
        version = payload.get("version") or "current"
        await jobs.enqueue(
            session,
            job_type="AI_ANALYSIS",
            payload={
                "agent_code": "SPECIFICATION_ANALYST",
                "task_type": "SPECIFICATION_COMPARISON",
                "entity_type": "specification",
                "entity_id": entity_id,
                "requested_by": None,
                "context": {"trigger": event_type, "version": version,
                            "source": payload.get("source"),
                            "change_request": payload.get("change_request")},
            },
            organization_id=organization_id,
            queue="ai",
            priority=30,  # HIGH: изменение согласованной спецификации влияет на закупку/сроки
            idempotency_key=f"spec-ai-impact:{entity_id}:{event_type}:{version}",
        )
    except Exception:
        logger.exception("subscriber_failed",
                         extra={"props": {"event": event_type, "entity_id": entity_id}})
