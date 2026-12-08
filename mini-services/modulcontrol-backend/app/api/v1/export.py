"""C-14 (roadmap кр.1, GAP-011): общий экспорт списков CSV/XLSX под правом export.run.

Канонический scope:
- экспорт списков projects/quotes/purchase-orders (+ clients/suppliers/contracts/
  deliveries/documents) — критерий приёмки GAP-011 «экспорт списков (projects/quotes/PO)
  под export.run, без себестоимости для ролей без finance.read»;
- данные, фильтры, сортировка и сериализация ПОЛНОСТЬЮ совпадают с list-эндпоинтами
  generic CRUD (RESOURCE_SPECS): экспорт не создаёт вторую систему выгрузки, а читает
  те же read_fields и те же фильтры (§12 задания: соответствие выгрузки запросу);
- права: export.run + {resource}.read на КАЖДЫЙ ресурс (§12: права на каждый набор);
- tenant isolation: обязательный organization_id-фильтр (тот же, что у list);
- чувствительные поля (себестоимость/маржа) вырезаются серверно, если у пользователя
  нет finance.read (фильтр по классификации, тест «экспорт не содержит маржевых полей»);
- аудит КАЖДОГО экспорта (GAP-011 критерий 4: «аудит каждого экспорта»);
- bulk-лимит: не более EXPORT_MAX_ROWS строк за раз, усечение честно помечается
  заголовком X-Export-Truncated и фиксируется в аудите;
- пустая выборка → валидный файл только с заголовком (соответствует результату запроса).

CSV-безопасность (§12 задания): значения, начинающиеся с =, +, @, TAB, CR, а также с
ведущих пробелов перед ними, получают префикс "'" (OWASP CSV Injection mitigation),
чтобы табличный редактор не интерпретировал ячейку как формулу. Числа с '-' (отрицательные)
сохраняются как числа. Преобразование специфично для формата экспорта и НЕ меняет
значения в БД. Документировано здесь и в отчёте C-14.

XLSX: openpyxl записывает строки строковым типом ячейки ('s') — Excel не исполняет их
как формулы; дополнительный префикс не требуется (data_type='s' фиксируется файлом).
"""
from __future__ import annotations

import csv
import datetime as dt
import io
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core import jobs
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok
from app.core.errors import NotFound, ValidationFailed
from app.api.v1.resources import RESOURCE_SPECS
from app.api.v1.crud import ResourceSpec, _model_column, _serialize
from app.models.system import Job

router = APIRouter()

# GAP-011: перечень экспортируемых сущностей — минимально достаточный набор списков
# (критерий: projects/quotes/PO; клиенты/поставщики/договоры/поставки/документы —
# списки тех же разделов, сериализация едина через RESOURCE_SPECS).
EXPORT_RESOURCES = ("projects", "quotes", "purchase-orders", "clients", "suppliers",
                    "contracts", "deliveries", "documents")

# Фильтр чувствительных полей (GAP-011: «без себестоимости для ролей без finance.read»;
# тест «экспорт не содержит маржевых полей» — roadmap кр.1). Применяется только к
# выгрузке; значения в БД не изменяются.
SENSITIVE_FIELDS: dict[str, tuple[str, ...]] = {
    "projects": ("planned_cost", "planned_margin"),
    "quotes": ("cost", "margin", "margin_percent"),
    "purchase-orders": (),   # total — документное обязательство закупки, не маржа
    "clients": (), "suppliers": (), "contracts": (), "deliveries": (), "documents": (),
}

EXPORT_MAX_ROWS = 10_000  # bulk-лимит (GAP-011: «bulk-лимиты»)


def _csv_safe(value) -> str:
    """OWASP CSV Injection mitigation (§12 задания). Только для формата экспорта:
    ячейка, начинающаяся с =, +, @, TAB, CR или ведущих пробелов перед ними,
    получает префикс "'" — редактор не исполняет её как формулу. Отрицательные
    числа ('-123') остаются числами. Значения в БД не меняются."""
    if value is None:
        return ""
    s = str(value)
    stripped = s.lstrip(" \t")
    if not stripped:
        return s
    first = stripped[0]
    if first in ("=", "+", "@", "\t", "\r"):
        return "'" + s
    if first == "-" and not _is_number(stripped):
        return "'" + s
    return s


def _is_number(s: str) -> bool:
    try:
        float(s.replace(",", "."))
        return True
    except (TypeError, ValueError):
        return False


