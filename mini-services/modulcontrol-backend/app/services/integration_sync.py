"""Integration Sync Core (W14 Block E, ТЗ 12.60-12.70, 8.51-8.52, 12.22-12.32).

Единый сервис синхронизации поверх SDK (app/integrations/sdk.py):
- sync_connector_entities: pull → transform → validate → domain upsert →
  SyncMapping (ТЗ 12.62) + data quality (ТЗ 12.65) + provenance (ТЗ 12.66);
- стратегии синхронизации (ТЗ 12.60) и предпочтительный порядок (ТЗ 12.61);
- конфликты: detect/resolve (ТЗ 8.52, 12.17, 12.26 — Warehouse Truth:
  склад 50 vs Excel 40 → CONFLICT + configured source priority);
- ERP: VERNO Purchase Order → ERP → Accounting → status → VERNO (ТЗ 12.23)
  через mock-ERP в TEST (R-12-020);
- Supplier Price Import: IMPORT→MAP→VALIDATE→MATCH EQUIPMENT→UPDATE OFFER→
  PRICE HISTORY (ТЗ 12.28) + Supplier Mapping SKU↔Equipment (ТЗ 12.29);
- AI-Assisted Mapping: AI suggestion → validation → mapping (ТЗ 12.64) —
  детерминированный suggestion-движок помечен suggested_by="AI" и требует
  подтверждения человеком (mapping_status SUGGESTED→CONFIRMED).
"""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import utcnow
from app.core import resilience
from app.integrations import providers as sdk_providers
from app.integrations.correlation import new_correlation_id
from app.integrations.envelope import build_envelope
from app.integrations.sdk import (
    MODE_PRODUCTION,
    MODE_TEST,
    SandboxViolation,
    SyncStrategy,
    preferred_sync_strategy,
)
from app.models.integrations import (
    ConnectorState,
    IntegrationEvent,
    SyncConflict,
    SyncMapping,
)

logger = logging.getLogger("modulcontrol.integration_sync")

CONNECTOR_VERSION = "w14-e-1.0"

SOURCE_PRIORITY_DEFAULT = ["WAREHOUSE", "EXCEL"]  # ТЗ 12.26: configured source priority


# ---------------------------------------------------------------------------
# Connector state (sandbox/cursor) — ТЗ 12.60/12.70
# ---------------------------------------------------------------------------

async def connector_state_for(session: AsyncSession, org_id: str,
                              integration_id: str) -> ConnectorState:
    state = (await session.execute(select(ConnectorState).where(
        ConnectorState.organization_id == org_id,
        ConnectorState.integration_id == integration_id))).scalars().first()
    if state is None:
        state = ConnectorState(organization_id=org_id,
                               integration_id=integration_id, mode=MODE_TEST)
        session.add(state)
        await session.flush()
    return state


def resolve_sync_strategy(integration, state: ConnectorState | None = None) -> str:
    """R-12-058: предпочитаемая стратегия коннектора
    (Webhook > Incremental API > Scheduled API > Full Sync)."""
    available = [integration.sync_strategy] if integration.sync_strategy else []
    contract = sdk_providers.contract_for_provider(integration.provider) or {}
    available += list(contract.get("sync_strategies") or [])
    if state and (state.cursor or {}):
        available.append(SyncStrategy.INCREMENTAL)
    try:
        return preferred_sync_strategy(available)
    except ValueError:
        return SyncStrategy.FULL


# ---------------------------------------------------------------------------
# Entity Mapping (ТЗ 12.62-12.64)
# ---------------------------------------------------------------------------

async def upsert_mapping(
    session: AsyncSession, *, organization_id: str, integration_id: str | None,
    external_system: str, external_entity_type: str, external_id: str,
    verno_entity_type: str, verno_entity_id: str,
    sync_strategy: str = SyncStrategy.SCHEDULED, sync_direction: str = "INBOUND",
    data_quality: str = "VALID", provenance: dict | None = None,
    mapping_status: str = "CONFIRMED", confidence: int = 100,
    suggested_by: str | None = None, connector_id: str | None = None,
) -> SyncMapping:
    """Создать/обновить entity mapping (ТЗ 12.62-12.63). Идемпотентно по
    (org, external_system, external_entity_type, external_id)."""
    mapping = (await session.execute(select(SyncMapping).where(
        SyncMapping.organization_id == organization_id,
        SyncMapping.external_system == external_system,
        SyncMapping.external_entity_type == external_entity_type,
        SyncMapping.external_id == external_id))).scalars().first()
    now = utcnow()
    prov = {
        "source_system": external_system,
        "source_record_id": external_id,
        "source_timestamp": (provenance or {}).get("source_timestamp"),
        "sync_timestamp": now.isoformat(),
        "connector_version": CONNECTOR_VERSION,
        **(provenance or {}),
    }
    if mapping:
        mapping.verno_entity_type = verno_entity_type
        mapping.verno_entity_id = verno_entity_id
        mapping.last_synced_at = now
        mapping.sync_status = "SYNCED"
        mapping.data_quality = data_quality
        mapping.provenance = prov
        mapping.sync_strategy = sync_strategy
        mapping.sync_direction = sync_direction
        if mapping_status:
            mapping.mapping_status = mapping_status
        if suggested_by:
            mapping.suggested_by = suggested_by
        mapping.confidence = int(confidence)
        return mapping
    mapping = SyncMapping(
        organization_id=organization_id, integration_id=integration_id,
        connector_id=connector_id, external_system=external_system,
        external_entity_type=external_entity_type, external_id=external_id,
        verno_entity_type=verno_entity_type, verno_entity_id=verno_entity_id,
        sync_strategy=sync_strategy, sync_direction=sync_direction,
        last_synced_at=now, sync_status="SYNCED", mapping_status=mapping_status,
        confidence=int(confidence), suggested_by=suggested_by,
        data_quality=data_quality, provenance=prov,
    )
    session.add(mapping)
    await session.flush()
    return mapping


