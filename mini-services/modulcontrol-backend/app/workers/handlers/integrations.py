"""Обработчик job `integration.sync`: синхронизация внешней системы по
расписанию (MASTER SPEC W8; ТЗ 8 ч.1, 12.86).

Ставится планировщиком (integration_auto_sync) для интеграций с включённой
авто-синхронизацией и stale-данными. Выполняет тот же путь, что и ручной
POST /integrations/{id}/sync: email_imap → письма (+ вложения → документы),
CRM/ERP/склад → импорт. Ошибки сети/авторизации — честный статус интеграции
ERROR/DEGRADED + IntegrationEvent FAILED; задание при этом считается
выполненным (повтор по расписанию, а не retry-спам).
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import jobs

logger = logging.getLogger("modulcontrol.workers.integrations")


@jobs.job_handler("integration.sync")
async def handle_integration_sync(session: AsyncSession, job) -> dict:
    from app.core.db import utcnow
    from app.models.integrations import Integration, IntegrationEvent

    integration_id = str((job.payload or {}).get("integration_id") or "")
    if not integration_id:
        return {"status": "SKIPPED", "error": "integration_id отсутствует"}
    integration = (await session.execute(select(Integration).where(
        Integration.id == integration_id))).scalars().first()
    if integration is None:
        return {"status": "SKIPPED", "error": "интеграция удалена"}

    from app.services import connectors

    org_id = integration.organization_id

    # W14 Block E (R-12-048/057): SDK-коннекторы (mock-провайдеры TEST) идут
    # через тот же worker-путь: pull → transform → validate → mapping.
    from app.integrations import providers as sdk_providers

    if integration.provider in sdk_providers.MOCK_CONNECTORS:
        from app.services import integration_sync

        result = await integration_sync.sync_connector_entities(
            session, org_id, integration)
        return {"status": "COMPLETED" if result.get("ok") else "SYNC_FAILED",
                "provider": integration.provider,
                "strategy": result.get("strategy"), "stats": result.get("stats")}

    if integration.provider in ("email_imap", "email_msgraph", "email_gmail"):
        if integration.provider == "email_imap":
            stats = await connectors.fetch_imap_emails(session, integration)
        elif integration.provider == "email_msgraph":
            stats = await connectors.fetch_msgraph_emails(session, integration)
        else:
            stats = await connectors.fetch_gmail_emails(session, integration)
        ok_sync = not stats["errors"]
        note = (f"писем: {stats['fetched']}, дублей: {stats['skipped']}"
                if ok_sync else "; ".join(stats["errors"])[:500])
        return {"status": "COMPLETED" if ok_sync else "SYNC_FAILED",
                "provider": integration.provider, "stats": stats, "note": note}

    meta = connectors.PROVIDERS.get(integration.provider)
    if not meta or not meta.sync_target:
        integration.last_error = f"провайдер {integration.provider} не поддерживает синхронизацию"
        integration.status = "ERROR"
        await session.commit()
        return {"status": "SKIPPED", "error": integration.last_error}

    creds = connectors.decrypt_credentials(integration.credentials_encrypted)
    # SSRF-защита исходящих запросов коннектора (defense-in-depth: та же
    # validate_url, что у вебхуков; публичные хосты не затрагивает)
    ssrf_error = connectors.validate_connector_urls(integration.provider,
                                                    integration.configuration or {})
    if ssrf_error:
        integration.status = "ERROR"
        integration.health = "ERROR"
        integration.last_error = ssrf_error
        integration.error_count = (integration.error_count or 0) + 1
        integration.last_sync_at = utcnow()
        session.add(IntegrationEvent(
            organization_id=org_id, integration_id=integration.id,
            direction="IN", event_type=f"SYNC_{meta.sync_target.upper()}",
            status="FAILED", error=ssrf_error))
        await session.commit()
        return {"status": "BLOCKED_SSRF", "error": ssrf_error}

    stats = await connectors.sync_provider(integration.provider,
                                           integration.configuration or {},
                                           creds, session, org_id)
    ok_sync = not stats["errors"]
    integration.status = "CONNECTED" if ok_sync else "DEGRADED"
    integration.health = "CONNECTED" if ok_sync else "WARNING"
    integration.last_error = None if ok_sync else "; ".join(stats["errors"])[:2000]
    integration.last_sync_at = utcnow()
    session.add(IntegrationEvent(
        organization_id=org_id, integration_id=integration.id,
        direction="IN", event_type=f"SYNC_{meta.sync_target.upper()}",
        status="PROCESSED" if ok_sync else "FAILED",
        error=None if ok_sync else integration.last_error,
        request_metadata=stats))
    await session.commit()
    return {"status": "COMPLETED" if ok_sync else "SYNC_FAILED",
            "provider": integration.provider, "stats": stats}


@jobs.job_handler("IMPORT_CONFIRM")
async def handle_import_confirm(session: AsyncSession, job) -> dict:
    """Реальная запись импорта каталога (W15-G, R-05-005, ТЗ 5.5/5.53).

    Ставится POST /imports/{import_id}/confirm (dry_run=false) — 202 + job_id.
    Гейт валидации повторно проверяется ЗДЕСЬ (fail-closed): без статуса
    VALIDATED запись запрещена (ТЗ 5.53) — job уходит в FAILED/DLQ с
    NEEDS_VALIDATION. Ошибка записи — max_attempts=1 (fail-fast: частичный
    импорт каталога не ретраится молча; восстановление — admin requeue).
    Результат — job.result {import_id, stats} и ImportJob.status=IMPORTED.
    """
    from app.core import audit as audit_service
    from app.core.db import utcnow
    from app.models.equipment import Equipment
    from app.models.integrations import ImportJob

    payload = job.payload or {}
    import_id = str(payload.get("import_id") or "")
    if not import_id:
        return {"status": "SKIPPED", "error": "import_id отсутствует"}
    import_row = (await session.execute(select(ImportJob).where(
        ImportJob.id == import_id,
        ImportJob.organization_id == job.organization_id))).scalars().first()
    if import_row is None:
        return {"status": "SKIPPED", "error": "импорт не найден"}
    if import_row.status != "VALIDATED":
        raise ValueError(f"NEEDS_VALIDATION: статус {import_row.status} — "
                         "реальная запись только после валидации (ТЗ 5.53)")
    # Валидация строк повторяется в воркере (единственный источник истины о
    # валидности — код импорт-движка; клиентская mapping зафиксирована в payload)
    from app.api.v1.integrations import _mapping_for_validation, _validate_import_rows

    mapping_used = _mapping_for_validation(import_row, payload.get("mapping"))
    valid_rows, errors, duplicates = await _validate_import_rows(
        session, job.organization_id, import_row, mapping_used)
    for r in valid_rows:
        session.add(Equipment(organization_id=job.organization_id,
                              name=r["name"], part_number=r["article"],
                              normalized_part_number=r["normalized_part_number"],
                              model=r["model"], unit=r["unit"],
                              default_price=r["price"], description=r["description"],
                              status="ACTIVE",
                              technical_attributes={"source": "IMPORT", "line": r["line"]}))
    import_row.status = "IMPORTED"
    import_row.mapping = mapping_used
    import_row.stats = {"valid": len(valid_rows), "errors": len(errors),
                        "duplicates": duplicates}
    import_row.error_report = errors[:100]
    import_row.confirmed_at = utcnow()
    await audit_service.audit(session, entity_type="import", entity_id=import_row.id,
                              action="IMPORT", new_value=import_row.stats,
                              source="IMPORT", organization_id=job.organization_id)
    await session.commit()
    return {"import_id": import_row.id, "status": import_row.status,
            "stats": import_row.stats}
