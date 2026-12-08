"""Обработчик job `EXPORT` (W14 Block E, R-08-040, ТЗ 8.45).

Большие выгрузки вне HTTP-запроса: POST /exports → Job → Queue → Worker →
файл в storage/exports → download link (GET /exports/{job_id}/download).
Данные/фильтры/сериализация — те же, что у синхронного GET /export/{resource}
(_collect_export_rows): фоновый экспорт не создаёт вторую систему выгрузки.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import jobs

logger = logging.getLogger("modulcontrol.workers.exports")


@jobs.job_handler("EXPORT")
async def handle_export(session: AsyncSession, job) -> dict:
    from app.core.config import STORAGE_DIR
    from app.api.v1.export import EXPORT_MAX_ROWS, _rows_to_csv, _rows_to_json, _rows_to_xlsx
    from app.api.v1.resources import RESOURCE_SPECS
    from app.api.v1.export import _collect_export_rows

    payload = job.payload or {}
    org_id = payload.get("organization_id") or job.organization_id
    resource = payload.get("resource") or ""
    fmt = (payload.get("format") or "csv").lower()
    if resource not in RESOURCE_SPECS:
        return {"status": "SKIPPED", "error": f"ресурс {resource!r} не поддерживается"}
    spec = RESOURCE_SPECS[resource]
    limit = max(1, min(int(payload.get("limit") or EXPORT_MAX_ROWS), EXPORT_MAX_ROWS))

    class _ShimAuth:  # минимальный шим для _collect_export_rows (org + finance.read)
        organization_id = org_id
        user_id = payload.get("user_id")

        def can(self, _perm: str) -> bool:
            # Системный экспорт по запросу пользователя: без finance.read
            # маржевые поля вырезаются (тот же фильтр, что у list-export).
            return False

    columns, data, total, truncated, sensitive_dropped = await _collect_export_rows(
        session, _ShimAuth(), spec, resource=resource, q=payload.get("q"),
        sort=payload.get("sort"), limit=limit)
    if fmt == "csv":
        blob = _rows_to_csv(data, columns)
    elif fmt == "json":
        blob = _rows_to_json(data, columns)
    else:
        blob = _rows_to_xlsx(data, columns)
    sha = hashlib.sha256(blob).hexdigest()
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    file_name = f"export-{resource}-{stamp}.{fmt}"
    key = f"exports/{job.id}/{file_name}"
    path = STORAGE_DIR / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    return {"status": "COMPLETED", "resource": resource, "format": fmt,
            "rows": len(data), "total": total, "truncated": truncated,
            "sensitive_fields_dropped": sensitive_dropped,
            "storage_key": key, "sha256": sha, "size": len(blob),
            "file_name": file_name}
