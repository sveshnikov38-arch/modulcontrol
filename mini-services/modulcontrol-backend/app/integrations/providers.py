"""Каталог коннекторов и mock-провайдеры SDK (W14 Block E).

R-08-024/R-08-028 (ТЗ 8.28-8.29, 12.x): каталог доступных типов коннекторов —
Email / CRM / ERP / Warehouse / Supplier / Storage / Messaging — со СТАТУСОМ
каждого:
  - «mock»            — работает в TEST-режиме через SDK (MockProvider);
  - «adapter-no-creds»— живой HTTP-адаптер реализован, внешние credentials
                        отсутствуют (честно: подключение невозможно до выдачи
                        доступов);
  - «external-blocked»— живой контур закрыт инфраструктурой (нет IMAP/SMTP/
                        CRM/ERP инстансов), код готов.

R-12-006 (ТЗ 12.9): Email-коннектор объявляет транспортные адаптеры
IMAP / Microsoft Graph / Gmail API / SMTP. IMAP+SMTP — живые адаптеры
(app/services/connectors.py); Graph/Gmail — контракт + adapter-no-creds.
Mock-EmailProvider позволяет прогонять Incoming Email Pipeline в TEST.

R-12-032 (ТЗ 12.32): у Supplier-коннектора НЕТ прямого доступа из AI —
только сервисные вызовы (app/services/integration_sync.py); правило
зафиксировано тестом w14_block_e_integrations (секция E17).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Iterable

from app.integrations.sdk import (
    MODE_PRODUCTION,
    MODE_TEST,
    BaseConnector,
    ConnectorContract,
    ConnectorResult,
    SandboxViolation,
    SyncStrategy,
    preferred_sync_strategy,
)

# ----------------------------------------------------------------------------
# Каталог типов коннекторов (R-08-024/028)
# ----------------------------------------------------------------------------

#: connector_type → {name, providers, credential_status, credential_status_note}
CONNECTOR_TYPES: dict[str, dict] = {
    "EMAIL": {
        "name": "Email",
        "providers": ["email_imap", "mailbox", "microsoft_graph", "gmail_api"],
        "credential_status": "adapter-no-creds",
        "note": "IMAP/SMTP — живые адаптеры (connectors.py); Microsoft Graph и Gmail API — "
                "контракт объявлен, внешних credentials нет; mock-коннектор для TEST",
    },
    "CRM": {
        "name": "CRM",
        "providers": ["bitrix24", "amocrm", "crm_mock"],
        "credential_status": "adapter-no-creds",
        "note": "Bitrix24/amoCRM — живые HTTP-адаптеры; доступов к инстансам нет; mock для TEST",
    },
    "ERP": {
        "name": "ERP / 1С",
        "providers": ["1c", "moysklad", "erp_mock"],
        "credential_status": "adapter-no-creds",
        "note": "1С OData/МойСклад — живые адаптеры номенклатуры; исходящий push заказов — "
                "mock-ERP в TEST (ТЗ 12.23)",
    },
    "WAREHOUSE": {
        "name": "Warehouse / WMS",
        "providers": ["moysklad", "warehouse_mock"],
        "credential_status": "adapter-no-creds",
        "note": "Складской коннектор: SKU/stock/reserved/incoming (ТЗ 12.25); mock для TEST",
    },
    "SUPPLIER": {
        "name": "Supplier",
        "providers": ["supplier_api", "supplier_excel", "supplier_csv", "supplier_email",
                      "supplier_sftp", "supplier_manual"],
        "credential_status": "adapter-no-creds",
        "note": "Источники ТЗ 12.27: API/Portal/Email/Excel/CSV/SFTP/Manual; Excel/CSV/Email/"
                "Manual реализованы импорт-движком; API/SFTP — adapter-no-creds; AI прямого "
                "доступа к supplier API не имеет (ТЗ 12.32)",
    },
    "STORAGE": {
        "name": "Storage",
        "providers": ["local_storage", "s3_compatible"],
        "credential_status": "adapter-no-creds",
        "note": "LocalStorage — активен; S3-compatible — адаптер готов, ключей нет (ADR-005)",
    },
    "MESSAGING": {
        "name": "Messaging",
        "providers": ["telegram", "smtp_channel"],
        "credential_status": "external-blocked",
        "note": "Каналы уведомлений NotificationChannel; живые Telegram/SMTP контуры закрыты "
                "инфраструктурой (нет токенов) — доставки честно SKIPPED (модели notifications)",
    },
}


def catalog() -> list[dict]:
    """Каталог типов коннекторов со статусами (R-08-024/028)."""
    return [
        {"type": t, **meta} for t, meta in CONNECTOR_TYPES.items()
    ]


# ----------------------------------------------------------------------------
# Mock-провайдеры (честно помечены mock=True; работают только в TEST)
# ----------------------------------------------------------------------------


class _MockConnectorBase(BaseConnector):
    """Общая база mock-коннекторов: данные в памяти, PRODUCTION запрещён."""

    contract: ConnectorContract

    def __init__(self, *, mode: str = MODE_TEST, configuration: dict | None = None,
                 credentials: dict | None = None, **kw) -> None:
        super().__init__(mode=mode, configuration=configuration,
                         credentials=credentials, **kw)
        self._store: dict[str, list[dict]] = {}
        self._cursor: dict[str, str] = {}

    def seed(self, entity_type: str, records: list[dict]) -> None:
        """Загрузить fixture-записи в mock-хранилище (только TEST)."""
        if self.mode != MODE_TEST:
            raise SandboxViolation("seed разрешён только в TEST-режиме mock-коннектора")
        self._store.setdefault(entity_type, []).extend(records)

    async def authenticate(self) -> ConnectorResult:
        # mock: аутентификация фактическая всегда успешна и ПОМЕЧЕНА mock
        self.connected = True
        return ConnectorResult(ok=True, status="CONNECTED",
                               message="mock-коннектор: аутентификация не требуется (TEST)")

    async def health_check(self) -> ConnectorResult:
        return ConnectorResult(ok=True, status="CONNECTED",
                               message="mock-коннектор: health OK (TEST, не живая система)",
                               details={"mock": True})

    async def pull(self, entity_type: str, *, changed_since: datetime | None = None,
                   limit: int = 100) -> ConnectorResult:
        records = list(self._store.get(entity_type, []))
        if changed_since is not None:
            records = [r for r in records
                       if _updated_at(r) > changed_since]  # INCREMENTAL: changed_since
        records = records[:max(1, limit)]
        async with await self._gated():
            pass  # слот concurrency удержан на время «передачи»
        self._cursor[entity_type] = datetime.utcnow().isoformat()
        return ConnectorResult(ok=True, status="CONNECTED", records=records,
                               details={"mock": True, "entity_type": entity_type,
                                        "changed_since": changed_since.isoformat() if changed_since else None,
                                        "cursor": self._cursor[entity_type]})

    async def push(self, entity_type: str, record: dict) -> ConnectorResult:
        self._store.setdefault(entity_type, []).append(dict(record))
        external_id = str(record.get("id") or hashlib.sha256(
            json.dumps(record, sort_keys=True, default=str).encode()).hexdigest()[:12])
        return ConnectorResult(ok=True, status="CONNECTED",
                               message="запись принята mock-внешней системой (TEST)",
                               records=[{"external_id": f"MOCK-{external_id}"}],
                               details={"mock": True})

    async def disconnect(self) -> ConnectorResult:
        return await super().disconnect()


def _updated_at(record: dict) -> datetime:
    value = record.get("updated_at") or record.get("date") or ""
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except (TypeError, ValueError):
        return datetime.min


class MockEmailConnector(_MockConnectorBase):
    """R-12-006 (ТЗ 12.9): email-коннектор TEST-режима (транспорт mock)."""

    contract = ConnectorContract(
        provider="email_mock",
        supported_entities=("email",),
        authentication="NONE (mock, ТЗ 12.70 — только TEST)",
        webhook_support=False,
        sync_strategies=(SyncStrategy.SCHEDULED, SyncStrategy.FULL),
        mock=True,
    )


class MockCrmConnector(_MockConnectorBase):
    """R-12-013/014 (ТЗ 12.16-12.17): CRM-коннектор TEST-режима: leads/deals."""

    contract = ConnectorContract(
        provider="crm_mock",
        supported_entities=("leads", "contacts", "clients", "deals"),
        authentication="NONE (mock, ТЗ 12.70 — только TEST)",
        webhook_support=True,
        sync_strategies=(SyncStrategy.WEBHOOK, SyncStrategy.INCREMENTAL,
                         SyncStrategy.SCHEDULED, SyncStrategy.FULL),
        mock=True,
    )


class MockErpConnector(_MockConnectorBase):
    """R-12-019/020 (ТЗ 12.22-12.23): ERP-коннектор TEST-режима; push заказов."""

    contract = ConnectorContract(
        provider="erp_mock",
        supported_entities=("counterparties", "products", "prices", "orders",
                            "invoices", "warehouse", "costs"),
        authentication="NONE (mock, ТЗ 12.70 — только TEST)",
        webhook_support=False,
        sync_strategies=(SyncStrategy.INCREMENTAL, SyncStrategy.SCHEDULED,
                         SyncStrategy.FULL),
        mock=True,
    )

    async def push(self, entity_type: str, record: dict) -> ConnectorResult:
        result = await super().push(entity_type, record)
        if result.ok:
            # ТЗ 12.23: VERNO PO → ERP → Accounting → status → VERNO (mock-цепочка)
            external_id = result.records[0]["external_id"]
            result.details["accounting_status"] = "REGISTERED"
            result.details["erp_status"] = "ACCEPTED"
            result.details["erp_order_id"] = external_id
        return result


class MockWarehouseConnector(_MockConnectorBase):
    """R-12-022 (ТЗ 12.25): складской коннектор TEST-режима: SKU/stock."""

    contract = ConnectorContract(
        provider="warehouse_mock",
        supported_entities=("stock", "sku", "incoming", "location", "serial", "batch"),
        authentication="NONE (mock, ТЗ 12.70 — только TEST)",
        webhook_support=False,
        sync_strategies=(SyncStrategy.INCREMENTAL, SyncStrategy.SCHEDULED, SyncStrategy.FULL),
        mock=True,
    )


class MockSupplierConnector(_MockConnectorBase):
    """R-12-024 (ТЗ 12.27): supplier-коннектор TEST-режима (прайс-лист).

    Архитектурное правило ТЗ 12.32: AI никогда не вызывает этот коннектор
    напрямую — только сервис supplier_price_import (см. тест E17).
    """

    contract = ConnectorContract(
        provider="supplier_mock",
        supported_entities=("price_list", "availability"),
        authentication="NONE (mock, ТЗ 12.70 — только TEST)",
        webhook_support=False,
        sync_strategies=(SyncStrategy.SCHEDULED, SyncStrategy.FULL),
        mock=True,
    )


#: provider → класс mock-коннектора (реестр SDK-провайдеров)
MOCK_CONNECTORS: dict[str, type[_MockConnectorBase]] = {
    "email_mock": MockEmailConnector,
    "crm_mock": MockCrmConnector,
    "erp_mock": MockErpConnector,
    "warehouse_mock": MockWarehouseConnector,
    "supplier_mock": MockSupplierConnector,
}


def build_mock_connector(provider: str, **kwargs) -> BaseConnector:
    """Фабрика mock-коннекторов; неизвестный провайдер — ValueError."""
    cls = MOCK_CONNECTORS.get(provider)
    if cls is None:
        raise ValueError(f"mock-провайдер «{provider}» не зарегистрирован: "
                         f"{sorted(MOCK_CONNECTORS)}")
    kwargs.setdefault("mode", MODE_TEST)
    return cls(**kwargs)


def contract_for_provider(provider: str) -> dict | None:
    """Контракт (ТЗ 12.72) по провайдеру: mock-провайдеры — из SDK,
    живые адаптеры — честная декларация без фикции о live-доступе."""
    cls = MOCK_CONNECTORS.get(provider)
    if cls is not None:
        return cls(mode=MODE_TEST).contract.to_dict()
    # Живые адаптеры app/services/connectors.py (R-12-006/019/024):
    live_contracts: dict[str, ConnectorContract] = {
        "email_imap": ConnectorContract(
            provider="email_imap", supported_entities=("email",),
            authentication="BASIC (password)", webhook_support=False,
            sync_strategies=(SyncStrategy.SCHEDULED,)),
        "mailbox": ConnectorContract(
            provider="mailbox", supported_entities=("outbound_email",),
            authentication="BASIC (password)", webhook_support=False,
            sync_strategies=()),
        "microsoft_graph": ConnectorContract(
            provider="microsoft_graph", supported_entities=("email",),
            authentication="OAUTH2", webhook_support=True,
            sync_strategies=(SyncStrategy.WEBHOOK, SyncStrategy.INCREMENTAL)),
        "gmail_api": ConnectorContract(
            provider="gmail_api", supported_entities=("email",),
            authentication="OAUTH2", webhook_support=True,
            sync_strategies=(SyncStrategy.WEBHOOK, SyncStrategy.INCREMENTAL)),
        "bitrix24": ConnectorContract(
            provider="bitrix24", supported_entities=("leads", "contacts", "deals"),
            authentication="WEBHOOK_TOKEN", webhook_support=True,
            sync_strategies=(SyncStrategy.WEBHOOK, SyncStrategy.SCHEDULED, SyncStrategy.FULL)),
        "amocrm": ConnectorContract(
            provider="amocrm", supported_entities=("leads", "contacts", "deals"),
            authentication="API_KEY (long-lived token)", webhook_support=False,
            sync_strategies=(SyncStrategy.INCREMENTAL, SyncStrategy.SCHEDULED, SyncStrategy.FULL)),
        "1c": ConnectorContract(
            provider="1c", supported_entities=("counterparties", "products", "prices",
                                               "orders", "invoices", "warehouse", "costs"),
            authentication="BASIC (OData)", webhook_support=False,
            sync_strategies=(SyncStrategy.INCREMENTAL, SyncStrategy.SCHEDULED, SyncStrategy.FULL)),
        "moysklad": ConnectorContract(
            provider="moysklad", supported_entities=("products", "stock"),
            authentication="BASIC / API_TOKEN", webhook_support=False,
            sync_strategies=(SyncStrategy.INCREMENTAL, SyncStrategy.SCHEDULED, SyncStrategy.FULL)),
        "supplier_api": ConnectorContract(
            provider="supplier_api", supported_entities=("price_list", "availability"),
            authentication="API_KEY", webhook_support=False,
            sync_strategies=(SyncStrategy.SCHEDULED,)),
        "supplier_sftp": ConnectorContract(
            provider="supplier_sftp", supported_entities=("price_list",),
            authentication="SSH_KEY", webhook_support=False,
            sync_strategies=(SyncStrategy.SCHEDULED,)),
        "local_storage": ConnectorContract(
            provider="local_storage", supported_entities=("files",),
            authentication="NONE (локальный каталог)", webhook_support=False,
            sync_strategies=()),
        "s3_compatible": ConnectorContract(
            provider="s3_compatible", supported_entities=("files",),
            authentication="OAUTH2 / SIGV4", webhook_support=False,
            sync_strategies=()),
    }
    contract = live_contracts.get(provider)
    return contract.to_dict() if contract else None


def preferred_strategy_for_provider(provider: str) -> str | None:
    """R-12-058: предпочтительная стратегия провайдера (Webhook > Incr > Sched > Full)."""
    contract = contract_for_provider(provider)
    if not contract or not contract["sync_strategies"]:
        return None
    try:
        return preferred_sync_strategy(contract["sync_strategies"])
    except ValueError:
        return None
