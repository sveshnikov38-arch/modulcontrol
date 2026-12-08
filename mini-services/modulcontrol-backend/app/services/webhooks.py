"""Исходящие webhooks-диспетчер (ТЗ 5.54, 8.39-8.41, 9.87, 12.44-12.45).

Полный цикл доставки:
  доменное событие (outbox) → enqueue_deliveries() → WebhookDelivery(QUEUED) + Job(webhook.deliver)
  → воркер вызывает deliver_webhook() → HTTP POST с подписью HMAC-SHA256
  → 2xx: DELIVERED; иначе retry-расписание 1м/5м/15м/1ч/6ч (ТЗ 8.40-8.41, 12.45),
  после исчерпания попыток — DEAD (dead letter, ТЗ 8.41).

Секрет endpoint'а хранится только шифрованным (webhook_endpoints.secret_encrypted,
Fernet — ТЗ 8.49, 12.53); колонка добавлена лёгкой миграцией app/core/migrations.py,
модель её не мапит — доступ через raw SQL (файл models не трогаем).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets as pysecrets
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import db, jobs
from app.models.integrations import WebhookDelivery, WebhookEndpoint
from app.services import connectors

logger = logging.getLogger("modulcontrol.webhooks")

# Retry-расписание (ТЗ 8.40-8.41, 12.45): 1м / 5м / 15м / 1ч / 6ч.
# «Количество попыток конфигурируется» (ТЗ 12.45) — константа модуля.
RETRY_DELAYS_SECONDS = [60, 300, 900, 3600, 21600]
# Попыток доставки: 1 стартовая + len(RETRY_DELAYS) повторных; после 5-й повторной — DEAD.
MAX_ATTEMPTS = len(RETRY_DELAYS_SECONDS) + 1
WEBHOOK_TIMEOUT_SECONDS = 10.0  # таймаут доставки (ТЗ 8.40)


# ----------------------------------------------------------------------------
# Enqueue: событие → доставки + jobs
# ----------------------------------------------------------------------------

def _subscribed(endpoint: WebhookEndpoint, event_type: str) -> bool:
    """Подписка endpoint'а: явный event_type или «*» (все события)."""
    events = endpoint.events or []
    return "*" in events or event_type in events


async def enqueue_deliveries(
    session: AsyncSession,
    *,
    organization_id: str,
    event_type: str,
    entity_type: str,
    entity_id: str,
    payload: dict | None = None,
    event_id: str | None = None,
) -> int:
    """Создать WebhookDelivery (QUEUED) + Job(webhook.deliver) для каждого подходящего endpoint'а.

    Вызывается из app.core.events.process_outbox после подписчиков; сбой здесь
    не должен ломать разгребание outbox (там обёрнуто в try/except).
    """
    if not organization_id or not event_type:
        return 0
    endpoints = (await session.execute(
        select(WebhookEndpoint).where(
            WebhookEndpoint.organization_id == organization_id,
            WebhookEndpoint.status == "ACTIVE",
        ))).scalars().all()
    # Дедупликация на уровне «событие × endpoint»: outbox — at-least-once
    # (ТЗ 14.41-14.42), повторная обработка события не должна плодить доставки.
    already = set()
    if event_id:
        already = set((await session.execute(
            select(WebhookDelivery.endpoint_id).where(
                WebhookDelivery.organization_id == organization_id,
                WebhookDelivery.event_id == event_id))).scalars())
    created = 0
    for endpoint in endpoints:
        if not _subscribed(endpoint, event_type) or endpoint.id in already:
            continue
        delivery = WebhookDelivery(
            organization_id=organization_id,
            endpoint_id=endpoint.id,
            event_id=event_id or db.new_uuid(),
            event_type=event_type,
            payload={
                "event_type": event_type,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "payload": payload or {},
            },
            status="QUEUED",
        )
        session.add(delivery)
        await session.flush()  # нужен id для job payload
        await jobs.enqueue(
            session,
            job_type="webhook.deliver",
            payload={"delivery_id": delivery.id},
            organization_id=organization_id,
            queue="default",
            priority=50,
            idempotency_key=f"webhook.deliver:{delivery.id}",
        )
        created += 1
    return created


# ----------------------------------------------------------------------------
# Доставка (job-хендлер)
# ----------------------------------------------------------------------------

def _sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def _endpoint_secret(session: AsyncSession, endpoint_id: str) -> str:
    """Расшифрованный secret endpoint'а (колонка вне ORM-модели — raw SQL)."""
    row = await session.execute(
        text("SELECT secret_encrypted FROM webhook_endpoints WHERE id = :id"),
        {"id": endpoint_id},
    )
    return connectors.decrypt_secret(row.scalar())


