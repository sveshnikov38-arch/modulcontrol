"""Реальные коннекторы внешних систем (ТЗ 8.31-8.32, Part 12).

Каждый провайдер — настоящие HTTP-вызовы через httpx:
- test_connection(): реальная проверка соединения (боевой запрос к API внешней системы);
- sync_provider(): реальный импорт данных (лиды CRM → leads, номенклатура → equipment).

Секреты (токены, пароли) шифруются Fernet и хранятся в БД в
Integration.credentials_encrypted; через API никогда не возвращаются (ТЗ 12.53).

Ошибки сети/авторизации отдаются человекочитаемым текстом — коннектор не
"притворяется подключённым" (раньше test-эндпоинт был заглушкой).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import utcnow

logger = logging.getLogger("modulcontrol.connectors")

HTTP_TIMEOUT = 12.0  # секунд на запрос к внешней системе


# ----------------------------------------------------------------------------
# Шифрование credentials (ТЗ 8.49, 12.53: секреты не в configuration, не в API)
# ----------------------------------------------------------------------------

def _fernet():
    from cryptography.fernet import Fernet

    # P1-7: отдельный секрет шифрования (MC_FERNET_KEY), не производный от JWT secret;
    # пусто → совместимый derive от jwt_secret (старые блобы читаются)
    key_source = settings.fernet_key or settings.jwt_secret
    key = hashlib.sha256(key_source.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_credentials(creds: dict) -> str:
    return _fernet().encrypt(json.dumps(creds, ensure_ascii=False).encode()).decode()


def encrypt_secret(value: str) -> str:
    """Зашифровать одиночный секрет (например secret исходящего webhook, ТЗ 8.49)."""
    return _fernet().encrypt((value or "").encode()).decode()


def decrypt_secret(blob: str | None) -> str:
    if not blob:
        return ""
    try:
        return _fernet().decrypt(blob.encode()).decode()
    except Exception:  # noqa: BLE001
        logger.warning("decrypt_secret: не удалось расшифровать secret")
        return ""


def decrypt_credentials(blob: str | None) -> dict:
    if not blob:
        return {}
    try:
        return json.loads(_fernet().decrypt(blob.encode()).decode())
    except Exception:  # noqa: BLE001 — повреждённый blob не должен ронять API
        logger.warning("decrypt_credentials: не удалось расшифровать credentials")
        return {}


# ----------------------------------------------------------------------------
# Метаданные провайдеров (для UI: форма подключения + инструкции)
# ----------------------------------------------------------------------------

@dataclass
class ProviderField:
    key: str
    label: str
    required: bool = False
    secret: bool = False          # password-input, шифруется
    placeholder: str = ""
    hint: str = ""


@dataclass
class ProviderMeta:
    provider: str
    name: str
    integration_type: str         # CRM | ERP | WAREHOUSE
    description: str
    sync_target: str              # "leads" | "equipment" | "" (нет синка)
    sync_label: str = ""          # подпись кнопки синхронизации
    instructions: str = ""
    fields: list[ProviderField] = field(default_factory=list)


PROVIDERS: dict[str, ProviderMeta] = {
    "bitrix24": ProviderMeta(
        provider="bitrix24",
        name="Битрикс24",
        integration_type="CRM",
        description="Импорт лидов из CRM Битрикс24 (входящий webhook).",
        sync_target="leads",
        sync_label="Импортировать лиды",
        instructions=(
            "В Битрикс24: Разработчикам → Другое → Входящий webhook → "
            "права crm. Скопируйте выданный адрес вида "
            "https://company.bitrix24.ru/rest/1/xxxxxxxxxxxxxxxx."
        ),
        fields=[
            ProviderField(
                key="webhook_url", label="Адрес входящего webhook", required=True,
                placeholder="https://company.bitrix24.ru/rest/1/xxxxxxxxxxxxxxxx",
                hint="Полный URL webhook с кодом доступа",
            ),
        ],
    ),
    "amocrm": ProviderMeta(
        provider="amocrm",
        name="amoCRM",
        integration_type="CRM",
        description="Импорт сделок из amoCRM (API v4, долгоживущий токен).",
        sync_target="leads",
        sync_label="Импортировать сделки",
        instructions=(
            "В amoCRM: Настройки → Интеграции → API. Создайте долгоживущий "
            "токен (18 месяцев) для видимости сделок. Subdomain — из адреса "
            "https://YOURCOMPANY.amocrm.ru."
        ),
        fields=[
            ProviderField(key="subdomain", label="Subdomain", required=True,
                          placeholder="yourcompany", hint="из yourcompany.amocrm.ru"),
            ProviderField(key="access_token", label="Access token", required=True,
                          secret=True, placeholder="long-lived token (Bearer)"),
        ],
    ),
    "moysklad": ProviderMeta(
        provider="moysklad",
        name="МойСклад",
        integration_type="WAREHOUSE",
        description="Импорт товаров и услуг из МойСклад в каталог оборудования.",
        sync_target="equipment",
        sync_label="Импортировать товары и услуги",
        instructions=(
            "В МойСклад: Администрирование → API-доступ. Достаточно логина и "
            "пароля администратора (Basic) или создать токен доступа."
        ),
        fields=[
            ProviderField(key="username", label="Логин", placeholder="admin@company.ru"),
            ProviderField(key="password", label="Пароль", secret=True),
            ProviderField(key="access_token", label="Или API-токен", secret=True,
                          hint="Если задан токен, логин/пароль игнорируются"),
        ],
    ),
    "mailbox": ProviderMeta(
        provider="mailbox",
        name="Почтовый ящик (SMTP)",
        integration_type="EMAIL",
        description="Исходящая почта организации: КП и письма клиентам отправляются из системы напрямую.",
        sync_target="",
        instructions=(
            "Укажите параметры SMTP вашего ящика (Яндекс 360, VK WorkMail, Mail.ru для бизнеса, "
            "корпоративный Exchange/Postfix). Логин и пароль — от имени ящика, с которого уходят "
            "письма; для многих провайдеров нужен «пароль приложения». Порт 465 обычно SSL, "
            "587 — STARTTLS (определяется автоматически, можно указать явно)."
        ),
        fields=[
            ProviderField(key="smtp_host", label="SMTP-сервер", required=True,
                          placeholder="smtp.yandex.ru", hint="Хост исходящей почты"),
            ProviderField(key="smtp_port", label="SMTP-порт",
                          placeholder="465", hint="465 (SSL) или 587 (STARTTLS); пусто — определяется автоматически"),
            ProviderField(key="smtp_security", label="Режим TLS",
                          placeholder="ssl|starttls|none",
                          hint="пусто — авто: 465 → ssl, иначе starttls; none — только локальные серверы без TLS"),
            ProviderField(key="from_email", label="Адрес отправителя", required=True,
                          placeholder="kp@company.ru"),
            ProviderField(key="from_name", label="Имя отправителя",
                          placeholder="ООО «МодульСтрой»"),
            ProviderField(key="username", label="Логин ящика", required=True,
                          placeholder="kp@company.ru"),
            ProviderField(key="password", label="Пароль / пароль приложения", required=True,
                          secret=True),
        ],
    ),
    # W16-B (R-12-006, ТЗ 12.9): Microsoft Graph Mail + Gmail API.
    # Живой обмен требует OAuth credentials клиента (matrix W13 §4) —
    # без них адаптеры дают честные ошибки (успех не имитируется).
    "email_msgraph": ProviderMeta(
        provider="email_msgraph",
        name="Microsoft Graph Mail",
        integration_type="EMAIL",
        description="Почта через Microsoft Graph (OAuth2 client credentials / delegated)",
        sync_target="EMAIL_INBOX",
        sync_label="Забрать письма",
        fields=[
            ProviderField(key="tenant_id", label="Tenant ID", required=True,
                          placeholder="contoso.onmicrosoft.com"),
            ProviderField(key="client_id", label="Client ID (application)", required=True),
            ProviderField(key="mailbox", label="Почтовый ящик (UPN)", required=True,
                          placeholder="inbox@contoso.com"),
            ProviderField(key="client_secret", label="Client Secret", required=True, secret=True),
        ],
    ),
    "email_gmail": ProviderMeta(
        provider="email_gmail",
        name="Gmail API",
        integration_type="EMAIL",
        description="Gmail через Google API (OAuth2 refresh token)",
        sync_target="EMAIL_INBOX",
        sync_label="Забрать письма",
        fields=[
            ProviderField(key="client_id", label="Client ID (OAuth)", required=True),
            ProviderField(key="mailbox", label="Почтовый ящик", required=True,
                          placeholder="inbox@gmail.com"),
            ProviderField(key="client_secret", label="Client Secret", required=True, secret=True),
            ProviderField(key="refresh_token", label="Refresh Token", required=True, secret=True),
        ],
    ),
    "1c": ProviderMeta(
        provider="1c",
        name="1С:Предприятие (OData)",
        integration_type="ERP",
        description="Импорт номенклатуры из 1С через стандартный интерфейс OData.",
        sync_target="equipment",
        sync_label="Импортировать номенклатуру",
        instructions=(
            "В 1С включите OData: Опубликовать стандартный интерфейс OData "
            "(адрес вида http://server/base/odata). Пользователю нужна роль "
            "«Базовые права» + чтение справочника номенклатуры."
        ),
        fields=[
            ProviderField(key="base_url", label="Базовый URL OData", required=True,
                          placeholder="http://1c-server:8080/base/odata"),
            ProviderField(key="username", label="Пользователь 1С", placeholder="odata_user"),
            ProviderField(key="password", label="Пароль", secret=True),
            ProviderField(
                key="catalog", label="Справочник номенклатуры",
                placeholder="Catalog_Номенклатура",
                hint="Имя сущности OData; по умолчанию Catalog_Номенклатура",
            ),
        ],
    ),
    # --- W15-E (R-12-004, ТЗ 12.7): недостающие типы интеграций в едином
    # реестре провайдеров: XML / EDI / FTP (SFTP — контракт, NOT_INSTALLED).
    # Парсеры/адаптеры: services/import_parsers/; импорт — через
    # POST /integrations/supplier/import (R-08-029), sync_target пуст —
    # файловый импорт выполняется загрузкой файла, а не pull-синхронизацией.
    "supplier_xml": ProviderMeta(
        provider="supplier_xml",
        name="Поставщик: XML-прайс",
        integration_type="SUPPLIER",
        description="Импорт XML-прайс-листа поставщика (R-12-004: XML-парсер с XXE-защитой).",
        sync_target="",
        instructions=(
            "Загрузите XML-прайс через POST /integrations/supplier/import "
            "(supplier_id + файл). Записи <item>/<product>/<position>/... с полями "
            "артикул/наименование/цена/валюта/наличие/срок нормализуются в каталог "
            "и офферы поставщика; ошибки валидации — в отчёте со строкой и причиной."
        ),
        fields=[
            ProviderField(key="expected_format", label="Формат",
                          placeholder="XML", hint="определяется автоматически по файлу"),
        ],
    ),
    "supplier_edi": ProviderMeta(
        provider="supplier_edi",
        name="Поставщик: EDI (EDIFACT/X12)",
        integration_type="SUPPLIER",
        description="Импорт EDI-прайса поставщика: UN/EDIFACT и ANSI X12 (сегменты → записи).",
        sync_target="",
        instructions=(
            "Загрузите .edi файл (EDIFACT UNB/UNH или X12 ISA/ST) через "
            "POST /integrations/supplier/import. Позиции LIN/PO1 с QTY/PRI/IMD "
            "нормализуются в SupplierProduct/SupplierOffer (ТЗ 8.34, R-08-029)."
        ),
        fields=[
            ProviderField(key="edi_dialect", label="Диалект EDI",
                          placeholder="EDIFACT|X12", hint="пусто — автоопределение по заголовку"),
        ],
    ),
    "supplier_ftp": ProviderMeta(
        provider="supplier_ftp",
        name="Поставщик: FTP-транспорт",
        integration_type="SUPPLIER",
        description="Забор прайс-файлов поставщика по FTP (stdlib ftplib; SFTP — NOT_INSTALLED).",
        sync_target="",
        instructions=(
            "Укажите ftp://host:port/dir и учётные данные. Список и чтение файлов — "
            "через единый контракт RemoteFileAdapter (services/import_parsers). "
            "SFTP требует пакет paramiko — сейчас честно недоступен (NOT_INSTALLED)."
        ),
        fields=[
            ProviderField(key="host", label="FTP-хост", required=True, placeholder="ftp.supplier.ru"),
            ProviderField(key="port", label="Порт", placeholder="21"),
            ProviderField(key="username", label="Логин"),
            ProviderField(key="password", label="Пароль", secret=True),
            ProviderField(key="remote_dir", label="Каталог", placeholder="/pub/prices"),
        ],
    ),
}


def transports_matrix() -> list[dict]:
    """Матрица транспортов ТЗ 12.7 (Integration Types) со статусами (R-12-004).

    Единый реестр: REST/Webhooks/SMTP/IMAP/CSV/XLSX/JSON — живые (были);
    XML/EDIFACT/X12/FTP — W15-E (import_parsers); SFTP — контракт+NOT_INSTALLED;
    GraphQL/SOAP/POP3/PDF — честно DECLARED (провайдеров нет).
    """
    from app.services.import_parsers import transports_matrix as _matrix

    return _matrix()


def providers_meta() -> list[dict]:
    """Схемы провайдеров для формы подключения в UI."""
    return [
        {
            "provider": p.provider, "name": p.name, "type": p.integration_type,
            "description": p.description, "sync_target": p.sync_target,
            "sync_label": p.sync_label, "instructions": p.instructions,
            "fields": [
                {"key": f.key, "label": f.label, "required": f.required,
                 "secret": f.secret, "placeholder": f.placeholder, "hint": f.hint}
                for f in p.fields
            ],
        }
        for p in PROVIDERS.values()
    ]


# ----------------------------------------------------------------------------
# Ошибки и результат
# ----------------------------------------------------------------------------

@dataclass
class ConnectorResult:
    ok: bool
    status: str            # CONNECTED | ERROR
    message: str
    details: dict = field(default_factory=dict)


async def _test_email_imap(config: dict, creds: dict) -> ConnectorResult:
    """Проверка IMAP-подключения (W16-B R-12-006: раньше handler отсутствовал —
    проверка шла только через sync). Блокирующий imaplib — в отдельном потоке."""
    import imaplib

    host = (config.get("host") or creds.get("host") or "").strip()
    user = (config.get("user") or config.get("username") or creds.get("user")
            or creds.get("username") or "").strip()
    try:
        port = int(config.get("port") or creds.get("port") or 993)
    except (TypeError, ValueError):
        port = 993
    security = (config.get("imap_security") or creds.get("imap_security") or "ssl").strip().lower()
    password = creds.get("password") or ""
    if not host or not user or not password:
        return ConnectorResult(False, "ERROR",
                               "Не заполнены host/user/password для IMAP-проверки")

    def _probe() -> str:
        conn = _imap_connect(host, port, security)
        try:
            conn.login(user, password)
            typ, _ = conn.select("INBOX", readonly=True)
            return "OK" if typ == "OK" else f"SELECT {typ}"
        finally:
            try:
                conn.logout()
            except Exception:  # noqa: BLE001
                pass

    try:
        result = await asyncio.wait_for(asyncio.to_thread(_probe), timeout=12.0)
        return ConnectorResult(True, "CONNECTED", f"IMAP {host}:{port}: вход выполнен ({result})")
    except Exception as e:  # noqa: BLE001 — честная ошибка сети/логина
        return ConnectorResult(False, "ERROR", f"IMAP {host}:{port}: {type(e).__name__}: {e}")


async def _graph_access_token(config: dict, creds: dict, *, transport=None) -> str:
    """OAuth2 токен Microsoft Graph: client_credentials или delegated refresh."""
    tenant = (config.get("tenant_id") or "common").strip()
    data = {"client_id": config.get("client_id") or creds.get("client_id") or "",
            "scope": "https://graph.microsoft.com/.default"}
    if config.get("refresh_token") or creds.get("refresh_token"):
        data.update({"refresh_token": config.get("refresh_token") or creds.get("refresh_token"),
                     "grant_type": "refresh_token"})
    else:
        data.update({"client_secret": creds.get("client_secret") or config.get("client_secret") or "",
                     "grant_type": "client_credentials"})
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, transport=transport) as client:
        r = await client.post(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
                              data=data)
        r.raise_for_status()
        return r.json().get("access_token", "")


async def _gmail_access_token(config: dict, creds: dict, *, transport=None) -> str:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, transport=transport) as client:
        r = await client.post("https://oauth2.googleapis.com/token", data={
            "client_id": config.get("client_id") or "",
            "client_secret": creds.get("client_secret") or "",
            "refresh_token": creds.get("refresh_token") or "",
            "grant_type": "refresh_token"})
        r.raise_for_status()
        return r.json().get("access_token", "")


async def _test_email_msgraph(config: dict, creds: dict) -> ConnectorResult:
    try:
        token = await _graph_access_token(config, creds)
        mailbox = (config.get("mailbox") or "").strip()
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            r = await client.get(
                f"https://graph.microsoft.com/v1.0/users/{mailbox}/mailFolders/Inbox/messages",
                params={"$top": 1, "$select": "id,subject"},
                headers={"Authorization": f"Bearer {token}"})
            r.raise_for_status()
        return ConnectorResult(True, "CONNECTED", "Microsoft Graph: доступ к ящику подтверждён")
    except httpx.HTTPError as e:
        return ConnectorResult(False, "ERROR", _http_error(e))


async def _test_email_gmail(config: dict, creds: dict) -> ConnectorResult:
    try:
        token = await _gmail_access_token(config, creds)
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            r = await client.get("https://gmail.googleapis.com/gmail/v1/users/me/messages",
                                 params={"maxResults": 1},
                                 headers={"Authorization": f"Bearer {token}"})
            r.raise_for_status()
        return ConnectorResult(True, "CONNECTED", "Gmail API: доступ к ящику подтверждён")
    except httpx.HTTPError as e:
        return ConnectorResult(False, "ERROR", _http_error(e))


def _http_error(e: Exception) -> str:
    """Человекочитаемая причина сбоя соединения."""
    if isinstance(e, httpx.TimeoutException):
        return "Таймаут соединения с внешней системой (проверьте адрес/доступность)"
    if isinstance(e, httpx.ConnectError):
        return "Не удалось подключиться: сервер недоступен или адрес неверен"
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        body = (e.response.text or "")[:200]
        if code in (401, 403):
            return f"Отказ в авторизации (HTTP {code}): проверьте токен/логин-пароль. {body}"
        return f"Внешняя система вернула HTTP {code}: {body}"
    return f"Ошибка сети: {e}"


def _norm_article(s: str | None) -> str | None:
    return s.upper().replace(" ", "").replace("-", "") if s else None


# ----------------------------------------------------------------------------
# Почтовый ящик (SMTP): реальная проверка + отправка писем с вложениями
# ----------------------------------------------------------------------------

def _smtp_params(config: dict) -> tuple[str, int, str]:
    """(host, port, security) из configuration; security: ssl | starttls | none."""
    host = (config.get("smtp_host") or "").strip()
    port_raw = str(config.get("smtp_port") or "").strip()
    security = (config.get("smtp_security") or "").strip().lower()
    if not security:
        security = "ssl" if port_raw == "465" else "starttls"
    try:
        port = int(port_raw) if port_raw else (465 if security == "ssl" else 587)
    except ValueError:
        port = 587
    return host, port, security


def _smtp_timeout() -> float:
    """Таймаут SMTP-соединения (W17 block C, R-08-064): настраиваемый, не общий HTTP_TIMEOUT."""
    try:
        return max(1.0, float(settings.smtp_timeout_seconds))
    except (TypeError, ValueError):
        return 12.0


def _smtp_connect_sync(config: dict, creds: dict):
    """Открыть SMTP-соединение с TLS и войти по логину/паролю. Возвращает открытый сервер."""
    import smtplib

    host, port, security = _smtp_params(config)
    if security == "ssl":
        server = smtplib.SMTP_SSL(host, port, timeout=_smtp_timeout())
    else:
        server = smtplib.SMTP(host, port, timeout=_smtp_timeout())
    try:
        if security == "starttls":
            server.starttls()
        user = (creds.get("username") or config.get("username") or "").strip()
        password = creds.get("password") or ""
        if user and password:
            server.login(user, password)
    except Exception:
        try:
            server.quit()
        except Exception:  # noqa: BLE001
            pass
        raise
    return server


def _smtp_error_message(e: Exception, host: str) -> str:
    import smtplib

    if isinstance(e, smtplib.SMTPAuthenticationError):
        return (f"SMTP отклонил логин/пароль (код {e.smtp_code}): проверьте пароль или "
                "используйте «пароль приложения» (для Яндекс/VK/Mail.ru обычный пароль не подходит)")
    if isinstance(e, smtplib.SMTPNotSupportedError):
        return f"Сервер {host} не поддерживает требуемый режим TLS — попробуйте другой порт/режим"
    if isinstance(e, smtplib.SMTPConnectError):
        return f"SMTP-сервер {host} отказал в соединении"
    if isinstance(e, smtplib.SMTPException):
        return f"Ошибка SMTP ({host}): {e}"
    return f"Не удалось подключиться к {host}: {e}"


async def validate_connector_urls_async(provider: str, config: dict) -> str:
    """Async-вариант SSRF-проверки коннектора (вызывается из API/воркера)."""
    from app.services.webhooks import validate_url

    url_fields = {
        "bitrix24": ("webhook_url",),
        "amocrm": ("base_url",),
        "moysklad": ("base_url",),
        "1c": ("base_url",),
        "supplier_api": ("base_url",),
    }.get(provider, ())
    for field in url_fields:
        value = str(config.get(field) or "").strip()
        if not value:
            continue
        if not value.startswith(("http://", "https://")):
            value = "https://" + value
        try:
            await validate_url(value)
        except Exception as exc:  # noqa: BLE001 — точная причина в ответе
            return f"{field}: URL отклонён SSRF-проверкой: {exc}"[:300]
    return ""


async def _test_mailbox(config: dict, creds: dict) -> ConnectorResult:
    """Реальная проверка ящика: TCP+TLS соединение и вход по логину/паролю."""
    import smtplib

    host, port, security = _smtp_params(config)
    user = (creds.get("username") or config.get("username") or "").strip()
    password = creds.get("password") or ""
    if not host:
        return ConnectorResult(False, "ERROR", "Не указан SMTP-сервер")
    if not user or not password:
        return ConnectorResult(False, "ERROR", "Не заполнены логин/пароль ящика")

    def _check() -> str:
        server = _smtp_connect_sync(config, creds)
        try:
            status = server.noop()[0]  # 250 — соединение живое
        finally:
            try:
                server.quit()
            except Exception:  # noqa: BLE001
                pass
        return f"{host}:{port} ({security}, NOOP {status})"

    try:
        info = await asyncio.to_thread(_check)
    except smtplib.SMTPResponseException as e:
        return ConnectorResult(False, "ERROR", f"SMTP-сервер вернул ошибку {e.smtp_code}: {e.smtp_error}")
    except Exception as e:  # noqa: BLE001 — человекочитаемая причина
        return ConnectorResult(False, "ERROR", _smtp_error_message(e, host))
    return ConnectorResult(True, "CONNECTED", f"Соединение установлено, авторизация прошла ({info})")


def _smtp_transient(e: Exception) -> bool:
    """Ретранзитивный ли сбой SMTP (сеть/таймаут/разрыв/4xx)? Постоянные ошибки
    (авторизация, 5xx-отказ сервера) не ретраятся — повторная попытка не
    исправит пароль (честный быстрый отказ).

    W17 (R-08-064, фикс): SMTP-классы smtplib наследуют OSError, поэтому
    проверка специфичных smtplib-исключений идёт ПЕРЕД веткой OSError —
    иначе SMTPAuthenticationError(535) классифицировался как transient
    (через общего предка OSError) и ретраился 3 раза."""
    import smtplib

    # --- специфичные smtplib-ошибки ПЕРЕД OSError- catch-all ---
    if isinstance(e, smtplib.SMTPAuthenticationError):
        return False  # постоянная: повтор не исправит пароль
    if isinstance(e, smtplib.SMTPRecipientsRefused):
        return False  # постоянный отказ сервера доставить
    if isinstance(e, smtplib.SMTPResponseException):
        return 400 <= e.smtp_code < 500  # 4xx — временно; 5xx — постоянный отказ
    # --- сетевые сбои ---
    if isinstance(e, (OSError, TimeoutError, asyncio.TimeoutError)):  # refused/reset/timeout
        return True
    if isinstance(e, smtplib.SMTPServerDisconnected):
        return True
    if isinstance(e, (smtplib.SMTPConnectError, smtplib.SMTPHeloError)):
        return True
    return False


def smtp_send_sync(config: dict, creds: dict, *, to_addrs: list[str], subject: str,
                   body_text: str, attachments: list[tuple[str, bytes]] | None = None) -> str:
    """Синхронная отправка письма (выполняется в отдельном потоке). Возвращает Message-ID.

    attachments: [(имя_файла, байты)] — DOCX КП, PDF спецификация и т.п.
    W17 block C (R-08-064): ретрай ТОЛЬКО transient-сбоев (сеть/разрыв/таймаут/4xx) —
    до settings.smtp_send_retries попыток с экспоненциальной паузой
    (settings.smtp_retry_backoff_seconds: 1x, 2x, 4x). Авторизация и 5xx
    поднимаются сразу. Отказ сервера доставить кого-то из получателей —
    честная ошибка, а не «тихая частичная доставка».
    """
    import email.utils
    import mimetypes
    import time
    from email.message import EmailMessage as PyEmailMessage
    from email.utils import formataddr

    host, _port, _security = _smtp_params(config)
    user = (creds.get("username") or config.get("username") or "").strip()
    password = creds.get("password") or ""
    from_email = (config.get("from_email") or user or settings.smtp_from_email).strip()
    from_name = (config.get("from_name") or "").strip()
    if not to_addrs or not any(a for a in to_addrs):
        raise ValueError("Не указан получатель письма")

    msg = PyEmailMessage()
    msg["From"] = formataddr((from_name, from_email)) if from_name else from_email
    msg["To"] = ", ".join(a for a in to_addrs if a)
    msg["Subject"] = subject
    domain = from_email.split("@")[-1] if "@" in from_email else "modulcontrol.local"
    msg["Message-ID"] = email.utils.make_msgid(domain=domain)
    msg.set_content(body_text or "")
    for filename, data in (attachments or []):
        maintype, _sep, subtype = (mimetypes.guess_type(filename or "")[0] or "").partition("/")
        if not maintype:
            maintype, subtype = "application", "octet-stream"
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)

    try:
        attempts = max(1, min(int(settings.smtp_send_retries or 3), 5))
    except (TypeError, ValueError):
        attempts = 3
    try:
        backoff = max(0.0, float(settings.smtp_retry_backoff_seconds))
    except (TypeError, ValueError):
        backoff = 2.0

    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            server = _smtp_connect_sync(config, creds)
            try:
                refused = server.send_message(msg)
            finally:
                try:
                    server.quit()
                except Exception:  # noqa: BLE001
                    pass
        except Exception as e:  # noqa: BLE001 — классифицируется в _smtp_transient
            last_exc = e
            if attempt >= attempts or not _smtp_transient(e):
                raise RuntimeError(_smtp_error_message(e, host)) from e
            time.sleep(backoff * (2 ** (attempt - 1)))
            continue
        if refused:  # сервер принял соединение, но отказал в доставке (5xx per-recipient)
            raise RuntimeError("SMTP отказался доставить получателям: " + "; ".join(
                f"{addr}: {code}" for addr, (code, _text) in refused.items()))
        return msg["Message-ID"]
    raise RuntimeError(_smtp_error_message(last_exc, host)) if last_exc else         RuntimeError("SMTP: попытки исчерпаны")


# ----------------------------------------------------------------------------
# Провайдеры: test (реальный запрос) + sync (реальный импорт)
# ----------------------------------------------------------------------------

async def test_connection(provider: str, config: dict, creds: dict) -> ConnectorResult:
    handler = {
        "bitrix24": _test_bitrix24,
        "amocrm": _test_amocrm,
        "moysklad": _test_moysklad,
        "1c": _test_1c,
        "mailbox": _test_mailbox,
        "email_imap": _test_email_imap,
        "email_msgraph": _test_email_msgraph,
        "email_gmail": _test_email_gmail,
    }.get(provider)
    if not handler:
        return ConnectorResult(False, "ERROR", f"Провайдер «{provider}» не поддерживается")
    meta = PROVIDERS.get(provider)
    required_fields = meta.fields if meta else [f for f in (
        # email_imap не в PROVIDERS (allow-list API create) — контракт полей здесь
        ProviderField(key="host", label="host", required=True),
        ProviderField(key="user", label="user", required=True),
        ProviderField(key="password", label="password", required=True, secret=True),
    )] if provider == "email_imap" else []
    missing = [f.key for f in required_fields
               if f.required and not (config.get(f.key) or creds.get(f.key))]
    if missing:
        return ConnectorResult(False, "ERROR", "Не заполнены обязательные поля: " + ", ".join(missing))
    try:
        return await handler(config, creds)
    except httpx.HTTPError as e:
        return ConnectorResult(False, "ERROR", _http_error(e))
    except Exception as e:  # noqa: BLE001
        logger.exception("connector test %s failed", provider)
        return ConnectorResult(False, "ERROR", f"Непредвиденная ошибка: {e}")


# --- Битрикс24 (входящий webhook: {webhook}/profile.json) ---------------------

def _b24_url(config: dict, method: str) -> str:
    base = (config.get("webhook_url") or "").rstrip("/")
    return f"{base}/{method}"


async def _test_bitrix24(config: dict, creds: dict) -> ConnectorResult:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.post(_b24_url(config, "profile.json"), json={})
        r.raise_for_status()
        payload = r.json()
    if payload.get("error"):
        return ConnectorResult(False, "ERROR",
                               f"Битрикс24: {payload.get('error')} — {payload.get('error_description', '')}")
    result = payload.get("result", {})
    who = result.get("NAME") or result.get("EMAIL") or result.get("ID") or "ok"
    return ConnectorResult(True, "CONNECTED",
                           f"Соединение установлено (пользователь: {who})", details={"user_id": result.get("ID")})


B24_LEAD_SELECT = ["ID", "TITLE", "NAME", "OPPORTUNITY", "CURRENCY_ID", "COMMENTS", "STATUS_ID"]


async def _fetch_bitrix24_leads(config: dict, limit: int = 500) -> list[dict]:
    leads: list[dict] = []
    start = -1
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for _ in range(10):  # до 10 страниц по 50
            r = await client.post(_b24_url(config, "crm.lead.list.json"),
                                  json={"select": B24_LEAD_SELECT, "start": start})
            r.raise_for_status()
            payload = r.json()
            if payload.get("error"):
                raise RuntimeError(f"Битрикс24: {payload.get('error')} — {payload.get('error_description', '')}")
            batch = payload.get("result", [])
            leads.extend(batch)
            nxt = payload.get("next")
            if not batch or nxt is None or len(leads) >= limit:
                break
            start = nxt
    return leads[:limit]


# --- amoCRM (API v4, Bearer) ---------------------------------------------------

def _amo_base(config: dict) -> str:
    return f"https://{(config.get('subdomain') or '').strip()}.amocrm.ru"


def _amo_headers(creds: dict) -> dict:
    return {"Authorization": f"Bearer {(creds.get('access_token') or '').strip()}"}


async def _test_amocrm(config: dict, creds: dict) -> ConnectorResult:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(f"{_amo_base(config)}/api/v4/accounts/current",
                             headers=_amo_headers(creds))
        r.raise_for_status()
        account = r.json()
    return ConnectorResult(True, "CONNECTED",
                           f"Соединение установлено (аккаунт: {account.get('name', 'ok')})",
                           details={"account_id": account.get("id")})


async def _fetch_amocrm_leads(config: dict, creds: dict, limit: int = 500) -> list[dict]:
    leads: list[dict] = []
    page = 1
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        while page <= 2 and len(leads) < limit:
            r = await client.get(f"{_amo_base(config)}/api/v4/leads",
                                 params={"limit": 250, "page": page},
                                 headers=_amo_headers(creds))
            r.raise_for_status()
            payload = r.json() or {}
            batch = payload.get("_embedded", {}).get("leads", [])
            leads.extend(batch)
            if not batch:
                break
            page += 1
    return leads[:limit]


# --- МойСклад (Basic или token) -------------------------------------------------

MS_BASE = "https://api.moysklad.ru/api/remap/1.2"


def _ms_headers(creds: dict) -> dict:
    token = (creds.get("access_token") or "").strip()
    if token:
        return {"Authorization": f"Bearer {token}"}
    user, pwd = (creds.get("username") or "").strip(), creds.get("password") or ""
    raw = f"{user}:{pwd}".encode()
    return {"Authorization": "Basic " + base64.b64encode(raw).decode()}


async def _test_moysklad(config: dict, creds: dict) -> ConnectorResult:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(f"{MS_BASE}/context/usersettings", headers=_ms_headers(creds))
        r.raise_for_status()
    return ConnectorResult(True, "CONNECTED", "Соединение установлено (МойСклад API)")


async def _fetch_moysklad_entities(creds: dict, entity: str, limit: int = 500) -> list[dict]:
    rows: list[dict] = []
    offset = 0
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        while offset < limit:
            r = await client.get(f"{MS_BASE}/entity/{entity}",
                                 params={"limit": 100, "offset": offset},
                                 headers=_ms_headers(creds))
            r.raise_for_status()
            payload = r.json() or {}
            batch = payload.get("rows", [])
            rows.extend(batch)
            if len(batch) < 100:
                break
            offset += 100
    return rows[:limit]


def _ms_price(row: dict) -> float | None:
    prices = row.get("salePrices") or []
    if prices:
        try:
            return float(prices[0].get("value") or 0) / 100.0  # копейки → рубли
        except (TypeError, ValueError):
            return None
    return None


# --- 1С:Предприятие (OData standard.odata, Basic) --------------------------------

def _1c_base(config: dict) -> str:
    return (config.get("base_url") or "").rstrip("/")


def _1c_headers(creds: dict) -> dict:
    user, pwd = (creds.get("username") or "").strip(), creds.get("password") or ""
    raw = f"{user}:{pwd}".encode()
    return {"Authorization": "Basic " + base64.b64encode(raw).decode()}


async def _test_1c(config: dict, creds: dict) -> ConnectorResult:
    url = f"{_1c_base(config)}/standard.odata"
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(url, params={"$format": "json", "$top": 1},
                             headers=_1c_headers(creds))
        r.raise_for_status()
    return ConnectorResult(True, "CONNECTED", "Соединение установлено (1С OData)")


async def _fetch_1c_catalog(config: dict, creds: dict, limit: int = 500) -> list[dict]:
    catalog = (config.get("catalog") or "Catalog_Номенклатура").strip()
    url = f"{_1c_base(config)}/standard.odata/{catalog}"
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        r = await client.get(url, params={"$format": "json", "$top": limit},
                             headers=_1c_headers(creds))
        r.raise_for_status()
        payload = r.json() or {}
    return payload.get("value", [])[:limit]


# ----------------------------------------------------------------------------
# Sync: реальный импорт данных в БД (лиды → leads, номенклатура → equipment)
# ----------------------------------------------------------------------------

async def sync_provider(provider: str, config: dict, creds: dict,
                        session: AsyncSession, org_id: str) -> dict:
    """Импорт данных из внешней системы. Возвращает статистику {imported, updated, skipped, errors}."""
    stats = {"imported": 0, "updated": 0, "skipped": 0, "errors": []}
    try:
        if provider == "bitrix24":
            items = await _fetch_bitrix24_leads(config)
            for it in items:
                name = (it.get("TITLE") or it.get("NAME") or "").strip()
                if not name:
                    stats["skipped"] += 1
                    continue
                ref = f"bitrix24:{it.get('ID')}"
                value = None
                try:
                    value = float(it.get("OPPORTUNITY") or 0) or None
                except (TypeError, ValueError):
                    pass
                await _upsert_lead(session, org_id, ref, name,
                                   description=(it.get("COMMENTS") or None),
                                   estimated_value=value,
                                   currency=(it.get("CURRENCY_ID") or "RUB"),
                                   source="bitrix24", stats=stats)
        elif provider == "amocrm":
            items = await _fetch_amocrm_leads(config, creds)
            for it in items:
                name = (it.get("name") or "").strip()
                if not name:
                    stats["skipped"] += 1
                    continue
                ref = f"amocrm:{it.get('id')}"
                await _upsert_lead(session, org_id, ref, name,
                                   description=None, estimated_value=it.get("price"),
                                   currency="RUB", source="amocrm", stats=stats)
        elif provider == "moysklad":
            for entity, is_service in (("product", False), ("service", True)):
                try:
                    rows = await _fetch_moysklad_entities(creds, entity)
                except httpx.HTTPError as e:
                    if entity == "service":  # у некоторых аккаунтов услуги недоступны
                        stats["errors"].append(f"услуги: {_http_error(e)}")
                        continue
                    raise
                for row in rows:
                    name = (row.get("name") or "").strip()
                    if not name:
                        stats["skipped"] += 1
                        continue
                    ref = f"moysklad:{row.get('id')}"
                    await _upsert_equipment(
                        session, org_id, ref, name,
                        part_number=(row.get("article") or None),
                        unit="услуга" if is_service else "шт",
                        price=_ms_price(row), description=row.get("description"),
                        stats=stats)
        elif provider == "mailbox":
            # Почтовый ящик — исходящая почта, импорт данных не предусмотрен
            raise RuntimeError("Почтовый ящик не поддерживает синхронизацию данных")
        elif provider == "1c":
            rows = await _fetch_1c_catalog(config, creds)
            for row in rows:
                name = (row.get("Description") or row.get("Наименование") or "").strip()
                if not name:
                    stats["skipped"] += 1
                    continue
                ref = f"1c:{row.get('Ref_Key', name)}"
                article = row.get("Article") or row.get("Артикул")
                # W17 fix (4-c defect #4): Цена/ЕдиницаИзмерения из 1C больше не
                # игнорируются — маппинг соответствует пути МойСклад
                unit_1c = (row.get("ЕдиницаИзмерения") or row.get("Unit") or "шт").strip() or "шт"
                price_1c = None
                for pk in ("Цена", "Price"):
                    pv = row.get(pk)
                    if pv is not None:
                        try:
                            price_1c = float(pv) or None
                        except (TypeError, ValueError):
                            price_1c = None
                        break
                await _upsert_equipment(session, org_id, ref, name,
                                        part_number=article, unit=unit_1c, price=price_1c,
                                        description=None, stats=stats)
        else:
            raise RuntimeError(f"Провайдер «{provider}» не поддерживает синхронизацию")
    except httpx.HTTPError as e:
        stats["errors"].append(_http_error(e))
    except Exception as e:  # noqa: BLE001
        logger.exception("connector sync %s failed", provider)
        stats["errors"].append(str(e))
    return stats


async def _upsert_lead(session: AsyncSession, org_id: str, ref: str, name: str, *,
                       description: str | None, estimated_value: float | None,
                       currency: str, source: str, stats: dict) -> None:
    from app.models.commercial import Lead

    row = (await session.execute(select(Lead).where(
        Lead.organization_id == org_id, Lead.external_ref == ref))).scalars().first()
    if row:
        row.name = name
        if estimated_value is not None:
            row.estimated_value = estimated_value
        if description:
            row.description = description
        stats["updated"] += 1
    else:
        session.add(Lead(organization_id=org_id, external_ref=ref, name=name,
                         description=description, estimated_value=estimated_value,
                         currency=currency or "RUB", source=source, status="NEW"))
        stats["imported"] += 1


async def _upsert_equipment(session: AsyncSession, org_id: str, ref: str, name: str, *,
                            part_number: str | None, unit: str, price: float | None,
                            description: str | None, stats: dict) -> None:
    from app.models.equipment import Equipment

    # 1) по внешней ссылке (technical_attributes.external_ref)
    rows = (await session.execute(select(Equipment).where(
        Equipment.organization_id == org_id,
        Equipment.deleted_at.is_(None)))).scalars().all()
    existing = next((e for e in rows
                     if (e.technical_attributes or {}).get("external_ref") == ref), None)
    # 2) по артикулу / имени
    if not existing and part_number:
        existing = next((e for e in rows
                         if (e.part_number or "").lower() == part_number.lower()), None)
    if not existing:
        existing = next((e for e in rows if e.name.lower() == name.lower()), None)

    if existing:
        existing.name = name
        if part_number:
            existing.part_number = part_number
            existing.normalized_part_number = _norm_article(part_number)
        if price is not None:
            existing.default_price = price
        if description:
            existing.description = description
        stats["updated"] += 1
        return

    session.add(Equipment(
        organization_id=org_id, name=name, part_number=part_number,
        normalized_part_number=_norm_article(part_number), unit=unit,
        default_price=price, description=description, status="ACTIVE",
        technical_attributes={"external_ref": ref, "source": "SYNC"}))
    stats["imported"] += 1


# ----------------------------------------------------------------------------
# IMAP-коннектор: приём писем → EmailMessage (ТЗ 12.x email, 8.21-8.26)
# ----------------------------------------------------------------------------

IMAP_FETCH_LIMIT = 20  # писем за один sync (периодический поллинг — вне текущего скоупа)


def _imap_connect(host: str, port: int, security: str = "ssl"):
    """Открыть IMAP-соединение (W17 block C, R-08-064): security = ssl (порт 993) |
    starttls (IMAP4 + TLS-рукопожатие) | none (локальные/внутренние серверы без TLS)."""
    import imaplib

    if security == "ssl":
        return imaplib.IMAP4_SSL(host, port)
    conn = imaplib.IMAP4(host, port)
    if security == "starttls":
        conn.starttls()
    return conn


def _imap_fetch_raw(host: str, port: int, user: str, password: str,
                    mailbox: str = "INBOX", limit: int = IMAP_FETCH_LIMIT,
                    security: str = "ssl", last_uid: int = 0) -> tuple[list[tuple[str, bytes]], int]:
    """Блокирующая IMAP-сессия (вызывается в отдельном потоке).

    W17 block C (R-08-064): настоящие UID-команды (UID SEARCH / UID FETCH) —
    UID не «плавает» между сессиями, в отличие от sequence numbers. Инкрементальный
    забор: last_uid > 0 → UID SEARCH UID last_uid+1:* (защита от «*»-края диапазона:
    письма с UID <= last_uid отфильтровываются); иначе UNSEEN. Каждый забранный
    кандидат помечается \\Seen (гигиена poller'а).

    Возвращает ([(uid, raw_bytes), ...], max_seen_uid) — max UID персистится
    в конфиге ящика (integration.configuration["last_uid"]).
    """
    import imaplib

    conn = _imap_connect(host, port, security)
    try:
        conn.login(user, password)
        conn.select(mailbox, readonly=False)
        if last_uid > 0:
            status, data = conn.uid("search", None, f"UID {last_uid + 1}:*")
        else:
            status, data = conn.uid("search", None, "UNSEEN")
        if status != "OK":
            raise RuntimeError(f"IMAP UID SEARCH failed: {status}")
        ids = data[0].split()[-limit:] if data and data[0] else []
        messages: list[tuple[str, bytes]] = []
        max_uid = last_uid
        for uid_bytes in ids:
            uid = uid_bytes.decode("ascii", "replace")
            try:
                uid_num = int(uid)
            except ValueError:
                continue
            if last_uid > 0 and uid_num <= last_uid:
                continue  # «*» всегда матчит max UID даже ниже границы диапазона
            status, msg_data = conn.uid("fetch", uid_bytes, "(RFC822)")
            if status != "OK" or not msg_data or msg_data[0] is None:
                continue
            raw = msg_data[0][1]
            if raw:
                messages.append((uid, raw))
                max_uid = max(max_uid, uid_num)
                try:  # письмо забрано — помечаем прочитанным (стандартная гигиена poller'а)
                    conn.uid("store", uid_bytes, "+FLAGS", "(\\Seen)")
                except Exception:  # noqa: BLE001
                    pass
        return messages, max_uid
    finally:
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass


def _decode_mime_header(value) -> str:
    """RFC2047-заголовки (=?utf-8?B?...?=) → читаемый текст."""
    from email.header import decode_header, make_header

    if not value:
        return ""
    try:
        return str(make_header(decode_header(str(value))))
    except Exception:  # noqa: BLE001
        return str(value)


def _parse_email(raw: bytes) -> dict:
    """Письмо → {message_id, thread_id, sender, recipients, subject, body_text, date}."""
    import email.utils
    from email import message_from_bytes

    msg = message_from_bytes(raw)

    def hdr(name: str) -> str:
        return _decode_mime_header(msg.get(name))

    sender_name, sender_addr = email.utils.parseaddr(hdr("From"))
    recipients = [email.utils.parseaddr(a.strip())[1] or a.strip()
                  for a in hdr("To").split(",") if a.strip()]
    cc = [email.utils.parseaddr(a.strip())[1] or a.strip()
          for a in hdr("Cc").split(",") if a.strip()]
    if cc:
        recipients.extend(cc)

    references = hdr("References").split()
    thread_id = references[0] if references else (hdr("In-Reply-To") or None)

    date_iso = None
    if msg.get("Date"):
        try:
            dt = email.utils.parsedate_to_datetime(msg.get("Date"))
            date_iso = dt.isoformat() if dt else None
        except (TypeError, ValueError):
            date_iso = None

    body_text = ""
    html_fallback = ""
    attachments: list[dict] = []
    warnings: list[str] = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        content_type = part.get_content_type()
        if part.get("Content-Disposition") and "attachment" in str(part.get("Content-Disposition")):
            # MASTER SPEC W8: вложения сохраняются как документы (пайплайн OCR);
            # в body не попадают (ТЗ 8.23)
            fname = part.get_filename()
            if fname:
                fname = _decode_mime_header(fname)
            try:
                data = part.get_payload(decode=True) or b""
            except Exception:  # noqa: BLE001
                data = b""
            # W17 block C (R-08-064): при обрезанной/битой base64 email-либа молча
            # возвращает СЫРОЙ текст вместо декода (InvalidBase64*-defect) —
            # мусорное «вложение» честно пропускается с причиной, не сохраняется.
            if data and str(part.get("Content-Transfer-Encoding") or "").strip().lower() == "base64":
                import re as _re_b64

                compact = _re_b64.sub(r"\s+", "", part.get_payload(decode=False) or "")
                try:
                    base64.b64decode(compact, validate=True)
                except Exception:  # noqa: BLE001 — битая base64
                    warnings.append(f"вложение «{fname or 'attachment'}»: битая/обрезанная "
                                    "base64 — вложение пропущено (письмо сохранено)")
                    continue
            if data:
                attachments.append({"filename": fname or "attachment.bin",
                                    "data": data})
            continue
        try:
            payload = part.get_payload(decode=True) or b""
        except Exception:  # noqa: BLE001
            payload = b""
        charset = part.get_content_charset() or "utf-8"
        try:
            text = payload.decode(charset, errors="replace")
        except (LookupError, UnicodeDecodeError):
            text = payload.decode("utf-8", errors="replace")
        if content_type == "text/plain" and not body_text:
            body_text = text
        elif content_type == "text/html" and not html_fallback:
            html_fallback = text
    if not body_text and html_fallback:
        import re as _re

        body_text = _re.sub(r"<[^>]+>", " ", html_fallback)
        body_text = _re.sub(r"\s+", " ", body_text).strip()

    return {
        "message_id": (msg.get("Message-ID") or "").strip() or None,
        "thread_id": thread_id,
        "sender": sender_addr or hdr("From"),
        "sender_name": sender_name,
        "recipients": recipients,
        "subject": hdr("Subject"),
        "body_text": body_text,
        "date": date_iso,
        "attachments": attachments,
        "warnings": warnings,
    }


def _map_graph_message(m: dict) -> dict:
    """Microsoft Graph message → каноническая форма письма (как _parse_email)."""
    import base64 as _b64
    import re as _re

    body = (m.get("body") or {})
    body_text = body.get("content") or ""
    if (body.get("contentType") or "").lower() == "html":
        body_text = _re.sub(r"<[^>]+>", " ", body_text)
        body_text = _re.sub(r"\s+", " ", body_text).strip()
    atts = []
    for a in m.get("attachments") or []:
        atts.append({"filename": a.get("name") or "attachment",
                     "data": _b64.b64decode(a.get("contentBytes") or "")})
    return {
        "message_id": m.get("internetMessageId") or m.get("id"),
        "thread_id": m.get("conversationId"),
        "sender": ((m.get("from") or {}).get("emailAddress") or {}).get("address") or "",
        "sender_name": ((m.get("from") or {}).get("emailAddress") or {}).get("name") or "",
        "recipients": ", ".join(
            ((r.get("emailAddress") or {}).get("address") or "")
            for r in (m.get("toRecipients") or [])) or None,
        "subject": m.get("subject") or "",
        "body_text": body_text,
        "date": m.get("receivedDateTime"),
        "attachments": atts,
    }


def _map_gmail_message(full: dict) -> dict:
    """Gmail message (format=full) → каноническая форма письма."""
    import base64 as _b64

    headers = {h.get("name", "").lower(): h.get("value", "")
               for h in (full.get("payload") or {}).get("headers", [])}
    body_text = ""

    def _walk(part: dict) -> None:
        nonlocal body_text
        if body_text:
            return
        if part.get("mimeType") == "text/plain" and part.get("body", {}).get("data"):
            body_text = _b64.urlsafe_b64decode(part["body"]["data"]).decode("utf-8", errors="replace")
        for child in part.get("parts") or []:
            _walk(child)

    _walk(full.get("payload") or {})
    if not body_text and (full.get("payload") or {}).get("body", {}).get("data"):
        body_text = _b64.urlsafe_b64decode(full["payload"]["body"]["data"]).decode("utf-8", errors="replace")
    atts = []
    for a in (full.get("payload") or {}).get("parts") or []:
        if a.get("filename") and a.get("body", {}).get("data"):
            atts.append({"filename": a["filename"],
                         "data": _b64.urlsafe_b64decode(a["body"]["data"])})
    return {
        "message_id": headers.get("message-id") or full.get("id"),
        "thread_id": full.get("threadId"),
        "sender": headers.get("from") or "",
        "sender_name": "",
        "recipients": headers.get("to") or None,
        "subject": headers.get("subject") or "",
        "body_text": body_text,
        "date": headers.get("date") or full.get("internalDate"),
        "attachments": atts,
    }


async def _fetch_cloud_emails(session: AsyncSession, integration, *, provider: str,
                              transport=None) -> dict:
    """Общий конвейер Graph/Gmail: token → список → дедуп sha256 → EmailMessage →
    вложения → документы; ошибки — честные (IntegrationEvent FAILED), как в IMAP.

    transport — httpx.MockTransport для тестов (реальный HTTP в проде)."""
    from app.models.integrations import EmailMessage, IntegrationEvent

    conf = integration.configuration or {}
    creds = decrypt_credentials(integration.credentials_encrypted)
    try:
        limit = int(conf.get("limit") or IMAP_FETCH_LIMIT)
    except (TypeError, ValueError):
        limit = IMAP_FETCH_LIMIT
    limit = max(1, min(limit, 50))
    org_id = integration.organization_id
    errors: list[str] = []
    parsed_list: list[dict] = []
    try:
        if provider == "email_msgraph":
            token = await _graph_access_token(conf, creds, transport=transport)
            mailbox = (conf.get("mailbox") or "").strip()
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, transport=transport) as client:
                r = await client.get(
                    f"https://graph.microsoft.com/v1.0/users/{mailbox}/mailFolders/Inbox/messages",
                    params={"$top": limit, "$orderby": "receivedDateTime desc",
                            "$expand": "attachments($select=name,contentBytes)"},
                    headers={"Authorization": f"Bearer {token}"})
                r.raise_for_status()
                parsed_list = [_map_graph_message(m) for m in r.json().get("value") or []]
        else:  # email_gmail
            token = await _gmail_access_token(conf, creds, transport=transport)
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, transport=transport) as client:
                r = await client.get("https://gmail.googleapis.com/gmail/v1/users/me/messages",
                                     params={"maxResults": limit},
                                     headers={"Authorization": f"Bearer {token}"})
                r.raise_for_status()
                ids = [m["id"] for m in r.json().get("messages") or []]
                for mid in ids:
                    rm = await client.get(
                        f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{mid}",
                        params={"format": "full"},
                        headers={"Authorization": f"Bearer {token}"})
                    rm.raise_for_status()
                    parsed_list.append(_map_gmail_message(rm.json()))
    except httpx.HTTPError as e:
        errors.append(f"{provider}: {_http_error(e)}")
    except Exception as e:  # noqa: BLE001
        logger.warning("cloud_mail_fetch_failed", extra={"props": {
            "integration_id": integration.id, "provider": provider, "error": str(e)[:200]}})
        errors.append(f"{provider}: {type(e).__name__}: {e}")

    fetched = skipped = 0
    attachments_saved_count = 0
    fetched_notes: list[str] = []
    for parsed in parsed_list:
        sha = hashlib.sha256(
            f"{parsed['message_id']}|{parsed['sender']}|{parsed['subject']}|{parsed['body_text']}"
            .encode()).hexdigest()
        existing = (await session.execute(select(EmailMessage).where(
            EmailMessage.organization_id == org_id, EmailMessage.sha256 == sha))).scalars().first()
        if existing:
            skipped += 1
            continue
        email_msg = EmailMessage(
            organization_id=org_id, direction="IN",
            external_id=(str(parsed["message_id"])[:255]
                         if parsed.get("message_id") else "") or f"{provider}:{sha[:16]}",
            thread_id=parsed["thread_id"], sender=(parsed["sender"] or "")[:255] or None,
            recipients=parsed["recipients"], subject=(parsed["subject"] or "")[:512] or None,
            body_text=parsed["body_text"] or None, sha256=sha,
            classification={"type": "GENERAL", "date": parsed["date"], "source": provider},
            status="RECEIVED")
        session.add(email_msg)
        await session.flush()
        fetched += 1
        atts = parsed.get("attachments") or []
        if atts:
            from app.services.inbox_attachments import save_email_attachments

            saved = await save_email_attachments(
                session, org_id=org_id, email_message_id=email_msg.id,
                attachments=[{"filename": a["filename"],
                              "content_base64": base64.b64encode(a["data"]).decode()}
                             for a in atts[:5]])
            if saved:
                fetched_notes.append(f"{parsed['subject'][:40]!r}: вложений {saved}")
        session.add(IntegrationEvent(
            organization_id=org_id, integration_id=integration.id, direction="IN",
            event_type="EMAIL_FETCH", status="PROCESSED", payload_hash=sha,
            request_metadata={"provider": provider, "subject": (parsed["subject"] or "")[:128]}))

    if errors:
        integration.status = "ERROR"
        integration.health = "ERROR"
        integration.last_error = "; ".join(errors)[:500]
        integration.error_count = (integration.error_count or 0) + 1
        for err in errors:
            session.add(IntegrationEvent(
                organization_id=org_id, integration_id=integration.id, direction="IN",
                event_type="EMAIL_FETCH", status="FAILED", error=err[:500]))
    else:
        integration.status = "CONNECTED"
        integration.health = "CONNECTED"
        integration.last_error = None
        integration.last_sync_at = utcnow()
    await session.commit()
    stats = {"provider": provider, "fetched": fetched, "skipped": skipped,
             "errors": errors, "notes": fetched_notes}
    return stats


async def fetch_msgraph_emails(session: AsyncSession, integration, *, transport=None) -> dict:
    """Microsoft Graph Mail → EmailMessage + вложения → документы (ТЗ 12.9)."""
    return await _fetch_cloud_emails(session, integration, provider="email_msgraph",
                                     transport=transport)


async def fetch_gmail_emails(session: AsyncSession, integration, *, transport=None) -> dict:
    """Gmail API → EmailMessage + вложения → документы (ТЗ 12.9)."""
    return await _fetch_cloud_emails(session, integration, provider="email_gmail",
                                     transport=transport)


async def fetch_imap_emails(session: AsyncSession, integration) -> dict:
    """Забрать письма с IMAP-сервера (UNSEEN) → EmailMessage + IntegrationEvent (ТЗ 12.x).

    configuration (несекретно): host, port, user, mailbox, limit;
    credentials (шифрованно): password. Блокирующий imaplib — в отдельном потоке.
    Ошибка сети/авторизации не рушит API: IntegrationEvent(FAILED) + last_error +
    error_count, интеграция честно уходит в ERROR (ТЗ 8.50, 14.x).
    """
    from app.models.integrations import EmailMessage, IntegrationEvent

    conf = integration.configuration or {}
    creds = decrypt_credentials(integration.credentials_encrypted)
    host = (conf.get("host") or creds.get("host") or settings.imap_host or "").strip()
    user = (conf.get("user") or conf.get("username") or creds.get("user")
            or creds.get("username") or settings.imap_user or "").strip()
    try:
        port = int(conf.get("port") or creds.get("port") or settings.imap_port)
    except (TypeError, ValueError):
        port = 993
    security = (conf.get("imap_security") or creds.get("imap_security")
                or settings.imap_security or "ssl").strip().lower()
    password = creds.get("password") or conf.get("password") or ""
    mailbox = (conf.get("mailbox") or "INBOX").strip()
    try:
        limit = int(conf.get("limit") or settings.imap_fetch_limit)
    except (TypeError, ValueError):
        limit = IMAP_FETCH_LIMIT
    # UID-курсор ящика (W17 block C, R-08-064): инкрементальный забор от последнего
    # увиденного UID; 0 → первый забор по UNSEEN (старое поведение сохранено).
    try:
        last_uid = int(conf.get("last_uid") or 0)
    except (TypeError, ValueError):
        last_uid = 0
    max_uid = last_uid

    org_id = integration.organization_id
    errors: list[str] = []
    if not host or not user:
        errors.append("Не заданы host/user IMAP (configuration: host, user; credentials: password)")

    raw_messages: list[tuple[str, bytes]] = []
    if not errors:
        try:
            raw_messages, max_uid = await asyncio.to_thread(
                _imap_fetch_raw, host, port, user, password, mailbox,
                max(1, min(limit, 50)), security, last_uid)
        except Exception as e:  # noqa: BLE001 — сеть/логин/протокол → FAILED, не 500
            logger.warning("imap_fetch_failed", extra={"props": {
                "integration_id": integration.id, "host": host, "error": str(e)[:200]}})
            errors.append(f"IMAP {host}:{port}/{mailbox}: {type(e).__name__}: {e}")

    fetched = skipped = 0
    attachments_saved_count = 0
    fetched_notes: list[str] = []
    if not errors:
        for uid, raw in raw_messages:
            # SAVEPOINT на письмо (R-08-064): сбой разбора/сохранения одного письма
            # не теряет остальные и не рушит sync — честный FAILED-журнал по письму.
            sp = await session.begin_nested()
            try:
                parsed = _parse_email(raw)
                for w in parsed.get("warnings") or []:
                    fetched_notes.append(f"{(parsed['subject'] or '')[:40]!r}: {w}")
                sha = hashlib.sha256(
                    f"{parsed['message_id']}|{parsed['sender']}|{parsed['subject']}|{parsed['body_text']}"
                    .encode()).hexdigest()
                # Дедуп Message-ID на уровне fetch (R-08-019): повторная доставка
                # того же письма ловится и при изменившемся теле (до sha-дедупа).
                if parsed["message_id"]:
                    existing = (await session.execute(select(EmailMessage).where(
                        EmailMessage.organization_id == org_id,
                        EmailMessage.external_id == parsed["message_id"]))).scalars().first()
                    if existing:
                        skipped += 1
                        await sp.commit()
                        continue
                existing = (await session.execute(select(EmailMessage).where(
                    EmailMessage.organization_id == org_id,
                    EmailMessage.sha256 == sha))).scalars().first()
                if existing:  # дедупликация писем (ТЗ 12.14)
                    skipped += 1
                    await sp.commit()
                    continue
                email_msg = EmailMessage(
                    organization_id=org_id, direction="IN",
                    external_id=parsed["message_id"] or f"imap:{uid}",
                    thread_id=parsed["thread_id"], sender=parsed["sender"],
                    recipients=parsed["recipients"] or None, subject=parsed["subject"][:512] or None,
                    body_text=parsed["body_text"] or None, sha256=sha,
                    classification={"type": "GENERAL", "date": parsed["date"],
                                    "mailbox": mailbox, "source": "IMAP"},
                    status="RECEIVED")
                session.add(email_msg)
                await session.flush()
                # MASTER SPEC W8: вложения → документы (source=EMAIL) → пайплайн OCR
                atts = parsed.get("attachments") or []
                if atts:
                    from app.services.inbox_attachments import save_email_attachments

                    saved = await save_email_attachments(
                        session, org_id=org_id, email_message_id=email_msg.id,
                        attachments=[{"filename": a["filename"],
                                      "content_base64": base64.b64encode(a["data"]).decode()}
                                     for a in atts[:5]])
                    if saved:
                        attachments_saved_count += saved
                        fetched_notes.append(f"{parsed['subject'][:40]!r}: вложений {saved}")
                # W13-5 (ТЗ 8 ч.1 / 12.6 Email connector): авто-создание черновика RFQ
                # из текста письма — ТОЛЬКО если владелец включил флаг организации
                # (settings.auto_create_rfq_from_email=true, дефолт OFF: поведение
                # существующих контуров не меняется). Тот же парсер, что и ручная
                # конвертация (rfq_import.parse_rfq_email_text); ошибка авто-RFQ
                # не рушит синхронизацию — честная заметка в статистике.
                try:
                    rfq_note = await _maybe_auto_create_rfq(
                        session, org_id=org_id, email_msg=email_msg,
                        subject=parsed["subject"] or "", body=parsed["body_text"] or "",
                        source_label=f"IMAP {mailbox}")
                    if rfq_note:
                        fetched_notes.append(f"{parsed['subject'][:40]!r}: {rfq_note}")
                except Exception as rfq_exc:  # noqa: BLE001 — авто-RFQ не рушит fetch
                    logger.warning("imap_auto_rfq_failed", extra={"props": {
                        "integration_id": integration.id, "error": str(rfq_exc)[:200]}})
                    fetched_notes.append(f"{parsed['subject'][:40]!r}: авто-RFQ не создан "
                                         f"({type(rfq_exc).__name__})")
                session.add(IntegrationEvent(
                    organization_id=org_id, integration_id=integration.id,
                    direction="IN", event_type="IMAP_FETCH",
                    external_id=parsed["message_id"] or f"imap:{uid}",
                    status="PROCESSED", payload_hash=sha,
                    request_metadata={"mailbox": mailbox, "subject": parsed["subject"][:200]},
                    processed_at=utcnow()))
                await sp.commit()
            except Exception as e:  # noqa: BLE001 — одно письмо не рушит партию
                await sp.rollback()
                logger.warning("imap_message_failed", extra={"props": {
                    "integration_id": integration.id, "uid": uid, "error": str(e)[:200]}})
                errors.append(f"IMAP {mailbox}[uid {uid}]: {type(e).__name__}: {e}")
                session.add(IntegrationEvent(
                    organization_id=org_id, integration_id=integration.id,
                    direction="IN", event_type="IMAP_FETCH",
                    external_id=f"imap:{uid}", status="FAILED",
                    error=f"{type(e).__name__}: {e}"[:500],
                    request_metadata={"mailbox": mailbox}))
                continue
            fetched += 1

    if max_uid > last_uid:
        # UID-курсор персистится в конфиге ящика (несекретный JSON): следующий
        # sync забирает только новые письма (UID SEARCH UID max+1:*).
        integration.configuration = {**(integration.configuration or {}),
                                     "last_uid": max_uid}
    if errors:
        integration.error_count = (integration.error_count or 0) + 1
        integration.last_error = "; ".join(errors)[:2000]
        integration.status = "ERROR"
        integration.health = "ERROR"
        session.add(IntegrationEvent(
            organization_id=org_id, integration_id=integration.id,
            direction="IN", event_type="IMAP_FETCH", status="FAILED",
            error=integration.last_error,
            request_metadata={"host": host, "port": port, "mailbox": mailbox}))
    else:
        integration.status = "CONNECTED"
        integration.health = "CONNECTED"
        integration.last_error = None
        # Журнальная запись о прогоне (R-08-064 journaling): даже 0 новых писем
        # фиксирует факт опроса ящика и позицию UID-курсора.
        session.add(IntegrationEvent(
            organization_id=org_id, integration_id=integration.id,
            direction="IN", event_type="IMAP_FETCH", status="PROCESSED",
            request_metadata={"mailbox": mailbox, "fetched": fetched,
                              "skipped": skipped, "last_uid": max_uid},
            processed_at=utcnow()))
    integration.last_sync_at = utcnow()
    await session.commit()
    stats = {"fetched": fetched, "skipped": skipped, "errors": errors,
             "provider": "email_imap", "mailbox": mailbox,
             "attachments_saved": attachments_saved_count,
             "notes": fetched_notes}
    return stats

async def _maybe_auto_create_rfq(session, *, org_id: str, email_msg, subject: str,
                                 body: str, source_label: str) -> str | None:
    """Авто-RFQ из письма по флагу организации (W13-5, ТЗ 8 ч.1, 12.6).

    Возвращает заметку для статистики или None. Флаг settings.auto_create_rfq_from_email
    выключен по умолчанию — авто-создание сущностей без явного решения владельца
    запрещено (Product Contract: automated_actions=false).
    """
    from types import SimpleNamespace

    from sqlalchemy import select as _select

    from app.models.commercial import Rfq  # noqa: F401 — контракт создателя
    from app.models.tenancy import Organization
    from app.services.rfq_import import create_rfq_from_rows, parse_rfq_email_text

    org = (await session.execute(_select(Organization).where(
        Organization.id == org_id))).scalars().first()
    if not org or not (org.settings or {}).get("auto_create_rfq_from_email"):
        return None
    if not body.strip():
        return None
    rows = parse_rfq_email_text(body)
    if not rows:
        return "позиции RFQ из текста не распознаны"
    shim = SimpleNamespace(organization_id=org_id, user_id=None)
    fragment_rows = [{**r, "source_fragment": f"Письмо «{subject}»: строка {r.get('row')}"}
                     for r in rows]
    rfq, _reqs = await create_rfq_from_rows(
        session, shim, fragment_rows,
        title=(subject or "RFQ из письма")[:255],
        source_channel="EMAIL",
        description=f"Из письма ({source_label}): {subject}")
    email_msg.entity_type = "rfq"
    email_msg.entity_id = rfq.id
    return f"RFQ создан автоматически ({len(rows)} позиций)"
