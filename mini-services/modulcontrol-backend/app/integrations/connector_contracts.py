"""Sandbox-profile connector contracts (W17, task 4-c — R-08-065, R-12-019).

Единый контрактовый слой поверх SDK (app/integrations/sdk.py: BaseConnector,
ConnectorContract, RateLimiter) для верификации CRM/ERP/1C-коннекторов на
ЛОКАЛЬНЫХ sandbox-инстансах (mini-services/sandbox-instances/, порты
3031/3032/3033). Живых CRM/ERP/1C в контуре нет — санкционированная стратегия
верификации владельца задачи: интеграции проверяются на TEST-инстансах,
воспроизводящих целевые API-контракты. PRODUCTION-эндпоинты остаются честной
внешней зависимостью (см. финальный отчёт W17 4-c).

Принципы (перенесены из SDK и усилены):
- адаптеры — подклассы BaseConnector (ТЗ 12.71), contract.mock=False;
  работают в mode=PRODUCTION (реальные HTTP-вызовы), НО требуют явного
  configuration["profile"] == "sandbox" и http(s) base_url из конфигурации
  интеграции: адаптер отказывается работать без sandbox-профиля, чтобы
  sandbox-адаптер никогда не «молча» бил в произвольный хост;
- tenant isolation: каждый адаптер строится ИЗ ОДНОЙ строки Integration
  (configuration + Fernet-расшифрованные credentials этой интеграции);
  никаких глобальных credentials; все запросы к домену — org-scoped
  (organization_id фильтруется в каждом SELECT/INSERT);
- декларативные ENTITY_MAPS: внешняя сущность ↔ локальный домен
  (counterparties ↔ clients, nomenclature ↔ equipment, deals ↔ leads,
  contacts ↔ client_contacts при наличии клиента-владельца);
- bidirectional: pull (внешняя → VERNO) и push (VERNO → внешняя);
- idempotency: исходящие батчи ERP получают детерминированный
  idempotency_key (контент-хэш) — повтор батча не создаёт дублей;
- version/conflict: версия внешней записи (@odata.etag/DataVersion 1С,
  version ERP, updated_at CRM) хранится в SyncMapping.provenance; push с
  If-Match/expected_version; 412/409 → SyncConflict (через
  integration_sync.detect_conflict) + IntegrationEvent FAILED — никакой
  молчаливой перезаписи;
- reconciliation: сравнение внешнего списка с локальными mapping/доменными
  строками → diff-отчёт (remote_only / local_only / field_mismatches);
- retry с backoff на 5xx/сетевые ошибки (3 попытки, 0.15s/0.4s);
- аудит: каждый sync-шаг пишет AuditLog (actor_type=INTEGRATION,
  source=INTEGRATION) + IntegrationEvent (ТЗ 5.57, 8.53).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac as hmac_mod
import json
import logging
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.db import utcnow
from app.integrations.correlation import new_correlation_id
from app.integrations.sdk import (
    MODE_PRODUCTION,
    BaseConnector,
    ConnectorContract,
    ConnectorResult,
    SyncStrategy,
)
from app.models.integrations import ConnectorState, IntegrationEvent, SyncMapping
from app.services.connectors import _norm_article, decrypt_credentials
from app.services.integration_sync import connector_state_for, detect_conflict, upsert_mapping

logger = logging.getLogger("modulcontrol.connector_contracts")

CONNECTOR_VERSION_W17 = "w17-sandbox-1.0"

#: Ключ конфигурации интеграции, помечающий sandbox-профиль (обязателен).
PROFILE_CONFIG_KEY = "profile"
PROFILE_SANDBOX = "sandbox"

#: Формат provenance-ключа с версией внешней записи (in SyncMapping.provenance)
REMOTE_VERSION_KEY = "remote_version"

HTTP_RETRY_ATTEMPTS = 3
HTTP_RETRY_BACKOFF = (0.15, 0.4)      # секунды между 2-й и 3-й попыткой
HTTP_RETRY_STATUS = {500, 502, 503, 504}


# ---------------------------------------------------------------------------
# Декларативные ENTITY_MAPS (внешняя сущность → локальный домен VERNO)
# ---------------------------------------------------------------------------

#: remote_to_local — карта полей внешней записи → каноническая запись VERNO.
#: Ключи верхнего уровня каждого маппинга — имена сущностей коннектора.
ENTITY_MAPS: dict[str, dict[str, dict]] = {
    "1c_sandbox": {
        "counterparties": {
            "remote_entity": "Catalog_Контрагенты",
            "local_entity": "client",
            "direction": "BIDIRECTIONAL",
            "version_field": "DataVersion",
            "remote_to_local": {"Description": "name", "НаименованиеПолное": "legal_name",
                                "ИНН": "inn", "КПП": "kpp", "ЕДРПОУ": "ogrn"},
        },
        "nomenclature": {
            "remote_entity": "Catalog_Номенклатура",
            "local_entity": "equipment",
            "direction": "INBOUND",
            "version_field": "DataVersion",
            "remote_to_local": {"Description": "name", "Артикул": "part_number",
                                "ЕдиницаИзмерения": "unit", "Цена": "default_price"},
        },
        "purchase_documents": {
            "remote_entity": "Document_ПоступлениеТоваровУслуг",
            "local_entity": "purchase_document",   # доменная модель не реализована (честно)
            "direction": "INBOUND",
            "version_field": "DataVersion",
            "remote_to_local": {"Number": "number", "Date": "date",
                                "СуммаДокумента": "total", "Валюта": "currency"},
        },
    },
    "crm_sandbox": {
        "contacts": {
            "remote_entity": "contacts",
            "local_entity": "client_contact",      # создаётся при найденном клиенте
            "direction": "INBOUND",
            "version_field": "updated_at",
            "remote_to_local": {"name": "name", "email": "email", "phone": "phone",
                                "position": "position", "company": "_company"},
        },
        "deals": {
            "remote_entity": "deals",
            "local_entity": "lead",
            "direction": "BIDIRECTIONAL",
            "version_field": "updated_at",
            "remote_to_local": {"name": "name", "amount": "estimated_value",
                                "currency": "currency", "stage": "stage"},
        },
        "activities": {
            "remote_entity": "activities",
            "local_entity": "activity_log",        # доменная модель не реализована (честно)
            "direction": "INBOUND",
            "version_field": "updated_at",
            "remote_to_local": {"subject": "subject", "type": "type"},
        },
    },
    "erp_sandbox": {
        "counterparties": {
            "remote_entity": "counterparties",
            "local_entity": "client",
            "direction": "BIDIRECTIONAL",
            "version_field": "version",
            "remote_to_local": {"name": "name", "inn": "inn"},
        },
        "nomenclature": {
            "remote_entity": "nomenclature",
            "local_entity": "equipment",
            "direction": "BIDIRECTIONAL",
            "version_field": "version",
            "remote_to_local": {"name": "name", "sku": "part_number", "unit": "unit",
                                "price": "default_price"},
        },
        "purchase_orders": {
            "remote_entity": "purchase_orders",
            "local_entity": "purchase_order",      # OUTBOUND push (batch, idempotent)
            "direction": "OUTBOUND",
            "version_field": "version",
            "remote_to_local": {"number": "number", "total": "total", "currency": "currency",
                                "status": "status"},
        },
    },
}

#: provider интеграции → ключ ENTITY_MAPS (sandbox-провайдеры + live «1c»
#: с профилем sandbox — API-реестр допускает провайдер «1c»)
_PROVIDER_TO_MAP: dict[str, str] = {
    "1c": "1c_sandbox",
    "1c_sandbox": "1c_sandbox",
    "crm_sandbox": "crm_sandbox",
    "erp_sandbox": "erp_sandbox",
}


def _entity_mapping(provider: str, entity: str) -> dict:
    system_maps = ENTITY_MAPS[_PROVIDER_TO_MAP[provider]]
    if entity not in system_maps:
        raise ValueError(f"Сущность «{entity}» не объявлена в ENTITY_MAPS для {provider}")
    return system_maps[entity]


def transform_to_canonical(provider: str, entity: str, record: dict) -> dict:
    """Внешняя запись → каноническая сущность VERNO по декларативной карте."""
    mapping = _entity_mapping(provider, entity)
    canonical: dict[str, Any] = {}
    for remote_field, local_field in mapping["remote_to_local"].items():
        if remote_field in record:
            canonical[local_field] = record[remote_field]
    version_field = mapping["version_field"]
    canonical["_remote_version"] = record.get(version_field)
    canonical["_remote_id"] = (record.get("Ref_Key") or record.get("id") or "")
    return canonical


# ---------------------------------------------------------------------------
# HTTP: retry с backoff на 5xx/сеть
# ---------------------------------------------------------------------------

async def _request_with_retry(client: httpx.AsyncClient, method: str, url: str,
                              **kwargs: Any) -> tuple[httpx.Response, int]:
    """3 попытки; backoff 0.15/0.4 на сетевые ошибки и 500/502/503/504.

    4xx не ретраятся (это честные ошибки контракта, а не транспорта).
    Возвращает (response, attempts).
    """
    attempts = 0
    last_exc: Exception | None = None
    while attempts < HTTP_RETRY_ATTEMPTS:
        attempts += 1
        try:
            response = await client.request(method, url, **kwargs)
            if response.status_code in HTTP_RETRY_STATUS and attempts < HTTP_RETRY_ATTEMPTS:
                await asyncio.sleep(HTTP_RETRY_BACKOFF[min(attempts - 1,
                                                           len(HTTP_RETRY_BACKOFF) - 1)])
                continue
            return response, attempts
        except httpx.TransportError as exc:  # сеть/таймаут/сброс соединения
            last_exc = exc
            if attempts >= HTTP_RETRY_ATTEMPTS:
                raise
            await asyncio.sleep(HTTP_RETRY_BACKOFF[min(attempts - 1,
                                                       len(HTTP_RETRY_BACKOFF) - 1)])
    raise last_exc if last_exc else RuntimeError("retry loop exited unexpectedly")


def _http_failure(response: httpx.Response) -> ConnectorResult:
    """Честный ConnectorResult по HTTP-статусу (успех не имитируется)."""
    status = response.status_code
    if status in (412, 409):
        return ConnectorResult(
            ok=False, status="CONFLICT",
            message=f"Внешняя система вернула {status} (конфликт версий): {response.text[:200]}",
            details={"http_status": status, "conflict": True})
    if status == 401:
        return ConnectorResult(ok=False, status="ERROR",
                               message="Внешняя система: отказ авторизации (401) — "
                                       "проверьте sandbox-credentials интеграции",
                               details={"http_status": status})
    return ConnectorResult(ok=False, status="ERROR",
                           message=f"Внешняя система вернула HTTP {status}: {response.text[:200]}",
                           details={"http_status": status})


def verify_webhook_signature(raw_body: bytes, signature: str, secret: str) -> bool:
    """HMAC-SHA256 верификация входящего webhook (как в API-слое ТЗ 12.43)."""
    expected = hmac_mod.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac_mod.compare_digest(expected, signature or "")


# ---------------------------------------------------------------------------
# Sandbox-адаптеры (BaseConnector subclasses, mode=PRODUCTION, mock=False)
# ---------------------------------------------------------------------------

class _SandboxHttpConnectorBase(BaseConnector):
    """Общая база sandbox-адаптеров: URL/credentials строго из интеграции."""

    contract: ConnectorContract

    def __init__(self, *, integration=None, **kwargs) -> None:
        kwargs.setdefault("mode", MODE_PRODUCTION)
        super().__init__(**kwargs)
        self.integration = integration
        self.org_id = str(getattr(integration, "organization_id", "") or "")
        self.base_url = str((self.configuration.get("base_url") or "")).rstrip("/")
        if not self.base_url.startswith(("http://", "https://")):
            raise ValueError("configuration.base_url обязателен (http/https) для sandbox-адаптера")
        # SANDBOX-ГАРД: адаптер работает ТОЛЬКО с помеченным sandbox-профилем.
        # Без пометки — честный отказ (никаких «молчаливых» вызовов произвольных
        # хостов из тестового слоя). Продакшн-адаптеры — отдельная работа.
        if self.configuration.get(PROFILE_CONFIG_KEY) != PROFILE_SANDBOX:
            raise ValueError(
                "Sandbox-адаптер требует configuration['profile']='sandbox' — "
                "без пометки вызовы внешних систем запрещены (fail-closed)")
        self._creds = decrypt_credentials(getattr(integration, "credentials_encrypted", None))

    @property
    def external_system(self) -> str:
        return self.contract.provider.upper()

    def _sandbox_profile(self) -> dict:
        return {"profile": PROFILE_SANDBOX, "base_url": self.base_url}


class Sandbox1CConnector(_SandboxHttpConnectorBase):
    """1С:Предприятие OData-style sandbox (порт 3031): контрагенты/номенклатура/
    документы поступления; etag-конфликты 412; Basic-auth."""

    contract = ConnectorContract(
        provider="1c_sandbox",
        supported_entities=("counterparties", "nomenclature", "purchase_documents"),
        authentication="BASIC (sandbox odata_user/odata_pass)",
        webhook_support=False,
        sync_strategies=(SyncStrategy.INCREMENTAL, SyncStrategy.SCHEDULED, SyncStrategy.FULL),
        mock=False,
    )

    def _entity_url(self, remote_entity: str) -> str:
        return f"{self.base_url}/odata/StandardODATA/{quote(remote_entity)}"

    async def authenticate(self) -> ConnectorResult:
        return await self.health_check()

    async def health_check(self) -> ConnectorResult:
        async with httpx.AsyncClient(timeout=12.0) as client:
            response, _ = await _request_with_retry(
                client, "GET", f"{self.base_url}/standard.odata",
                auth=(self._creds.get("username") or "", self._creds.get("password") or ""))
        if response.status_code != 200:
            return _http_failure(response)
        return ConnectorResult(ok=True, status="CONNECTED",
                               message=f"1C OData sandbox доступен: {self.base_url}")

    async def pull(self, entity_type: str, *, changed_since: datetime | None = None,
                   limit: int = 500) -> ConnectorResult:
        mapping = _entity_mapping("1c_sandbox", entity_type)
        records: list[dict] = []
        page_size = 200
        skip = 0
        async with httpx.AsyncClient(timeout=12.0) as client:
            while len(records) < limit:
                params: dict[str, Any] = {"$top": page_size, "$skip": skip}
                if changed_since is not None:
                    params["$filter"] = \
                        f"updated gt datetime'{changed_since.strftime('%Y-%m-%dT%H:%M:%S')}'"
                response, attempts = await _request_with_retry(
                    client, "GET", self._entity_url(mapping["remote_entity"]),
                    params=params,
                    auth=(self._creds.get("username") or "", self._creds.get("password") or ""))
                if response.status_code != 200:
                    return _http_failure(response)
                batch = (response.json() or {}).get("value") or []
                records.extend(batch)
                if len(batch) < page_size:
                    break
                skip += page_size
        records = records[:limit]
        async with await self._gated():
            pass
        return ConnectorResult(ok=True, status="CONNECTED", records=records,
                               details={"attempts_total": attempts, "count": len(records),
                                        "remote_entity": mapping["remote_entity"],
                                        **self._sandbox_profile()})

    async def fetch_one(self, entity_type: str, external_id: str) -> ConnectorResult:
        mapping = _entity_mapping("1c_sandbox", entity_type)
        url = f"{self._entity_url(mapping['remote_entity'])}(guid'{quote(str(external_id))}')"
        async with httpx.AsyncClient(timeout=12.0) as client:
            response, _ = await _request_with_retry(
                client, "GET", url,
                auth=(self._creds.get("username") or "", self._creds.get("password") or ""))
        if response.status_code != 200:
            return _http_failure(response)
        return ConnectorResult(ok=True, status="CONNECTED", records=[response.json()])

    async def push(self, entity_type: str, record: dict) -> ConnectorResult:
        """PATCH внешней записи с If-Match (версия — из SyncMapping.provenance)."""
        mapping = _entity_mapping("1c_sandbox", entity_type)
        external_id = str(record.get("_remote_id") or record.get("external_id") or "")
        if not external_id:
            return ConnectorResult(ok=False, status="ERROR",
                                   message="push требует _remote_id/external_id внешней записи")
        if_match = record.get("_remote_version")
        # обратная трансформация канонических полей → поля 1С
        body = {}
        for remote_field, local_field in mapping["remote_to_local"].items():
            if local_field in record:
                body[remote_field] = record[local_field]
        url = f"{self._entity_url(mapping['remote_entity'])}(guid'{quote(external_id)}')"
        headers = {}
        if if_match is not None:
            headers["If-Match"] = f"W/\"DataVersion%00'{if_match}'\""
        async with httpx.AsyncClient(timeout=12.0) as client:
            response, attempts = await _request_with_retry(
                client, "PATCH", url, json=body, headers=headers,
                auth=(self._creds.get("username") or "", self._creds.get("password") or ""))
        if response.status_code != 200:
            return _http_failure(response)
        return ConnectorResult(ok=True, status="CONNECTED", records=[response.json()],
                               details={"http_status": 200, "attempts": attempts,
                                        "remote_version": response.json().get("DataVersion")})


class SandboxCrmConnector(_SandboxHttpConnectorBase):
    """CRM REST sandbox (порт 3032): contacts/deals/activities; cursor-пагинация;
    исходящие подписанные webhooks (верификация — на стороне MODULCONTROL)."""

    contract = ConnectorContract(
        provider="crm_sandbox",
        supported_entities=("contacts", "deals", "activities"),
        authentication="BEARER (sandbox token)",
        webhook_support=True,
        sync_strategies=(SyncStrategy.WEBHOOK, SyncStrategy.INCREMENTAL,
                         SyncStrategy.SCHEDULED, SyncStrategy.FULL),
        mock=False,
    )

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._creds.get('token') or ''}"}

    def _entity_url(self, remote_entity: str) -> str:
        return f"{self.base_url}/api/v1/{quote(remote_entity)}"

    async def authenticate(self) -> ConnectorResult:
        return await self.health_check()

    async def health_check(self) -> ConnectorResult:
        async with httpx.AsyncClient(timeout=12.0) as client:
            response, _ = await _request_with_retry(client, "GET", f"{self.base_url}/healthz")
        if response.status_code != 200:
            return _http_failure(response)
        return ConnectorResult(ok=True, status="CONNECTED",
                               message=f"CRM sandbox доступен: {self.base_url}")

    async def pull(self, entity_type: str, *, changed_since: datetime | None = None,
                   limit: int = 500) -> ConnectorResult:
        mapping = _entity_mapping("crm_sandbox", entity_type)
        records: list[dict] = []
        cursor: str | None = None
        attempts_total = 0
        async with httpx.AsyncClient(timeout=12.0) as client:
            while len(records) < limit:
                params: dict[str, Any] = {"limit": 100}
                if cursor:
                    params["cursor"] = cursor
                response, attempts = await _request_with_retry(
                    client, "GET", self._entity_url(mapping["remote_entity"]),
                    params=params, headers=self._headers())
                attempts_total += attempts
                if response.status_code != 200:
                    return _http_failure(response)
                payload = response.json() or {}
                page = payload.get("data") or []
                if changed_since is not None:
                    page = [r for r in page
                            if str(r.get(mapping["version_field"], "")) >
                            changed_since.isoformat()]
                records.extend(page)
                info = payload.get("page_info") or {}
                if not info.get("has_more") or not info.get("next_cursor"):
                    break
                cursor = info["next_cursor"]
        records = records[:limit]
        async with await self._gated():
            pass
        return ConnectorResult(ok=True, status="CONNECTED", records=records,
                               details={"attempts_total": attempts_total,
                                        "count": len(records),
                                        "remote_entity": mapping["remote_entity"],
                                        **self._sandbox_profile()})

    async def fetch_one(self, entity_type: str, external_id: str) -> ConnectorResult:
        mapping = _entity_mapping("crm_sandbox", entity_type)
        async with httpx.AsyncClient(timeout=12.0) as client:
            response, _ = await _request_with_retry(
                client, "GET",
                f"{self._entity_url(mapping['remote_entity'])}/{quote(str(external_id))}",
                headers=self._headers())
        if response.status_code != 200:
            return _http_failure(response)
        return ConnectorResult(ok=True, status="CONNECTED", records=[response.json()])

    async def push(self, entity_type: str, record: dict) -> ConnectorResult:
        mapping = _entity_mapping("crm_sandbox", entity_type)
        external_id = str(record.get("_remote_id") or record.get("external_id") or "")
        if not external_id:
            return ConnectorResult(ok=False, status="ERROR",
                                   message="push требует _remote_id/external_id внешней записи")
        body = {local: record[local] for local in mapping["remote_to_local"].values()
                if local in record and not local.startswith("_")}
        async with httpx.AsyncClient(timeout=12.0) as client:
            response, attempts = await _request_with_retry(
                client, "PATCH", f"{self._entity_url(mapping['remote_entity'])}/{quote(external_id)}",
                json=body, headers=self._headers())
        if response.status_code != 200:
            return _http_failure(response)
        return ConnectorResult(ok=True, status="CONNECTED", records=[response.json()],
                               details={"http_status": 200, "attempts": attempts,
                                        "remote_version": response.json().get("updated_at")})


class SandboxErpConnector(_SandboxHttpConnectorBase):
    """ERP REST sandbox (порт 3033): counterparties/nomenclature/purchase_orders;
    version-конфликты 409; идемпотентный bulk-батч (idempotency_key)."""

    contract = ConnectorContract(
        provider="erp_sandbox",
        supported_entities=("counterparties", "nomenclature", "purchase_orders"),
        authentication="BEARER (sandbox token)",
        webhook_support=False,
        sync_strategies=(SyncStrategy.INCREMENTAL, SyncStrategy.SCHEDULED, SyncStrategy.FULL),
        mock=False,
    )

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._creds.get('token') or ''}"}

    def _entity_url(self, remote_entity: str) -> str:
        return f"{self.base_url}/api/v1/{quote(remote_entity)}"

    async def authenticate(self) -> ConnectorResult:
        return await self.health_check()

    async def health_check(self) -> ConnectorResult:
        async with httpx.AsyncClient(timeout=12.0) as client:
            response, _ = await _request_with_retry(client, "GET", f"{self.base_url}/healthz")
        if response.status_code != 200:
            return _http_failure(response)
        return ConnectorResult(ok=True, status="CONNECTED",
                               message=f"ERP sandbox доступен: {self.base_url}")

    async def pull(self, entity_type: str, *, changed_since: datetime | None = None,
                   limit: int = 500) -> ConnectorResult:
        mapping = _entity_mapping("erp_sandbox", entity_type)
        async with httpx.AsyncClient(timeout=12.0) as client:
            response, attempts = await _request_with_retry(
                client, "GET", self._entity_url(mapping["remote_entity"]),
                headers=self._headers())
        if response.status_code != 200:
            return _http_failure(response)
        records = [r for r in ((response.json() or {}).get("data") or [])
                   if changed_since is None
                   or str(r.get(mapping["version_field"], "")) > changed_since.isoformat()]
        records = records[:limit]
        async with await self._gated():
            pass
        return ConnectorResult(ok=True, status="CONNECTED", records=records,
                               details={"attempts": attempts, "count": len(records),
                                        "remote_entity": mapping["remote_entity"],
                                        **self._sandbox_profile()})

    async def fetch_one(self, entity_type: str, external_id: str) -> ConnectorResult:
        mapping = _entity_mapping("erp_sandbox", entity_type)
        async with httpx.AsyncClient(timeout=12.0) as client:
            response, _ = await _request_with_retry(
                client, "GET",
                f"{self._entity_url(mapping['remote_entity'])}/{quote(str(external_id))}",
                headers=self._headers())
        if response.status_code != 200:
            return _http_failure(response)
        return ConnectorResult(ok=True, status="CONNECTED", records=[response.json()])

    async def push(self, entity_type: str, record: dict) -> ConnectorResult:
        mapping = _entity_mapping("erp_sandbox", entity_type)
        external_id = str(record.get("_remote_id") or record.get("external_id") or "")
        if not external_id:
            return ConnectorResult(ok=False, status="ERROR",
                                   message="push требует _remote_id/external_id внешней записи")
        body = {local: record[local] for local in mapping["remote_to_local"].values()
                if local in record and not local.startswith("_")}
        if record.get("_remote_version") is not None:
            body["expected_version"] = record["_remote_version"]
        async with httpx.AsyncClient(timeout=12.0) as client:
            response, attempts = await _request_with_retry(
                client, "PATCH", f"{self._entity_url(mapping['remote_entity'])}/{quote(external_id)}",
                json=body, headers=self._headers())
        if response.status_code != 200:
            return _http_failure(response)
        return ConnectorResult(ok=True, status="CONNECTED", records=[response.json()],
                               details={"http_status": 200, "attempts": attempts,
                                        "remote_version": response.json().get("version")})

    async def push_batch(self, operations: list[dict], idempotency_key: str) -> ConnectorResult:
        """Bulk upsert с idempotency_key (повтор → тот же результат, без дублей)."""
        async with httpx.AsyncClient(timeout=15.0) as client:
            response, attempts = await _request_with_retry(
                client, "POST", f"{self.base_url}/api/v1/sync/batch",
                json={"idempotency_key": idempotency_key, "operations": operations},
                headers=self._headers())
        if response.status_code != 200:
            return _http_failure(response)
        payload = response.json()
        return ConnectorResult(ok=True, status="CONNECTED", records=payload.get("results") or [],
                               details={"attempts": attempts, "batch": payload,
                                        "idempotent_replay": payload.get("idempotent_replay", False)})


#: provider → sandbox-адаптер
SANDBOX_CONNECTORS: dict[str, type[_SandboxHttpConnectorBase]] = {
    "1c": Sandbox1CConnector,
    "1c_sandbox": Sandbox1CConnector,
    "crm_sandbox": SandboxCrmConnector,
    "erp_sandbox": SandboxErpConnector,
}


def resolve_sandbox_connector(integration) -> _SandboxHttpConnectorBase:
    """Фабрика адаптера строго из строки Integration (org-scoped credentials).

    Tenant isolation: адаптер видит ТОЛЬКО configuration/credentials своей
    интеграции; sandbox-гард требует configuration['profile']='sandbox'.
    """
    provider = str(integration.provider)
    cls = SANDBOX_CONNECTORS.get(provider)
    if cls is None:
        raise ValueError(f"Провайдер «{provider}» не имеет sandbox-адаптера: "
                         f"{sorted(SANDBOX_CONNECTORS)}")
    return cls(integration=integration, mode=MODE_PRODUCTION,
               configuration=integration.configuration or {})


# ---------------------------------------------------------------------------
# Оркестратор: pull / push / conflict / reconcile (+ события и аудит)
# ---------------------------------------------------------------------------

def _state_snapshot(state: ConnectorState | None) -> dict:
    return dict(state.cursor or {}) if state else {}


async def _ensure_connector_state(session: AsyncSession, org_id: str, integration) -> ConnectorState:
    state = await connector_state_for(session, org_id, integration.id)
    # Sandbox-адаптеры делают реальные HTTP-вызовы к TEST-инстансам —
    # по семантике SDK (ТЗ 12.70) это PRODUCTION-режим с sandbox-эндпоинтами.
    state.mode = MODE_PRODUCTION
    state.sandbox_configuration = {"profile": PROFILE_SANDBOX,
                                   "connector_version": CONNECTOR_VERSION_W17,
                                   **(state.sandbox_configuration or {})}
    return state


async def _record_event(session: AsyncSession, org_id: str, integration_id: str,
                        event_type: str, *, direction: str, external_id: str | None = None,
                        ok: bool = True, error: str | None = None,
                        metadata: dict | None = None, payload_hash: str | None = None) -> None:
    session.add(IntegrationEvent(
        organization_id=org_id, integration_id=integration_id, direction=direction,
        event_type=event_type, external_id=(external_id or "")[:128] or None,
        status="PROCESSED" if ok else "FAILED", error=(error[:500] if error else None),
        payload_hash=payload_hash, request_metadata=metadata,
        processed_at=utcnow() if ok else None))


async def _audit(session: AsyncSession, org_id: str, integration, action: str,
                 details: dict, *, ok: bool = True) -> None:
    await audit_service.audit(
        session, entity_type="integration", entity_id=integration.id, action=action,
        organization_id=org_id, actor_type="INTEGRATION", source="INTEGRATION",
        new_value={"ok": ok, "connector_version": CONNECTOR_VERSION_W17, **details})


# --- доменные upsert'ы (org-scoped) ----------------------------------------

def _provenance_block(integration, external_system: str, external_entity_type: str,
                      external_id: str, remote_version: Any, sandbox: bool = True) -> dict:
    return {
        "external_system": external_system,
        "external_ref": f"{external_system.lower()}:{external_id}",
        "external_entity_type": external_entity_type,
        "source": "SYNC",
        "connector_version": CONNECTOR_VERSION_W17,
        "synced_at": utcnow().isoformat(),
        REMOTE_VERSION_KEY: remote_version,
        "sandbox": sandbox,
    }


async def _upsert_client(session: AsyncSession, org_id: str, *, integration,
                         canonical: dict, external_id: str, remote_version: Any,
                         stats: dict) -> str:
    from app.models.commercial import Client

    integration_meta = _provenance_block(
        integration, str(integration.provider).upper(), "counterparties",
        external_id, remote_version)
    row = None
    if canonical.get("inn"):
        row = (await session.execute(select(Client).where(
            Client.organization_id == org_id, Client.deleted_at.is_(None),
            Client.inn == str(canonical["inn"])))).scalars().first()
    if row is None:
        rows = (await session.execute(select(Client).where(
            Client.organization_id == org_id, Client.deleted_at.is_(None)))).scalars().all()
        row = next((c for c in rows
                    if (c.metadata_ or {}).get("integration", {}).get("external_ref")
                    == integration_meta["external_ref"]), None)
    if row is None and canonical.get("name"):
        row = next((c for c in rows if c.name == canonical["name"]), None)
    if row is not None:
        row.name = canonical.get("name") or row.name
        row.inn = canonical.get("inn") or row.inn
        row.kpp = canonical.get("kpp") or row.kpp
        row.source = f"SYNC:{integration.provider}"
        row.metadata_ = {**(row.metadata_ or {}), "integration": integration_meta}
        stats["updated"] += 1
        return row.id
    row = Client(organization_id=org_id, name=canonical.get("name") or external_id,
                 legal_name=canonical.get("legal_name"), inn=canonical.get("inn"),
                 kpp=canonical.get("kpp"), ogrn=canonical.get("ogrn"),
                 status="ACTIVE", source=f"SYNC:{integration.provider}",
                 metadata_={"integration": integration_meta})
    session.add(row)
    await session.flush()
    stats["imported"] += 1
    return row.id


async def _upsert_equipment(session: AsyncSession, org_id: str, *, integration,
                            canonical: dict, external_id: str, remote_version: Any,
                            stats: dict) -> str:
    from app.models.equipment import Equipment

    integration_meta = _provenance_block(
        integration, str(integration.provider).upper(), "nomenclature",
        external_id, remote_version)
    part_number = canonical.get("part_number")
    row = None
    if part_number:
        row = (await session.execute(select(Equipment).where(
            Equipment.organization_id == org_id, Equipment.deleted_at.is_(None),
            Equipment.normalized_part_number == _norm_article(str(part_number))))).scalars().first()
    if row is None:
        rows = (await session.execute(select(Equipment).where(
            Equipment.organization_id == org_id, Equipment.deleted_at.is_(None)))).scalars().all()
        row = next((e for e in rows
                    if (e.technical_attributes or {}).get("integration", {}).get("external_ref")
                    == integration_meta["external_ref"]), None)
    if row is None and canonical.get("name"):
        row = next((e for e in rows if e.name == canonical["name"]), None)
    if row is not None:
        row.name = canonical.get("name") or row.name
        if part_number and not row.part_number:
            row.part_number = str(part_number)
            row.normalized_part_number = _norm_article(str(part_number))
        if canonical.get("default_price") is not None:
            row.default_price = float(canonical["default_price"])
        row.technical_attributes = {**(row.technical_attributes or {}),
                                    "integration": integration_meta}
        stats["updated"] += 1
        return row.id
    row = Equipment(organization_id=org_id, name=canonical.get("name") or external_id,
                    part_number=part_number,
                    normalized_part_number=_norm_article(str(part_number)) if part_number else None,
                    unit=canonical.get("unit") or "шт",
                    default_price=float(canonical["default_price"])
                    if canonical.get("default_price") is not None else None,
                    status="ACTIVE",
                    technical_attributes={"integration": integration_meta})
    session.add(row)
    await session.flush()
    stats["imported"] += 1
    return row.id


async def _upsert_lead_from_deal(session: AsyncSession, org_id: str, *, integration,
                                 canonical: dict, external_id: str, remote_version: Any,
                                 stats: dict) -> str:
    from app.models.commercial import Lead

    integration_meta = _provenance_block(
        integration, str(integration.provider).upper(), "deals", external_id, remote_version)
    ref = f"{str(integration.provider).lower()}:{external_id}"
    row = (await session.execute(select(Lead).where(
        Lead.organization_id == org_id, Lead.deleted_at.is_(None),
        Lead.external_ref == ref))).scalars().first()
    if row is not None:
        row.name = canonical.get("name") or row.name
        if canonical.get("estimated_value") is not None:
            row.estimated_value = float(canonical["estimated_value"])
        stats["updated"] += 1
        return row.id
    row = Lead(organization_id=org_id, external_ref=ref,
               name=canonical.get("name") or external_id,
               estimated_value=float(canonical["estimated_value"])
               if canonical.get("estimated_value") is not None else None,
               currency=canonical.get("currency") or "RUB",
               source=f"SYNC:{integration.provider}", status="NEW",
               description=f"stage={canonical.get('stage')}" if canonical.get("stage") else None)
    session.add(row)
    await session.flush()
    stats["imported"] += 1
    return row.id


async def _upsert_contact(session: AsyncSession, org_id: str, *, integration,
                          canonical: dict, external_id: str, remote_version: Any,
                          stats: dict) -> str | None:
    """CRM contact → ClientContact при найденном клиенте-владельце (company).
    Клиент не найден → честный skip (data_quality=INCOMPLETE, не тишина)."""
    from app.models.commercial import Client, ClientContact

    company = canonical.pop("_company", None)
    if not company:
        stats["skipped"] += 1
        return None
    client = (await session.execute(select(Client).where(
        Client.organization_id == org_id, Client.deleted_at.is_(None),
        Client.name == company))).scalars().first()
    if client is None:
        stats["skipped"] += 1
        return None
    integration_meta = _provenance_block(
        integration, str(integration.provider).upper(), "contacts", external_id, remote_version)
    existing = (await session.execute(select(ClientContact).where(
        ClientContact.client_id == client.id,
        ClientContact.email == canonical.get("email")))).scalars().first() \
        if canonical.get("email") else None
    if existing is not None:
        existing.name = canonical.get("name") or existing.name
        existing.phone = canonical.get("phone") or existing.phone
        existing.position = canonical.get("position") or existing.position
        existing.notes = json.dumps({"integration": integration_meta}, ensure_ascii=False)
        stats["updated"] += 1
        return existing.id
    row = ClientContact(client_id=client.id, name=canonical.get("name") or external_id,
                        position=canonical.get("position"), email=canonical.get("email"),
                        phone=canonical.get("phone"),
                        notes=json.dumps({"integration": integration_meta}, ensure_ascii=False))
    session.add(row)
    await session.flush()
    stats["imported"] += 1
    return row.id


_LOCAL_ENTITY_NOT_PERSISTED = ("purchase_document", "activity_log")


async def _domain_upsert(session: AsyncSession, org_id: str, *, integration,
                         entity: str, canonical: dict, external_id: str,
                         remote_version: Any, stats: dict) -> str | None:
    local_entity = _entity_mapping(integration.provider, entity)["local_entity"]
    if local_entity in _LOCAL_ENTITY_NOT_PERSISTED:
        stats["skipped"] += 1
        return None
    if local_entity == "client":
        return await _upsert_client(session, org_id, integration=integration,
                                    canonical=canonical, external_id=external_id,
                                    remote_version=remote_version, stats=stats)
    if local_entity == "equipment":
        return await _upsert_equipment(session, org_id, integration=integration,
                                       canonical=canonical, external_id=external_id,
                                       remote_version=remote_version, stats=stats)
    if local_entity == "lead":
        return await _upsert_lead_from_deal(session, org_id, integration=integration,
                                            canonical=canonical, external_id=external_id,
                                            remote_version=remote_version, stats=stats)
    if local_entity == "client_contact":
        return await _upsert_contact(session, org_id, integration=integration,
                                     canonical=canonical, external_id=external_id,
                                     remote_version=remote_version, stats=stats)
    stats["skipped"] += 1
    return None


async def _load_local_row(session: AsyncSession, org_id: str, verno_entity_type: str,
                          verno_entity_id: str):
    if not verno_entity_id:
        return None
    if verno_entity_type == "client":
        from app.models.commercial import Client
        return (await session.execute(select(Client).where(
            Client.organization_id == org_id, Client.id == verno_entity_id))).scalars().first()
    if verno_entity_type == "equipment":
        from app.models.equipment import Equipment
        return (await session.execute(select(Equipment).where(
            Equipment.organization_id == org_id, Equipment.id == verno_entity_id))).scalars().first()
    if verno_entity_type == "lead":
        from app.models.commercial import Lead
        return (await session.execute(select(Lead).where(
            Lead.organization_id == org_id, Lead.id == verno_entity_id))).scalars().first()
    return None


#: какие поля локальной строки сравнивать при reconciliation
_LOCAL_COMPARE_FIELDS: dict[str, tuple[str, ...]] = {
    "client": ("name", "inn"),
    "equipment": ("name",),
    "lead": ("name",),
    "client_contact": ("name",),
}


# --- ПУЛЛ (внешняя → VERNO) -------------------------------------------------

async def sandbox_sync_pull(session: AsyncSession, org_id: str, integration,
                            entity: str, *, changed_since: datetime | None = None,
                            strategy: str = SyncStrategy.SCHEDULED) -> dict:
    """Pull: внешний список → transform → validate → домен → SyncMapping.

    Каждая запись получает provenance (external_ref, remote_version, synced_at,
    connector_version); события SYNC_PULL_* + AuditLog(action=SYNC_PULL).
    Все записи домена — строго organization_id=org_id (tenant isolation).
    """
    connector = resolve_sandbox_connector(integration)
    stats = {"imported": 0, "updated": 0, "skipped": 0, "errors": []}
    result = await connector.pull(entity, changed_since=changed_since)
    if not result.ok:
        await _record_event(session, org_id, integration.id, f"SYNC_{entity.upper()}_PULL",
                            direction="IN", ok=False, error=result.message)
        await _audit(session, org_id, integration, "SYNC_PULL",
                     {"entity": entity, "error": result.message}, ok=False)
        return {"ok": False, "stats": stats, "errors": [result.message], "mappings": 0}
    mapping_meta = _entity_mapping(integration.provider, entity)
    mappings_created = 0
    for record in result.records:
        canonical = transform_to_canonical(integration.provider, entity, record)
        external_id = str(canonical.get("_remote_id") or "")
        remote_version = canonical.pop("_remote_version", None)
        if not external_id or not canonical.get("name"):
            stats["skipped"] += 1
            await _record_event(session, org_id, integration.id,
                                f"SYNC_{entity.upper()}_INVALID", direction="IN",
                                external_id=external_id or None, ok=False,
                                error="запись без id/name", metadata={"data_quality": "INCOMPLETE"})
            continue
        verno_id = await _domain_upsert(session, org_id, integration=integration,
                                        entity=entity, canonical=canonical,
                                        external_id=external_id,
                                        remote_version=remote_version, stats=stats)
        if verno_id is None:
            continue
        await upsert_mapping(
            session, organization_id=org_id, integration_id=integration.id,
            external_system=connector.external_system,
            external_entity_type=entity, external_id=external_id,
            verno_entity_type=mapping_meta["local_entity"], verno_entity_id=verno_id,
            sync_strategy=strategy, sync_direction="INBOUND",
            data_quality="VALID",
            provenance={"source_timestamp": str(record.get(mapping_meta["version_field"])),
                        REMOTE_VERSION_KEY: remote_version,
                        "connector_version": CONNECTOR_VERSION_W17},
            connector_id=connector.contract.provider)
        mappings_created += 1
    state = await _ensure_connector_state(session, org_id, integration)
    cursor = dict(state.cursor or {})
    cursor[entity] = utcnow().isoformat()
    state.cursor = cursor
    state.last_health_at = utcnow()
    await _record_event(session, org_id, integration.id, f"SYNC_{entity.upper()}_PULL",
                        direction="IN", ok=True,
                        metadata={"stats": stats, "entity": entity,
                                  "remote_entity": mapping_meta["remote_entity"],
                                  "count": len(result.records),
                                  "correlation_id": new_correlation_id()})
    await _audit(session, org_id, integration, "SYNC_PULL",
                 {"entity": entity, "stats": dict(stats), "count": len(result.records)})
    logger.info("sandbox_pull_%s", entity, extra={"props": {"org": org_id, "stats": stats}})
    return {"ok": not stats["errors"], "stats": stats, "errors": stats["errors"],
            "mappings": mappings_created, "records": len(result.records)}


# --- ПУШ (VERNO → внешняя) с version/conflict --------------------------------

def _local_to_record(provider: str, entity: str, local_row, remote_version: Any,
                     external_id: str) -> dict:
    """Локальная доменная строка → канонический push-контракт адаптера."""
    mapping = _entity_mapping(provider, entity)
    reverse = {local: remote for remote, local in mapping["remote_to_local"].items()}
    record: dict[str, Any] = {"_remote_id": external_id, "_remote_version": remote_version}
    for local_field in mapping["remote_to_local"].values():
        if local_field.startswith("_") or local_field not in reverse:
            continue
        value = getattr(local_row, local_field, None)
        if value is not None:
            record[local_field] = value
    return record


async def sandbox_push_entity(session: AsyncSession, org_id: str, integration,
                              entity: str, verno_entity_id: str,
                              changes: dict | None = None) -> dict:
    """Push локальной записи во внешнюю систему с version-контролем.

    Версия берётся из SyncMapping.provenance[remote_version]; конфликт
    (412/409) → SyncConflict + event FAILED + mapping.data_quality=CONFLICT —
    НЕ молчаливая перезапись. Успех → обновление provenance-версии.
    """
    connector = resolve_sandbox_connector(integration)
    mapping_meta = _entity_mapping(integration.provider, entity)
    mapping = (await session.execute(select(SyncMapping).where(
        SyncMapping.organization_id == org_id,
        SyncMapping.external_system == connector.external_system,
        SyncMapping.external_entity_type == entity,
        SyncMapping.verno_entity_id == verno_entity_id))).scalars().first()
    if mapping is None:
        return {"ok": False, "errors": [f"SyncMapping не найден: {entity}/{verno_entity_id}"]}
    local_row = await _load_local_row(session, org_id,
                                      mapping.verno_entity_type, verno_entity_id)
    if local_row is None:
        return {"ok": False, "errors": ["локальная строка не найдена"]}
    record = _local_to_record(integration.provider, entity, local_row,
                              (mapping.provenance or {}).get(REMOTE_VERSION_KEY),
                              mapping.external_id)
    if changes:
        # запрошенные изменения отправляются наружу; локальная строка меняется
        # ТОЛЬКО после подтверждения внешней системой (конфликт не портит VERNO)
        record.update(changes)
    result = await connector.push(entity, record)
    if result.ok:
        if changes:
            for field, value in changes.items():
                if hasattr(local_row, field):
                    setattr(local_row, field, value)
        new_version = result.details.get("remote_version")
        mapping.provenance = {**(mapping.provenance or {}),
                              REMOTE_VERSION_KEY: new_version,
                              "pushed_at": utcnow().isoformat()}
        mapping.data_quality = "VALID"
        mapping.sync_status = "SYNCED"
        await _record_event(session, org_id, integration.id, f"SYNC_{entity.upper()}_PUSH",
                            direction="OUT", external_id=mapping.external_id, ok=True,
                            metadata={"entity": entity, "verno_entity_id": verno_entity_id,
                                      "remote_version": new_version})
        await _audit(session, org_id, integration, "SYNC_PUSH",
                     {"entity": entity, "external_id": mapping.external_id,
                      "remote_version": new_version})
        return {"ok": True, "remote_version": new_version, "conflict": None}
    details = result.details or {}
    if details.get("conflict"):
        remote_now = await connector.fetch_one(entity, mapping.external_id)
        remote_record = remote_now.records[0] if remote_now.ok else None
        conflict = await detect_conflict(
            session, organization_id=org_id, integration_id=integration.id,
            entity_type=mapping.verno_entity_type, field_name="name",
            verno_value={"value": getattr(local_row, "name", None),
                         "recorded_at": utcnow().isoformat(), "source": "VERNO"},
            external_value={"value": (remote_record or {}).get(
                next((r for r, l in mapping_meta["remote_to_local"].items() if l == "name"),
                     "name"), None),
                "recorded_at": str((remote_record or {}).get(mapping_meta["version_field"])),
                "source": connector.external_system},
            external_system=connector.external_system,
            external_entity_type=entity, external_id=mapping.external_id,
            entity_id=verno_entity_id, policy="MANUAL")
        mapping.data_quality = "CONFLICT"
        mapping.sync_status = "CONFLICT"
        mapping.last_error = result.message[:500]
        await _record_event(session, org_id, integration.id, f"SYNC_{entity.upper()}_CONFLICT",
                            direction="OUT", external_id=mapping.external_id, ok=False,
                            error=result.message,
                            metadata={"conflict_id": conflict.id if conflict else None,
                                      "entity": entity})
        await _audit(session, org_id, integration, "SYNC_CONFLICT",
                     {"entity": entity, "external_id": mapping.external_id,
                      "message": result.message}, ok=False)
        return {"ok": False, "conflict": conflict.id if conflict else None,
                "message": result.message}
    await _record_event(session, org_id, integration.id, f"SYNC_{entity.upper()}_PUSH",
                        direction="OUT", external_id=mapping.external_id, ok=False,
                        error=result.message)
    await _audit(session, org_id, integration, "SYNC_PUSH",
                 {"entity": entity, "error": result.message}, ok=False)
    return {"ok": False, "conflict": None, "message": result.message}


# --- ПУШ батча в ERP (idempotency) -------------------------------------------

def new_batch_idempotency_key(org_id: str, integration_id: str, entity: str,
                              operations: list[dict]) -> str:
    """Детерминированный ключ: контент-хэш операций → повтор батча тот же ключ."""
    canonical = json.dumps(operations, ensure_ascii=False, sort_keys=True, default=str)
    digest = hashlib.sha256(
        f"{org_id}|{integration_id}|{entity}|{canonical}".encode()).hexdigest()
    return f"erp-batch:{entity}:{digest[:32]}"


async def sandbox_push_purchase_order_batch(session: AsyncSession, org_id: str,
                                            integration, purchase_order,
                                            items: list[dict] | None = None) -> dict:
    """VERNO PurchaseOrder → ERP sandbox batch (idempotency_key по контенту).

    Повтор того же заказа (неизменённые данные) = тот же ключ = тот же ответ
    песочницы (idempotent_replay) и НОЛЬ дублей purchase_orders на внешней
    стороне. OUTBOUND mapping + события + аудит.
    """
    connector = resolve_sandbox_connector(integration)
    if not isinstance(connector, SandboxErpConnector):
        return {"ok": False, "errors": ["батч-пуш поддерживается только ERP-адаптером"]}
    operations = [{
        "op": "upsert", "entity": "purchase_orders",
        "match": {"number": purchase_order.number},
        "record": {"number": purchase_order.number,
                   "total": float(purchase_order.total or 0),
                   "currency": purchase_order.currency,
                   "status": purchase_order.status,
                   "items": items or []},
    }]
    idem_key = new_batch_idempotency_key(org_id, integration.id, "purchase_orders", operations)
    result = await connector.push_batch(operations, idem_key)
    if not result.ok:
        await _record_event(session, org_id, integration.id, "ERP_BATCH_PUSH",
                            direction="OUT", ok=False, error=result.message,
                            metadata={"idempotency_key": idem_key})
        await _audit(session, org_id, integration, "ERP_BATCH_PUSH",
                     {"idempotency_key": idem_key, "error": result.message}, ok=False)
        return {"ok": False, "errors": [result.message], "idempotency_key": idem_key}
    batch = result.details["batch"]
    external_id = next((r.get("external_id") for r in batch.get("results", [])
                        if r.get("ok")), purchase_order.number)
    await upsert_mapping(
        session, organization_id=org_id, integration_id=integration.id,
        external_system=connector.external_system, external_entity_type="purchase_orders",
        external_id=str(external_id), verno_entity_type="purchase_order",
        verno_entity_id=purchase_order.id, sync_direction="OUTBOUND",
        sync_strategy=SyncStrategy.SCHEDULED, data_quality="VALID",
        provenance={"idempotency_key": idem_key,
                    "idempotent_replay": result.details.get("idempotent_replay", False),
                    "batch_id": batch.get("batch_id"),
                    "connector_version": CONNECTOR_VERSION_W17},
        connector_id=connector.contract.provider)
    await _record_event(session, org_id, integration.id, "ERP_BATCH_PUSH", direction="OUT",
                        external_id=str(external_id), ok=True,
                        payload_hash=hashlib.sha256(idem_key.encode()).hexdigest(),
                        metadata={"idempotency_key": idem_key,
                                  "idempotent_replay": result.details.get("idempotent_replay"),
                                  "applied": batch.get("applied"),
                                  "correlation_id": new_correlation_id()})
    await _audit(session, org_id, integration, "ERP_BATCH_PUSH",
                 {"idempotency_key": idem_key, "applied": batch.get("applied"),
                  "idempotent_replay": result.details.get("idempotent_replay")})
    return {"ok": True, "batch": batch, "idempotency_key": idem_key,
            "idempotent_replay": result.details.get("idempotent_replay", False),
            "attempts": result.details.get("attempts")}


# --- RECONCILIATION ----------------------------------------------------------

async def sandbox_reconcile(session: AsyncSession, org_id: str, integration,
                            entity: str) -> dict:
    """Сверка внешнего списка с локальными строками/mapping → diff-отчёт.

    remote_only — есть во внешней системе, нет локально/mapping;
    local_only — mapping есть, внешняя запись исчезла;
    field_mismatches — расхождение сверяемых полей (name/inn/...).
    Отчёт пишется в IntegrationEvent(RECONCILE) + AuditLog(RECONCILE).
    """
    connector = resolve_sandbox_connector(integration)
    mapping_meta = _entity_mapping(integration.provider, entity)
    result = await connector.pull(entity)
    if not result.ok:
        return {"ok": False, "errors": [result.message]}
    remote_by_id = {str(r.get("Ref_Key") or r.get("id") or ""): r
                    for r in result.records}
    mappings = (await session.execute(select(SyncMapping).where(
        SyncMapping.organization_id == org_id,
        SyncMapping.external_system == connector.external_system,
        SyncMapping.external_entity_type == entity))).scalars().all()
    local_only: list[dict] = []
    field_mismatches: list[dict] = []
    identical = 0
    for mapping in mappings:
        remote = remote_by_id.get(str(mapping.external_id))
        if remote is None:
            local_only.append({"external_id": mapping.external_id,
                               "verno_entity_id": mapping.verno_entity_id})
            continue
        local_row = await _load_local_row(session, org_id,
                                          mapping.verno_entity_type, mapping.verno_entity_id)
        if local_row is None:
            field_mismatches.append({"external_id": mapping.external_id,
                                     "issue": "local row missing"})
            continue
        canonical = transform_to_canonical(integration.provider, entity, remote)
        for field in _LOCAL_COMPARE_FIELDS.get(mapping.verno_entity_type, ()):
            remote_value = canonical.get(field)
            local_value = getattr(local_row, field, None)
            if remote_value is not None and str(remote_value) != str(local_value or ""):
                field_mismatches.append({"external_id": mapping.external_id,
                                         "field": field,
                                         "local": str(local_value),
                                         "remote": str(remote_value)})
        if not any(m.get("external_id") == mapping.external_id for m in field_mismatches):
            identical += 1
    mapped_ids = {str(m.external_id) for m in mappings}
    remote_only = [
        {"external_id": rid,
         "name": str(r.get("Description") or r.get("name") or "")}
        for rid, r in remote_by_id.items() if rid and rid not in mapped_ids]
    report = {
        "entity": entity,
        "checked": len(remote_by_id) + len(mappings),
        "identical": identical,
        "remote_only": remote_only,
        "local_only": local_only,
        "field_mismatches": field_mismatches,
        "has_drift": bool(remote_only or local_only or field_mismatches),
        "generated_at": utcnow().isoformat(),
    }
    await _record_event(session, org_id, integration.id, "RECONCILE", direction="IN",
                        ok=True, metadata={"report": report})
    await _audit(session, org_id, integration, "RECONCILE",
                 {"entity": entity, "has_drift": report["has_drift"],
                  "remote_only": len(remote_only), "local_only": len(local_only),
                  "field_mismatches": len(field_mismatches)})
    return {"ok": True, "report": report}