async def suggest_entity_mapping(
    session: AsyncSession, org_id: str, *, external_system: str,
    external_entity_type: str, external_records: list[dict],
) -> list[dict]:
    """AI-Assisted Mapping (ТЗ 12.64, R-12-061): предложение соответствий
    «ABB S201-C16» → Equipment. Порядок строго: AI suggestion → validation →
    mapping (не наоборот): предложение помечено suggested_by="AI",
    mapping_status="SUGGESTED", confidence<100 и НЕ создаётся без явного
    подтверждения (confirm — отдельный API-вызов человеком).

    Реализация suggestion — детерминированный матчинг по
    normalized_part_number/model/имени (mock-AI, честно: "engine": "rules").
    """
    from app.models.equipment import Equipment

    equipment_rows = (await session.execute(select(Equipment).where(
        Equipment.organization_id == org_id,
        Equipment.deleted_at.is_(None)))).scalars().all()
    suggestions: list[dict] = []
    for record in external_records:
        title = str(record.get("name") or record.get("title") or "").strip()
        article = str(record.get("article") or record.get("sku")
                      or record.get("part_number") or "").strip()
        model = str(record.get("model") or "").strip()
        best: Equipment | None = None
        confidence = 0
        matched_by = None
        if article:
            norm = article.upper().replace(" ", "").replace("-", "")
            for eq in equipment_rows:
                if eq.normalized_part_number and eq.normalized_part_number == norm:
                    best, confidence, matched_by = eq, 90, "normalized_part_number"
                    break
        if best is None and model:
            for eq in equipment_rows:
                if (eq.model or "").lower() == model.lower() and title and \
                        title.lower() in (eq.name or "").lower():
                    best, confidence, matched_by = eq, 70, "model+name"
                    break
        if best is None and title:
            for eq in equipment_rows:
                if (eq.name or "").lower() == title.lower():
                    best, confidence, matched_by = eq, 60, "name_exact"
                    break
        suggestions.append({
            "external_system": external_system,
            "external_entity_type": external_entity_type,
            "external_record": record,
            "suggested_equipment_id": best.id if best else None,
            "suggested_equipment_name": best.name if best else None,
            "confidence": confidence,
            "matched_by": matched_by,
            "engine": "rules (AI-assisted, mock — честно не LLM)",
            "requires_human_confirmation": True,
        })
    return suggestions


async def confirm_mapping_suggestion(
    session: AsyncSession, org_id: str, *, suggestion: dict, integration_id: str | None,
    confirmed_by: str | None, verno_entity_id: str | None = None,
) -> SyncMapping:
    """Человек подтвердил suggestion → mapping CONFIRMED (ТЗ 12.64, не наоборот)."""
    record = suggestion.get("external_record") or {}
    return await upsert_mapping(
        session, organization_id=org_id, integration_id=integration_id,
        external_system=suggestion["external_system"],
        external_entity_type=suggestion["external_entity_type"],
        external_id=str(record.get("external_id") or record.get("sku")
                         or record.get("article") or record.get("id") or ""),
        verno_entity_type="equipment",
        verno_entity_id=verno_entity_id or suggestion.get("suggested_equipment_id") or "",
        mapping_status="CONFIRMED", confidence=100,
        suggested_by="AI", data_quality="VALID" if verno_entity_id else "INCOMPLETE",
    )


# ---------------------------------------------------------------------------
# Conflicts (ТЗ 8.52, 12.17, 12.26) — R-08-047
# ---------------------------------------------------------------------------

CONFLICT_POLICIES = ("SOURCE_PRIORITY", "NEWEST_WINS", "VERNO_WINS", "EXTERNAL_WINS", "MANUAL")


async def detect_conflict(
    session: AsyncSession, *, organization_id: str, integration_id: str | None,
    entity_type: str, field_name: str, verno_value: dict | None,
    external_value: dict | None, external_system: str,
    external_entity_type: str | None = None, external_id: str | None = None,
    entity_id: str | None = None, policy: str = "MANUAL",
) -> SyncConflict | None:
    """Значения различаются → SYNC_CONFLICT (значения НЕ перезаписываются молча,
    ТЗ 12.17/12.26). Равные значения → None (конфликта нет)."""
    verno = (verno_value or {}).get("value")
    external = (external_value or {}).get("value")
    if _norm_value(verno) == _norm_value(external):
        return None
    conflict = SyncConflict(
        organization_id=organization_id, integration_id=integration_id,
        entity_type=entity_type, entity_id=entity_id,
        external_system=external_system,
        external_entity_type=external_entity_type, external_id=external_id,
        field_name=field_name, verno_value=verno_value, external_value=external_value,
        policy=policy if policy in CONFLICT_POLICIES else "MANUAL",
        resolution=None, correlation_id=new_correlation_id(),
    )
    session.add(conflict)
    await session.flush()
    return conflict


