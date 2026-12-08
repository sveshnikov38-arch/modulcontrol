"""Integrations API: реестр, health, входящие webhooks, импорт/экспорт (ТЗ Part 12, 5.53, 8.38-8.45)."""
from __future__ import annotations

import hashlib
import hmac
import json

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.jobs import enqueue
from app.core import jobs
from app.core.config import settings
from app.core.context import AuthContext, get_auth
from app.core.db import get_session, new_uuid, utcnow
from app.core.envelope import accepted, ok
from app.core.errors import NotFound, UnsupportedMediaError, ValidationFailed
from app.models.integrations import (
    ConnectorCredential,
    ConnectorState,
    EmailMessage,
    ImportJob,
    Integration,
    IntegrationEvent,
    SyncConflict,
    SyncMapping,
    WebhookDelivery,
    WebhookEndpoint,
)
from app.models.system import InboxEvent
from app.services import connectors, integration_sync, webhooks as webhooks_service
from app.services import email_pipeline
from app.integrations import providers as sdk_providers
from app.integrations.correlation import (from_job_payload, get_correlation_id,
                                          job_payload_correlation, new_correlation_id,
                                          set_correlation_id)

router = APIRouter()


# --- Каталог поддерживаемых провайдеров (схемы форм подключения для UI) ---
@router.get("/integrations/providers")
async def integration_providers(auth: AuthContext = Depends(get_auth)):
    auth.require("integration.read")
    return ok(connectors.providers_meta())


