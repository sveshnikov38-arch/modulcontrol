"""Event Envelope (R-12-044, ТЗ 12.47-12.48).

Каждое интеграционное событие сериализуется единым конвертом:

    event_id / event_type / source / organization_id / occurred_at /
    entity_type / entity_id / payload / schema_version

schema_version обязателен (ТЗ 12.48: нельзя менять формат события без версии).
Envelope используется в payload исходящих webhook-доставок (additive-ключ
"envelope": существующие подписчики продолжают читать прежние поля) и в
API-ответах интеграционных событий.
"""
from __future__ import annotations

from datetime import datetime

SCHEMA_VERSION = 1

#: source → коннектор/подсистема, породившая событие (ТЗ 12.47: "warehouse")
ALLOWED_SOURCES = (
    "verno", "email", "crm", "erp", "warehouse", "supplier",
    "webhook", "import", "export", "job", "system",
)


def build_envelope(
    *,
    event_type: str,
    entity_type: str,
    entity_id: str,
    payload: dict | None = None,
    organization_id: str | None = None,
    source: str = "verno",
    event_id: str | None = None,
    occurred_at: datetime | None = None,
    schema_version: int = SCHEMA_VERSION,
) -> dict:
    """Собрать envelope события (ТЗ 12.47). Все поля обязательны по контракту."""
    occurred = occurred_at or datetime.utcnow()
    return {
        "event_id": event_id or f"evt-{occurred.strftime('%Y%m%d%H%M%S')}-{abs(hash((event_type, entity_id))) % 10**8:08d}",
        "event_type": event_type,
        "source": source,
        "organization_id": organization_id or "",
        "occurred_at": occurred.isoformat(),
        "entity_type": entity_type,
        "entity_id": entity_id,
        "payload": payload or {},
        "schema_version": schema_version,
    }