def _rows_to_csv(rows: list[dict], columns: list[str]) -> bytes:
    """CSV: ';' (локаль RU-Excel), UTF-8 c BOM (кириллица открывается корректно)."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    writer.writerow(columns)
    for r in rows:
        writer.writerow([_csv_safe(r.get(c)) for c in columns])
    return buf.getvalue().encode("utf-8-sig")


def _rows_to_xlsx(rows: list[dict], columns: list[str]) -> bytes:
    """XLSX: строковые значения сохраняются типом 's' — Excel не исполняет их как формулы."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "export"
    ws.append(list(columns))
    for r in rows:
        ws.append([r.get(c) for c in columns])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _rows_to_json(rows: list[dict], columns: list[str]) -> bytes:
    """JSON-экспорт (R-08-040): UTF-8, только выбранные колонки, порядок строк."""
    import json

    payload = [{c: r.get(c) for c in columns} for r in rows]
    return json.dumps({"rows": payload, "count": len(payload)},
                      ensure_ascii=False, default=str).encode("utf-8")


async def _collect_export_rows(session, auth, spec: ResourceSpec, *, resource: str,
                               q, sort, limit, request=None) -> tuple[list[str], list[dict], int, bool, list[str]]:
    """Общий сборщик строк экспорта (тот же запрос, что у list) — используется
    синхронным GET /export/{resource} и фоновым POST /exports (R-08-040)."""
    model = spec.model
    query = select(model).where(model.organization_id == auth.organization_id)
    if hasattr(model, "deleted_at"):
        query = query.where(model.deleted_at.is_(None))
    if q:
        conds = [func.lower(_model_column(model, f)).like(f"%{q.lower()}%")
                 for f in spec.search_fields if _model_column(model, f) is not None]
        if conds:
            query = query.where(or_(*conds))
    if request is not None:
        for key, value in request.query_params.items():
            if key in spec.filter_fields and value:
                column = _model_column(model, key)
                if column is not None:
                    query = query.where(column == value)
    sort_key = (sort or spec.default_sort).lstrip("-")
    column = _model_column(model, sort_key)
    if column is not None:
        query = query.order_by(column.desc() if (sort or spec.default_sort).startswith("-") else column.asc())

    total = (await session.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    rows = (await session.execute(query.limit(limit))).scalars().all()
    truncated = total > len(rows)

    columns = list(spec.read_fields or [c.key for c in model.__table__.columns])
    if "metadata" in columns:
        columns.remove("metadata")
    if "metadata_" in columns:
        columns.remove("metadata_")
    sensitive_dropped: list[str] = []
    if not auth.can("finance.read"):
        for f in SENSITIVE_FIELDS.get(resource, ()):  # resource — ключ SENSITIVE_FIELDS
            if f in columns:
                columns.remove(f)
                sensitive_dropped.append(f)
    data = [_serialize(r, spec) for r in rows]
    for d in data:
        for f in sensitive_dropped:
            d.pop(f, None)
    return columns, data, int(total), truncated, sensitive_dropped


@router.get("/export/{resource}")
async def export_resource(resource: str,
                          format: str = Query("csv", pattern="^(csv|xlsx|json)$"),
                          limit: int = Query(EXPORT_MAX_ROWS, ge=1, le=EXPORT_MAX_ROWS),
                          q: str | None = Query(None, max_length=200),
                          sort: str | None = Query(None, max_length=64),
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth),
                          request: Request = None):
    """Экспорт списка в CSV/XLSX/JSON: те же данные, фильтры и сериализация, что у list
    (RESOURCE_SPECS); право export.run + {resource}.read; чувствительные поля
    скрываются без finance.read; каждый экспорт аудируется.
    PDF-экспорт — честно не поддержан (нет движка печати в контуре)."""
    if resource not in RESOURCE_SPECS or resource not in EXPORT_RESOURCES:
        raise NotFound(f"Ресурс {resource} не поддерживается экспортом")
    spec: ResourceSpec = RESOURCE_SPECS[resource]
    # §12 задания: права на каждый набор экспортируемых данных
    auth.require("export.run")
    auth.require(f"{spec.permission}.read")

    columns, data, total, truncated, sensitive_dropped = await _collect_export_rows(
        session, auth, spec, resource=resource, q=q, sort=sort, limit=limit,
        request=request)

    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    filename = f"export-{resource}-{stamp}.{format}"
    if format == "csv":
        payload = _rows_to_csv(data, columns)
        media_type = "text/csv; charset=utf-8"
    elif format == "json":
        payload = _rows_to_json(data, columns)
        media_type = "application/json; charset=utf-8"
    else:
        payload = _rows_to_xlsx(data, columns)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    # GAP-011 критерий 4: аудит КАЖДОГО экспорта (действие EXPORT, без содержимого).
    await audit_service.audit(
        session, entity_type=resource, entity_id="*", action="EXPORT",
        new_value={"format": format, "rows": len(data), "total": int(total),
                   "truncated": truncated, "q": q, "sort": sort,
                   "sensitive_fields_dropped": sensitive_dropped},
        organization_id=auth.organization_id)
    await session.commit()

    ascii_name = filename.encode("ascii", "ignore").decode() or "export"
    return Response(
        content=payload,
        media_type=media_type,
        headers={
            "Content-Disposition": (f"attachment; filename=\"{ascii_name}\"; "
                                    f"filename*=UTF-8''{quote(filename)}"),
            "X-Export-Rows": str(len(data)),
            "X-Export-Total": str(int(total)),
            "X-Export-Truncated": "true" if truncated else "false",
        })