def _norm_value(value):
    try:
        return round(float(value), 6)
    except (TypeError, ValueError):
        return str(value or "").strip().lower()


async def resolve_conflict(
    session: AsyncSession, org_id: str, conflict: SyncConflict, *,
    resolution: str, resolved_by: str | None,
    resolution_payload: dict | None = None,
) -> SyncConflict:
    """Разрешение конфликта (ТЗ 8.52/12.18): USE_VERNO/USE_EXTERNAL/MERGE/
    MANUAL_REVIEW. Решение возвращается вызывающему для применения к домену
    и аудируется (audit делает API-слой)."""
    allowed = ("USE_VERNO", "USE_EXTERNAL", "MERGE", "MANUAL_REVIEW")
    if resolution not in allowed:
        raise ValueError(f"resolution должен быть одним из {allowed}")
    conflict.resolution = resolution
    conflict.resolved_by = resolved_by
    conflict.resolved_at = utcnow()
    conflict.resolution_payload = resolution_payload or {}
    if conflict.entity_type and conflict.entity_id:
        await upsert_mapping(
            session, organization_id=org_id, integration_id=conflict.integration_id,
            external_system=conflict.external_system,
            external_entity_type=conflict.external_entity_type or conflict.entity_type,
            external_id=conflict.external_id or conflict.entity_id,
            verno_entity_type=conflict.entity_type,
            verno_entity_id=conflict.entity_id,
            data_quality="CONFLICT" if resolution == "MANUAL_REVIEW" else "VALID",
        )
    return conflict


def apply_policy(conflict: SyncConflict, *, source_priority: list[str] | None = None) -> str | None:
    """Автоприменение политики (R-08-047):
    SOURCE_PRIORITY — configured source priority (ТЗ 12.26);
    NEWEST_WINS — свежее значение по recorded_at;
    VERNO_WINS/EXTERNAL_WINS — фиксированный источник;
    MANUAL — не применяется автоматически (None → ручная очередь).

    Выбранный источник и применённое значение фиксируются в resolution_payload
    ( Warehouse Truth: оба значения видны, выбор объяснён — ТЗ 12.26/12.67)."""
    verno_ts = (conflict.verno_value or {}).get("recorded_at")
    ext_ts = (conflict.external_value or {}).get("recorded_at")
    policy = conflict.policy
    if policy == "SOURCE_PRIORITY":
        sources = dict((conflict.external_value or {}).get("sources") or
                       {((conflict.external_value or {}).get("source") or "EXTERNAL"):
                        (conflict.external_value or {}).get("value")})
        for source in (source_priority or SOURCE_PRIORITY_DEFAULT):
            src = source.upper()
            if src == "VERNO":
                conflict.resolution_payload = {"chosen_source": "VERNO",
                                               "applied_value": (conflict.verno_value or {}).get("value")}
                return "USE_VERNO"
            if src in sources:
                conflict.resolution_payload = {"chosen_source": src,
                                               "applied_value": sources[src]}
                return "USE_EXTERNAL"
        return None
    if policy == "NEWEST_WINS":
        if not verno_ts:
            return "USE_EXTERNAL"
        if not ext_ts:
            return "USE_VERNO"
        return "USE_EXTERNAL" if str(ext_ts) > str(verno_ts) else "USE_VERNO"
    if policy == "VERNO_WINS":
        return "USE_VERNO"
    if policy == "EXTERNAL_WINS":
        return "USE_EXTERNAL"
    return None


# ---------------------------------------------------------------------------
# Sync: pull → transform → validate → domain (ТЗ 12.5-12.6, 12.60)
# ---------------------------------------------------------------------------

