"""Доставка уведомлений по внешним каналам (H-5, ТЗ 52 ч.1/ч.2, 6.43).

Каналы конфигурируются администратором (NotificationChannel: EMAIL/TELEGRAM/
WEBHOOK). Отправка выполняется ВНЕ бизнес-транзакции — notify() только ставит
Job `notification.deliver` (idempotency_key дедуплицирует повторы той же
бизнес-новости), воркер доставляет и пишет честный журнал NotificationDelivery:

  SENT     — провайдер принял сообщение;
  FAILED   — ошибка доставки (текст ошибки в NotificationDelivery.error);
  SKIPPED  — канал не настроен (нет SMTP-хоста/токена/адресата) или URL не
             прошёл SSRF-проверку. Успех НЕ имитируется: если реальные
             credentials отсутствуют, факт фиксируется как SKIPPED, а не SENT.

Секреты канала (password/bot_token/secret) хранятся Fernet-шифрованными
(encrypt_secret, префикс распознаётся decrypt_secret) и никогда не возвращаются
API в открытом виде (маскирование в API-слое).
"""
from __future__ import annotations

import hashlib
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import jobs
from app.models.integrations import NotificationChannel

logger = logging.getLogger("modulcontrol.notification_channels")

CHANNEL_TYPES = ("EMAIL", "TELEGRAM", "WEBHOOK", "SLACK", "TEAMS")
SENSITIVE_KEYS = ("password", "bot_token", "secret")

# --- Messaging исходящие (R-12-037, ТЗ 12.40): Telegram Bot API / Slack
# Incoming Webhook / Teams Office 365 Connector Card. Конфигурация канала —
# в NotificationChannel.configuration (секреты шифруются), адрес Bot API
# Telegram переопределяется env (без ключей в коде): MC_TELEGRAM_API_BASE.
MESSAGING_HTTP_TIMEOUT = 10.0
#: retry-политика проекта (ТЗ 14.42): backoff [2,8,30]с ±20% jitter — на уровне
#: job'а (notification.deliver → jobs.retry_delay_seconds). Внутри одной попытки
#: адаптера допускается до 2 быстрых повторов ТОЛЬКО на транспортных ошибках/5xx
#: (thundering-herd-безопасный уменьшенный аналог), 4xx не ретраится никогда.
MESSAGING_QUICK_RETRY_ATTEMPTS = 3
MESSAGING_QUICK_RETRY_BASE = 0.2


def _quick_retry_delay(attempt: int) -> float:
    """Быстрый аналог backoff проекта с тем же ±20% jitter (attempt=1,2)."""
    import random

    base = MESSAGING_QUICK_RETRY_BASE * attempt
    return random.uniform(0.8, 1.2) * base


def _ssrf_reject(url: str) -> str | None:
    """Человекочитаемая причина отказа URL или None (validate_url + env-обход тестов)."""
    from app.services.webhooks import validate_url

    return validate_url(url)


