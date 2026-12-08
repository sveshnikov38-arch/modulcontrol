"""Generic CRUD-фреймворк API: единые list/get/create/patch/delete для бизнес-сущностей.

Соблюдает ТЗ 5.53-5.51 (пагинация, фильтры, сортировка по whitelist), 5.56 (проверка прав),
5.57 (аудит), 5.61 (события), 9.6 (soft delete). Спец-эндпоинты (transitions, analyze, receive)
реализуются отдельно в своих модулях.
"""
from __future__ import annotations

import datetime as dt
import decimal
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.context import AuthContext, get_auth
from app.core.db import Base, get_session, utcnow
from app.core.envelope import ok, paginated
from app.core.errors import BusinessRuleBlocked, Forbidden, NotFound, ValidationFailed
from app.core.utils import page_params
from app.models.system import IdempotencyKey
from app.services.security_service import (assert_abac, check_expected_version, mask_sensitive,
                                           strip_sensitive_write_fields, visible_projects_condition)


@dataclass
class ResourceSpec:
    model: type[Base]
    permission: str                      # префикс права, напр. "client"
    read_fields: list[str] = field(default_factory=list)   # пусто = все колонки
    write_fields: list[str] = field(default_factory=list)
    filter_fields: list[str] = field(default_factory=list)
    search_fields: list[str] = field(default_factory=list)
    default_sort: str = "-created_at"
    soft_delete: bool = False
    create_event: str | None = None
    update_event: str | None = None
    number_field: str | None = None      # автогенерация номера
    number_prefix: str = ""
    # W3/W17-FINAL: сообщение для «содержательной» UNIQUE-коллизии (не номерной):
    # если задано, IntegrityError по UNIQUE-констрейнту (кроме номерной коллизии)
    # маппится в ConflictError(409) с этим текстом вместо 500.
    unique_conflict_message: str | None = None
    required_fields: list[str] = field(default_factory=list)
    # Лимит бесплатного тарифа (запрос 12.3): ключ из billing.PLAN_LIMITS, проверяется при создании
    limit_key: str | None = None
    # Workflow-сущность (ТЗ 10.63): статус через PATCH меняется только по статус-машине
    # (напр. "PROJECT"/"CONTRACT"); недопустимый переход → 422 с подсказкой использовать
    # POST /{resource}/{id}/transition. Легальный переход проходит те же ворота,
    # что и /transition (напр. handover-проверка при закрытии проекта).
    workflow_entity: str | None = None
    # P0 INTEGRITY HARDENING (15.10.2026): документированный набор допустимых статусов
    # для сущностей БЕЗ статус-машины (контракт — комментарий модели, напр.
    # tasks "NEW|IN_PROGRESS|DONE|CANCELLED|OVERDUE"). Значение вне набора → 422.
    # None = контракт не документирован (тип/пустота проверяются всегда, набор — нет).
    allowed_statuses: tuple[str, ...] | None = None
    # P0-8: статус НЕ является записываемым полем — жизненный цикл управляется
    # только выделенным механизмом утверждения (напр. спецификация — утверждением
    # версии, change request — submit/approve/apply). Попытка смены статуса через
    # PATCH → 409 WORKFLOW_TRANSITION_REQUIRED с легальным путём (не generic 400/500);
    # статус в payload при СОЗДАНИИ отклоняется (422): сущность рождается только
    # в начальном состоянии. Значение, равное текущему, — no-op (совместимость).
    status_immutable: bool = False
    status_immutable_hint: str = ""
    # Хук перед удалением: guards (BusinessRuleBlocked) + ручной каскад детей
    # (SQLite: PRAGMA foreign_keys выключен — ondelete CASCADE/SET NULL не срабатывают)
    before_delete: Callable[[AsyncSession, Any], Awaitable[None]] | None = None
    # Хук валидации ПЕРЕД созданием (P0-5): целостность связей, которую generic
    # create не проверяет (напр. deliveries: project_id должен совпадать с проектом
    # заказа — иначе одна физическая единица учитывается в потребности двух
    # проектов). Валидатор получает (session, data) и может мутировать data
    # (напр. донаследовать project_id из заказа); нарушение → ValidationFailed.
    validate_create: Callable[[AsyncSession, dict], Awaitable[None]] | None = None
    # P1.5: хук ПОСЛЕ записи (create и PATCH), до коммита — синхронизация
    # ПРОИЗВОДНЫХ записей с их авторитетным источником (напр. акт → Revenue:
    # APPROVED-акт с суммой обязан иметь ACTUAL-выручку, не-APPROVED — не обязан).
    # Хук получает (session, instance); идемпотентность — на совести хука.
    after_write: Callable[[AsyncSession, Any], Awaitable[None]] | None = None
    # D-3/D-7 (FINAL HARDENING): хук валидации ПЕРЕД применением PATCH.
    # Получает (session, instance, data, payload): data — уже отфильтрованные по
    # write_fields новые значения, instance — текущее состояние. Нарушение →
    # ValidationFailed/BusinessRuleBlocked ДО setattr (PATCH не применяется частично).
    validate_update: Callable[[AsyncSession, Any, dict, dict], Awaitable[None]] | None = None
    # D-3/D-7: защита производных финансовых записей от изменения/удаления через
    # generic API (ими управляет синхронизация с первичным объектом).
    # Хук получает (session, instance) и зовётся в PATCH и DELETE; нарушение →
    # BusinessRuleBlocked.
    guard_derived_write: Callable[[AsyncSession, Any], Awaitable[None]] | None = None
    # GAP-082 (W2-6): org-валидация внешних ключей при create и PATCH. Словарь
    # «поле → модель-цель» для ссылок на org-владельческие сущности: значение,
    # указывающее на существующий объект ДРУГОЙ организации, отклоняется 422 ДО
    # сохранения (кросс-tenant ссылка неотличима от несуществующей — ТЗ 13.50,
    # прецедент roadmap §16 для заказов поставок).
    # НЕ включаются: глобальные справочники без organization_id (manufacturer,
    # category — намеренное разделение организациями) и полиморфные ссылки
    # (entity_id/source_id — целевая модель определяется в рантайме).
    # Несуществующие значения не перехватываются: их отклоняет FK-движок
    # (PRAGMA foreign_keys=ON, P1-8) — существующий контракт сохранён.
    org_foreign_keys: dict[str, type[Base]] = field(default_factory=dict)
    # W9 W1 (G1, 2026-11-02): присоединить provenance текущей версии документа
    # (additive ключи provenance/file_state/effective_classification/verified_*
    # в элементы списка и карточки; Addendum R2 §2). Только для model=Document.
    provenance_enrich: bool = False
    # W14 Block F (R-09-084, ТЗ 9.92): список фильтруется по тегу (?tag_id=) —
    # подзапрос entity_tags (org-scoped); entity_type = ключ ресурса.
    tag_filterable: bool = False
    # W14 Block F (R-09-084/085): additive-обогащение ответов — tags: [{id,name,color}]
    # и custom_fields: {key: value} (ТЗ 9.92/9.93, без изменения схемы сущностей).
    tag_enrich: bool = False
    custom_fields_enrich: bool = False