async def sync_connector_entities(
    session: AsyncSession, org_id: str, integration, *,
    entity_type: str | None = None, strategy: str | None = None,
    seeded_records: dict[str, list[dict]] | None = None,
) -> dict:
    """Синхронизация через SDK-коннектора (TEST: mock-провайдер, честно).

    Возвращает {ok, strategy, stats{imported,updated,skipped,errors}, mappings}.
    PRODUCTION-режим с mock-провайдером невозможен (sandbox-гард) — честная
    ошибка, а не «успешная» синхронизация с несуществующей системой.
    """
    state = await connector_state_for(session, org_id, integration.id)
    provider = integration.provider
    mock_cls = sdk_providers.MOCK_CONNECTORS.get(provider)
    if mock_cls is None:
        return {"ok": False, "strategy": strategy or SyncStrategy.FULL,
                "stats": {"imported": 0, "updated": 0, "skipped": 0,
                          "errors": [f"провайдер {provider} не является SDK-коннектором"]},
                "mappings": []}
    if state.mode != MODE_TEST:
        return {"ok": False, "strategy": strategy or SyncStrategy.FULL,
                "stats": {"imported": 0, "updated": 0, "skipped": 0,
                          "errors": ["SDK-sync доступен только в TEST-режиме (ТЗ 12.70); "
                                     "PRODUCTION требует живого адаптера и credentials"]},
                "mappings": []}
    connector = mock_cls(mode=MODE_TEST,
                         configuration=integration.configuration or {},
                         credentials={})
    chosen_strategy = strategy or resolve_sync_strategy(integration, state)
    entities = [entity_type] if entity_type else list(connector.contract.supported_entities)
    stats = {"imported": 0, "updated": 0, "skipped": 0, "errors": []}
    # R-14-045: старт sync — переход в SYNCING (виден в /admin/observability/*)
    from app.domain import connector_fsm as _fsm_start

    await _fsm_start.mark_state(session, integration, "SYNCING",
                                reason=f"sync start ({chosen_strategy})",
                                organization_id=org_id)
    mappings_created = 0
    cursor = dict(state.cursor or {})
    for entity in entities:
        if entity not in connector.contract.supported_entities:
            continue
        changed_since = None
        if chosen_strategy == SyncStrategy.INCREMENTAL:
            raw = cursor.get(entity)
            if raw:
                try:
                    changed_since = datetime.fromisoformat(raw)
                except (TypeError, ValueError):
                    changed_since = None
        try:
            # R-14-029 (ТЗ 14.37): внешний вызов через circuit breaker
            # (per-connector; rate-limit/sandbox не учитываются — свои состояния)
            from app.integrations.sdk import RateLimitExceeded

            result = await resilience.guarded(
                f"connector:{provider}",
                lambda: connector.pull(entity, changed_since=changed_since),
                non_fatal=(RateLimitExceeded, SandboxViolation))
        except SandboxViolation as exc:
            stats["errors"].append(str(exc))
            continue
        except resilience.CircuitOpenError as exc:
            stats["errors"].append(str(exc))
            break  # зависимость вниз — лавину повторов по entity не устраиваем
        if not result.ok:
            stats["errors"].append(result.message or "pull failed")
            continue
        records = list(result.records)
        if seeded_records and entity in seeded_records:
            records = list(seeded_records[entity]) + records
        for record in records:
            canonical = _transform_record(connector, entity, record)
            ok, errors = connector.validate(entity, canonical)
            external_id = str(record.get("id") or record.get("external_id")
                              or record.get("sku") or "")
            if not ok:
                stats["skipped"] += 1
                await _record_event(session, org_id, integration.id,
                                    event_type=f"SYNC_{entity.upper()}_INVALID",
                                    external_id=external_id, ok=False,
                                    error="; ".join(errors),
                                    metadata={"data_quality": "INCOMPLETE"})
                continue
            verno_id = await _upsert_domain_entity(
                session, org_id, entity, canonical, record, stats)
            if verno_id is None:
                stats["skipped"] += 1
                continue
            data_quality = "VALID" if not errors else "WARNING"
            await upsert_mapping(
                session, organization_id=org_id, integration_id=integration.id,
                external_system=provider.upper(), external_entity_type=entity,
                external_id=external_id, verno_entity_type=_verno_type(entity),
                verno_entity_id=verno_id, sync_strategy=chosen_strategy,
                sync_direction="INBOUND", data_quality=data_quality,
                provenance={"source_timestamp": str(record.get("updated_at") or "")},
                connector_id=connector.contract.provider)
            mappings_created += 1
        cursor[entity] = utcnow().isoformat()
    state.cursor = cursor
    state.last_health_at = utcnow()
    await _record_event(session, org_id, integration.id, "SYNC_SDK",
                        ok=not stats["errors"], metadata={
                            "strategy": chosen_strategy, "stats": stats,
                            "envelope": build_envelope(
                                event_type="integration.sync.completed",
                                entity_type="integration", entity_id=integration.id,
                                organization_id=org_id, source="verno",
                                payload={"provider": provider,
                                         "strategy": chosen_strategy, **stats})})
    integration.last_sync_at = utcnow()
    # R-14-045 (ТЗ 14.54): статус-машина коннектора — переход по фактическому
    # результату sync (CONNECTED / DEGRADED / AUTH_ERROR / RATE_LIMITED) + аудит
    from app.domain import connector_fsm

    await connector_fsm.apply_sync_result(
        session, integration, ok=not stats["errors"], errors=stats["errors"],
        operation="sdk_sync", organization_id=org_id)
    return {"ok": not stats["errors"], "strategy": chosen_strategy,
            "stats": stats, "mappings": mappings_created}


def _transform_record(connector, entity: str, record: dict) -> dict:
    try:
        canonical = connector.transform(entity, record)
    except NotImplementedError:
        canonical = dict(record)
    return canonical if isinstance(canonical, dict) else dict(record)


def _verno_type(entity: str) -> str:
    return {"leads": "lead", "deals": "lead", "contacts": "client_contact",
            "clients": "client", "products": "equipment", "counterparties": "client",
            "prices": "equipment", "stock": "stock_item", "sku": "equipment",
            "email": "email_message", "price_list": "supplier_offer",
            # W17 fix (4-c defect #10): purchase-order сущности ERP-push
            "orders": "purchase_order", "purchase_orders": "purchase_order",
            }.get(entity, entity)


