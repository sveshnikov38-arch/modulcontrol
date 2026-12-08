"""Обработчик job `notification.deliver`: доставка уведомления во внешний канал
(H-5, MASTER SPEC W2).

Выполняется воркером ВНЕ бизнес-транзакции notify(). Адаптеры:
  EMAIL     — SMTP (inline-конфиг канала или mailbox-интеграция integration_id);
  TELEGRAM  — Bot API sendMessage (api.telegram.org — фиксированный хост);
  WEBHOOK   — HTTP POST с подписью HMAC и SSRF-проверкой URL (validate_url).

Каждая попытка завершается записью NotificationDelivery со СТАТУСОМ ФАКТА:
SENT / FAILED (с ошибкой) / SKIPPED (не настроено). Отсутствие credentials —
не успех и не сбой: это SKIPPED с причиной (внешняя зависимость видна).
"""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import jobs
from app.models.integrations import Integration, NotificationChannel, NotificationDelivery

logger = logging.getLogger("modulcontrol.workers.notifications")

HTTP_TIMEOUT = 15.0


@jobs.job_handler("notification.deliver")
async def handle_notification_deliver(session: AsyncSession, job) -> dict:
    payload = job.payload or {}
    channel_id = str(payload.get("channel_id") or "")
    if not channel_id:
        return {"status": "SKIPPED", "error": "channel_id отсутствует в payload"}

    channel = (await session.execute(select(NotificationChannel).where(
        NotificationChannel.id == channel_id))).scalars().first()
    if channel is None:
        return {"status": "SKIPPED", "error": "канал удалён"}

    # Отложенный импорт: адаптеры требуют опциональных зависимостей (httpx и др.)
    from app.services.notification_channels import decrypt_sensitive

    ntype = str(payload.get("notification_type") or "INFO")
    title = str(payload.get("title") or "")[:255]
    message = str(payload.get("message") or "")
    severity = str(payload.get("severity") or "INFO")
    entity_type = payload.get("entity_type")
    entity_id = payload.get("entity_id")

    config = decrypt_sensitive(channel.configuration)
    status, error = "SKIPPED", ""
    try:
        if channel.type == "EMAIL":
            status, error = await _deliver_email(session, channel, config,
                                                 title, message)
        elif channel.type in ("TELEGRAM", "SLACK", "TEAMS"):
            # W15-E (R-12-037): messaging-адаптеры Telegram/Slack/Teams —
            # общий модуль notification_channels (таймаут + retry-политика проекта)
            from app.services.notification_channels import MESSAGING_SENDERS

            sender = MESSAGING_SENDERS.get(channel.type)
            if sender is None:
                status, error = "SKIPPED", f"неподдерживаемый messaging-канал: {channel.type}"
            else:
                status, error = await sender(config, title, message)
        elif channel.type == "WEBHOOK":
            status, error = await _deliver_webhook(config, payload)
        else:
            status, error = "SKIPPED", f"неподдерживаемый тип канала: {channel.type}"
    except Exception as exc:  # noqa: BLE001 — ошибка доставки не роняет очередь
        status, error = "FAILED", f"{type(exc).__name__}: {exc}"[:1000]

    session.add(NotificationDelivery(
        organization_id=channel.organization_id,
        channel_id=channel.id,
        notification_type=ntype,
        severity=severity,
        title=title,
        entity_type=entity_type,
        entity_id=entity_id,
        status=status,
        error=error or None,
    ))
    await session.commit()
    return {"status": status, "error": error}


async def _deliver_email(session: AsyncSession, channel, config: dict,
                         title: str, message: str) -> tuple[str, str]:
    """SMTP-доставка: inline-конфиг канала или mailbox-интеграция."""
    to_addrs = [a for a in (config.get("to_addrs") or []) if a]
    host = str(config.get("host") or "").strip()
    integration_id = str(config.get("integration_id") or "").strip()

    creds: dict = {}
    if integration_id and not host:
        integ = (await session.execute(select(Integration).where(
            Integration.id == integration_id))).scalars().first()
        if integ is None:
            return "SKIPPED", f"интеграция {integration_id} не найдена"
        if (integ.provider or "") not in ("mailbox", "email_imap"):
            return "SKIPPED", f"интеграция {integration_id} не является mailbox"
        from app.services.connectors import decrypt_credentials

        cfg = dict(integ.configuration or {})
        creds = decrypt_credentials(integ.credentials_encrypted)
        host = str(cfg.get("smtp_host") or cfg.get("host") or "").strip()
        config = {**cfg, **{k: v for k, v in config.items() if v}}
    if not host or not to_addrs:
        return "SKIPPED", "SMTP-канал не настроен (host/to_addrs не заданы) — " \
                          "внешние credentials отсутствуют, доставка не имитируется"

    def _send() -> str:
        from app.services.connectors import smtp_send_sync

        return smtp_send_sync(
            {"host": host, "port": config.get("port") or 587,
             "security": config.get("security") or "STARTTLS"},
            {"username": config.get("username") or creds.get("username") or "",
             "password": config.get("password") or creds.get("password") or ""},
            to_addrs=to_addrs,
            subject=title,
            body_text=message or title,
        )

    try:
        message_id = await asyncio.to_thread(_send)
        return "SENT", f"message-id={message_id}"
    except Exception as exc:  # noqa: BLE001
        return "FAILED", f"{type(exc).__name__}: {exc}"[:1000]


async def _deliver_telegram(config: dict, title: str, message: str) -> tuple[str, str]:
    """Telegram Bot API (устаревшая обёртка; W15-E: адаптер перенесён в
    services/notification_channels.send_telegram с env-конфигом Bot API)."""
    from app.services.notification_channels import send_telegram

    return await send_telegram(config, title, message)


async def _deliver_webhook(config: dict, payload: dict) -> tuple[str, str]:
    """HTTP POST c HMAC-подписью; URL проходит SSRF-проверку (validate_url)."""
    import hashlib
    import hmac as hmac_mod
    import json as json_mod

    import httpx

    from app.services.webhooks import validate_url

    url = str(config.get("url") or "").strip()
    secret = str(config.get("secret") or "").strip()
    if not url:
        return "SKIPPED", "Webhook-канал не настроен (url не задан)"
    # W15-E fix: validate_url — синхронная функция (str|None); прежний
    # «await validate_url(url)» поднимал TypeError на None и маскировал
    # реальный результат проверки под SKIPPED-заглушку.
    ssrf_error = validate_url(url)
    if ssrf_error:
        return "SKIPPED", f"URL отклонён SSRF-проверкой: {ssrf_error}"[:300]
    body = json_mod.dumps({
        "type": payload.get("notification_type"),
        "severity": payload.get("severity"),
        "title": payload.get("title"),
        "message": payload.get("message"),
        "entity_type": payload.get("entity_type"),
        "entity_id": payload.get("entity_id"),
    }, ensure_ascii=False).encode()
    headers = {"Content-Type": "application/json",
               "X-MC-Event": "notification.deliver"}
    if secret:
        headers["X-MC-Signature"] = "sha256=" + hmac_mod.new(
            secret.encode(), body, hashlib.sha256).hexdigest()
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        resp = await client.post(url, content=body, headers=headers)
    if 200 <= resp.status_code < 300:
        return "SENT", f"http {resp.status_code}"
    return "FAILED", f"http {resp.status_code}: {resp.text[:300]}"