def _serialize(instance: Any, spec: ResourceSpec) -> dict:
    out = {}
    columns = spec.read_fields or [c.key for c in spec.model.__table__.columns]
    for name in columns:
        if not hasattr(instance, name):
            continue
        value = getattr(instance, name)
        if isinstance(value, (dt.datetime, dt.date)):
            value = value.isoformat()
        elif isinstance(value, decimal.Decimal):
            value = float(value)  # Numeric-колонки → float (иначе Decimal не сериализуется в JSON)
        elif hasattr(value, "isoformat"):
            value = value.isoformat()
        elif name == "metadata_":
            continue
        out[name] = value
    if hasattr(instance, "metadata_") and (not spec.read_fields or "metadata" in spec.read_fields):
        out["metadata"] = instance.metadata_ or {}
    return out


async def _attach_provenance(session: AsyncSession, model: type[Base],
                             rows: list[Any], serialized: list[dict]) -> None:
    """W9 W1: присоединить provenance текущей версии к элементам /documents.

    Additive-ключи (Addendum R2 §2.1/§2.3): provenance, file_state,
    effective_classification, file_expected, verified_at/sha256/source,
    provenance_basis. Tenant-безопасно: версии читаются по document_id
    строк СВОЕЙ организации (список уже org-фильтрован); NULL provenance
    нормализуется к UNKNOWN. Ошибка обогащения не ломает выдачу списка —
    документ отдаётся без provenance-блока (fail-open только для UI-бейджей,
    не для контура безопасности).
    """
    from app.models.documents import Document, DocumentVersion
    from app.services.provenance import (
        effective_classification, file_expected, normalize_provenance,
    )

    if model is not Document or not rows:
        return
    doc_ids = [r.id for r in rows if getattr(r, "id", None)]
    if not doc_ids:
        return
    try:
        versions = (await session.execute(select(DocumentVersion).where(
            DocumentVersion.document_id.in_(doc_ids)).order_by(
            DocumentVersion.version_number.desc()))).scalars().all()
        current_by_doc: dict[str, DocumentVersion] = {}
        for v in versions:
            current_by_doc.setdefault(v.document_id, v)
        for row, item in zip(rows, serialized):
            v = current_by_doc.get(getattr(row, "id", None))
            if v is None:
                continue
            prov = normalize_provenance(v.provenance)
            item["provenance"] = {
                "provenance": prov,
                "file_state": v.file_state,
                "effective_classification": effective_classification(v.provenance, v.file_state),
                "file_expected": file_expected(v.file_state),
                "verified_at": v.verified_at.isoformat() if v.verified_at else None,
                "verified_sha256": v.verified_sha256,
                "verified_source": v.verified_source,
                "provenance_basis": v.provenance_basis,
            }
    except Exception:  # noqa: BLE001 — UI-обогащение не критично для выдачи
        pass