async def _upsert_domain_entity(session: AsyncSession, org_id: str, entity: str,
                                canonical: dict, raw: dict, stats: dict) -> str | None:
    """Доменный upsert по типу сущности (External → Canonical → Domain, ТЗ 12.5-12.6).
    Возвращает verno_id или None (пропуск)."""
    from app.models.commercial import Lead
    from app.models.equipment import Equipment

    name = (canonical.get("name") or raw.get("name") or raw.get("title") or "").strip()
    if not name:
        return None
    if entity in ("leads", "deals"):
        ref = f"{raw.get('external_ref') or raw.get('id') or name}"
        row = (await session.execute(select(Lead).where(
            Lead.organization_id == org_id, Lead.external_ref == ref))).scalars().first()
        if row:
            row.name = name
            if canonical.get("estimated_value") is not None:
                row.estimated_value = canonical["estimated_value"]
            stats["updated"] += 1
            return row.id
        row = Lead(organization_id=org_id, external_ref=ref, name=name,
                   estimated_value=canonical.get("estimated_value"),
                   currency=canonical.get("currency") or "RUB",
                   source="INTEGRATION", status="NEW")
        session.add(row)
        await session.flush()
        stats["imported"] += 1
        return row.id
    if entity == "counterparties":
        # W17 fix (4-c defect #1): counterparties → Client (контрагент), а не в
        # каталог оборудования; матч по ИНН → metadata_.integration.external_ref → name.
        # provenance внешней ссылки — Client.metadata_.integration (как в connector_contracts).
        import json as _json

        from app.models.commercial import Client

        inn = str(canonical.get("inn") or raw.get("inn") or raw.get("ИНН") or "").strip()
        ext_ref = str(canonical.get("external_ref") or raw.get("external_ref") or "").strip()
        meta_blob = _json.dumps(canonical.get("metadata_") or raw.get("metadata") or {})
        row = None
        if inn:
            row = (await session.execute(select(Client).where(
                Client.organization_id == org_id,
                Client.deleted_at.is_(None),
                Client.inn == inn))).scalars().first()
        if row is None:
            row = (await session.execute(select(Client).where(
                Client.organization_id == org_id,
                Client.deleted_at.is_(None),
                Client.name == name))).scalars().first()
        if row:
            row.name = name
            if inn and not row.inn:
                row.inn = inn
            md = dict(row.metadata_ or {})
            integ = dict(md.get("integration") or {})
            if ext_ref:
                integ.setdefault("external_ref", ext_ref)
            md["integration"] = integ
            row.metadata_ = md
            stats["updated"] += 1
            return row.id
        row = Client(organization_id=org_id, name=name, inn=inn or None,
                     status="ACTIVE", source="INTEGRATION",
                     metadata_={"integration": ({"external_ref": ext_ref} if ext_ref else {})})
        session.add(row)
        await session.flush()
        stats["imported"] += 1
        return row.id
    if entity in ("products", "prices", "sku"):
        from app.services.connectors import _norm_article

        part_number = canonical.get("part_number") or canonical.get("article") \
            or raw.get("article") or raw.get("sku")
        row = None
        if part_number:
            row = (await session.execute(select(Equipment).where(
                Equipment.organization_id == org_id,
                Equipment.deleted_at.is_(None),
                Equipment.normalized_part_number == _norm_article(part_number))
            )).scalars().first()
        if row is None:
            row = (await session.execute(select(Equipment).where(
                Equipment.organization_id == org_id,
                Equipment.deleted_at.is_(None),
                Equipment.name == name))).scalars().first()
        if row:
            row.name = name
            if part_number and not row.part_number:
                row.part_number = part_number
                row.normalized_part_number = _norm_article(part_number)
            stats["updated"] += 1
            return row.id
        row = Equipment(organization_id=org_id, name=name, part_number=part_number,
                        normalized_part_number=_norm_article(part_number),
                        unit=canonical.get("unit") or "шт", status="ACTIVE",
                        technical_attributes={"source": "INTEGRATION_SYNC"})
        session.add(row)
        await session.flush()
        stats["imported"] += 1
        return row.id
    return None


async def _record_event(session: AsyncSession, org_id: str, integration_id: str,
                        event_type: str, *, external_id: str | None = None,
                        ok: bool = True, error: str | None = None,
                        metadata: dict | None = None) -> None:
    session.add(IntegrationEvent(
        organization_id=org_id, integration_id=integration_id, direction="IN",
        event_type=event_type, external_id=external_id,
        status="PROCESSED" if ok else "FAILED", error=error,
        request_metadata=metadata, processed_at=utcnow() if ok else None))


# ---------------------------------------------------------------------------
# Warehouse (ТЗ 12.25-12.26) — Warehouse Truth
# ---------------------------------------------------------------------------