# --- Реестр интеграций (ТЗ 8.32, 12.56-12.58) ---
@router.get("/integrations")
async def list_integrations(session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    auth.require("integration.read")
    rows = (await session.execute(select(Integration).where(
        Integration.organization_id == auth.organization_id))).scalars().all()
    from datetime import timedelta

    from app.core.db import utcnow

    result = []
    for i in rows:
        stale = (i.last_sync_at is None or
                 (utcnow() - i.last_sync_at) > timedelta(minutes=i.freshness_minutes))
        result.append({"id": i.id, "provider": i.provider, "type": i.integration_type,
                       "name": i.name, "status": i.status, "health": i.health,
                       "last_sync_at": i.last_sync_at, "is_stale": stale,
                       "freshness_minutes": i.freshness_minutes,
                       "auto_sync_minutes": i.auto_sync_minutes,
                       "sandbox": i.is_sandbox,
                       "has_credentials": bool(i.credentials_encrypted),
                       "last_error": i.last_error})
    return ok(result)


class IntegrationIn(BaseModel):
    provider: str
    integration_type: str
    name: str
    configuration: dict = {}   # несекретные параметры (URL, subdomain, каталог)
    credentials: dict = {}     # секреты (токены, пароли) — шифруются, не возвращаются
    sync_direction: str = "INBOUND"
    is_sandbox: bool = False
    auto_sync_minutes: int | None = None  # MASTER SPEC W8: расписание авто-синхронизации (NULL = выкл)


@router.post("/integrations")
async def create_integration(body: IntegrationIn, session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Секреты — только в credentials (шифруются Fernet), configuration — без секретов (ТЗ 12.53)."""
    auth.require("integration.manage")
    from app.core.billing import enforce_limit_by_org_id

    await enforce_limit_by_org_id(session, auth.organization_id, "integrations")
    mock_provider = body.provider in sdk_providers.MOCK_CONNECTORS
    # W17 fix (4-c defect #11): sandbox-профили коннекторов (connector_contracts)
    # допущены к созданию через API — помечены is_sandbox, отдельного PROVIDERS-реестра
    # не требуют; боевые провайдеры по-прежнему ограничены allowlist.
    sandbox_provider = body.provider in (
        "1c_sandbox", "crm_sandbox", "erp_sandbox")
    if (not mock_provider and not sandbox_provider
            and body.provider not in connectors.PROVIDERS and body.provider not in (
            "email_imap", "email_msgraph", "email_gmail", "telegram", "supplier_api")):
        raise ValidationFailed(
            f"Провайдер «{body.provider}» не поддерживается. Доступны: "
            + ", ".join(connectors.PROVIDERS))
    if any(k.lower() in ("password", "secret", "api_key", "token") for k in (body.configuration or {})):
        raise ValidationFailed("Секреты в configuration запрещены. Передайте их в credentials")
    # W14 Block E: mock-коннекторы (TEST) не требуют реальных credentials —
    # честная пометка в отчёте; живые адаптеры — обязательны (подключать не к чему).
    if not mock_provider and not any(v for v in (body.credentials or {}).values() if v):
        raise ValidationFailed("Не заполнены учётные данные (credentials) — подключать не к чему")
    if body.auto_sync_minutes is not None and not (5 <= int(body.auto_sync_minutes) <= 1440):
        raise ValidationFailed("auto_sync_minutes: от 5 до 1440 (NULL — выключено)")
    integration = Integration(organization_id=auth.organization_id, provider=body.provider,
                              integration_type=body.integration_type, name=body.name,
                              configuration=body.configuration, sync_direction=body.sync_direction,
                              is_sandbox=body.is_sandbox, status="DISCONNECTED",
                              auto_sync_minutes=body.auto_sync_minutes,
                              credentials_encrypted=connectors.encrypt_credentials(body.credentials))
    session.add(integration)
    await session.commit()
    return ok({"id": integration.id, "status": integration.status})


@router.delete("/integrations/{integration_id}")
async def delete_integration(integration_id: str, session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    auth.require("integration.manage")
    integration = (await session.execute(select(Integration).where(
        Integration.id == integration_id, Integration.organization_id == auth.organization_id))).scalars().first()
    if not integration:
        raise NotFound("Интеграция не найдена")
    await session.delete(integration)
    await session.commit()
    return ok({"id": integration_id, "deleted": True})


@router.get("/integrations/{integration_id}/events")
async def list_integration_events(integration_id: str,
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """Журнал обменов интеграции (Wave-3 E5, ТЗ 8.53, 9.86, 12.82).

    Последние 50 событий IntegrationEvent (IN/OUT, статус, retries, ошибка) —
    БЕЗ секретов: payload не возвращается вовсе (только хеш и метаданные).
    Честное пустое состояние — пустой список. Tenant isolation: только СВОЯ
    организация (чужая интеграция → 404).
    """
    auth.require("integration.read")
    integration = (await session.execute(select(Integration).where(
        Integration.id == integration_id,
        Integration.organization_id == auth.organization_id))).scalars().first()
    if not integration:
        raise NotFound("Интеграция не найдена")
    rows = (await session.execute(select(IntegrationEvent).where(
        IntegrationEvent.integration_id == integration_id,
        IntegrationEvent.organization_id == auth.organization_id,
    ).order_by(IntegrationEvent.created_at.desc()).limit(50))).scalars().all()
    return ok([{
        "id": e.id, "direction": e.direction, "event_type": e.event_type,
        "external_id": e.external_id, "status": e.status,
        "payload_hash": e.payload_hash, "retries": e.retries,
        "error": e.error, "request_metadata": e.request_metadata,
        "created_at": e.created_at, "processed_at": e.processed_at,
    } for e in rows])


@router.post("/integrations/{integration_id}/test")
async def test_integration(integration_id: str, session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Реальный health_check (ТЗ 8.31, 12.x): боевой запрос к API внешней системы.
    Не соединилось — честный статус ERROR и человекочитаемая причина."""
    auth.require("integration.read")
    integration = (await session.execute(select(Integration).where(
        Integration.id == integration_id, Integration.organization_id == auth.organization_id))).scalars().first()
    if not integration:
        raise NotFound("Интеграция не найдена")
    # W14 Block E: mock-коннекторы SDK — честный health_check (помечен mock);
    # живые адаптеры — боевой запрос к внешней системе (ТЗ 8.31).
    if integration.provider in sdk_providers.MOCK_CONNECTORS:
        from app.integrations.sdk import MODE_TEST

        state = await integration_sync.connector_state_for(
            session, auth.organization_id, integration.id)
        conn = sdk_providers.build_mock_connector(
            integration.provider, mode=MODE_TEST,
            configuration=integration.configuration or {})
        hc = await conn.health_check()
        result_status = "CONNECTED_MOCK" if hc.ok else "ERROR"
        integration.status = result_status
        integration.health = "CONNECTED" if hc.ok else "ERROR"
        integration.last_error = None if hc.ok else hc.message
        session.add(IntegrationEvent(
            organization_id=auth.organization_id, integration_id=integration.id,
            direction="IN", event_type="HEALTH_CHECK",
            status="PROCESSED" if hc.ok else "FAILED",
            error=None if hc.ok else hc.message,
            request_metadata={"sandbox": state.mode, "mock": True,
                              "details": hc.details}))
        await session.commit()
        return ok({"id": integration.id, "status": result_status,
                   "ok": hc.ok, "message": hc.message, "mock": True})
    creds = connectors.decrypt_credentials(integration.credentials_encrypted)
    # MASTER SPEC W8: SSRF-проверка исходящих URL коннектора (до запроса)
    ssrf = await connectors.validate_connector_urls_async(integration.provider,
                                                          integration.configuration or {})
    if ssrf:
        raise ValidationFailed(f"URL отклонён SSRF-проверкой: {ssrf}")
    result = await connectors.test_connection(integration.provider, integration.configuration or {}, creds)
    integration.status = result.status
    integration.health = "CONNECTED" if result.ok else "ERROR"
    integration.last_error = None if result.ok else result.message
    session.add(IntegrationEvent(
        organization_id=auth.organization_id, integration_id=integration.id,
        direction="IN", event_type="HEALTH_CHECK",
        status="PROCESSED" if result.ok else "FAILED",
        error=None if result.ok else result.message,
        request_metadata={"sandbox": integration.is_sandbox,
                          "details": result.details}))
    await session.commit()
    return ok({"id": integration.id, "status": result.status,
               "ok": result.ok, "message": result.message})


@router.post("/integrations/{integration_id}/sync")
async def sync_integration(integration_id: str, session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Реальный импорт данных: CRM → лиды, ERP/склад → каталог оборудования."""
    auth.require("integration.manage")
    integration = (await session.execute(select(Integration).where(
        Integration.id == integration_id, Integration.organization_id == auth.organization_id))).scalars().first()
    if not integration:
        raise NotFound("Интеграция не найдена")
    # IMAP-коннектор (ТЗ 12.x email): письма UNSEEN → EmailMessage + IntegrationEvent.
    # Ошибки сети/логина аккуратно логируются (IntegrationEvent FAILED + last_error),
    # интеграция не «падает» — честный статус ERROR (ТЗ 8.50).
    if integration.provider in ("email_imap", "email_msgraph", "email_gmail"):
        if integration.provider == "email_imap":
            stats = await connectors.fetch_imap_emails(session, integration)
        elif integration.provider == "email_msgraph":
            stats = await connectors.fetch_msgraph_emails(session, integration)
        else:
            stats = await connectors.fetch_gmail_emails(session, integration)
        ok_sync = not stats["errors"]
        return ok({"id": integration.id, "sync_target": "EMAIL_INBOX",
                   "stats": stats, "ok": ok_sync,
                   "message": (f"Забрано писем: {stats['fetched']}, пропущено (дубли): {stats['skipped']}")
                   if ok_sync else "; ".join(stats["errors"])})
    meta = connectors.PROVIDERS.get(integration.provider)
    if not meta or not meta.sync_target:
        raise ValidationFailed(f"Провайдер «{integration.provider}» не поддерживает синхронизацию данных")
    creds = connectors.decrypt_credentials(integration.credentials_encrypted)
    stats = await connectors.sync_provider(integration.provider, integration.configuration or {},
                                           creds, session, auth.organization_id)
    ok_sync = not stats["errors"]
    integration.status = "CONNECTED" if ok_sync else "DEGRADED"
    integration.health = "CONNECTED" if ok_sync else "WARNING"
    integration.last_error = None if ok_sync else "; ".join(stats["errors"])
    integration.last_sync_at = utcnow()
    event_status = "PROCESSED" if ok_sync else "FAILED"
    session.add(IntegrationEvent(
        organization_id=auth.organization_id, integration_id=integration.id,
        direction="IN", event_type=f"SYNC_{meta.sync_target.upper()}",
        status=event_status, error=None if ok_sync else integration.last_error,
        request_metadata=stats))
    await audit_service.audit(session, entity_type="integration", entity_id=integration.id,
                              action="SYNC", new_value=stats, source="INTEGRATION",
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": integration.id, "sync_target": meta.sync_target,
               "stats": stats, "ok": ok_sync,
               "message": (f"Импортировано: {stats['imported']}, обновлено: {stats['updated']}, "
                           f"пропущено: {stats['skipped']}") if ok_sync
                          else "; ".join(stats["errors"])})


# --- Входящие webhooks (ТЗ 8.38, 12.42-12.43) ---

class _NonceCache:
    """Replay-защита по nonce (ТЗ 12.43): in-memory TTL-кэш.

    Честно для одного инстанса (как и весь in-memory rate limiting); при
    горизонтальном масштабировании кэш переезжает в shared store.
    """

    def __init__(self, ttl_seconds: int = 3600) -> None:
        self._ttl = ttl_seconds
        self._seen: dict[str, float] = {}

    def check_and_store(self, key: str) -> bool:
        """True — nonce новый; False — уже видел (replay)."""
        import time

        now = time.monotonic()
        stale = [k for k, ts in self._seen.items() if now - ts > self._ttl]
        for k in stale:
            self._seen.pop(k, None)
        if key in self._seen:
            return False
        self._seen[key] = now
        return True


_NONCE_CACHE = _NonceCache()
_WEBHOOK_LIMITER = None  # инициализируется лениво (см. _webhook_limiter())


class RateLimitMiddlewareLimiter:
    """Скоростной лимит входящих вебхуков на provider (ТЗ 12.43)."""

    def __init__(self) -> None:
        from app.core.ratelimit import SlidingWindowLimiter

        self._limiter = SlidingWindowLimiter()

    def allow(self, provider: str) -> tuple[bool, int]:
        limit = settings.inbox_webhook_rate_limit_per_minute
        return self._limiter.check(f"inbox-webhook:{provider}", limit)


def _webhook_limiter() -> RateLimitMiddlewareLimiter:
    global _WEBHOOK_LIMITER
    if _WEBHOOK_LIMITER is None:
        _WEBHOOK_LIMITER = RateLimitMiddlewareLimiter()
    return _WEBHOOK_LIMITER


def _webhook_ip_allowed(client_ip: str) -> bool:
    """IP restrictions (ТЗ 12.43): CIDR-allowlist из настроек; пусто = выкл."""
    allowlist = (settings.inbox_webhook_ip_allowlist or "").strip()
    if not allowlist:
        return True
    import ipaddress

    try:
        addr = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    for cidr in allowlist.split(","):
        cidr = cidr.strip()
        if not cidr:
            continue
        try:
            if addr in ipaddress.ip_network(cidr, strict=False):
                return True
        except ValueError:
            continue
    return False


@router.post("/webhooks/incoming/{provider}")
async def incoming_webhook(provider: str, request: Request,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Проверка подписи → timestamp/nonce/replay-защита → IP allowlist →
    rate limit → inbox → событие (ТЗ 12.43, R-08-033/R-12-040)."""
    body = await request.body()
    # Rate limit на provider (ТЗ 12.43)
    allowed, retry_after = _webhook_limiter().allow(provider)
    if not allowed:
        raise ValidationFailed(
            "Превышен лимит входящих вебхуков для провайдера",
            details={"code": "RATE_LIMITED", "retry_after_seconds": retry_after})
    # IP restrictions (ТЗ 12.43)
    client_ip = request.client.host if request.client else "unknown"
    if not _webhook_ip_allowed(client_ip):
        raise ValidationFailed("Источник вебхука не входит в разрешённый список",
                               details={"code": "IP_FORBIDDEN"})
    # MASTER SPEC W8 (безопасность, ТЗ 12.43): подпись проверяется СЕРВЕРНЫМ
    # секретом (inbox_webhook_secret), а не секретом из запроса — секрет,
    # переданный в query/заголовке самим клиентом, не доказывает ничего.
    server_secret = settings.inbox_webhook_secret
    signature = request.headers.get("X-Signature", "")
    if server_secret:
        expected = hmac.new(server_secret.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise ValidationFailed("Неверная подпись webhook")
    # Timestamp freshness (ТЗ 12.43): защита от повторной отправки старых тел.
    timestamp_header = request.headers.get("X-Timestamp")
    if timestamp_header:
        try:
            ts = float(timestamp_header)
        except ValueError:
            raise ValidationFailed("X-Timestamp должен быть unix-временем (секунды)")
        import time as _time

        if abs(_time.time() - ts) > settings.inbox_webhook_timestamp_tolerance_seconds:
            raise ValidationFailed("X-Timestamp вне допустимого окна (replay?)",
                                   details={"code": "TIMESTAMP_STALE"})
    elif settings.inbox_webhook_require_timestamp:
        raise ValidationFailed("X-Timestamp обязателен (строгий режим ТЗ 12.43)",
                               details={"code": "TIMESTAMP_REQUIRED"})
    try:
        payload = json.loads(body or b"{}")
    except json.JSONDecodeError:
        raise ValidationFailed("Некорректный JSON")
    external_id = str(payload.get("event_id", hashlib.sha256(body).hexdigest()))
    # Nonce replay-защита (ТЗ 12.43): переданный X-Nonce не должен повторяться
    nonce = request.headers.get("X-Nonce")
    if nonce:
        if not _NONCE_CACHE.check_and_store(f"{auth.organization_id}:{nonce}"):
            raise ValidationFailed("Повторный X-Nonce (replay отклонён)",
                                   details={"code": "NONCE_REPLAYED"})
    # P0 INTEGRITY HARDENING: дедупликация в рамках организации — существование
    # события чужой организации не раскрывается (ТЗ 13.50)
    existing = (await session.execute(select(InboxEvent).where(
        InboxEvent.external_event_id == external_id,
        InboxEvent.organization_id == auth.organization_id))).scalars().first()
    if existing:
        return ok({"status": "DUPLICATE"})  # дедупликация (ТЗ 12.14, 14.44)
    session.add(InboxEvent(organization_id=auth.organization_id, source=provider,
                           event_type=str(payload.get("event_type", "external")),
                           external_event_id=external_id, payload=payload,
                           status="PENDING"))
    await session.commit()
    return ok({"status": "ACCEPTED",
               "security": {"signature_verified": bool(server_secret),
                            "timestamp_checked": bool(timestamp_header),
                            "nonce_checked": bool(nonce),
                            "ip_allowed": True, "rate_limit": True}})


# --- Исходящие webhooks (ТЗ 5.54, 8.39-8.41, 9.87, 12.44-12.45) ---

class WebhookEndpointIn(BaseModel):
    url: str
    events: list[str] = ["*"]
    description: str | None = None
    secret: str | None = None  # опционален: не передан — сгенерируем и вернём ОДИН раз


class WebhookStatusIn(BaseModel):
    status: str


_ALLOWED_WEBHOOK_STATUSES = ("ACTIVE", "PAUSED")


async def _has_secrets(session: AsyncSession, org_id: str) -> dict[str, bool]:
    """Карта endpoint_id → есть ли secret (колонка вне ORM-модели — raw SQL)."""
    from sqlalchemy import text

    rows = await session.execute(
        text("SELECT id, secret_encrypted FROM webhook_endpoints WHERE organization_id = :org"),
        {"org": org_id},
    )
    return {r[0]: bool(r[1]) for r in rows.fetchall()}


@router.get("/webhooks")
async def list_webhook_endpoints(session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    """Endpoints организации + счётчики доставок (ТЗ 8.40, 12.44)."""
    auth.require("integration.read")
    endpoints = (await session.execute(select(WebhookEndpoint).where(
        WebhookEndpoint.organization_id == auth.organization_id,
        WebhookEndpoint.status.in_(["ACTIVE", "PAUSED"]),
    ).order_by(WebhookEndpoint.created_at.desc()))).scalars().all()
    counters = {r[0]: r for r in (await session.execute(
        select(
            WebhookDelivery.endpoint_id,
            func.count(),
            func.sum(case((WebhookDelivery.status == "DELIVERED", 1), else_=0)),
            func.sum(case((WebhookDelivery.status == "DEAD", 1), else_=0)),
            func.sum(case((WebhookDelivery.status.in_(["RETRYING", "QUEUED"]), 1), else_=0)),
            func.max(WebhookDelivery.last_attempt_at),
        ).where(WebhookDelivery.organization_id == auth.organization_id)
        .group_by(WebhookDelivery.endpoint_id))).all()}
    secrets_map = await _has_secrets(session, auth.organization_id)
    result = []
    for e in endpoints:
        c = counters.get(e.id)
        result.append({
            "id": e.id, "url": e.url, "events": e.events or [],
            "description": e.description, "status": e.status,
            "has_secret": secrets_map.get(e.id, False),
            "created_at": e.created_at,
            "deliveries": {
                "total": int(c[1]) if c else 0,
                "delivered": int(c[2] or 0) if c else 0,
                "dead": int(c[3] or 0) if c else 0,
                "pending": int(c[4] or 0) if c else 0,
                "last_attempt_at": c[5] if c else None,
            },
        })
    return ok(result)


@router.post("/webhooks")
async def create_webhook_endpoint(body: WebhookEndpointIn,
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """Создать endpoint. secret опционален: передан — шифруем; нет — генерируем.
    Plaintext secret возвращается ровно один раз (ТЗ 8.49, 12.53)."""
    auth.require("integration.manage")
    from app.core.billing import enforce_limit_by_org_id

    await enforce_limit_by_org_id(session, auth.organization_id, "integrations")
    url_error = webhooks_service.validate_url(body.url)
    if url_error:
        raise ValidationFailed(url_error)
    events = [str(ev).strip() for ev in (body.events or []) if str(ev).strip()]
    if not events:
        raise ValidationFailed("Не указан список событий (events) — например [\"*\"] или [\"QUOTE_UPDATED\"]")
    secret_plain = body.secret or webhooks_service.generate_secret()
    endpoint = WebhookEndpoint(
        organization_id=auth.organization_id, url=body.url.strip(), events=events,
        description=(body.description or None), status="ACTIVE",
        secret_reference="webhook_endpoints.secret_encrypted",
    )
    session.add(endpoint)
    await session.flush()
    from sqlalchemy import text as _text

    await session.execute(_text("UPDATE webhook_endpoints SET secret_encrypted = :s WHERE id = :i"),
                          {"s": connectors.encrypt_secret(secret_plain), "i": endpoint.id})
    await audit_service.audit(session, entity_type="webhook_endpoint", entity_id=endpoint.id,
                              action="CREATE", new_value={"url": endpoint.url, "events": events},
                              source="INTEGRATION", organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": endpoint.id, "url": endpoint.url, "events": endpoint.events,
               "description": endpoint.description, "status": endpoint.status,
               "secret": secret_plain,
               "secret_notice": "Секрет показывается один раз — сохраните его: подпись X-MC-Signature считается по нему"})


async def _get_own_endpoint(session: AsyncSession, endpoint_id: str, org_id: str) -> WebhookEndpoint:
    endpoint = (await session.execute(select(WebhookEndpoint).where(
        WebhookEndpoint.id == endpoint_id,
        WebhookEndpoint.organization_id == org_id))).scalars().first()
    if not endpoint:
        raise NotFound("Webhook endpoint не найден")
    return endpoint


@router.patch("/webhooks/{endpoint_id}")
async def update_webhook_endpoint(endpoint_id: str, body: WebhookStatusIn,
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """Включение/пауза endpoint'а: status ACTIVE | PAUSED."""
    auth.require("integration.manage")
    endpoint = await _get_own_endpoint(session, endpoint_id, auth.organization_id)
    status = (body.status or "").strip().upper()
    if status not in _ALLOWED_WEBHOOK_STATUSES:
        raise ValidationFailed("status должен быть ACTIVE или PAUSED")
    endpoint.status = status
    await audit_service.audit(session, entity_type="webhook_endpoint", entity_id=endpoint.id,
                              action="UPDATE", new_value={"status": status},
                              source="INTEGRATION", organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": endpoint.id, "status": endpoint.status})


@router.delete("/webhooks/{endpoint_id}")
async def delete_webhook_endpoint(endpoint_id: str,
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    auth.require("integration.manage")
    endpoint = await _get_own_endpoint(session, endpoint_id, auth.organization_id)
    await session.delete(endpoint)
    await session.commit()
    return ok({"id": endpoint_id, "deleted": True})


@router.get("/webhooks/{endpoint_id}/deliveries")
async def list_webhook_deliveries(endpoint_id: str,
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """Последние 50 доставок endpoint'а: статус, попытки, код ответа, ошибка (ТЗ 12.44)."""
    auth.require("integration.read")
    await _get_own_endpoint(session, endpoint_id, auth.organization_id)
    rows = (await session.execute(select(WebhookDelivery).where(
        WebhookDelivery.endpoint_id == endpoint_id,
        WebhookDelivery.organization_id == auth.organization_id,
    ).order_by(WebhookDelivery.created_at.desc()).limit(50))).scalars().all()
    return ok([{
        "id": d.id, "event_id": d.event_id, "event_type": d.event_type,
        "status": d.status, "attempts": d.attempts, "response_code": d.response_code,
        "error": d.error, "last_attempt_at": d.last_attempt_at,
        "next_retry_at": d.next_retry_at, "created_at": d.created_at,
    } for d in rows])


@router.post("/webhooks/{endpoint_id}/deliveries/{delivery_id}/redeliver")
async def redeliver_webhook_delivery(endpoint_id: str, delivery_id: str,
                                     session: AsyncSession = Depends(get_session),
                                     auth: AuthContext = Depends(get_auth)):
    """Повторная доставка webhook (Wave-3 E2, ТЗ 8.41/12.44).

    Разрешена ТОЛЬКО для проблемных статусов (FAILED/RETRYING/DEAD): дубль
    доставки для QUEUED/SENT/DELIVERED запрещён (защита от повторной отправки —
    честный 422). DEAD/FAILED → RETRYING + немедленная постановка Job
    webhook.deliver; попытки/расписание начинаются заново. Аудит: REDELIVER.
    """
    auth.require("integration.manage")
    await _get_own_endpoint(session, endpoint_id, auth.organization_id)
    delivery = (await session.execute(select(WebhookDelivery).where(
        WebhookDelivery.id == delivery_id,
        WebhookDelivery.endpoint_id == endpoint_id,
        WebhookDelivery.organization_id == auth.organization_id))).scalars().first()
    if not delivery:
        raise NotFound("Доставка не найдена")
    if delivery.status in ("QUEUED", "SENT", "DELIVERED"):
        raise ValidationFailed(
            f"Повторная доставка не требуется: статус {delivery.status} — "
            "защита от дублей (redeliver только для FAILED/RETRYING/DEAD)")
    from app.core.db import utcnow

    old_status = delivery.status
    delivery.status = "RETRYING"
    delivery.attempts = 0
    delivery.next_retry_at = utcnow()
    await audit_service.audit(session, entity_type="webhook_delivery", entity_id=delivery.id,
                              action="REDELIVER",
                              old_value={"status": old_status},
                              new_value={"status": "RETRYING", "endpoint_id": endpoint_id,
                                         "event_type": delivery.event_type},
                              organization_id=auth.organization_id)
    await enqueue(session, job_type="webhook.deliver", queue="default",
                  payload={"delivery_id": delivery.id},
                  organization_id=auth.organization_id,
                  idempotency_key=f"webhook.redeliver:{delivery.id}",
                  priority=90)
    await session.commit()
    return ok({"status": "RETRYING", "id": delivery.id, "event_type": delivery.event_type,
               "attempts": 0})


@router.post("/webhooks/{endpoint_id}/test")
async def test_webhook_endpoint(endpoint_id: str,
                                session: AsyncSession = Depends(get_session),
                                auth: AuthContext = Depends(get_auth)):
    """Тестовая доставка события webhook.test — Job с высоким приоритетом (немедленно)."""
    auth.require("integration.manage")
    endpoint = await _get_own_endpoint(session, endpoint_id, auth.organization_id)
    delivery = WebhookDelivery(
        organization_id=auth.organization_id, endpoint_id=endpoint.id,
        event_id=new_uuid(), event_type="webhook.test",
        payload={"event_type": "webhook.test", "entity_type": "webhook_endpoint",
                 "entity_id": endpoint.id,
                 "payload": {"test": True, "description": endpoint.description}},
        status="QUEUED",
    )
    session.add(delivery)
    await session.flush()
    await jobs.enqueue(session, job_type="webhook.deliver", payload={"delivery_id": delivery.id},
                       organization_id=auth.organization_id, queue="default", priority=10,
                       idempotency_key=f"webhook.deliver:{delivery.id}")
    await session.commit()
    return ok({"delivery_id": delivery.id, "status": delivery.status,
               "message": "Тестовая доставка поставлена в очередь с высоким приоритетом"})


# --- Email: InboundMessage (ТЗ 8.21-8.26) ---
@router.get("/emails")
async def list_emails(session: AsyncSession = Depends(get_session), auth: AuthContext = Depends(get_auth)):
    auth.require("integration.read")
    rows = (await session.execute(select(EmailMessage).where(
        EmailMessage.organization_id == auth.organization_id).order_by(EmailMessage.created_at.desc()).limit(50))).scalars().all()
    return ok([{"id": e.id, "direction": e.direction, "sender": e.sender, "subject": e.subject,
                "classification": e.classification, "status": e.status,
                "entity_type": e.entity_type, "entity_id": e.entity_id} for e in rows])


class EmailInboundIn(BaseModel):
    sender: str
    subject: str = ""
    body_text: str = ""
    external_id: str | None = None
    thread_id: str | None = None


@router.post("/emails/inbound")
async def email_inbound(body: EmailInboundIn, session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Ручная/коннекторная доставка письма: полный Incoming Email Pipeline
    (ТЗ 12.10-12.14): HASH-дедуп → THREADING → CLASSIFY (9 классов, ТЗ 12.11)
    → LINK TO ENTITY («RE: RFQ 1045» → существующий RFQ, ТЗ 12.13)."""
    auth.require("integration.read")
    result = await email_pipeline.ingest_email(
        session, auth.organization_id,
        sender=body.sender, subject=body.subject, body_text=body.body_text,
        message_id=body.external_id, thread_id=body.thread_id, source="API")
    await session.commit()
    if result["status"] == "DUPLICATE":
        return ok({"status": "DUPLICATE", "id": result["id"]})
    linked = result["entity"].get("entity_type")
    return ok({"id": result["id"], "status": result["status"], "linked": linked,
               "classification": result["classification"]["type"],
               "thread_id": result["thread_id"],
               "pipeline_steps": result["steps"]})


# --- Импорт (ТЗ 5.53, 8.42-8.44, 12.34-12.37) ---
@router.post("/imports")
async def create_import(file: UploadFile = File(...), import_type: str = "EQUIPMENT",
                        session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """STAGING: файл сохраняется, колонки распознаются, пользователь подтверждает mapping."""
    auth.require("import.run")
    from app.core.billing import enforce_limit_by_org_id

    await enforce_limit_by_org_id(session, auth.organization_id, "import_export")
    data = await file.read()
    rows: list[list[str]] = []
    file_meta: dict = {}
    lower_name = (file.filename or "").lower()
    if lower_name.endswith((".xlsx", ".xls")):
        import io

        import openpyxl

        # W14 Block E (ТЗ 12.33): определение sheets/merged cells/formulas —
        # структура файла отдаётся клиенту до импорта (данные — с data_only).
        wb_struct = openpyxl.load_workbook(io.BytesIO(data), data_only=False)
        merged_total = sum(len(ws.merged_cells.ranges) for ws in wb_struct.worksheets)
        formula_cells = sum(
            1 for ws in wb_struct.worksheets
            for row in ws.iter_rows()
            for cell in row
            if isinstance(cell.value, str) and cell.value.startswith("="))
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        ws = wb.worksheets[0]
        rows = [[("" if c is None else str(c)) for c in row] for row in ws.iter_rows(values_only=True)]
        file_meta = {"sheets": wb.sheetnames,
                     "active_sheet": wb.active.title,
                     "merged_cells_ranges": merged_total,
                     "formula_cells": formula_cells}
    elif lower_name.endswith(".csv"):
        import csv as csv_mod
        import io

        # Excel (русская локаль) сохраняет CSV с «;» и BOM — определяем разделитель по образцу
        text = data.decode("utf-8-sig", errors="replace")
        sample = text[:4096]
        counts = {d: sample.count(d) for d in (",", ";", "\t")}
        delimiter = max(counts, key=lambda d: counts[d]) if counts else ","
        rows = list(csv_mod.reader(io.StringIO(text), delimiter=delimiter))
    elif lower_name.endswith(".json"):
        import json as _json
        import io

        # W14 Block E (R-08-037): JSON — реальный импорт: массив объектов → строки.
        try:
            parsed = _json.loads(data.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            raise ValidationFailed("Некорректный JSON")
        if isinstance(parsed, dict):
            parsed = parsed.get("rows") or parsed.get("items") or []
        if not isinstance(parsed, list) or not all(isinstance(r, dict) for r in parsed):
            raise ValidationFailed("Ожидается JSON-массив объектов или {rows: [...] }")
        header: list[str] = []
        for obj in parsed[:50]:
            for key in obj.keys():
                if key not in header:
                    header.append(key)
        rows = [header] + [[str(obj.get(col, "")) for col in header] for obj in parsed]
        file_meta = {"format": "JSON", "objects": len(parsed)}
    elif lower_name.endswith((".pdf", ".docx", ".xml")):
        # R-08-037 честно: конвертеры PDF/DOCX/XML не входят в контур (нет
        # внешних сервисов) — 415 Unsupported Media Type, не имитация импорта.
        raise UnsupportedMediaError(
            f"Формат {lower_name.rsplit('.', 1)[-1].upper()} не поддерживается импорт-движком "
            "(реальные: XLSX/CSV/JSON; PDF/DOCX/XML требуют конвертера — external-blocked)")
    else:
        raise UnsupportedMediaError("Поддерживаются XLSX, CSV и JSON")
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        raise ValidationFailed("Файл пуст")
    header = rows[0]
    data_rows = rows[1:]
    source_kind = ("XLSX" if lower_name.endswith((".xlsx", ".xls"))
                   else "JSON" if lower_name.endswith(".json") else "CSV")
    job = ImportJob(organization_id=auth.organization_id, import_type=import_type,
                    status="STAGING", source=source_kind,
                    file_name=file.filename, rows=rows[:2000])
    session.add(job)
    await session.commit()
    return ok({"id": job.id, "status": job.status, "columns": header,
               "rows_count": len(data_rows),
               "preview": data_rows[:5],
               "source": source_kind,
               "file_structure": file_meta or None,
               "suggested_mapping": suggest_mapping(header, import_type)})


# Распознавание полей: синонимы заголовков (RU/EN) → поля системы (ТЗ 12.35)
FIELD_SYNONYMS: dict[str, list[str]] = {
    "name": ["наименование", "название", "имя", "товар", "номенклатура", "продукция",
             "оборудование", "наименование позиции", "позиция", "name", "title", "product", "item"],
    "article": ["артикул", "арт", "арт.", "код", "code", "sku", "article", "номер модели", "partnumber"],
    "model": ["модель", "model", "мод."],
    "unit": ["ед", "ед.", "ед.изм", "ед.изм.", "единица", "единицы измерения", "измерения", "unit"],
    "price": ["цена", "цена закупки", "стоимость", "закупочная цена", "price", "cost", "закупка"],
    "quantity": ["количество", "кол", "кол-во", "кол.", "qty", "quantity", "штук"],
    "description": ["описание", "примечание", "комментарий", "характеристики", "description", "note", "comment"],
}


def suggest_mapping(header: list[str], import_type: str) -> dict:
    """Автораспознавание колонок: точное совпадение → подстрока (ТЗ 12.35)."""
    mapping: dict[str, str | None] = {}
    used: set[str] = set()
    for field_key, synonyms in FIELD_SYNONYMS.items():
        found = None
        for col in header:
            cl = col.lower().strip()
            if col in used:
                continue
            if cl in synonyms:
                found = col
                break
        if not found:
            for col in header:
                cl = col.lower().strip()
                if col in used:
                    continue
                if any(s in cl for s in synonyms):
                    found = col
                    break
        if found:
            used.add(found)
        mapping[field_key] = found
    return mapping


class ConfirmImportIn(BaseModel):
    mapping: dict
    # W14-Block B (R-05-053, ТЗ 5.53): confirm по умолчанию — DRY-RUN (только
    # валидация + отчёт); реальная запись — явно: dry_run=false, и только
    # ПОСЛЕ успешно пройденной валидации (статус VALIDATED).
    dry_run: bool = True


async def _validate_import_rows(session: AsyncSession, org_id: str, job: ImportJob,
                                mapping: dict) -> tuple[list[dict], list[dict], int]:
    """Валидация staging-строк с маппингом БЕЗ записи (стадия VALIDATION, ТЗ 5.53).

    Возвращает (valid_rows, errors, duplicates). valid_rows — готовые к записи
    поля Equipment; дедуп по имени/артикулу против каталога (ТЗ 12.37), ошибки —
    построчно {line, error}.
    """
    from app.models.equipment import Equipment

    rows = job.rows or []
    header = rows[0] if rows else []
    idx = {name: i for i, name in enumerate(header)}
    valid_rows: list[dict] = []
    errors: list[dict] = []
    duplicates = 0
    for line_no, row in enumerate(rows[1:], start=2):
        def cell(field: str) -> str:
            col = mapping.get(field)
            if not col or col not in idx or idx[col] >= len(row):
                return ""
            return str(row[idx[col]]).strip()
        name = cell("name")
        if not name:
            errors.append({"line": line_no, "error": "Нет наименования"})
            continue
        try:
            qty = float((cell("quantity") or "1").replace(",", "."))
        except ValueError:
            errors.append({"line": line_no, "error": "Некорректное количество"})
            continue
        if qty < 0:
            errors.append({"line": line_no, "error": "Отрицательное количество"})
            continue
        price_raw = cell("price").replace("\u00a0", "").replace(" ", "").replace(",", ".")
        try:
            price = float(price_raw) if price_raw else None
        except ValueError:
            errors.append({"line": line_no, "error": f"Некорректная цена: {cell('price')}"})
            continue
        article = cell("article") or None
        existing = (await session.execute(select(Equipment).where(
            Equipment.organization_id == org_id,
            Equipment.deleted_at.is_(None),
            func.lower(Equipment.name) == func.lower(name)))).scalars().first()
        if not existing and article:
            existing = (await session.execute(select(Equipment).where(
                Equipment.organization_id == org_id,
                Equipment.deleted_at.is_(None),
                func.lower(Equipment.part_number) == func.lower(article)))).scalars().first()
        if existing:
            duplicates += 1
            continue
        valid_rows.append({
            "line": line_no, "name": name, "article": article,
            "normalized_part_number": (article.upper().replace(" ", "").replace("-", "")
                                       if article else None),
            "model": cell("model") or None, "unit": cell("unit") or "шт",
            "price": price, "description": cell("description") or None, "quantity": qty,
        })
    return valid_rows, errors, duplicates


def _mapping_for_validation(job: ImportJob, explicit: dict | None) -> dict:
    """Маппинг для валидации: явный → подтверждённый → автораспознанный."""
    if explicit:
        return explicit
    rows = job.rows or []
    return job.mapping or suggest_mapping(rows[0] if rows else [], job.import_type)


@router.get("/imports/{import_id}/preview")
async def preview_import(import_id: str, mapping: str | None = None,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """PREVIEW: валидация staging-строк БЕЗ записи (ТЗ 5.53: STAGING → VALIDATION
    → PREVIEW → CONFIRM → IMPORT). Валидация с маппингом (query-параметр
    mapping=JSON, иначе подтверждённый/автораспознанный), переводит импорт в
    VALIDATED и возвращает отчёт: что попадёт в каталог, ошибки построчно, дубли."""
    import json as _json

    auth.require("import.run")
    job = (await session.execute(select(ImportJob).where(
        ImportJob.id == import_id, ImportJob.organization_id == auth.organization_id))).scalars().first()
    if not job:
        raise NotFound("Импорт не найден")
    if job.status in ("IMPORTED", "CONFIRMED"):
        raise ValidationFailed(f"Импорт в статусе {job.status} уже подтверждён — preview недоступен")
    try:
        explicit = _json.loads(mapping) if mapping else None
    except ValueError:
        raise ValidationFailed("mapping должен быть JSON-объектом {field: column}")
    mapping_used = _mapping_for_validation(job, explicit)
    valid_rows, errors, duplicates = await _validate_import_rows(
        session, auth.organization_id, job, mapping_used)
    if job.status == "STAGING":
        job.status = "VALIDATED"  # валидация пройдена → возможен confirm(dry_run=false)
    job.mapping = mapping_used
    job.stats = {"valid": len(valid_rows), "errors": len(errors), "duplicates": duplicates}
    job.error_report = errors[:100]
    await session.commit()
    return ok({"id": job.id, "status": job.status,
               "mapping_used": mapping_used,
               "stats": job.stats, "errors": job.error_report or [],
               "valid_preview": valid_rows[:5],
               "duplicates": duplicates})


@router.post("/imports/{import_id}/confirm",
             responses={202: {"description": "Реальная запись принята в обработку (ТЗ 5.5): {job_id, status}"}})
async def confirm_import(import_id: str, body: ConfirmImportIn,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """CONFIRM → IMPORT (ТЗ 5.53, 8.44, 12.37 — частичный импорт).

    dry_run=true (по умолчанию) — только валидация + отчёт, НИЧЕГО не пишется,
    импорт переводится в VALIDATED. dry_run=false — реальная запись в каталог,
    доступна ТОЛЬКО после валидации (статус VALIDATED): без валидации в
    production-таблицы писать нельзя (ТЗ 5.53) → 422 NEEDS_VALIDATION.

    W15-G (R-05-005, ТЗ 5.5): реальная запись — ДОЛГАЯ операция (до 2000 строк
    каталога в одной транзакции) → 202 Accepted + {job_id, status: QUEUED}.
    Выполнение — воркер (job_type=IMPORT_CONFIRM, идемпотентность по import_id:
    повторный confirm вернёт ТУ ЖЕ работу); результат — GET /jobs/{job_id}
    (result: stats) и GET /imports/{import_id} (status IMPORTED, stats,
    error_report). Обратная совместимость: синхронного ответа {stats} больше нет —
    клиенты, ждущие мгновенную запись, получают 202 и поллинг (ТЗ 5.5: large
    imports = 202).
    """
    auth.require("import.run")
    job = (await session.execute(select(ImportJob).where(
        ImportJob.id == import_id, ImportJob.organization_id == auth.organization_id))).scalars().first()
    if not job:
        raise NotFound("Импорт не найден")
    if body.dry_run:
        if job.status in ("IMPORTED", "CONFIRMED"):
            raise ValidationFailed(f"Импорт в статусе {job.status} уже выполнен")
        mapping_used = _mapping_for_validation(job, body.mapping)
        valid_rows, errors, duplicates = await _validate_import_rows(
            session, auth.organization_id, job, mapping_used)
        if job.status == "STAGING":
            job.status = "VALIDATED"
        job.mapping = mapping_used
        job.stats = {"valid": len(valid_rows), "errors": len(errors), "duplicates": duplicates}
        job.error_report = errors[:100]
        await session.commit()
        return ok({"id": job.id, "dry_run": True, "status": job.status,
                   "stats": job.stats, "errors": job.error_report or [],
                   "next": "Реальная запись: POST /imports/{id}/confirm с dry_run=false "
                           "(доступна только после успешной валидации)"})
    # реальный импорт — гейт валидации (ТЗ 5.53: без валидации в production нельзя)
    if job.status != "VALIDATED":
        raise ValidationFailed(
            "Реальный импорт доступен только после валидации: сначала "
            "GET /imports/{id}/preview или confirm с dry_run=true",
            details={"code": "NEEDS_VALIDATION", "status": job.status})
    mapping_used = _mapping_for_validation(job, body.mapping)
    # W15-G (R-05-005, ТЗ 5.5): реальная запись — через очередь (202 + job),
    # НЕ в HTTP-запросе. max_attempts=1 — честный fail-fast: частичная запись
    # каталога не ретраится молча; восстановление — admin requeue (jobs.fail).
    job_row = await jobs.enqueue(
        session, job_type="IMPORT_CONFIRM", queue="default",
        payload={"import_id": job.id, "mapping": mapping_used},
        organization_id=auth.organization_id,
        idempotency_key=f"import-confirm:{job.id}", max_attempts=1)
    await audit_service.audit(session, entity_type="import", entity_id=job.id,
                              action="IMPORT_CONFIRMED",
                              new_value={"job_id": job_row.id, "status": job_row.status},
                              source="API", organization_id=auth.organization_id)
    await session.commit()
    return accepted(job_row.id)


@router.get("/imports/{import_id}")
async def get_import(import_id: str, session: AsyncSession = Depends(get_session),
                     auth: AuthContext = Depends(get_auth)):
    """Стейджинг импорта: колонки, preview, предложенный маппинг, статус/отчёт."""
    auth.require("import.run")
    job = (await session.execute(select(ImportJob).where(
        ImportJob.id == import_id, ImportJob.organization_id == auth.organization_id))).scalars().first()
    if not job:
        raise NotFound("Импорт не найден")
    rows = job.rows or []
    data_rows = rows[1:]
    return ok({"id": job.id, "import_type": job.import_type, "status": job.status,
               "file_name": job.file_name, "columns": rows[0] if rows else [],
               "rows_count": len(data_rows), "preview": data_rows[:5],
               "mapping": job.mapping, "stats": job.stats,
               "error_report": job.error_report or [],
               "suggested_mapping": suggest_mapping(rows[0] if rows else [], job.import_type)})


# ===========================================================================
# W14 BLOCK E: интеграции (ТЗ ч.8 §8.24-8.65, ч.12 §12.x)
# ===========================================================================

# --- Каталог коннекторов (R-08-024/028, ТЗ 8.28-8.29) -----------------------
@router.get("/integrations/catalog")
async def integrations_catalog(auth: AuthContext = Depends(get_auth)):
    """Каталог типов коннекторов Email/CRM/ERP/Warehouse/Supplier/Storage/Messaging
    со СТАТУСОМ каждого (mock | adapter-no-creds | external-blocked) — без
    выдачи mock за live-доступ."""
    auth.require("integration.read")
    return ok(sdk_providers.catalog())


# --- Контракт коннектора (R-12-069, ТЗ 12.72) -------------------------------
async def _get_integration_or_404(session: AsyncSession, integration_id: str,
                                  org_id: str) -> Integration:
    integration = (await session.execute(select(Integration).where(
        Integration.id == integration_id,
        Integration.organization_id == org_id))).scalars().first()
    if not integration:
        raise NotFound("Интеграция не найдена")
    return integration


@router.get("/integrations/{integration_id}/contract")
async def integration_contract(integration_id: str,
                               session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    """Connector Contract (ТЗ 12.72): supported_entities/operations,
    authentication, rate_limits, webhook_support, sync_strategies,
    error_mapping + предпочитаемая стратегия (ТЗ 12.61)."""
    auth.require("integration.read")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    contract = sdk_providers.contract_for_provider(integration.provider)
    if contract is None:
        raise NotFound(f"Контракт провайдера «{integration.provider}» не декларирован")
    state = await integration_sync.connector_state_for(
        session, auth.organization_id, integration.id)
    return ok({**contract,
               "integration_id": integration.id,
               "preferred_sync_strategy": integration_sync.resolve_sync_strategy(integration, state),
               "mode": state.mode})


# --- Integration Sandbox режимы (R-12-067, ТЗ 12.70) ------------------------
class ConnectorModeIn(BaseModel):
    mode: str  # TEST | PRODUCTION


@router.post("/integrations/{integration_id}/mode")
async def set_connector_mode(integration_id: str, body: ConnectorModeIn,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Режим TEST/PRODUCTION (ТЗ 12.70). TEST: реальные внешние вызовы
    запрещены (гард SDK); PRODUCTION требует живого адаптера + credentials —
    mock-провайдеры в PRODUCTION честно отклоняются."""
    auth.require("integration.manage")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    mode = (body.mode or "").strip().upper()
    if mode not in ("TEST", "PRODUCTION"):
        raise ValidationFailed("mode должен быть TEST или PRODUCTION")
    state = await integration_sync.connector_state_for(
        session, auth.organization_id, integration.id)
    state.mode = mode
    integration.is_sandbox = mode == "TEST"
    note = None
    if mode == "PRODUCTION" and sdk_providers.MOCK_CONNECTORS.get(integration.provider):
        note = ("Провайдер — mock-коннектор SDK: в PRODUCTION его синхронизации будут "
                "честно отклоняться (ТЗ 12.70: реальный вызов требует живого адаптера)")
    await audit_service.audit(session, entity_type="integration", entity_id=integration.id,
                              action="SET_MODE", new_value={"mode": mode},
                              source="INTEGRATION", organization_id=auth.organization_id)
    await session.commit()
    return ok({"integration_id": integration.id, "mode": mode, "note": note})


# --- Integration Jobs: тяжёлая синхронизация через workers (R-12-048, ТЗ 12.51)
@router.post("/integrations/{integration_id}/jobs")
async def enqueue_integration_job(integration_id: str,
                                  body: dict | None = None,
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """API → Job → Queue → Worker → Result (ТЗ 12.51): тяжёлая синхронизация
    не выполняется в HTTP-запросе. correlation_id (ТЗ 12.80) переносится в
    payload job'а и возвращается клиенту для трассировки цепочки."""
    auth.require("integration.manage")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    payload = job_payload_correlation({"integration_id": integration.id,
                                       "trigger": "api"})
    job = await jobs.enqueue(session, job_type="integration.sync", payload=payload,
                             organization_id=auth.organization_id, queue="default",
                             priority=30, idempotency_key=None)
    session.add(IntegrationEvent(
        organization_id=auth.organization_id, integration_id=integration.id,
        direction="IN", event_type="SYNC_JOB_ENQUEUED", status="PENDING",
        request_metadata={"job_id": job.id,
                          "correlation_id": payload["correlation_id"]}))
    await session.commit()
    from app.core.envelope import current_request_id
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=202, content={
        "data": {"job_id": job.id, "status": "QUEUED",
                 "correlation_id": payload["correlation_id"],
                 "provider": integration.provider},
        "meta": {"request_id": current_request_id()}})


# --- Entity Mapping API (R-12-059/060/061, ТЗ 12.62-12.64) -------------------
@router.get("/integrations/{integration_id}/mappings")
async def list_sync_mappings(integration_id: str,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Entity Mapping интеграции (ТЗ 12.62): external/verno-пара, свежесть
    (last_synced_at — R-12-082), sync_status, качество данных, provenance."""
    auth.require("integration.read")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    rows = (await session.execute(select(SyncMapping).where(
        SyncMapping.organization_id == auth.organization_id,
        SyncMapping.integration_id == integration.id)
        .order_by(SyncMapping.last_synced_at.desc()).limit(200))).scalars().all()
    return ok([{
        "id": m.id, "external_system": m.external_system,
        "external_entity_type": m.external_entity_type, "external_id": m.external_id,
        "verno_entity_type": m.verno_entity_type, "verno_entity_id": m.verno_entity_id,
        "sync_strategy": m.sync_strategy, "sync_direction": m.sync_direction,
        "last_synced_at": m.last_synced_at, "sync_status": m.sync_status,
        "mapping_status": m.mapping_status, "confidence": m.confidence,
        "suggested_by": m.suggested_by, "data_quality": m.data_quality,
        "provenance": m.provenance,
    } for m in rows])


class MappingSuggestIn(BaseModel):
    external_system: str
    external_entity_type: str = "sku"
    records: list[dict]  # [{external_id|sku, name, model, article}]


@router.post("/integrations/mappings/suggest")
async def suggest_mappings(body: MappingSuggestIn,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """AI-Assisted Mapping (ТЗ 12.64): AI suggestion → validation → mapping
    (не наоборот). Предложения НЕ создают mapping — требует подтверждения
    человеком (POST /integrations/mappings/confirm)."""
    auth.require("integration.read")
    if not body.records:
        raise ValidationFailed("Не переданы записи для сопоставления")
    suggestions = await integration_sync.suggest_entity_mapping(
        session, auth.organization_id,
        external_system=body.external_system,
        external_entity_type=body.external_entity_type,
        external_records=body.records)
    return ok({"suggestions": suggestions,
               "engine_note": "suggestion-движок детерминированный (mock-AI); "
                              "подтверждение — вручную (ТЗ 12.64)"})


class MappingConfirmIn(BaseModel):
    suggestion: dict
    integration_id: str | None = None
    verno_entity_id: str | None = None  # человек мог исправить предложение


@router.post("/integrations/mappings/confirm")
async def confirm_mapping(body: MappingConfirmIn,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Человек подтверждает соответствие → mapping CONFIRMED (ТЗ 12.64)."""
    auth.require("integration.manage")
    if not isinstance(body.suggestion, dict) or not body.suggestion:
        raise ValidationFailed("suggestion обязателен")
    mapping = await integration_sync.confirm_mapping_suggestion(
        session, auth.organization_id, suggestion=body.suggestion,
        integration_id=body.integration_id, confirmed_by=auth.user_id,
        verno_entity_id=body.verno_entity_id)
    await audit_service.audit(session, entity_type="sync_mapping", entity_id=mapping.id,
                              action="MAPPING_CONFIRMED",
                              new_value={"external_id": mapping.external_id,
                                         "verno_entity_id": mapping.verno_entity_id,
                                         "suggested_by": "AI"},
                              source="INTEGRATION", organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": mapping.id, "mapping_status": mapping.mapping_status,
               "confidence": mapping.confidence,
               "verno_entity_id": mapping.verno_entity_id})


# --- Conflict Resolution (R-08-047, ТЗ 8.52, 12.17-12.18) --------------------
@router.get("/integrations/conflicts")
async def list_sync_conflicts(session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """SYNC_CONFLICT очереди (ТЗ 8.52): неразрешённые + последние разрешённые."""
    auth.require("integration.read")
    rows = (await session.execute(select(SyncConflict).where(
        SyncConflict.organization_id == auth.organization_id)
        .order_by(SyncConflict.created_at.desc()).limit(100))).scalars().all()
    return ok([{
        "id": c.id, "entity_type": c.entity_type, "entity_id": c.entity_id,
        "external_system": c.external_system,
        "external_entity_type": c.external_entity_type, "external_id": c.external_id,
        "field_name": c.field_name, "verno_value": c.verno_value,
        "external_value": c.external_value, "policy": c.policy,
        "resolution": c.resolution, "resolved_by": c.resolved_by,
        "resolved_at": c.resolved_at, "correlation_id": c.correlation_id,
        "created_at": c.created_at,
    } for c in rows])


class ConflictResolveIn(BaseModel):
    resolution: str  # USE_VERNO | USE_EXTERNAL | MERGE | MANUAL_REVIEW
    payload: dict = {}


@router.post("/integrations/conflicts/{conflict_id}/resolve")
async def resolve_conflict_api(conflict_id: str, body: ConflictResolveIn,
                               session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    """Ручное разрешение конфликта (ТЗ 8.52/12.18): решение аудируется."""
    auth.require("integration.manage")
    conflict = (await session.execute(select(SyncConflict).where(
        SyncConflict.id == conflict_id,
        SyncConflict.organization_id == auth.organization_id))).scalars().first()
    if not conflict:
        raise NotFound("Конфликт не найден")
    try:
        await integration_sync.resolve_conflict(
            session, auth.organization_id, conflict, resolution=body.resolution,
            resolved_by=auth.user_id, resolution_payload=body.payload)
    except ValueError as exc:
        raise ValidationFailed(str(exc))
    await audit_service.audit(session, entity_type="sync_conflict", entity_id=conflict.id,
                              action="CONFLICT_RESOLVED",
                              new_value={"resolution": body.resolution,
                                         "field": conflict.field_name},
                              source="INTEGRATION", organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": conflict.id, "resolution": conflict.resolution,
               "resolved_by": conflict.resolved_by})


# --- OAuth2 для внешних систем (R-08-051/R-12-051, ТЗ 8.56, 12.54) ----------
class OAuthAuthorizeIn(BaseModel):
    scopes: list[str] = []
    redirect_uri: str | None = None


@router.post("/integrations/{integration_id}/oauth/authorize")
async def oauth_authorize(integration_id: str, body: OAuthAuthorizeIn,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Authorization → Consent (ТЗ 12.54). В TEST — mock-URL авторизации
    (честно помечен mock); PRODUCTION без credentials провайдера — честный
    422 external-blocked (credentials не выданы)."""
    auth.require("integration.manage")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    state = await integration_sync.connector_state_for(
        session, auth.organization_id, integration.id)
    oauth_state = new_correlation_id(prefix="oauth")
    cfg = dict(state.sandbox_configuration or {})
    cfg["oauth_state"] = oauth_state
    cfg["oauth_scopes"] = body.scopes
    state.sandbox_configuration = cfg
    await session.commit()
    if state.mode == "TEST":
        return ok({"authorization_url": f"https://oauth.mock.local/authorize?"
                                        f"state={oauth_state}&scope={'+'.join(body.scopes)}",
                   "state": oauth_state, "mock": True,
                   "note": "TEST-режим: авторизация mock-провайдера (ТЗ 12.70)"})
    raise ValidationFailed(
        "PRODUCTION-авторизация требует зарегистрированного OAuth-приложения "
        "провайдера (client_id/secret отсутствуют) — external-blocked",
        details={"code": "EXTERNAL_BLOCKED"})


class OAuthTokenIn(BaseModel):
    code: str
    state: str


@router.post("/integrations/{integration_id}/oauth/token")
async def oauth_token(integration_id: str, body: OAuthTokenIn,
                      session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Token exchange (ТЗ 12.54): Access Token + Refresh Token ШИФРОВАННО в
    connector_credentials (R-08-051). Токены через API не возвращаются."""
    auth.require("integration.manage")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    state = await integration_sync.connector_state_for(
        session, auth.organization_id, integration.id)
    cfg = state.sandbox_configuration or {}
    if cfg.get("oauth_state") != body.state:
        raise ValidationFailed("state не соответствует начатой авторизации (CSRF)")
    if state.mode == "TEST":
        from app.services import credential_vault

        cred = await credential_vault.store_oauth_tokens(
            session, organization_id=auth.organization_id,
            integration_id=integration.id,
            access_token=f"mock-access-{new_correlation_id('at')}",
            refresh_token=f"mock-refresh-{new_correlation_id('rt')}",
            token_type="Bearer", scope=" ".join(cfg.get("oauth_scopes") or []),
            expires_in=3600, provider_user=auth.user_id)
        await audit_service.audit(session, entity_type="integration",
                                  entity_id=integration.id, action="OAUTH_TOKEN_STORED",
                                  new_value={"kind": "OAUTH2", "mode": "TEST (mock)"},
                                  source="INTEGRATION", organization_id=auth.organization_id)
        await session.commit()
        return ok({"credential_id": cred.id, "status": cred.status,
                   "expires_at": cred.expires_at, "mock": True,
                   "note": "токены сохранены шифрованно (Fernet); наружу не возвращаются"})
    raise ValidationFailed("PRODUCTION token exchange требует credentials провайдера — "
                           "external-blocked", details={"code": "EXTERNAL_BLOCKED"})


@router.post("/integrations/{integration_id}/oauth/refresh")
async def oauth_refresh(integration_id: str,
                        session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Refresh Token → новый Access Token (ТЗ 12.54); ротация шифрованного блоба."""
    auth.require("integration.manage")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    state = await integration_sync.connector_state_for(
        session, auth.organization_id, integration.id)
    if state.mode != "TEST":
        raise ValidationFailed("PRODUCTION refresh требует credentials провайдера — "
                               "external-blocked", details={"code": "EXTERNAL_BLOCKED"})
    from app.services import credential_vault

    try:
        cred = await credential_vault.refresh_credentials(
            session, organization_id=auth.organization_id,
            integration_id=integration.id,
            new_access_token=f"mock-access-{new_correlation_id('at')}",
            expires_in=3600)
    except LookupError:
        raise NotFound("Активные credentials не найдены — сначала authorize/token")
    await session.commit()
    return ok({"credential_id": cred.id, "status": cred.status,
               "expires_at": cred.expires_at, "rotated_at": cred.rotated_at,
               "mock": True})


@router.post("/integrations/{integration_id}/oauth/revoke")
async def oauth_revoke(integration_id: str,
                       session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    """Отзыв credentials (revocable, ТЗ 12.54)."""
    auth.require("integration.manage")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    from app.services import credential_vault

    revoked = await credential_vault.revoke_credentials(
        session, organization_id=auth.organization_id, integration_id=integration.id)
    await audit_service.audit(session, entity_type="integration",
                              entity_id=integration.id, action="OAUTH_REVOKED",
                              new_value={"revoked": revoked},
                              source="INTEGRATION", organization_id=auth.organization_id)
    await session.commit()
    return ok({"revoked": revoked})


@router.get("/integrations/{integration_id}/credentials")
async def list_credentials(integration_id: str,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Метаданные credentials БЕЗ секретов (ТЗ 12.53): kind/status/expiry."""
    auth.require("integration.read")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    from app.services import credential_vault

    rows = (await session.execute(select(ConnectorCredential).where(
        ConnectorCredential.organization_id == auth.organization_id,
        ConnectorCredential.integration_id == integration.id)
        .order_by(ConnectorCredential.created_at.desc()))).scalars().all()
    return ok([credential_vault.credential_metadata(c) for c in rows])


# --- Rate Limiting коннектора (R-12-049, ТЗ 12.52) ---------------------------
_RATE_LIMITERS: dict[str, object] = {}


@router.get("/integrations/{integration_id}/rate-limit")
async def integration_rate_limit(integration_id: str,
                                 session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    """Лимиты коннектора (ТЗ 12.52): requests/minute, requests/hour,
    concurrency + фактическое потребление бакета этой интеграции."""
    auth.require("integration.read")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    contract = sdk_providers.contract_for_provider(integration.provider) or {}
    limits = contract.get("rate_limits") or {"requests_per_minute": 60,
                                            "requests_per_hour": 1000, "concurrency": 4}
    limiter = _RATE_LIMITERS.get(integration.id)
    usage = limiter.status() if limiter else {"minute_used": 0, "hour_used": 0,
                                              "total_allowed": 0, "total_rejected": 0}
    return ok({"integration_id": integration.id, "provider": integration.provider,
               "limits": limits, "usage": usage,
               "note": "токен-бакет в памяти процесса (один инстанс — честно); "
                       "для кластера требуется shared store"})


# --- Retry Policy (R-12-042, ТЗ 12.45) ---------------------------------------
@router.get("/integrations/retry-policy")
async def retry_policy(auth: AuthContext = Depends(get_auth)):
    """Политика повторов интеграций (ТЗ 12.45): 1м/5м/15м/1ч/6ч; попытки
    конфигурируются (webhook MAX_ATTEMPTS, job max_attempts)."""
    auth.require("integration.read")
    from app.services.webhooks import MAX_ATTEMPTS as WEBHOOK_MAX_ATTEMPTS
    from app.services.webhooks import RETRY_DELAYS_SECONDS as WEBHOOK_DELAYS

    return ok({
        "webhook_delivery": {"delays_seconds": list(WEBHOOK_DELAYS),
                             "delays_human": ["1м", "5м", "15м", "1ч", "6ч"],
                             "max_attempts": WEBHOOK_MAX_ATTEMPTS,
                             "terminal_status": "DEAD (DLQ, R-12-056)"},
        "outbox_events": {"max_retries": 3, "delays_seconds": [60, 300]},
        "jobs": {"default_max_attempts": 3,
                 "backoff_seconds": [2, 8, 30],
                 "jitter": "±20% (thundering herd protection)"},
        "configurable": "max_attempts задаётся при enqueue (jobs.enqueue(max_attempts=...))",
    })


# --- Warehouse Sync + Warehouse Truth (R-12-022/023, ТЗ 12.25-12.26) ---------
class WarehouseSyncIn(BaseModel):
    excel_records: list[dict] = []  # [{sku, quantity, recorded_at}] — второй источник (ТЗ 12.26)
    seeded_records: dict | None = None  # TEST-only: fixture склада mock-коннектора


@router.post("/integrations/{integration_id}/warehouse/sync")
async def warehouse_sync_api(integration_id: str, body: WarehouseSyncIn,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Складская синхронизация (ТЗ 12.25) + Warehouse Truth (ТЗ 12.26):
    склад 50 vs Excel 40 → CONFLICT (оба значения сохраняются) + configured
    source priority; молчаливого выбора значения нет."""
    auth.require("integration.manage")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    if integration.provider not in ("warehouse_mock", "moysklad", "warehouse"):
        raise ValidationFailed(
            f"Провайдер «{integration.provider}» не является складским коннектором")
    result = await integration_sync.warehouse_sync(
        session, auth.organization_id, integration, excel_records=body.excel_records,
        seeded_records=body.seeded_records)
    await session.commit()
    return ok(result)


# --- ERP Sync: PO → ERP → Accounting → status (R-12-020, ТЗ 12.22-12.23) -----
@router.post("/integrations/{integration_id}/erp/orders/{po_id}/push")
async def erp_push_order(integration_id: str, po_id: str,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """VERNO Purchase Order → ERP → Accounting → status → VERNO (ТЗ 12.23).
    TEST: mock-ERP (честно); PRODUCTION без ERP — честный external-blocked."""
    auth.require("integration.manage")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    from app.models.procurement import PurchaseOrder

    po = (await session.execute(select(PurchaseOrder).where(
        PurchaseOrder.id == po_id,
        PurchaseOrder.organization_id == auth.organization_id))).scalars().first()
    if not po:
        raise NotFound("Заказ поставщику не найден")
    result = await integration_sync.erp_push_purchase_order(
        session, auth.organization_id, integration, po)
    await session.commit()
    if not result.get("ok"):
        raise ValidationFailed("; ".join(result.get("errors") or ["push failed"]),
                               details={"code": "ERP_PUSH_BLOCKED"})
    return ok(result)


# --- CRM write-back: WIN → CRM Deal Updated (R-12-014, ТЗ 12.17-12.18) --------
@router.post("/integrations/{integration_id}/crm/leads/{lead_id}/push")
async def crm_push_lead(integration_id: str, lead_id: str,
                        session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Вернуть статус лида (WIN/...) в CRM (ТЗ 12.17: цепочка CRM Deal → Lead →
    RFQ → Quote → WIN → CRM Deal Updated). TEST: mock-CRM (честно);
    PRODUCTION без CRM-credentials — честный external-blocked."""
    auth.require("integration.manage")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    from app.models.commercial import Lead

    lead = (await session.execute(select(Lead).where(
        Lead.id == lead_id,
        Lead.organization_id == auth.organization_id))).scalars().first()
    if not lead:
        raise NotFound("Лид не найден")
    result = await integration_sync.crm_push_lead_status(
        session, auth.organization_id, integration, lead)
    await session.commit()
    if not result.get("ok"):
        raise ValidationFailed("; ".join(result.get("errors") or ["push failed"]),
                               details={"code": "CRM_PUSH_BLOCKED"})
    return ok(result)


# --- Supplier Price Import (R-12-024/025/026, ТЗ 12.27-12.30) -----------------
class SupplierPriceImportIn(BaseModel):
    supplier_id: str
    rows: list[dict]  # [{article|sku, name, price, currency, availability}]
    source: str = "API"


@router.post("/integrations/{integration_id}/supplier/prices/import")
async def supplier_prices_import(integration_id: str, body: SupplierPriceImportIn,
                                 session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    """IMPORT→MAP→VALIDATE→MATCH EQUIPMENT→UPDATE OFFER→PRICE HISTORY (ТЗ 12.28)
    + Supplier Mapping SKU↔Equipment (ТЗ 12.29) + history append (ТЗ 12.30).
    Архитектурное правило ТЗ 12.32: AI не имеет прямого доступа к supplier API —
    эндпоинт доступен только пользователю с integration.manage."""
    auth.require("integration.manage")
    await _get_integration_or_404(session, integration_id, auth.organization_id)
    if not body.rows:
        raise ValidationFailed("Не переданы строки прайса")
    from app.models.commercial import Supplier

    supplier = (await session.execute(select(Supplier).where(
        Supplier.id == body.supplier_id,
        Supplier.organization_id == auth.organization_id))).scalars().first()
    if not supplier:
        raise NotFound("Поставщик не найден")
    report = await integration_sync.supplier_price_import(
        session, auth.organization_id, supplier.id, body.rows, source=body.source)
    await audit_service.audit(session, entity_type="supplier_price_import",
                              entity_id=supplier.id, action="IMPORT",
                              new_value={"received": report["received"],
                                         "offers_updated": report["offers_updated"],
                                         "history_appended": report["history_appended"]},
                              source="INTEGRATION", organization_id=auth.organization_id)
    await session.commit()
    return ok(report)


# --- SDK sync (TEST: mock-коннекторы через integration jobs) ------------------
@router.post("/integrations/{integration_id}/sync-sdk")
async def sync_sdk(integration_id: str,
                   body: dict | None = None,
                   session: AsyncSession = Depends(get_session),
                   auth: AuthContext = Depends(get_auth)):
    """Синхронизация через SDK-коннектора (TEST: mock; честный статус).
    R-12-057: стратегия — авто (предпочтительный порядок ТЗ 12.61) или явная."""
    auth.require("integration.manage")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    body = body or {}
    strategy = (body.get("strategy") or "").strip().upper() or None
    if strategy and strategy not in ("WEBHOOK", "INCREMENTAL", "SCHEDULED", "FULL"):
        raise ValidationFailed("strategy: WEBHOOK|INCREMENTAL|SCHEDULED|FULL")
    seeded = body.get("seeded_records") or None
    result = await integration_sync.sync_connector_entities(
        session, auth.organization_id, integration, entity_type=body.get("entity_type"),
        strategy=strategy, seeded_records=seeded)
    await session.commit()
    return ok(result)


# ===========================================================================
# W15 BLOCK E: внутренняя полнота интеграций (R-12-004, R-08-029, R-08-019,
#              R-08-036, R-08-052)
# ===========================================================================

# --- Матрица транспортов ТЗ 12.7 (R-12-004) ---------------------------------
@router.get("/integrations/transports")
async def integration_transports(auth: AuthContext = Depends(get_auth)):
    """Матрица типов интеграций (ТЗ 12.7) со СТАТУСОМ реализации:
    REST/Webhooks/SMTP/IMAP/CSV/XLSX/JSON — уже были; XML/EDIFACT/X12/FTP —
    W15-E (services/import_parsers); SFTP — контракт + честный NOT_INSTALLED;
    GraphQL/SOAP/POP3/PDF — DECLARED (провайдеров нет)."""
    auth.require("integration.read")
    return ok({"transports": connectors.transports_matrix(),
               "formats": __import__("app.services.import_parsers", fromlist=["format_registry"])
                          .format_registry()})


# --- Supplier импорт XML/EDI (R-08-029, ТЗ 8.34) -----------------------------
@router.post("/integrations/supplier/import")
async def supplier_file_import(file: UploadFile = File(...),
                               supplier_id: str = Form(""),
                               session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    """Импорт прайс-файла поставщика: XML / EDIFACT / X12 (ТЗ 8.34, R-08-029).

    parse → validate (обязательные поля, единицы, валюта) → upsert
    (дедуп supplier+part_number: Equipment/SupplierOffer/SupplierPriceHistory)
    → отчёт {received, created, updated, skipped, skipped_rows[{line, reason}],
    history_appended}. Нормализация в модели app/models/equipment.py:72-106:
    SupplierProduct→Equipment, SupplierOffer/Availability/LeadTime→SupplierOffer,
    SupplierPrice→SupplierPriceHistory (append-only, ТЗ 12.30)."""
    auth.require("integration.manage")
    if not supplier_id:
        raise ValidationFailed("Не указан supplier_id")
    from app.models.commercial import Supplier

    supplier = (await session.execute(select(Supplier).where(
        Supplier.id == supplier_id,
        Supplier.organization_id == auth.organization_id))).scalars().first()
    if not supplier:
        raise NotFound("Поставщик не найден")
    raw = await file.read()
    from app.services.import_parsers import import_supplier_file

    try:
        report = await import_supplier_file(
            session, auth.organization_id, supplier_id, file.filename, raw,
            source="IMPORT")
    except ValueError as exc:
        raise ValidationFailed(f"Файл прайса не разобран: {exc}")
    await audit_service.audit(session, entity_type="supplier_price_import",
                              entity_id=supplier_id, action="IMPORT",
                              new_value={"format": report.get("format"),
                                         "received": report.get("received"),
                                         "created": report.get("created"),
                                         "updated": report.get("updated"),
                                         "skipped": report.get("skipped")},
                              source="INTEGRATION", organization_id=auth.organization_id)
    await session.commit()
    return ok(report)


# --- Email MIME inbound (R-08-019, ТЗ 8.21-8.23) -----------------------------
@router.post("/integrations/email/mime-inbound")
async def email_mime_inbound(request: Request,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Доставка сырого письма (.eml/RFC822) → Message Normalizer → Attachment
    Extractor → Document Pipeline (ТЗ 8.21). Вложения сохраняются СУЩЕСТВУЮЩИМ
    сервисом inbox_attachments (→ document_service.create_document), дедуп по
    Message-ID: повторная доставка возвращает DUPLICATE без создания дубля."""
    auth.require("integration.read")
    raw = await request.body()
    from app.services.import_parsers import ingest_mime_email

    try:
        result = await ingest_mime_email(session, auth.organization_id, raw,
                                         source="EMAIL")
    except ValueError as exc:
        raise ValidationFailed(f"Письмо не принято: {exc}")
    await session.commit()
    return ok(result)


# --- Универсальная DLQ (R-08-036, ТЗ 8.41) -----------------------------------
@router.get("/integrations/dlq")
async def integration_dlq(session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Единая DLQ ВСЕХ исходящих каналов (webhook/email/messaging) + счётчики:
    DEAD/RETRYING webhook-доставки (ТЗ 8.40-8.41) + FAILED доставки
    notification-каналов (Telegram/Slack/Teams/Email)."""
    auth.require("integration.read")
    return ok(await webhooks_service.dlq_entries(session, auth.organization_id))


@router.post("/integrations/dlq/{delivery_id}/resend")
async def integration_dlq_resend(delivery_id: str,
                                 session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    """Admin re-send из DLQ (ТЗ 8.41: «администратор может повторить отправку»).

    Универсально для webhook/email/messaging: запись переводится в QUEUED и
    повторно ставится в ЕДИНУЮ очередь доставки (jobs, idempotency по
    delivery+attempt). Факт доставки — честный: его фиксирует воркер."""
    auth.require("integration.manage")
    try:
        result = await webhooks_service.dlq_resend(session, auth.organization_id,
                                                   delivery_id)
    except LookupError:
        raise NotFound("Запись DLQ не найдена")
    except ValueError as exc:
        raise ValidationFailed(str(exc))
    await audit_service.audit(session, entity_type="dlq_delivery",
                              entity_id=delivery_id, action="RESEND",
                              new_value=result, source="INTEGRATION",
                              organization_id=auth.organization_id)
    await session.commit()
    return ok(result)


# --- Per-integration rate limit override (R-08-052, ТЗ 8.57, 12.52) ----------
class IntegrationRateLimitIn(BaseModel):
    requests_per_minute: int | None = None  # default-лимит интеграции
    limits: dict | None = None              # полная карта: {default|ai|search|...: N}


@router.post("/integrations/{integration_id}/rate-limit")
async def set_integration_rate_limit(integration_id: str, body: IntegrationRateLimitIn,
                                     session: AsyncSession = Depends(get_session),
                                     auth: AuthContext = Depends(get_auth)):
    """Override лимита интеграции (ТЗ 8.57: integration_id > org > категория >
    глобальный). Значение сохраняется в ConnectorState.rate_limits (ТЗ 12.52)
    и немедленно применяется in-process (единый бакет X-Integration-ID).
    requests_per_minute=null снимает override."""
    auth.require("integration.manage")
    integration = await _get_integration_or_404(session, integration_id, auth.organization_id)
    limits: dict = dict(body.limits or {})
    if body.requests_per_minute is not None:
        if body.requests_per_minute < 1 or body.requests_per_minute > 100000:
            raise ValidationFailed("requests_per_minute: от 1 до 100000")
        limits["requests_per_minute"] = int(body.requests_per_minute)
    from app.core.ratelimit import apply_connector_rate_limits

    state = await integration_sync.connector_state_for(
        session, auth.organization_id, integration.id)
    state.rate_limits = limits or {}
    apply_connector_rate_limits(integration.id, limits or None)
    await audit_service.audit(session, entity_type="integration", entity_id=integration.id,
                              action="SET_RATE_LIMIT", new_value=limits,
                              source="INTEGRATION", organization_id=auth.organization_id)
    await session.commit()
    from app.core.ratelimit import LIMIT_RESOLVER

    return ok({"integration_id": integration.id, "rate_limits": limits or {},
               "effective_requests_per_minute": LIMIT_RESOLVER.resolve(
                   integration_id=integration.id),
               "note": "бакет X-Integration-ID: единый лимит запросов интеграции "
                       "(ТЗ 8.57); категорийные лимиты AI/Search/Exports/Imports/"
                       "Webhooks применяются к путям без override"})