async def _attach_meta(session: AsyncSession, spec: "ResourceSpec", resource_key: str,
                       rows: list[Any], serialized: list[dict]) -> None:
    """W14 Block F (R-09-084/085): пакетное обогащение ответов тегами и
    пользовательскими полями (additive-ключи tags/custom_fields; ТЗ 9.92/9.93).
    Ошибка обогащения не ломает выдачу списка (fail-open для UI-меток)."""
    try:
        from app.services import custom_field_service, tag_service

        ids = [r.id for r in rows if getattr(r, "id", None)]
        if spec.tag_enrich:
            tags_map = await tag_service.tags_for_entities(
                session, rows[0].organization_id, resource_key, ids)
            for row, item in zip(rows, serialized):
                item["tags"] = tags_map.get(getattr(row, "id", None), [])
        if spec.custom_fields_enrich:
            cf_map = await custom_field_service.values_for_entities(
                session, rows[0].organization_id, resource_key, ids)
            for row, item in zip(rows, serialized):
                item["custom_fields"] = cf_map.get(getattr(row, "id", None), {})
    except Exception:  # noqa: BLE001 — UI-обогащение не критично для выдачи
        pass


def _coerce(value: Any) -> Any:
    if isinstance(value, str) and len(value) == 24:
        pass
    if isinstance(value, str):
        # даты из ISO
        for fmt_len in (10,):
            if len(value) == fmt_len:
                try:
                    return dt.date.fromisoformat(value)
                except ValueError:
                    pass
        try:
            if len(value) >= 19 and ("T" in value or " " in value):
                return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            pass
    return value


async def _next_number(session: AsyncSession, spec: ResourceSpec, org_id: str) -> str:
    """Следующий номер = MAX(числового хвоста существующих) + 1.

    Count+1 выдаёт занятый номер после удаления записей (дырки);
    max+1 устойчив к удалениям, retry-суффикс ниже остаётся guard'ом от гонок.
    """
    col = getattr(spec.model, spec.number_field, None)
    if col is None:
        return f"{spec.number_prefix}00001"
    rows = (await session.execute(
        select(col).where(spec.model.organization_id == org_id))).scalars().all()
    max_seq = 0
    plen = len(spec.number_prefix)
    for num in rows:
        tail = num[plen:] if num and num.startswith(spec.number_prefix) else ""
        if tail.isdigit():
            max_seq = max(max_seq, int(tail))
    return f"{spec.number_prefix}{max_seq + 1:05d}"