@jobs.job_handler("webhook.deliver")
async def deliver_webhook(session: AsyncSession, job) -> dict:
    """Доставить webhook: POST JSON + подпись X-MC-Signature (ТЗ 5.54, 8.40, 12.44).

    Результат доставки отражается в WebhookDelivery: 2xx → DELIVERED,
    неуспех → RETRYING + next_retry_at по расписанию, исчерпание → DEAD.
    Job при «штатной» неудаче доставки завершается успешно (COMPLETED) —
    retry-циклом управляет сама доставка (WebhookDelivery + promote_due_retries),
    jobs.fail сработал бы поверх своим backoff'ом.
    """
    delivery_id = (job.payload or {}).get("delivery_id")
    delivery = (await session.execute(
        select(WebhookDelivery).where(WebhookDelivery.id == delivery_id))).scalars().first()
    if not delivery:
        return {"status": "NOT_FOUND", "delivery_id": delivery_id}
    if delivery.status in ("DELIVERED", "SENT", "DEAD"):
        return {"status": delivery.status, "skipped": True, "delivery_id": delivery.id}

    endpoint = (await session.execute(
        select(WebhookEndpoint).where(WebhookEndpoint.id == delivery.endpoint_id))).scalars().first()
    if not endpoint:
        delivery.status = "DEAD"
        delivery.error = "Webhook endpoint удалён"
        await session.commit()
        return {"status": "DEAD", "reason": "endpoint_missing", "delivery_id": delivery.id}
    if endpoint.status != "ACTIVE":
        delivery.status = "DEAD"
        delivery.error = f"Webhook endpoint неактивен ({endpoint.status})"
        await session.commit()
        return {"status": "DEAD", "reason": "endpoint_inactive", "delivery_id": delivery.id}

    body_obj: dict[str, Any] = {
        "event_type": delivery.event_type,
        "entity_type": (delivery.payload or {}).get("entity_type"),
        "entity_id": (delivery.payload or {}).get("entity_id"),
        "payload": (delivery.payload or {}).get("payload") or {},
        "occurred_at": delivery.created_at.isoformat() if delivery.created_at else db.utcnow().isoformat(),
    }
    body = json.dumps(body_obj, ensure_ascii=False, default=str).encode()
    secret = await _endpoint_secret(session, endpoint.id)
    # P1-7 defense-in-depth: SSRF-проверка непосредственно перед доставкой
    assert_deliverable_url(endpoint.url)
    headers = {
        "Content-Type": "application/json",
        "X-MC-Event": delivery.event_type,
        "X-MC-Delivery": delivery.id,
        "X-MC-Signature": _sign(secret, body),
    }

    success = False
    response_code: int | None = None
    error: str | None = None
    try:
        async with httpx.AsyncClient(timeout=WEBHOOK_TIMEOUT_SECONDS) as client:
            resp = await client.post(endpoint.url, content=body, headers=headers)
        response_code = resp.status_code
        success = 200 <= resp.status_code < 300
        if not success:
            error = f"HTTP {resp.status_code}: {resp.text[:300]}"
    except Exception as exc:  # noqa: BLE001 — сеть/DNS/таймаут → retry по расписанию
        error = f"{type(exc).__name__}: {exc}"

    delivery.attempts += 1
    delivery.last_attempt_at = db.utcnow()
    delivery.response_code = response_code
    if success:
        delivery.status = "DELIVERED"
        delivery.error = None
        delivery.next_retry_at = None
    else:
        delivery.error = (error or "")[:2000]
        if delivery.attempts >= MAX_ATTEMPTS:
            delivery.status = "DEAD"
            delivery.next_retry_at = None
            logger.warning("webhook_delivery_dead", extra={"props": {
                "delivery_id": delivery.id, "endpoint_id": endpoint.id,
                "attempts": delivery.attempts, "error": delivery.error[:200]}})
        else:
            delivery.status = "RETRYING"
            delay = RETRY_DELAYS_SECONDS[min(delivery.attempts, len(RETRY_DELAYS_SECONDS)) - 1]
            delivery.next_retry_at = db.utcnow() + timedelta(seconds=delay)
    await session.commit()
    logger.info("webhook_delivery_%s", delivery.status.lower(), extra={"props": {
        "delivery_id": delivery.id, "endpoint_id": endpoint.id,
        "event_type": delivery.event_type, "attempts": delivery.attempts,
        "response_code": response_code}})
    return {"status": delivery.status, "delivery_id": delivery.id,
            "response_code": response_code, "attempts": delivery.attempts}


# ----------------------------------------------------------------------------
# Retry-промоутер: due RETRYING → очередь (вызывается воркером каждый цикл)
# ----------------------------------------------------------------------------