async def warehouse_sync(
    session: AsyncSession, org_id: str, integration, *,
    excel_records: list[dict] | None = None,
    apply_policy_auto: bool = True,
    seeded_records: dict[str, list[dict]] | None = None,
) -> dict:
    """Складская синхронизация (ТЗ 12.25) + Warehouse Truth (ТЗ 12.26).

    склад 50 vs Excel 40 → CONFLICT (оба значения сохраняются) + политика
    configured source priority; молчаливого выбора значения нет.
    """
    state = await connector_state_for(session, org_id, integration.id)
    connector = sdk_providers.build_mock_connector(
        "warehouse_mock", mode=MODE_TEST, configuration=integration.configuration or {})
    from app.core import resilience as _res
    from app.integrations.sdk import RateLimitExceeded

    result = await _res.guarded("connector:warehouse_mock",
                                lambda: connector.pull("stock"),
                                non_fatal=(RateLimitExceeded, SandboxViolation))
    if not result.ok:
        # R-14-045: фактический результат → машина состояний коннектора
        from app.domain import connector_fsm

        await connector_fsm.apply_sync_result(
            session, integration, ok=False, errors=[result.message],
            operation="warehouse_sync", organization_id=org_id)
        return {"ok": False, "errors": [result.message], "conflicts": [], "updated": 0}
    records = list(result.records)
    if seeded_records:
        records = list(seeded_records.get("stock") or []) + records
    source_priority = list((state.sandbox_configuration or {}).get(
        "source_priority") or SOURCE_PRIORITY_DEFAULT)
    from app.models.supply import StockItem

    conflicts = []
    updated = 0
    for record in records:
        sku = str(record.get("sku") or "")
        qty = float(record.get("quantity") or 0)
        equipment_id = record.get("equipment_id")
        stock = None
        if equipment_id:
            stock = (await session.execute(select(StockItem).where(
                StockItem.organization_id == org_id,
                StockItem.equipment_id == equipment_id))).scalars().first()
        verno_value = ({"value": float(stock.quantity), "recorded_at":
                        stock.updated_at.isoformat() if stock.updated_at else None,
                        "source": "VERNO"} if stock else None)
        external_value = {"value": qty, "recorded_at": str(record.get("updated_at") or ""),
                          "source": "WAREHOUSE"}
        # Excel-источник (ТЗ 12.26): сравниваем все источники, если передан;
        # оба значения сохраняются в конфликте (ТЗ 12.67 — исходные не уничтожаются)
        excel_value = None
        for ex in (excel_records or []):
            if str(ex.get("sku") or "") == sku:
                excel_value = {"value": float(ex.get("quantity") or 0),
                               "recorded_at": str(ex.get("recorded_at") or ""),
                               "source": "EXCEL"}
                break
        target_external = excel_value or external_value
        if excel_value is not None:
            target_external = dict(excel_value)
            target_external["sources"] = {"WAREHOUSE": qty,
                                          "EXCEL": excel_value["value"]}
        conflict = await detect_conflict(
            session, organization_id=org_id, integration_id=integration.id,
            entity_type="stock_item", field_name="quantity",
            verno_value=verno_value, external_value=target_external,
            external_system="WAREHOUSE", external_entity_type="stock",
            external_id=sku, entity_id=stock.id if stock else None,
            policy=str((state.sandbox_configuration or {}).get(
                "conflict_policy") or "SOURCE_PRIORITY"))
        if conflict is not None:
            resolution = apply_policy(conflict, source_priority=source_priority) \
                if apply_policy_auto else None
            if resolution and resolution in ("USE_VERNO", "USE_EXTERNAL"):
                conflict.resolution = resolution
                conflict.resolved_at = utcnow()
                conflict.resolved_by = "SYSTEM_POLICY"
            conflicts.append({
                "conflict_id": conflict.id, "sku": sku,
                "warehouse": external_value, "excel": excel_value,
                "verno": verno_value, "policy": conflict.policy,
                "auto_resolution": conflict.resolution,
                "source_priority": source_priority,
            })
            continue
        # конфликта нет → честное обновление остатка из внешнего источника
        if stock is None and equipment_id:
            stock = StockItem(organization_id=org_id,
                              warehouse_id=record.get("warehouse_id") or
                              await _default_warehouse(session, org_id),
                              equipment_id=equipment_id, quantity=qty)
            session.add(stock)
        elif stock is not None:
            stock.quantity = qty
        if stock is not None:
            stock.reserved_quantity = float(record.get("reserved") or 0)
            updated += 1
        await upsert_mapping(
            session, organization_id=org_id, integration_id=integration.id,
            external_system="WAREHOUSE", external_entity_type="stock",
            external_id=sku, verno_entity_type="stock_item",
            verno_entity_id=stock.id if stock else (equipment_id or sku),
            data_quality="VALID" if (record.get("location") or record.get("batch")
                                     or record.get("serial")) else "INCOMPLETE",
            provenance={"source_timestamp": str(record.get("updated_at") or ""),
                        "warehouse": {"reserved": record.get("reserved"),
                                      "incoming": record.get("incoming"),
                                      "location": record.get("location"),
                                      "serial": record.get("serial"),
                                      "batch": record.get("batch")}},
            connector_id="warehouse_mock")
    await _record_event(session, org_id, integration.id, "SYNC_WAREHOUSE",
                        ok=True, metadata={"updated": updated, "conflicts": len(conflicts)})
    integration.last_sync_at = utcnow()
    return {"ok": True, "updated": updated, "conflicts": conflicts,
            "source_priority": source_priority,
            "errors": []}


async def _default_warehouse(session: AsyncSession, org_id: str) -> str:
    from app.models.supply import Warehouse

    wh = (await session.execute(select(Warehouse).where(
        Warehouse.organization_id == org_id))).scalars().first()
    if wh is None:
        wh = Warehouse(organization_id=org_id, name="Интеграционный склад (sync)")
        session.add(wh)
        await session.flush()
    return wh.id


# ---------------------------------------------------------------------------
# ERP: VERNO Purchase Order → ERP → Accounting → status → VERNO (ТЗ 12.23)
# ---------------------------------------------------------------------------