async def _post_json_with_retry(url: str, *, body: dict | list,
                                headers: dict | None = None) -> tuple[int, str, dict | None]:
    """HTTP POST JSON с таймаутом и быстрым retry (транспорт/5xx → retry; 4xx — нет).

    Возвращает (status_code, response_text, parsed_json_or_None). Сетевые ошибки
    после исчерпания попыток → AdapterUnavailable (ловится вызывающим как FAILED).
    """
    import asyncio

    import httpx

    class _AdapterUnavailable(RuntimeError):
        pass

    last_error: Exception | None = None
    for attempt in range(1, MESSAGING_QUICK_RETRY_ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient(timeout=MESSAGING_HTTP_TIMEOUT) as client:
                resp = await client.post(url, json=body, headers=headers or {})
            text = resp.text[:400]
            try:
                parsed = resp.json()
            except ValueError:
                parsed = None
            if resp.status_code >= 500 and attempt < MESSAGING_QUICK_RETRY_ATTEMPTS:
                await asyncio.sleep(_quick_retry_delay(attempt))
                continue
            return resp.status_code, text, parsed
        except httpx.HTTPError as exc:  # сеть/DNS/таймаут — ретраибельно
            last_error = exc
            if attempt < MESSAGING_QUICK_RETRY_ATTEMPTS:
                await asyncio.sleep(_quick_retry_delay(attempt))
                continue
            raise _AdapterUnavailable(f"{type(exc).__name__}: {exc}") from exc
    raise _AdapterUnavailable(f"недоступен после {MESSAGING_QUICK_RETRY_ATTEMPTS} попыток: "
                              f"{last_error}")


async def send_telegram(config: dict, title: str, message: str = "") -> tuple[str, str]:
    """Telegram Bot API sendMessage (R-12-037). Честный статус: SENT/FAILED/SKIPPED.

    Конфиг: bot_token (секрет, шифруется), chat_id. Базовый URL Bot API —
    env MC_TELEGRAM_API_BASE (по умолчанию https://api.telegram.org) — без ключей
    в коде; тестовый контур подменяет адрес на локальный stub.
    """
    import os

    bot_token = str((config or {}).get("bot_token") or "").strip()
    chat_id = str((config or {}).get("chat_id") or "").strip()
    if not bot_token or not chat_id:
        return "SKIPPED", "Telegram-канал не настроен (bot_token/chat_id не заданы) — " \
                          "внешние credentials отсутствуют, доставка не имитируется"
    base = os.environ.get("MC_TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/")
    url = f"{base}/bot{bot_token}/sendMessage"
    text = f"{title}\n\n{message}" if message else title
    try:
        code, text_resp, parsed = await _post_json_with_retry(
            url, body={"chat_id": chat_id, "text": text[:4000],
                       "disable_web_page_preview": True})
    except RuntimeError as exc:
        return "FAILED", f"telegram недоступен: {exc}"[:500]
    if code == 200 and isinstance(parsed, dict) and parsed.get("ok") is True:
        return "SENT", ""
    if 400 <= code < 500:
        desc = parsed.get("description") if isinstance(parsed, dict) else text_resp
        return "FAILED", f"telegram api {code}: {desc}"[:500]
    return "FAILED", f"telegram api {code}: {text_resp[:300]}"[:500]


async def send_slack(config: dict, title: str, message: str = "") -> tuple[str, str]:
    """Slack Incoming Webhook (R-12-037): POST {"text": ...} → честный статус."""
    url = str((config or {}).get("url") or "").strip()
    if not url:
        return "SKIPPED", "Slack-канал не настроен (url не задан)"
    ssrf = _ssrf_reject(url)
    if ssrf:
        return "SKIPPED", f"URL отклонён SSRF-проверкой: {ssrf}"[:500]
    text = f"{title}\n{message}".strip()
    try:
        code, text_resp, parsed = await _post_json_with_retry(
            url, body={"text": text[:4000]},
            headers={"Content-Type": "application/json"})
    except RuntimeError as exc:
        return "FAILED", f"slack недоступен: {exc}"[:500]
    if 200 <= code < 300 and (parsed is None or parsed.get("ok") in (True, None)):
        # классический incoming webhook отвечает 200 "ok"; новые — 200 {"ok":true}
        if parsed is None and text_resp.strip().lower() not in ("ok", ""):
            return "FAILED", f"slack api {code}: неожиданное тело {text_resp[:200]}"
        return "SENT", ""
    err = parsed.get("error") if isinstance(parsed, dict) else text_resp
    return "FAILED", f"slack api {code}: {err}"[:500]


async def send_teams(config: dict, title: str, message: str = "") -> tuple[str, str]:
    """Teams Office 365 Connector Card (R-12-037): MessageCard → честный статус."""
    url = str((config or {}).get("url") or "").strip()
    if not url:
        return "SKIPPED", "Teams-канал не настроен (url не задан)"
    ssrf = _ssrf_reject(url)
    if ssrf:
        return "SKIPPED", f"URL отклонён SSRF-проверкой: {ssrf}"[:500]
    card = {
        "@type": "MessageCard",
        "@context": "http://schema.org/extensions",
        "summary": (title or "MODULCONTROL")[:80],
        "themeColor": "0076D7",
        "title": (title or "")[:255],
        "sections": [{"text": (message or title or "")[:4000]}],
    }
    try:
        code, text_resp, parsed = await _post_json_with_retry(
            url, body=card, headers={"Content-Type": "application/json"})
    except RuntimeError as exc:
        return "FAILED", f"teams недоступен: {exc}"[:500]
    if 200 <= code < 300:
        return "SENT", ""
    return "FAILED", f"teams api {code}: {text_resp[:300]}"[:500]


MESSAGING_SENDERS = {
    "TELEGRAM": send_telegram,
    "SLACK": send_slack,
    "TEAMS": send_teams,
}


def mask_configuration(configuration: dict | None) -> dict:
    """Маскирование секретов канала для API-ответов (значение не раскрывается)."""
    masked: dict = {}
    for key, value in (configuration or {}).items():
        if key in SENSITIVE_KEYS and value:
            text = str(value)
            masked[key] = f"•••{text[-4:]}" if len(text) > 4 else "•••"
        else:
            masked[key] = value
    return masked


def encrypt_sensitive(configuration: dict | None) -> dict:
    """Секретные поля конфигурации шифруются перед записью (Fernet)."""
    from app.services.connectors import encrypt_secret

    prepared = dict(configuration or {})
    for key in SENSITIVE_KEYS:
        value = prepared.get(key)
        if value:
            prepared[key] = encrypt_secret(str(value))
    return prepared


def decrypt_sensitive(configuration: dict | None) -> dict:
    """Расшифровать секретные поля конфигурации (для адаптеров доставки)."""
    from app.services.connectors import decrypt_secret

    prepared = dict(configuration or {})
    for key in SENSITIVE_KEYS:
        value = prepared.get(key)
        if value and str(value).startswith("gAAAA"):
            prepared[key] = decrypt_secret(str(value))
    return prepared


def _channels_match(channel: NotificationChannel, ntype: str, severity: str) -> bool:
    cats = [str(c).upper() for c in (channel.categories or [])]
    if not cats:
        return True
    up_type = (ntype or "").upper()
    up_sev = (severity or "").upper()
    return up_type in cats or up_sev in cats


async def queue_channel_deliveries(
    session: AsyncSession,
    *,
    organization_id: str,
    ntype: str,
    title: str,
    message: str | None = None,
    severity: str = "INFO",
    entity_type: str | None = None,
    entity_id: str | None = None,
) -> int:
    """Поставить задачи доставки активным внешним каналам организации.

    Вызывается из notify() внутри бизнес-транзакции: сбой постановки не должен
    ломать бизнес-операцию (обёртка на стороне вызывающего). Возвращает число
    поставленных задач (0 — внешние каналы не настроены; это нормальный
    быстрый путь). Идемпотентность: дайджест (канал+тип+заголовок+сущность)
    дедуплицирует повторные постановки той же бизнес-новости.
    """
    channels = (await session.execute(
        select(NotificationChannel).where(
            NotificationChannel.organization_id == organization_id,
            NotificationChannel.status == "ACTIVE",
            NotificationChannel.type.in_(CHANNEL_TYPES),
        ))).scalars().all()
    enqueued = 0
    for ch in channels:
        if not _channels_match(ch, ntype, severity):
            continue
        digest = hashlib.sha256(
            "|".join([ch.id, ntype, title, entity_type or "", entity_id or ""])
            .encode()).hexdigest()[:24]
        await jobs.enqueue(
            session,
            job_type="notification.deliver",
            queue="low",
            payload={
                "channel_id": ch.id,
                "channel_type": ch.type,
                "notification_type": ntype,
                "title": (title or "")[:255],
                "message": (message or "")[:4000],
                "severity": severity,
                "entity_type": entity_type,
                "entity_id": entity_id,
            },
            idempotency_key=f"notify.deliver:{digest}",
        )
        enqueued += 1
    return enqueued