async def promote_due_retries(session: AsyncSession, limit: int = 100) -> int:
    """Перенести доставке с наступившим next_retry_at обратно в очередь jobs.

    RETRYING + next_retry_at <= now → status=QUEUED (маркер «в полёте») + Job.
    Идемпотентность: promote больше не увидит доставку в RETRYING, а повторный
    enqueue того же attempt отсечён idempotency_key (webhook.deliver:{id}:{attempts}).
    """
    now = db.utcnow()
    rows = (await session.execute(
        select(WebhookDelivery)
        .where(WebhookDelivery.status == "RETRYING",
               WebhookDelivery.next_retry_at.is_not(None),
               WebhookDelivery.next_retry_at <= now)
        .limit(limit))).scalars().all()
    promoted = 0
    for delivery in rows:
        delivery.status = "QUEUED"
        await jobs.enqueue(
            session,
            job_type="webhook.deliver",
            payload={"delivery_id": delivery.id},
            organization_id=delivery.organization_id,
            queue="default",
            priority=30,
            idempotency_key=f"webhook.deliver:{delivery.id}:{delivery.attempts}",
        )
        promoted += 1
    if promoted:
        await session.commit()
        logger.info("webhook_retries_promoted", extra={"props": {"count": promoted}})
    return promoted


# ----------------------------------------------------------------------------
# Хелперы для API (app/api/v1/integrations.py)
# ----------------------------------------------------------------------------

def generate_secret() -> str:
    """Случайный secret endpoint'а (возвращается plaintext один раз, ТЗ 8.39)."""
    return pysecrets.token_hex(24)


def _local_outbound_allowed() -> bool:
    """W15-E: тестовый обход SSRF-loopback-запрета (строго opt-in через env).

    По умолчанию False — защита включена (P1-7). Значение «1» выставляется
    ТОЛЬКО явно самим тестом, которому оно нужно (tests/w15_block_integrations.py:
    на уровне процесса теста и через env_extra его изолированного контура),
    чтобы проверки доставок могли бить в локальные stub-серверы 127.0.0.1.
    На живом контуре переменная не выставляется — поведение прежнее.

    W16.5 (P1-7 env-leak hardening): в production-окружении обход запрещён
    СТРУКТУРНО — даже при случайной утечке MC_ALLOW_LOCAL_OUTBOUND=1 в env
    боевого процесса SSRF-защита остаётся fail-closed (см. W16 RECOVERY
    REGRESSION REPORT §1: перенос обхода в боевой контур — единственный
    известный механизм изменения поведения SSRF-валидации). Обход действует
    только на non-production контурах.
    """
    import os

    if os.environ.get("MC_ALLOW_LOCAL_OUTBOUND") != "1":
        return False
    try:
        from app.core.config import get_settings

        if get_settings().environment == "production":
            logger.warning(
                "ssrf_local_outbound_bypass_ignored_in_production",
                extra={"props": {"flag": "MC_ALLOW_LOCAL_OUTBOUND"}},
            )
            return False
    except Exception:  # noqa: BLE001 — конфиг недоступен: fail-closed
        return False
    return True


def validate_url(url: str) -> str | None:
    """Человекочитаемая ошибка валидации URL или None (P1-7: + SSRF-защита)."""
    if not url or not url.strip():
        return "Не указан URL webhook"
    url = url.strip()
    if len(url) > 512:
        return "URL длиннее 512 символов"
    from urllib.parse import urlparse

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return "URL должен начинаться с http:// или https://"
    # P1-7 SSRF: приватные/loopback/link-local/зарезервированные адреса запрещены —
    # webhook не должен быть «окном» во внутреннюю сеть
    import ipaddress
    import socket

    allow_local = _local_outbound_allowed()
    host = (parsed.hostname or "").strip()
    if not host:
        return "URL не содержит хост"
    try:
        addr = ipaddress.ip_address(host)
        if not allow_local and (addr.is_private or addr.is_loopback or addr.is_link_local
                                or addr.is_reserved or addr.is_multicast):
            return "URL указывает на приватный/зарезервированный адрес (SSRF-защита)"
    except ValueError:
        pass  # hostname — проверяем разрешение ниже
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except OSError:
        return f"Не удалось разрешить хост: {host}"
    if allow_local:
        return None
    for info in infos:
        try:
            addr = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved or addr.is_multicast:
            return "Хост URL разрешается в приватный/зарезервированный адрес (SSRF-защита)"
    return None


def assert_deliverable_url(url: str) -> None:
    """P1-7 defense-in-depth: повторная SSRF-проверка непосредственно перед доставкой."""
    error = validate_url(url)
    if error:
        raise ValueError(f"Webhook URL отклонён (SSRF-защита): {error}")


# ----------------------------------------------------------------------------
# Универсальная DLQ + admin re-send (R-08-036, ТЗ 8.41)
# ----------------------------------------------------------------------------

#: статусы, из которых разрешён повтор отправки (не «уже доставлено»)
DLQ_RESENDABLE = ("DEAD", "FAILED", "RETRYING")
#: исходящие каналы, попадающие в универсальную DLQ
OUTBOUND_CHANNEL_TYPES = ("webhook", "email", "messaging", "telegram", "slack", "teams")