async def erp_push_purchase_order(session: AsyncSession, org_id: str, integration,
                                  purchase_order) -> dict:
    """Push заказа поставщику в ERP (ТЗ 12.23, R-12-020).

    TEST: mock-ERP коннектор (честно); цепочка статуса фиксируется в
    SyncMapping (OUTBOUND) + IntegrationEvent; ERP-статус возвращается в VERNO
    как внешний факт (не статус-машина PO — домен решает сам).
    """
    state = await connector_state_for(session, org_id, integration.id)
    if state.mode != MODE_TEST:
        return {"ok": False,
                "errors": ["push в ERP доступен только в TEST-режиме (mock-ERP); "
                           "PRODUCTION — после выдачи ERP-credentials (external-blocked)"]}
    connector = sdk_providers.build_mock_connector(
        "erp_mock", mode=MODE_TEST, configuration=integration.configuration or {})
    await connector.authenticate()
    record = {
        "id": purchase_order.id, "number": purchase_order.number,
        "total": float(purchase_order.total or 0),
        "currency": purchase_order.currency, "status": purchase_order.status,
        "supplier_id": purchase_order.supplier_id,
    }
    ok_valid, errors = connector.validate("orders", {"name": purchase_order.number})
    if not ok_valid:
        return {"ok": False, "errors": errors}
    result = await connector.push("orders", record)
    if not result.ok:
        return {"ok": False, "errors": [result.message]}
    external_id = result.records[0]["external_id"] if result.records else None
    mapping = await upsert_mapping(
        session, organization_id=org_id, integration_id=integration.id,
        external_system="ERP", external_entity_type="orders",
        external_id=external_id or purchase_order.number,
        verno_entity_type="purchase_order", verno_entity_id=purchase_order.id,
        sync_direction="OUTBOUND", sync_strategy=SyncStrategy.SCHEDULED,
        data_quality="VALID",
        provenance={"erp_status": result.details.get("erp_status"),
                    "accounting_status": result.details.get("accounting_status"),
                    "erp_order_id": result.details.get("erp_order_id")},
        connector_id="erp_mock")
    envelope = build_envelope(
        event_type="erp.order.registered", entity_type="purchase_order",
        entity_id=purchase_order.id, organization_id=org_id, source="erp",
        payload={"erp_order_id": result.details.get("erp_order_id"),
                 "erp_status": result.details.get("erp_status"),
                 "accounting_status": result.details.get("accounting_status"),
                 "correlation_id": new_correlation_id()})
    await _record_event(session, org_id, integration.id, "ERP_PUSH_ORDER",
                        external_id=external_id, ok=True,
                        metadata={"envelope": envelope})
    return {"ok": True, "erp_order_id": result.details.get("erp_order_id"),
            "erp_status": result.details.get("erp_status"),
            "accounting_status": result.details.get("accounting_status"),
            "mapping_id": mapping.id, "envelope": envelope}


# ---------------------------------------------------------------------------
# CRM write-back: WIN → CRM Deal Updated (ТЗ 12.17, R-12-014)
# ---------------------------------------------------------------------------

async def crm_push_lead_status(session: AsyncSession, org_id: str, integration,
                               lead) -> dict:
    """Обратная запись статуса лида в CRM (ТЗ 12.17, R-12-014).

    Цепочка ТЗ: CRM Deal → VERNO Lead → RFQ → Quote → WIN → CRM Deal Updated.
    Входная половина (CRM Deal → Lead) — sync_connector_entities (deals→lead,
    upsert по external_ref); Lead→RFQ→Quote→WIN — доменный контур (ч.2);
    здесь — замыкающая исходящая половина: факт WIN/статус лида пишется в CRM.
    TEST: crm_mock (честно помечен); PRODUCTION без CRM-credentials — честный
    external-blocked (не имитация записи в живую CRM).
    """
    state = await connector_state_for(session, org_id, integration.id)
    if state.mode != MODE_TEST:
        return {"ok": False,
                "errors": ["запись статуса в CRM доступна только в TEST-режиме (mock-CRM); "
                           "PRODUCTION — после выдачи CRM-credentials (external-blocked)"]}
    connector = sdk_providers.build_mock_connector(
        "crm_mock", mode=MODE_TEST, configuration=integration.configuration or {})
    await connector.authenticate()
    external_ref = lead.external_ref or lead.id
    record = {
        "id": external_ref, "name": lead.name, "status": lead.status,
        "estimated_value": float(lead.estimated_value or 0),
        "currency": lead.currency or "RUB",
    }
    ok_valid, errors = connector.validate("deals", {"name": lead.name})
    if not ok_valid:
        return {"ok": False, "errors": errors}
    result = await connector.push("deals", record)
    if not result.ok:
        return {"ok": False, "errors": [result.message]}
    external_id = result.records[0]["external_id"] if result.records else None
    mapping = await upsert_mapping(
        session, organization_id=org_id, integration_id=integration.id,
        external_system="CRM", external_entity_type="deals",
        external_id=str(external_ref),
        verno_entity_type="lead", verno_entity_id=lead.id,
        sync_direction="OUTBOUND", sync_strategy=SyncStrategy.WEBHOOK,
        data_quality="VALID",
        provenance={"lead_status": lead.status,
                    "source_timestamp": utcnow().isoformat(),
                    "crm_deal_id": external_id},
        connector_id="crm_mock")
    envelope = build_envelope(
        event_type="crm.deal.updated", entity_type="lead",
        entity_id=lead.id, organization_id=org_id, source="crm",
        payload={"lead_status": lead.status, "external_ref": str(external_ref),
                 "crm_deal_id": external_id,
                 "correlation_id": new_correlation_id()})
    await _record_event(session, org_id, integration.id, "CRM_DEAL_UPDATED",
                        external_id=str(external_ref), ok=True,
                        metadata={"envelope": envelope})
    return {"ok": True, "crm_deal_id": external_id, "lead_status": lead.status,
            "mapping_id": mapping.id, "envelope": envelope}