# ---------------------------------------------------------------------------
# W14 Block E (R-08-040, ТЗ 8.45): большие выгрузки через POST /exports →
# Job → Worker → download link. PDF честно не поддержан (нет движка печати).
# ---------------------------------------------------------------------------

class ExportJobIn(BaseModel):
    resource: str
    format: str = "csv"          # csv | xlsx | json (pdf → 422 honest)
    q: str | None = None
    sort: str | None = None
    limit: int = EXPORT_MAX_ROWS


@router.post("/exports")
async def create_export_job(body: ExportJobIn,
                            session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth),
                            request: Request = None):
    """Асинхронный экспорт: POST /exports → {job_id, status: QUEUED} →
    GET /exports/{job_id} → download link (ТЗ 8.45: большие выгрузки вне HTTP)."""
    auth.require("export.run")
    fmt = (body.format or "csv").lower()
    if fmt == "pdf":
        raise ValidationFailed("PDF-экспорт не поддержан движком выгрузки контура "
                               "(нет движка печати) — доступно csv/xlsx/json",
                               details={"code": "UNSUPPORTED_FORMAT"})
    if fmt not in ("csv", "xlsx", "json"):
        raise ValidationFailed("format: csv | xlsx | json")
    if body.resource not in RESOURCE_SPECS or body.resource not in EXPORT_RESOURCES:
        raise NotFound(f"Ресурс {body.resource} не поддерживается экспортом")
    spec = RESOURCE_SPECS[body.resource]
    auth.require(f"{spec.permission}.read")
    limit = max(1, min(int(body.limit or EXPORT_MAX_ROWS), EXPORT_MAX_ROWS))
    job = await jobs.enqueue(
        session, job_type="EXPORT",
        payload={"resource": body.resource, "format": fmt, "q": body.q,
                 "sort": body.sort, "limit": limit,
                 "organization_id": auth.organization_id,
                 "user_id": auth.user_id},
        organization_id=auth.organization_id, queue="default", priority=50,
        idempotency_key=None, created_by=auth.user_id)
    await session.commit()
    from app.core.envelope import accepted

    return accepted(job.id, status=job.status)


@router.get("/exports/{job_id}")
async def get_export_job(job_id: str, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Статус фонового экспорта: result содержит download-ссылку по завершении."""
    auth.require("export.run")
    job = (await session.execute(select(Job).where(
        Job.id == job_id, Job.organization_id == auth.organization_id))).scalars().first()
    if not job:
        raise NotFound("Экспорт-задача не найдена")
    result = job.result or {}
    return ok({"job_id": job.id, "job_type": job.job_type, "status": job.status,
               "progress": job.progress, "error": job.error,
               "result": result,
               "download_url": (f"/api/v1/exports/{job.id}/download"
                                if job.status == "COMPLETED" and result.get("storage_key") else None)})


@router.get("/exports/{job_id}/download")
async def download_export(job_id: str, session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Выдача файла экспорта (download link из job.result)."""
    auth.require("export.run")
    job = (await session.execute(select(Job).where(
        Job.id == job_id, Job.organization_id == auth.organization_id))).scalars().first()
    if not job:
        raise NotFound("Экспорт-задача не найдена")
    if job.status != "COMPLETED":
        raise ValidationFailed(f"Экспорт ещё не готов (status={job.status})")
    result = job.result or {}
    key = result.get("storage_key")
    if not key:
        raise NotFound("Файл экспорта отсутствует")
    from app.services.storage import read_verified_sync

    data = read_verified_sync(key, result.get("sha256"), result.get("size"))
    media_types = {"csv": "text/csv; charset=utf-8",
                   "json": "application/json; charset=utf-8",
                   "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    return Response(
        content=data,
        media_type=media_types.get(result.get("format"), "application/octet-stream"),
        headers={"Content-Disposition": f"attachment; filename=\"{result.get('file_name', 'export')}\"",
                 "X-Export-Rows": str(result.get("rows", 0)),
                 "X-Export-Total": str(result.get("total", 0)),
                 "X-Export-Truncated": "true" if result.get("truncated") else "false"})