async def dlq_entries(session: AsyncSession, organization_id: str, *,
                      limit: int = 100) -> dict:
    """Единый список DLQ по ВСЕМ исходящим каналам (webhook/email/messaging) + счётчики.

    webhook:     WebhookDelivery в статусе DEAD/FAILED (ТЗ 8.41 dead letter);
    messaging/email: NotificationDelivery в статусе FAILED (письмо/мессенджер
                 не доставлены — можно повторить).
    """
    from app.models.integrations import NotificationDelivery

    webhook_rows = (await session.execute(
        select(WebhookDelivery)
        .where(WebhookDelivery.organization_id == organization_id,
               WebhookDelivery.status.in_(DLQ_RESENDABLE))
        .order_by(WebhookDelivery.last_attempt_at.desc().nullslast(),
                  WebhookDelivery.created_at.desc())
        .limit(limit))).scalars().all()
    notification_rows = (await session.execute(
        select(NotificationDelivery)
        .where(NotificationDelivery.organization_id == organization_id,
               NotificationDelivery.status == "FAILED")
        .order_by(NotificationDelivery.created_at.desc())
        .limit(limit))).scalars().all()
    return {
        "counters": {
            "webhook_dead": sum(1 for d in webhook_rows if d.status == "DEAD"),
            "webhook_retrying": sum(1 for d in webhook_rows if d.status == "RETRYING"),
            "webhook_failed": sum(1 for d in webhook_rows if d.status == "FAILED"),
            "messaging_failed": len(notification_rows),
            "total": len(webhook_rows) + len(notification_rows),
        },
        "webhook": [{
            "id": d.id, "channel": "webhook", "status": d.status,
            "event_type": d.event_type, "attempts": d.attempts,
            "response_code": d.response_code, "error": (d.error or "")[:300],
            "created_at": d.created_at,
        } for d in webhook_rows],
        "messaging": [{
            "id": d.id,
            "channel": "messaging", "status": d.status,
            "notification_type": d.notification_type, "title": d.title,
            "error": (d.error or "")[:300], "created_at": d.created_at,
        } for d in notification_rows],
    }


async def dlq_resend(session: AsyncSession, organization_id: str,
                     delivery_id: str) -> dict:
    """Повторная отправка из DLQ (ТЗ 8.41: «администратор может повторить отправку»).

    Единая очередь доставки — jobs (переиспользуется, ТЗ 14.x): повтор создаёт
    Job в СУЩЕСТВУЮЩЕЙ очереди, идемпотентный по (delivery, attempts).
    Успех — честный: фактическая отправка выполнится воркером и запишет статус.

    Выбрасывает LookupError (не найдено), ValueError (статус не позволяет).
    """
    from app.models.integrations import NotificationDelivery

    delivery = (await session.execute(
        select(WebhookDelivery).where(
            WebhookDelivery.id == delivery_id,
            WebhookDelivery.organization_id == organization_id))).scalars().first()
    if delivery:
        if delivery.status not in DLQ_RESENDABLE:
            raise ValueError(
                f"Доставка в статусе {delivery.status}: повтор не требуется "
                "(отправка уже успешна или в полёте)")
        delivery.status = "QUEUED"
        delivery.error = None
        await jobs.enqueue(
            session, job_type="webhook.deliver",
            payload={"delivery_id": delivery.id},
            organization_id=organization_id, queue="default", priority=20,
            idempotency_key=f"webhook.deliver:{delivery.id}:{delivery.attempts}:resend")
        return {"channel": "webhook", "delivery_id": delivery.id,
                "status": "QUEUED", "attempts_before": delivery.attempts}

    notif = (await session.execute(
        select(NotificationDelivery).where(
            NotificationDelivery.id == delivery_id,
            NotificationDelivery.organization_id == organization_id))).scalars().first()
    if notif:
        if notif.status != "FAILED":
            raise ValueError(
                f"Доставка в статусе {notif.status}: повтор разрешён только для FAILED")
        await jobs.enqueue(
            session, job_type="notification.deliver",
            payload={"channel_id": notif.channel_id,
                     "channel_type": "RESEND",
                     "notification_type": notif.notification_type,
                     "title": notif.title,
                     "message": "",
                     "severity": notif.severity,
                     "entity_type": notif.entity_type,
                     "entity_id": notif.entity_id,
                     "resend_of": notif.id},
            organization_id=organization_id, queue="low", priority=40,
            idempotency_key=f"notify.resend:{notif.id}")
        return {"channel": "messaging", "delivery_id": notif.id,
                "status": "QUEUED", "resend_of": notif.id}

    raise LookupError("Запись DLQ не найдена в исходящих каналах (webhook/messaging)")