# ---------------------------------------------------------------------------
# Supplier Price Import (ТЗ 12.27-12.30) — IMPORT→MAP→VALIDATE→MATCH→OFFER→HISTORY
# ---------------------------------------------------------------------------

AVAILABILITY_STATUSES = ("IN_STOCK", "LIMITED", "BACKORDER", "UNKNOWN", "DISCONTINUED")


async def supplier_price_import(
    session: AsyncSession, org_id: str, supplier_id: str, rows: list[dict], *,
    source: str = "IMPORT",
) -> dict:
    """Пайплайн импорта прайса поставщика (ТЗ 12.28, R-12-025):

    IMPORT → MAP → VALIDATE → MATCH EQUIPMENT → UPDATE OFFER → PRICE HISTORY.

    Старая цена НЕ перезаписывается молча: SupplierPriceHistory — append-only
    (ТЗ 12.30, R-08-031); mapping SKU↔Equipment фиксируется в SyncMapping
    (ТЗ 12.29). AI к supplier API не обращается (ТЗ 12.32) — это сервисный
    вызов, доступный только доменному коду и пользователю.
    """
    from app.models.equipment import Equipment, SupplierOffer, SupplierPriceHistory
    from app.services.connectors import _norm_article

    report: dict = {"received": len(rows), "mapped": 0, "validated": 0,
                    "errors": [], "offers_updated": 0, "history_appended": 0,
                    "mappings": 0}
    if not supplier_id:
        report["errors"].append("supplier_id обязателен")
        return report
    for line_no, row in enumerate(rows, start=2):
        article = str(row.get("article") or row.get("sku") or "").strip()
        name = str(row.get("name") or row.get("description") or "").strip()
        if not article and not name:
            report["errors"].append({"line": line_no, "error": "нет артикула и наименования"})
            continue
        price_raw = str(row.get("price") or "").replace("\u00a0", "").replace(" ", "").replace(",", ".")
        try:
            price = float(price_raw) if price_raw else None
        except ValueError:
            report["errors"].append({"line": line_no, "error": f"некорректная цена: {row.get('price')!r}"})
            continue
        if price is not None and price < 0:
            report["errors"].append({"line": line_no, "error": "отрицательная цена"})
            continue
        currency = str(row.get("currency") or "RUB").upper()[:8]
        availability = str(row.get("availability") or "UNKNOWN").upper()
        if availability not in AVAILABILITY_STATUSES:
            availability = "UNKNOWN"
        report["validated"] += 1
        # --- MATCH EQUIPMENT (ТЗ 12.29: Manufacturer/Model/Article) ---
        equipment = None
        if article:
            norm = _norm_article(article)
            equipment = (await session.execute(select(Equipment).where(
                Equipment.organization_id == org_id,
                Equipment.deleted_at.is_(None),
                Equipment.normalized_part_number == norm))).scalars().first()
        if equipment is None and name:
            equipment = (await session.execute(select(Equipment).where(
                Equipment.organization_id == org_id,
                Equipment.deleted_at.is_(None),
                Equipment.name == name))).scalars().first()
        if equipment is None:
            report["errors"].append({"line": line_no,
                                     "error": f"оборудование не сопоставлено: {article or name!r}"})
            continue
        report["mapped"] += 1
        # --- Supplier Mapping (ТЗ 12.29): Supplier SKU ↔ VERNO Equipment ---
        if article:
            await upsert_mapping(
                session, organization_id=org_id, integration_id=None,
                external_system="SUPPLIER", external_entity_type="sku",
                external_id=article, verno_entity_type="equipment",
                verno_entity_id=equipment.id, data_quality="VALID",
                provenance={"supplier_id": supplier_id, "import_source": source})
            report["mappings"] += 1
        # --- UPDATE OFFER ---
        offer = (await session.execute(select(SupplierOffer).where(
            SupplierOffer.organization_id == org_id,
            SupplierOffer.supplier_id == supplier_id,
            SupplierOffer.equipment_id == equipment.id))).scalars().first()
        old_price = None
        if offer:
            old_price = offer.price
            offer.price = price if price is not None else offer.price
            offer.currency = currency
            offer.availability = availability
            offer.external_article = article or offer.external_article
            offer.last_price_update = utcnow()
            offer.source = source
        else:
            offer = SupplierOffer(
                organization_id=org_id, supplier_id=supplier_id,
                equipment_id=equipment.id, external_article=article or None,
                price=price, currency=currency, availability=availability,
                source=source, last_price_update=utcnow())
            session.add(offer)
            await session.flush()
        report["offers_updated"] += 1
        # --- PRICE HISTORY: append-only, старая цена сохраняется (ТЗ 12.30) ---
        if price is not None and price != old_price:
            session.add(SupplierPriceHistory(
                organization_id=org_id, supplier_id=supplier_id,
                equipment_id=equipment.id, price=price, currency=currency,
                recorded_at=utcnow(), source=source))
            report["history_appended"] += 1
    return report