def _validate_status_value(value: Any, spec: "ResourceSpec", *, creating: bool) -> None:
    """P0 INTEGRITY HARDENING (дефект A1, 15.10.2026): контракт значения status.

    Единая точка для create/PATCH: статус — ТОЛЬКО непустая строка; нестроковые
    значения (null/число/boolean/массив/объект) и пустые строки отклоняются
    422 ДО setattr — раньше нестроковый status обходил статус-машину
    (гард срабатывал только на isinstance(str)) и писал сырое значение в БД.
    Для сущностей с документированным набором статусов (allowed_statuses)
    дополнительно отклоняются неизвестные строки. Blanket-правила нет: сущности
    без задокументированного контракта статуса проверяются только на тип/пустоту.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValidationFailed(
            "status должен быть непустой строкой: нестроковые и пустые значения "
            "не принимаются (жизненный цикл управляется статус-машиной)",
            details={"field": "status", "received_type": type(value).__name__})
    if spec.allowed_statuses is not None and value not in spec.allowed_statuses:
        raise ValidationFailed(
            f"Недопустимый статус: {value}. Допустимые значения: "
            f"{', '.join(spec.allowed_statuses)}",
            details={"field": "status", "allowed": list(spec.allowed_statuses)})


def _model_column(model: type[Base], field_name: str):
    return getattr(model, field_name, None) if field_name != "metadata" else getattr(model, "metadata_", None)


async def _validate_org_foreign_keys(
    session: AsyncSession, spec: "ResourceSpec", data: dict, *,
    org_id: str, instance: Any = None,
) -> None:
    """GAP-082 (W2-6): каждая ссылка на org-владельческую сущность проверяется
    на принадлежность организации ДО сохранения записи.

    - проверяется именно принадлежность, а не только существование: объект
      может существовать в другой организации (FK-движок P1-8 чужую ссылку
      НЕ отклоняет — она «валидна» на уровне целостности БД);
    - ссылка на чужой объект отклоняется 422 ДО flush/аудита/событий —
      частичные записи и побочные действия исключены; формулировка ошибки
      не раскрывает существование чужого объекта (прецедент _validate_delivery_create:
      кросс-tenant ссылка неотличима от несуществующей);
    - несуществующее значение пропускается: контракт «не найдено» обеспечивает
      FK-движок (PRAGMA foreign_keys=ON, P1-8) — поведение API сохранено;
    - PATCH проверяет только ИЗМЕНЯЕМЫЕ значения (повторная отправка текущего
      значения — no-op); org записи равен org контекста: экземпляр выбран
      запросом с org-фильтром, клиентский org_id полномочием не является;
    - вызывается ПОСЛЕ spec.validate_create: хук может донаследовать поле
      (напр. project_id поставки из заказа) — проверяется итоговое значение."""
    for field_name, target_model in spec.org_foreign_keys.items():
        value = data.get(field_name)
        if value in (None, ""):
            continue
        if instance is not None and value == getattr(instance, field_name, None):
            continue  # PATCH: значение не меняется — no-op
        target = (await session.execute(
            select(target_model).where(target_model.id == value))).scalars().first()
        if target is None:
            continue  # несуществующая ссылка — контракт FK-движка (P1-8) сохранён
        if getattr(target, "organization_id", None) != org_id:
            raise ValidationFailed(
                f"Связанный объект не найден: {field_name} недействителен",
                details={"field": field_name})


def build_crud_router(specs: dict[str, ResourceSpec]) -> APIRouter:
    router = APIRouter()

    for resource, spec in specs.items():
        tag = spec.permission.split(".")[0].title()

        @router.get(f"/{resource}", tags=[tag])
        async def list_items(
            resource_key: str = resource,
            session: AsyncSession = Depends(get_session),
            auth: AuthContext = Depends(get_auth),
            page: int = Query(1, ge=1),
            page_size: int = Query(25, ge=1, le=100),
            q: str | None = Query(None),
            sort: str | None = Query(None),
            request: Request = None,
        ):
            s = specs[resource_key]
            auth.require(f"{s.permission}.read")
            model = s.model
            query = select(model).where(model.organization_id == auth.organization_id)
            if hasattr(model, "deleted_at"):
                query = query.where(model.deleted_at.is_(None))
            # W14 Block G (R-13-015): Project.visibility фильтрует список (ABAC).
            # ORGANIZATION — все; DEPARTMENT/PROJECT_TEAM/PRIVATE — PM + org-admin;
            # API-принципалы видят только ORGANIZATION (fail-closed).
            if resource_key == "projects":
                _cond = visible_projects_condition(auth, model)
                if _cond is not None:
                    query = query.where(_cond)
            if q:
                conds = [func.lower(_model_column(model, f)).like(f"%{q.lower()}%") for f in s.search_fields if _model_column(model, f) is not None]
                if conds:
                    query = query.where(or_(*conds))
            for key, value in request.query_params.items():
                if key in s.filter_fields and value:
                    column = _model_column(model, key)
                    if column is not None:
                        query = query.where(column == value)
            tag_id_param = request.query_params.get("tag_id")
            if tag_id_param and s.tag_filterable:
                # W14 Block F (R-09-084): фильтр списка по тегу (org-scoped)
                from app.models.governance import EntityTag

                query = query.where(model.id.in_(select(EntityTag.entity_id).where(
                    EntityTag.organization_id == auth.organization_id,
                    EntityTag.entity_type == resource_key,
                    EntityTag.tag_id == tag_id_param)))
            sort_key = (sort or s.default_sort).lstrip("-")
            column = _model_column(model, sort_key)
            if column is not None:
                query = query.order_by(column.desc() if (sort or s.default_sort).startswith("-") else column.asc())
            total = (await session.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
            rows = (await session.execute(query.offset((page - 1) * page_size).limit(page_size))).scalars().all()
            serialized = [_serialize(r, s) for r in rows]
            # W14 Block G (R-13-016): RESTRICTED-поля (маржа/закупочные) скрыты от
            # принципалов без finance.read — в списках и в карточке (ТЗ 13.20-13.22).
            serialized = [mask_sensitive(resource_key, item, auth) for item in serialized]
            if s.provenance_enrich:
                await _attach_provenance(session, s.model, rows, serialized)
            if s.tag_enrich or s.custom_fields_enrich:
                await _attach_meta(session, s, resource_key, rows, serialized)
            return paginated(serialized, page, page_size, total)

        @router.post(f"/{resource}", tags=[tag])
        async def create_item(
            payload: dict,
            resource_key: str = resource,
            session: AsyncSession = Depends(get_session),
            auth: AuthContext = Depends(get_auth),
            request: Request = None,
        ):
            s = specs[resource_key]
            auth.require(f"{s.permission}.create")
            model = s.model
            if s.limit_key:
                from app.core.billing import enforce_limit_by_org_id

                await enforce_limit_by_org_id(session, auth.organization_id, s.limit_key, model=model)
            data = {k: _coerce(v) for k, v in payload.items() if k in s.write_fields and v is not None}
            if "status" in data:
                # A1: контракт статуса проверяется ДО setattr (create-путь)
                _validate_status_value(data["status"], s, creating=True)
            for required in s.required_fields:
                if required not in data:
                    raise ValidationFailed(f"Обязательное поле не заполнено: {required}")
            # P0-8: сущности с утверждаемым жизненным циклом создаются только в
            # начальном состоянии — финальный статус от клиента не принимается
            # (нельзя POST /specifications {status: APPROVED} мимо утверждения версии).
            if s.status_immutable and payload.get("status") not in (None, ""):
                raise ValidationFailed(
                    f"Статус при создании не принимается — сущность создаётся в начальном "
                    f"состоянии. {s.status_immutable_hint}")
            data["organization_id"] = auth.organization_id
            # Workflow-энфорсмент при СОЗДАНИИ (P0-2): статус можно задать только
            # начальный (напр. QUOTE=DRAFT) — создать КП сразу «APPROVED» в обход
            # Margin Guard нельзя. Статусные изменения — через /transition или PATCH.
            if s.workflow_entity and "status" in data:
                from app.domain import workflows as _workflows

                if data["status"] != _workflows.initial_state(s.workflow_entity):
                    raise ValidationFailed(
                        f"Статус при создании {s.workflow_entity} может быть только "
                        f"{_workflows.initial_state(s.workflow_entity)} — дальнейшие "
                        "переходы через /transition или PATCH статуса")
                data["status"] = _workflows.initial_state(s.workflow_entity)
            # Валидация целостности связей перед созданием (P0-5: защита от
            # двойного счёта покрытия между проектами и др.; P1-6: материальные
            # ворота читают gate_*-ключи из сырого payload, минуя write_fields)
            if s.validate_create:
                await s.validate_create(session, data, payload=payload)
            # GAP-082 (W2-6): org-валидация FK — ПОСЛЕ хука validate_create
            # (хук может донаследовать поле, напр. project_id из заказа поставки)
            # и ДО создания записи/аудита/событий — отказ не оставляет следов
            await _validate_org_foreign_keys(session, s, data, org_id=auth.organization_id)
            # Производная колонка normalized_name (NOT NULL, поиск/дедуп): заполняем из name,
            # если клиент её не передал (найдено write-sweep'ом: POST /manufacturers → IntegrityError)
            if hasattr(model, "normalized_name") and not data.get("normalized_name") and data.get("name"):
                data["normalized_name"] = str(data["name"]).lower()
            if s.number_field and not data.get(s.number_field):
                data[s.number_field] = await _next_number(session, s, auth.organization_id)
            # Коллизия номера (софт-удалённые записи занимают номер в UNIQUE-индексе):
            # до 3 попыток с автогенерацией уникального суффикса, иначе IntegrityError → 500.
            from sqlalchemy.exc import IntegrityError as _IntegrityError

            instance = None
            for attempt in range(3):
                try:
                    instance = model(**data)
                    session.add(instance)
                    await session.flush()
                    break
                except _IntegrityError as exc:
                    await session.rollback()
                    if (s.number_field and "UNIQUE constraint" in str(exc.orig)
                            and attempt < 2):
                        import time as _time

                        data[s.number_field] = f"{data[s.number_field]}-{_time.monotonic_ns() % 100000:05d}"
                        continue
                    # W3: содержательная UNIQUE-коллизия (напр. stock-items
                    # warehouse+equipment) — честный 409 вместо 500
                    if s.unique_conflict_message and "UNIQUE constraint" in str(exc.orig):
                        from app.core.errors import ConflictError

                        raise ConflictError(s.unique_conflict_message) from exc
                    raise
            if instance is None:
                raise ValidationFailed("Не удалось создать запись: коллизия номера")
            await audit_service.audit(session, entity_type=resource_key, entity_id=instance.id,
                                      action="CREATE", new_value=_serialize(instance, s),
                                      organization_id=auth.organization_id)
            if s.create_event:
                from app.core import events as events_service

                await events_service.emit_event(session, event_type=s.create_event,
                                                entity_type=resource_key, entity_id=instance.id,
                                                organization_id=auth.organization_id)
            if s.after_write:
                # P1.5: производные записи (напр. Revenue от APPROVED-акта) синхронны с источником
                await s.after_write(session, instance)
            await session.commit()
            return ok(_serialize(instance, s))

        @router.get(f"/{resource}/{{item_id}}", tags=[tag])
        async def get_item(
            item_id: str,
            resource_key: str = resource,
            session: AsyncSession = Depends(get_session),
            auth: AuthContext = Depends(get_auth),
        ):
            s = specs[resource_key]
            auth.require(f"{s.permission}.read")
            instance = (await session.execute(select(s.model).where(
                s.model.id == item_id, s.model.organization_id == auth.organization_id))).scalars().first()
            if not instance:
                # Не раскрываем существование чужого объекта (ТЗ 13.50)
                raise NotFound("Объект не найден")
            if getattr(instance, "deleted_at", None) is not None:
                # soft-deleted объект недоступен и по прямому GET (как и в списке)
                raise NotFound("Объект не найден")
            # W14 Block G (R-13-013/015): ABAC на чтение карточки (видимость проекта)
            if resource_key == "projects":
                await assert_abac(session, auth, "read", "project", instance)
            out = _serialize(instance, s)
            out = mask_sensitive(resource_key, out, auth)
            if s.provenance_enrich:
                await _attach_provenance(session, s.model, [instance], [out])
            if s.tag_enrich or s.custom_fields_enrich:
                await _attach_meta(session, s, resource_key, [instance], [out])
            return ok(out)

        @router.patch(f"/{resource}/{{item_id}}", tags=[tag])
        async def patch_item(
            item_id: str,
            payload: dict,
            resource_key: str = resource,
            session: AsyncSession = Depends(get_session),
            auth: AuthContext = Depends(get_auth),
        ):
            s = specs[resource_key]
            auth.require(f"{s.permission}.update")
            instance = (await session.execute(select(s.model).where(
                s.model.id == item_id, s.model.organization_id == auth.organization_id))).scalars().first()
            if not instance:
                raise NotFound("Объект не найден")
            # W14 Block G (R-13-013/015): ABAC на изменение (видимость проекта)
            if resource_key == "projects":
                await assert_abac(session, auth, "update", "project", instance)
            # W14 Block G (R-13-052): optimistic concurrency —
            # expected_updated_at (токен версии: Timestamps.updated_at) ≠ текущий → 409.
            check_expected_version(instance, payload)
            old = _serialize(instance, s)
            if getattr(instance, "deleted_at", None) is not None:
                # soft-deleted объект недоступен и для изменения (как GET/список)
                raise NotFound("Объект не найден")
            if s.guard_derived_write:
                # D-3/D-7: производные финансовые записи не изменяются через generic API
                await s.guard_derived_write(session, instance)
            data = {k: _coerce(v) for k, v in payload.items() if k in s.write_fields}
            # W14 Block G (R-13-016): запись RESTRICTED-полей (planned_cost/planned_margin)
            # без finance.read молча отклоняется — поле не изменяется.
            data = strip_sensitive_write_fields(resource_key, data, auth)
            if "status" in data:
                # A1 (P0 INTEGRITY HARDENING): контракт статуса ДО всех веток —
                # нестроковый/пустой status больше не минует ни статус-машину,
                # ни ENDPOINT_ONLY-409, ни Margin Guard, ни производные записи
                _validate_status_value(data["status"], s, creating=False)
            # GAP-082 (W2-6): перевязка FK через PATCH проверяется так же, как
            # create — иначе исправление create обходилось бы последующей
            # перевязкой на чужой объект. Только изменяемые значения (no-op — мимо)
            await _validate_org_foreign_keys(
                session, s, data, org_id=instance.organization_id, instance=instance)
            if s.validate_update:
                # D-3/D-7: валидация ПЕРЕД применением (без частичного PATCH)
                await s.validate_update(session, instance, data, payload)
            # Workflow-энфорсмент смены статуса (ТЗ 10.63, P0-8): та же статус-машина,
            # что у POST /transition — раньше PATCH менял статус без проверки.
            status_notes = None
            if s.workflow_entity and "status" in data:
                from app.services import lifecycle_service

                status_notes = await lifecycle_service.enforce_patch_status(
                    session, auth, s.model, instance, s.workflow_entity, data["status"])
            elif s.status_immutable and payload.get("status") not in (None, "") \
                    and payload.get("status") != getattr(instance, "status", None):
                # P0-8: попытка сменить статус сущности с утверждаемым жизненным
                # циклом (статус не в write_fields) — явный 409 с легальным путём
                # вместо тихого игнорирования. Значение, равное текущему, — no-op.
                from app.core.errors import WorkflowTransitionRequired

                raise WorkflowTransitionRequired(
                    f"Прямая смена статуса запрещена: {getattr(instance, 'status', None)} → "
                    f"{payload.get('status')}. {s.status_immutable_hint}",
                    details={
                        "entity": resource_key,
                        "current_state": getattr(instance, "status", None),
                        "requested_state": payload.get("status"),
                        "allowed_transitions": [],
                        "required_action": s.status_immutable_hint,
                        "reason": "статус управляется выделенным механизмом утверждения, "
                                  "а не прямой записью поля",
                    })
            for k, v in data.items():
                setattr(instance, k, v)
            # Переименование: синхронизируем производную normalized_name
            if "name" in data and hasattr(instance, "normalized_name"):
                instance.normalized_name = str(data["name"]).lower()
            await session.flush()
            await audit_service.audit(session, entity_type=resource_key, entity_id=instance.id,
                                      action="UPDATE", old_value=old,
                                      new_value={k: _serialize(instance, s).get(k) for k in data},
                                      organization_id=auth.organization_id)
            if s.update_event and not (status_notes and status_notes.get("skip_update_event")):
                # P0-2: при смене статуса workflow-сущности доменное событие статуса
                # (напр. QUOTE_APPROVED) уже эмитится ниже — generic QUOTE_UPDATED
                # не дублируется. Обычные PATCH-правки без смены статуса — как раньше.
                from app.core import events as events_service

                await events_service.emit_event(session, event_type=s.update_event,
                                                entity_type=resource_key, entity_id=instance.id,
                                                organization_id=auth.organization_id)
            if status_notes and status_notes.get("events"):
                # CONTRACT_STATUS_CHANGED / PROJECT_STATUS_CHANGED — тот же аутбокс,
                # что у POST /transition (SSE, webhooks, правила)
                from app.core import events as events_service

                for ev in status_notes["events"]:
                    await events_service.emit_event(session, event_type=ev["event_type"],
                                                    entity_type=resource_key,
                                                    entity_id=instance.id,
                                                    payload=ev.get("payload"),
                                                    organization_id=auth.organization_id)
            if s.after_write:
                # P1.5: производные записи синхронизируются при ЛЮБОМ изменении источника
                # (напр. акт: сумма изменена или статус ушёл из APPROVED → Revenue пересчитан/снят)
                await s.after_write(session, instance)
            await session.commit()
            return ok(_serialize(instance, s))

        @router.delete(f"/{resource}/{{item_id}}", tags=[tag])
        async def delete_item(
            item_id: str,
            resource_key: str = resource,
            session: AsyncSession = Depends(get_session),
            auth: AuthContext = Depends(get_auth),
        ):
            s = specs[resource_key]
            auth.require(f"{s.permission}.delete" if any(
                p.endswith(".delete") for p in auth.permissions) else f"{s.permission}.update")
            instance = (await session.execute(select(s.model).where(
                s.model.id == item_id, s.model.organization_id == auth.organization_id))).scalars().first()
            if not instance:
                raise NotFound("Объект не найден")
            # W14 Block G (R-13-013/015): ABAC на удаление (видимость проекта)
            if resource_key == "projects":
                await assert_abac(session, auth, "delete", "project", instance)
            if s.guard_derived_write:
                # D-3/D-7: производные финансовые записи не удаляются через generic API
                # (снятие выполняет синхронизация первичного объекта)
                await s.guard_derived_write(session, instance)
            if s.before_delete:
                await s.before_delete(session, instance)
            if s.soft_delete or hasattr(instance, "deleted_at"):
                # Universal soft delete (ТЗ 3.62, 9.57; Task 26-e): модель с deleted_at
                # никогда не удаляется физически — spec.soft_delete задавать не обязательно.
                # Покрывает в т.ч. quotes/rfqs, чьи specs объявлены в resources.py.
                instance.deleted_at = utcnow()
                action = "SOFT_DELETE"
            else:
                await session.delete(instance)
                action = "DELETE"
            await audit_service.audit(session, entity_type=resource_key, entity_id=item_id, action=action,
                                      old_value=_serialize(instance, s), organization_id=auth.organization_id)
            await session.commit()
            return ok({"status": "DELETED"})

    return router
