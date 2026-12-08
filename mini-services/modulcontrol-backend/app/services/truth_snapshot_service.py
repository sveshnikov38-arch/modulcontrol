"""Персистентность снимков Project Truth и явное разрешение конфликтов (P1-3 финализация).

РАЗДЕЛЕНИЕ ЧТЕНИЯ И ЗАПИСИ (FINALIZATION §3):

- GET /projects/{id}/truth — ЧИСТОЕ чтение: build_project_truth() не пишет ни
  бизнес-строк, ни аудита, ни снимков; этот модуль её не вызывает на запись.
- Сохранение снимка — ТОЛЬКО явное действие: POST /projects/{id}/truth/snapshots
  (право project.update) или вызов save_truth_snapshot() из writer-контекста.
  Снимок фиксирует неизменяемый отпечаток фактов (fingerprint), участвующие
  источники, значения сторон конфликтов, приоритет, impact и baseline-мету.
- Разрешение конфликта — ТОЛЬКО явное действие: POST /truth/conflicts/{id}/resolve;
  статус RESOLVED_BY_USER выставляется после проверки прав, валидации сторон
  и сохранения аудита. Решение НЕ переписывает исходные документы и не меняет
  финансовый канон (это потребовало бы отдельного утверждённого бизнес-правила —
  семантика override, решение владельца В8, открыто).
  W2-9 (roadmap D-4): решение фиксируется СНАПШОТОМ РЕЗОЛЮЦИИ — снимок,
  создаваемый в той же транзакции, отражает состояние Truth с учётом решения
  (конфликт помечен RESOLVED_BY_USER, запись решения встроена), история
  append-only; первичные документы и канон не трогаются.

ГАРАНТИИ ИДЕМПОТЕНТНОСТИ / ИСТОРИИ:
- Повторная фиксация неизменившегося состояния НЕ создаёт дубль (fingerprint
  последнего снимка совпадает → возвращается существующий);
- изменённое состояние или новый конфликт → НОВЫЙ snapshot_version = max+1;
  история append-only, старые снимки не перезаписываются;
- параллельная запись: per-project asyncio.Lock сериализует запись внутри
  процесса; межпроцессная защита — аддитивный UNIQUE-индекс
  (organization_id, project_id, snapshot_version), создаваемый штатным
  startup-механизмом (migrations.py, идемпотентно для свежих и существующих БД;
  проверено на временных БД в изолированных тестах). Гонка между процессами
  разрешается ретраем: IntegrityError → rollback → перечитать latest →
  повторить; дубль версии на уровне БД невозможен. Ограничение фиксируется
  честно: полная корректность многих писателей ограничена сериализацией записи
  самой SQLite (busy timeout); текущее развёртывание — один процесс uvicorn;
  масштабирование на несколько процессов/воркеров требует PostgreSQL
  (известный архитектурный блокер roadmap);
- ошибка транзакции → rollback эндпоинта: ни неполного снимка, ни
  несогласованной audit-записи не остаётся (один commit в конце).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import datetime as _datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core import audit, events
from app.core.db import current_user_id
from app.core.errors import NotFound, ValidationFailed
from app.domain.source_priority import (
    CONFLICT_RESOLVED_BY_USER,
    CONFLICT_UNRESOLVED,
)
from app.domain.truth import ProjectTruth
from app.models.system import ProjectTruthConflictResolution, ProjectTruthSnapshot
from app.services.truth_service import build_project_truth

# Сериализация записи снимков в рамках одного процесса (per-project).
_snapshot_locks: dict[str, asyncio.Lock] = {}


def _lock_for(project_id: str) -> asyncio.Lock:
    lock = _snapshot_locks.get(project_id)
    if lock is None:
        lock = asyncio.Lock()
        _snapshot_locks[project_id] = lock
    return lock


# ---------------------------------------------------------------------------
# Fingerprint — неизменяемый отпечаток состояния Project Truth
# ---------------------------------------------------------------------------

def compute_truth_fingerprint(truth: ProjectTruth) -> str:
    """Детерминированный SHA-256 отпечаток состояния (ТЗ 9.61: производное, не источник).

    Вход: totals, построчные количества, финансовый канон, обязательные документы,
    конфликты (conflict_id + стороны). Исключены производные представления,
    не влияющие на смысл (lineage-подписи не входят в отпечаток значений).
    """
    lines_payload = sorted(
        (
            l.key,
            round(l.agreed, 6), round(l.planned, 6), round(l.ordered, 6),
            round(l.confirmed, 6), round(l.expected, 6), round(l.delivered, 6),
            round(l.installed, 6), round(l.approved, 6),
        )
        for l in truth.lines
    )
    conflicts_payload = sorted(
        (
            c.get("conflict_id") or "",
            c.get("entity") or "", c.get("field") or "",
            c.get("resolution_status") or "",
            round(float((c.get("source_a") or {}).get("value") or 0), 2),
            round(float((c.get("source_b") or {}).get("value") or 0), 2),
        )
        for c in truth.conflicts
    )
    fin = truth.financial or {}
    fin_payload = {k: fin.get(k) for k in sorted(fin) if k != "warnings"}
    payload = {
        "totals": {k: round(v, 6) for k, v in truth.totals.items()},
        "lines": lines_payload,
        "financial": fin_payload,
        "documents_missing": sorted(truth.documents_missing),
        "open_issues": truth.open_issues,
        "open_risks": truth.open_risks,
        "conflicts": conflicts_payload,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return "TFS-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _json_safe(value):
    """Привести значение к JSON-сохраняемому виду (datetime → ISO-строка).

    Снимок хранится в JSON-колонке: вложенные записи решений содержат
    resolved_at (datetime) — без санитизации flush уронит TypeError.
    """
    if isinstance(value, _datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def apply_conflict_resolutions(truth: ProjectTruth, resolutions: dict[str, dict]) -> ProjectTruth:
    """Аннотировать конфликты активными решениями (RESOLVED_BY_USER) — чистая функция.

    Решение НЕ меняет стороны/значения конфликта: к конфликту добавляются
    состояние разрешения и запись решения. Используется writer-контуром
    снапшотов: снимок фиксирует состояние с учётом решений (fingerprint
    различает «конфликт открыт» и «конфликт решён» — снапшот начинает жить
    на решениях, roadmap C-8 кр.2 / D-4 кр.1).
    """
    for c in truth.conflicts:
        r = resolutions.get(c.get("conflict_id") or "")
        if r is not None:
            c["resolution_status"] = CONFLICT_RESOLVED_BY_USER
            c["resolution"] = _json_safe(r)
    return truth


def _snapshot_public(row: ProjectTruthSnapshot) -> dict:
    snap = row.snapshot or {}
    return {
        "id": row.id,
        "project_id": row.project_id,
        "snapshot_version": row.snapshot_version,
        "fingerprint": snap.get("fingerprint"),
        "conflicts_count": snap.get("conflicts_count", 0),
        "generated_by": row.generated_by,
        "created_at": row.created_at,
        "summary": {
            "totals": snap.get("totals"),
            "baseline": snap.get("baseline"),
            "conflicts": snap.get("conflicts"),
            "documents_missing": snap.get("documents_missing"),
            "financial": {k: v for k, v in (snap.get("financial") or {}).items()
                          if k in ("revenue", "cost", "margin", "committed", "actual_cost")},
            "lines_count": snap.get("lines_count"),
        },
    }


def _resolution_public(row: ProjectTruthConflictResolution) -> dict:
    return {
        "id": row.id,
        "conflict_id": row.conflict_id,
        "entity": row.entity,
        "field": row.field,
        "chosen_source_type": row.chosen_source_type,
        "chosen_source_ref": row.chosen_source_ref,
        "chosen_value": float(row.chosen_value or 0),
        "reason": row.reason,
        "resolved_by": row.resolved_by,
        "resolved_by_label": row.resolved_by_label,
        "resolved_at": row.resolved_at,
        "snapshot_id": row.snapshot_id,
        "source_a": row.source_a,
        "source_b": row.source_b,
    }


# ---------------------------------------------------------------------------
# Сохранение снимка (явная запись)
# ---------------------------------------------------------------------------

async def save_truth_snapshot(session: AsyncSession, *, project_id: str,
                              truth: ProjectTruth | None = None,
                              generated_by: str | None = None,
                              source: str = "WEB_UI") -> dict:
    """Явная фиксация снимка. Идемпотентна по fingerprint последнего снимка.

    Возвращает {"created": bool, "snapshot": {...}}. Запись выполняется в
    текущей транзакции сессии; commit делает вызывающий (эндпоинт) — при ошибке
    rollback не оставляет частичного снимка или audit-записи.

    Межпроцессная гонка (ACTIVATION §3B): UNIQUE-индекс
    (organization_id, project_id, snapshot_version) отклоняет дубль версии;
    IntegrityError → rollback → перечитать latest → повторить (до 5 попыток).
    Победитель при этом мог зафиксировать ДРУГОЕ состояние — ретрай сравнивает
    fingerprint заново, поэтому ни дубль версии, ни потерянное состояние
    не возникают.
    """
    if truth is None:
        truth = await build_project_truth(session, project_id)
    # W2-9 (roadmap D-4/C-8): снимок фиксирует состояние С УЧЁТОМ активных
    # решений конфликтов — «конфликт решён» и «конфликт открыт» это РАЗНЫЕ
    # состояния (разный fingerprint, разные версии снимков).
    resolutions = await get_resolutions_map(session, project_id=project_id)
    if resolutions:
        apply_conflict_resolutions(truth, resolutions)
    fingerprint = compute_truth_fingerprint(truth)

    async with _lock_for(project_id):
        for _attempt in range(5):
            latest = (await session.execute(
                select(ProjectTruthSnapshot)
                .where(ProjectTruthSnapshot.project_id == project_id)
                .order_by(ProjectTruthSnapshot.snapshot_version.desc())
                .limit(1)
            )).scalars().first()
            if latest is not None and (latest.snapshot or {}).get("fingerprint") == fingerprint:
                # Идемпотентность: неизменившееся состояние не создаёт дубль.
                return {"created": False, "snapshot": _snapshot_public(latest)}

            row = ProjectTruthSnapshot(
                project_id=project_id,
                snapshot_version=(latest.snapshot_version + 1) if latest else 1,
                generated_by=generated_by or current_user_id.get(),
                snapshot={
                    "fingerprint": fingerprint,
                    "totals": truth.totals,
                    "financial": truth.financial,
                    "documents_missing": list(truth.documents_missing),
                    "open_issues": truth.open_issues,
                    "open_risks": truth.open_risks,
                    "baseline": truth.baseline_meta,
                    "conflicts": truth.conflicts,
                    "conflicts_count": len(truth.conflicts),
                    "lines_count": len(truth.lines),
                    "lines": [ProjectTruth.line_dict(l) for l in truth.lines],
                },
            )
            try:
                # SAVEPOINT вместо полного rollback: неудачная попытка
                # (межпроцессная гонка UNIQUE org+project+version или busy)
                # откатывает ТОЛЬКО эту попытку записи (снимок + его audit/событие),
                # а записи вызывающего в той же транзакции (например, только что
                # зафиксированное решение конфликта в resolve) сохраняются.
                async with session.begin_nested():
                    session.add(row)
                    await session.flush()
                    await audit.audit(
                        session, entity_type="project_truth_snapshot", entity_id=row.id,
                        action="CREATE",
                        new_value={"project_id": project_id,
                                   "snapshot_version": row.snapshot_version,
                                   "fingerprint": fingerprint,
                                   "conflicts_count": len(truth.conflicts)},
                        source=source,
                    )
                    await events.emit_event(
                        session, event_type="TRUTH_SNAPSHOT_CREATED", entity_type="project",
                        entity_id=project_id,
                        payload={"snapshot_id": row.id,
                                 "snapshot_version": row.snapshot_version,
                                 "fingerprint": fingerprint,
                                 "conflicts_count": len(truth.conflicts)},
                    )
            except IntegrityError:
                # Межпроцессная гонка: другой процесс записал эту версию
                # (UNIQUE org+project+version). Откатить savepoint, перечитать
                # победителя и повторить; частичных записей нет.
                continue
            except OperationalError as exc:
                if "locked" not in str(exc).lower():
                    raise
                # Блокировка записи другим процессом (SQLite busy timeout):
                # откатить savepoint и повторить (попытки ограничены).
                continue

            return {"created": True, "snapshot": _snapshot_public(row)}

    # Не сошлись за 5 попыток (экстремальная межпроцессная конкуренция) —
    # честный отказ без частичного снимка (транзакция откатывается эндпоинтом).
    raise ValidationFailed(
        "Не удалось зафиксировать снимок: параллельная запись не разрешилась "
        "за отведённое число попыток. Повторите действие.")


async def list_truth_snapshots(session: AsyncSession, *, project_id: str, limit: int = 50) -> list[dict]:
    """История снимков (append-only): новые первыми, без перезаписи."""
    rows = (await session.execute(
        select(ProjectTruthSnapshot)
        .where(ProjectTruthSnapshot.project_id == project_id)
        .order_by(ProjectTruthSnapshot.snapshot_version.desc())
        .limit(max(1, min(int(limit), 200)))
    )).scalars().all()
    return [_snapshot_public(r) for r in rows]


# ---------------------------------------------------------------------------
# Разрешения конфликтов пользователем (явное действие)
# ---------------------------------------------------------------------------

async def get_resolutions_map(session: AsyncSession, *, project_id: str) -> dict[str, dict]:
    """Активные решения конфликтов проекта: {conflict_id: resolution} — только чтение."""
    rows = (await session.execute(
        select(ProjectTruthConflictResolution)
        .where(ProjectTruthConflictResolution.project_id == project_id)
        .order_by(ProjectTruthConflictResolution.resolved_at.desc())
    )).scalars().all()
    return {r.conflict_id: _resolution_public(r) for r in rows}


async def resolve_truth_conflict(session: AsyncSession, *, project_id: str,
                                 conflict_id: str, chosen_source_type: str,
                                 reason: str, user_id: str | None,
                                 user_label: str | None = None,
                                 source: str = "WEB_UI") -> dict:
    """Явное решение пользователя по конфликту (RESOLVED_BY_USER).

    Требования FINALIZATION §4:
    - конфликт существует СЕЙЧАС (пересчитывается truth: устаревший/несуществующий
      conflict_id → 404 — «решение вслепую» невозможно);
    - выбирается конкретный источник-сторона конфликта (не произвольное значение);
    - обязательны основание (reason ≥ 5 символов), пользователь, время;
    - решение НЕ переписывает исходные документы: записывается только факт решения;
    - идемпотентность: повторное применение не создаёт дубль (UNIQUE org+conflict_id).
    W2-9 (roadmap D-4 кр.1): решение фиксируется СНАПШОТОМ РЕЗОЛЮЦИИ в той же
    транзакции — снимок отражает состояние Truth с учётом решения (fingerprint
    различает «решён»/«открыт»), resolution.snapshot_id ссылается на него;
    итоговый аудит содержит ссылку на этот снимок. Первичные документы и
    финансовый канон не изменяются (В8). Полный отказ (в т.ч. невозможность
    зафиксировать снимок) откатывает ВСЮ транзакцию — без частичных записей.
    """
    if not reason or len(reason.strip()) < 5:
        raise ValidationFailed("Требуется основание решения (минимум 5 символов)")

    truth = await build_project_truth(session, project_id)
    conflict = next((c for c in truth.conflicts if c.get("conflict_id") == conflict_id), None)
    if conflict is None:
        raise NotFound("Конфликт не найден: данные изменились или конфликт уже неактуален. "
                       "Обновите Project Truth и проверьте актуальные конфликты.")

    parties = {conflict["source_a"]["source_type"], conflict["source_b"]["source_type"]}
    if chosen_source_type not in parties:
        raise ValidationFailed(
            f"Выбранный источник ({chosen_source_type}) не является стороной конфликта: "
            f"{', '.join(sorted(parties))}")

    existing = (await session.execute(
        select(ProjectTruthConflictResolution)
        .where(ProjectTruthConflictResolution.conflict_id == conflict_id)
    )).scalars().first()
    if existing is not None:
        # Идемпотентность: решение уже зафиксировано — дубль не создаётся.
        return {"created": False, "resolution": _resolution_public(existing)}

    chosen = conflict["source_a"] if conflict["source_a"]["source_type"] == chosen_source_type \
        else conflict["source_b"]

    row = ProjectTruthConflictResolution(
        project_id=project_id,
        conflict_id=conflict_id,
        entity=conflict.get("entity") or "PROJECT_SCOPE_VALUE",
        field=conflict.get("field") or "total_value",
        source_a=conflict["source_a"],
        source_b=conflict["source_b"],
        chosen_source_type=chosen["source_type"],
        chosen_source_ref=chosen.get("source_ref"),
        chosen_value=float(chosen.get("value") or 0),
        reason=reason.strip(),
        resolved_by=user_id or current_user_id.get(),
        resolved_by_label=user_label,
    )
    session.add(row)
    try:
        await session.flush()
    except IntegrityError:
        # Параллельное решение того же конфликта: UNIQUE(org, conflict_id) — дубля нет.
        await session.rollback()
        existing = (await session.execute(
            select(ProjectTruthConflictResolution)
            .where(ProjectTruthConflictResolution.conflict_id == conflict_id)
        )).scalars().first()
        return {"created": False, "resolution": _resolution_public(existing)}

    # W2-9 (roadmap D-4): снапшот резолюции — фиксирует состояние Truth С УЧЁТОМ
    # решения (конфликт RESOLVED_BY_USER + запись решения встроены); append-only
    # (новая snapshot_version). SAVEPOINT внутри save_truth_snapshot защищает
    # строку решения от отката при ретрае снимка; полный отказ поднимает
    # исключение → транзакция эндпоинта откатывает и решение и снимок целиком.
    snap = await save_truth_snapshot(session, project_id=project_id, truth=truth,
                                     generated_by=user_id or current_user_id.get(),
                                     source=source)
    row.snapshot_id = snap["snapshot"]["id"]
    await session.flush()

    # Аудит: старое состояние (обе стороны) + новое решение — история сохраняется.
    await audit.audit(
        session, entity_type="project_truth_conflict", entity_id=conflict_id, action="RESOLVE",
        old_value={"resolution_status": CONFLICT_UNRESOLVED,
                   "entity": conflict.get("entity"), "field": conflict.get("field"),
                   "source_a": conflict["source_a"], "source_b": conflict["source_b"]},
        new_value={"resolution_status": CONFLICT_RESOLVED_BY_USER,
                   "chosen_source_type": chosen["source_type"],
                   "chosen_source_ref": chosen.get("source_ref"),
                   "chosen_value": float(chosen.get("value") or 0),
                   "reason": reason.strip(), "resolution_id": row.id,
                   "snapshot_id": row.snapshot_id},
        source=source,
    )
    await events.emit_event(
        session, event_type="TRUTH_CONFLICT_RESOLVED", entity_type="project",
        entity_id=project_id,
        payload={"conflict_id": conflict_id, "chosen_source_type": chosen["source_type"],
                 "resolution_id": row.id, "resolution_status": CONFLICT_RESOLVED_BY_USER},
    )
    return {"created": True, "resolution": _resolution_public(row)}


async def list_resolutions(session: AsyncSession, *, project_id: str) -> list[dict]:
    """История решений конфликтов проекта (append-only, для UI/аудита)."""
    rows = (await session.execute(
        select(ProjectTruthConflictResolution)
        .where(ProjectTruthConflictResolution.project_id == project_id)
        .order_by(ProjectTruthConflictResolution.resolved_at.desc())
    )).scalars().all()
    return [_resolution_public(r) for r in rows]


# ---------------------------------------------------------------------------
# Baseline-трассировка по позициям (сквозная, только устойчивые связи)
# ---------------------------------------------------------------------------

async def build_truth_traceability(session: AsyncSession, project_id: str) -> dict:
    """Сквозная трассировка по позициям (FINALIZATION §5): baseline → спецификация →
    закупка → поставка → монтаж, old→new по CR, с честными UNMATCHED-маркерами.

    Связи — ТОЛЬКО по устойчивым идентификаторам (equipment_id / артикул);
    сопоставление по совпадению названия, цены или суммы запрещено.
    """
    from app.models.execution import InstalledEquipment
    from app.models.projects import (
        ChangeRequest, ChangeRequestItem, ProjectBaseline, ProjectBaselineItem,
        Specification, SpecificationItem, SpecificationVersion,
    )
    from app.models.procurement import PurchaseOrder, PurchaseOrderItem
    from app.models.supply import Delivery, DeliveryItem
    from app.models.equipment import Equipment

    # 1) Спецификации проекта: все APPROVED-версии + позиции по equipment_id.
    spec_versions = (await session.execute(
        select(Specification, SpecificationVersion)
        .join(SpecificationVersion, SpecificationVersion.specification_id == Specification.id)
        .where(Specification.project_id == project_id,
               SpecificationVersion.status == "APPROVED")
        .order_by(SpecificationVersion.version_number.asc())
    )).all()
    items_by_equipment: dict[str, list[dict]] = {}
    req_ids_by_item: dict[str, str] = {}  # specification_item_id → source_requirement_id
    for spec, version in spec_versions:
        items = (await session.execute(
            select(SpecificationItem).where(
                SpecificationItem.specification_version_id == version.id,
                SpecificationItem.equipment_id.is_not(None),
            ))).scalars().all()
        for it in items:
            if it.source_requirement_id:
                req_ids_by_item[it.id] = it.source_requirement_id
            items_by_equipment.setdefault(it.equipment_id, []).append({
                "specification_id": spec.id, "specification_name": spec.name,
                "version_id": version.id, "version_number": version.version_number,
                "is_current": bool(spec.current_version_id and spec.current_version_id == version.id),
                "quantity": float(it.quantity or 0),
                "unit_price": float(it.unit_price) if it.unit_price is not None else None,
                "specification_item_id": it.id,
                "source_requirement_id": it.source_requirement_id,
            })

    # 2) Baseline-позиции (по equipment_id — первичный ключ связи).
    baseline = (await session.execute(
        select(ProjectBaseline).where(ProjectBaseline.project_id == project_id,
                                      ProjectBaseline.status == "APPROVED")
        .order_by(ProjectBaseline.version_number.desc()).limit(1)
    )).scalars().first()
    baseline_by_equipment: dict[str, dict] = {}
    if baseline is not None:
        bl_items = (await session.execute(
            select(ProjectBaselineItem).where(
                ProjectBaselineItem.baseline_id == baseline.id,
                ProjectBaselineItem.entity_type == "SPECIFICATION_ITEM",
                ProjectBaselineItem.entity_id.is_not(None),
            ))).scalars().all()
        for bi in bl_items:
            baseline_by_equipment[bi.entity_id] = {
                "baseline_id": baseline.id, "baseline_version": baseline.version_number,
                "snapshot": bi.snapshot or {}, "baseline_item_id": bi.id,
            }

    # 3) Закупки (PO items по equipment_id, активные заказы).
    po_rows = (await session.execute(
        select(PurchaseOrderItem, PurchaseOrder)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
        .where(PurchaseOrder.project_id == project_id,
               PurchaseOrderItem.equipment_id.is_not(None),
               PurchaseOrder.status.notin_(["DRAFT", "CANCELLED"]))
        .order_by(PurchaseOrder.created_at.asc())
    )).all()
    po_by_equipment: dict[str, list[dict]] = {}
    for item, po in po_rows:
        po_by_equipment.setdefault(item.equipment_id, []).append({
            "purchase_order_id": po.id, "number": po.number, "status": po.status,
            "quantity": float(item.quantity or 0),
            "unit_price": float(item.unit_price or 0),
            "received_quantity": float(item.received_quantity or 0),
            "purchase_order_item_id": item.id,
        })

    # 4) Поставки (принятые) по equipment_id.
    dl_rows = (await session.execute(
        select(DeliveryItem, Delivery)
        .join(Delivery, Delivery.id == DeliveryItem.delivery_id)
        .where(Delivery.project_id == project_id,
               DeliveryItem.equipment_id.is_not(None),
               Delivery.status.in_(["ACCEPTED", "PARTIALLY_ACCEPTED"]))
        .order_by(Delivery.created_at.asc())
    )).all()
    dl_by_equipment: dict[str, list[dict]] = {}
    for item, dl in dl_rows:
        dl_by_equipment.setdefault(item.equipment_id, []).append({
            "delivery_id": dl.id, "number": dl.number, "status": dl.status,
            "delivered_quantity": float(item.delivered_quantity or 0),
            "accepted_quantity": float(item.accepted_quantity or 0),
            "source_document_ref": item.source_document_ref,
        })

    # 5) Монтаж по equipment_id.
    installed_rows = (await session.execute(
        select(InstalledEquipment).where(
            InstalledEquipment.project_id == project_id,
            InstalledEquipment.equipment_id.is_not(None),
        ))).scalars().all()
    inst_by_equipment: dict[str, list[dict]] = {}
    for inst in installed_rows:
        inst_by_equipment.setdefault(inst.equipment_id, []).append({
            "installed_equipment_id": inst.id,
            "quantity": float(inst.quantity or 0),
            "status": inst.status, "verification_status": inst.verification_status,
        })

    # 6) old→new: CR-позиции по specification_item (устойчивый entity_id).
    all_spec_item_ids = [it["specification_item_id"]
                         for rows in items_by_equipment.values() for it in rows]
    cr_changes_by_item: dict[str, list[dict]] = {}
    if all_spec_item_ids:
        cr_rows = (await session.execute(
            select(ChangeRequestItem, ChangeRequest)
            .join(ChangeRequest, ChangeRequest.id == ChangeRequestItem.change_request_id)
            .where(ChangeRequestItem.entity_type == "specification_item",
                   ChangeRequestItem.entity_id.in_(all_spec_item_ids),
                   ChangeRequest.project_id == project_id)
            .order_by(ChangeRequest.created_at.asc())
        )).all()
        for cri, cr in cr_rows:
            cr_changes_by_item.setdefault(cri.entity_id, []).append({
                "change_request_id": cr.id, "number": cr.number, "status": cr.status,
                "reason": cri.reason or cr.reason,
                "requested_by": cr.requested_by, "created_at": cr.created_at,
                "field_name": cri.field_name,
                "old_value": cri.old_value, "new_value": cri.new_value,
            })

    # 7) Сборка строк трассировки (только equipment_id-связи; остальное — UNMATCHED).
    equipment_rows = (await session.execute(select(Equipment))).scalars().all()
    equipment_names = {e.id: {"name": e.name, "part_number": e.part_number} for e in equipment_rows}
    # Требования-источники позиций спецификации (доказанная связь
    # SpecificationItem.source_requirement_id; ТЗ §7/§12: Project Truth видит,
    # из какого исходного требования выросла позиция; отсутствие связи —
    # честное «не подтверждено», без эвристик по названию/цене).
    from app.models.commercial import Requirement as _Requirement

    requirement_refs: dict[str, dict] = {}
    if req_ids_by_item:
        for r in (await session.execute(select(_Requirement).where(
                _Requirement.id.in_(set(req_ids_by_item.values()))))).scalars().all():
            requirement_refs[r.id] = {
                "requirement_id": r.id, "name": r.name, "status": r.status,
                "line_number": r.line_number, "quantity": float(r.quantity) if r.quantity is not None else None,
            }
    lines: list[dict] = []
    for equipment_id, spec_items in items_by_equipment.items():
        initial = spec_items[0] if spec_items else None
        current = next((it for it in reversed(spec_items) if it["is_current"]), spec_items[-1] if spec_items else None)
        meta = equipment_names.get(equipment_id, {})
        cr_changes = []
        for it in spec_items:
            for ch in cr_changes_by_item.get(it["specification_item_id"], []):
                cr_changes.append({**ch, "spec_version": it["version_number"]})
        lines.append({
            "equipment_id": equipment_id,
            "name": meta.get("name"),
            "part_number": meta.get("part_number"),
            "match_basis": "EQUIPMENT_ID",
            "requirements": ([requirement_refs[it["source_requirement_id"]]
                              for it in spec_items if it.get("source_requirement_id")
                              and it["source_requirement_id"] in requirement_refs]
                             or None),
            "specification": {
                "initial": ({k: initial[k] for k in ("version_number", "version_id", "quantity", "unit_price", "specification_name")} if initial else None),
                "current": ({k: current[k] for k in ("version_number", "version_id", "quantity", "unit_price", "specification_name")} if current else None),
            },
            "baseline": baseline_by_equipment.get(equipment_id),
            "orders": po_by_equipment.get(equipment_id, []),
            "deliveries": dl_by_equipment.get(equipment_id, []),
            "installed": inst_by_equipment.get(equipment_id, []),
            "changes": cr_changes,
            "unmatched_stages": [
                stage for stage, data in (
                    ("BASELINE", baseline_by_equipment.get(equipment_id)),
                    ("ORDERS", po_by_equipment.get(equipment_id, [])),
                    ("DELIVERIES", dl_by_equipment.get(equipment_id, [])),
                    ("INSTALLED", inst_by_equipment.get(equipment_id, [])),
                ) if not data
            ],
        })
    # Позиции закупки/поставки/монтажа БЕЗ связи со спецификацией — честный UNMATCHED
    # (никаких подстановок по названию/цене).
    orphans: list[dict] = []
    for equipment_id in sorted((set(po_by_equipment) | set(dl_by_equipment) | set(inst_by_equipment)) - set(items_by_equipment)):
        meta = equipment_names.get(equipment_id, {})
        orphans.append({
            "equipment_id": equipment_id,
            "name": meta.get("name"), "part_number": meta.get("part_number"),
            "match_basis": "UNMATCHED",
            "specification": None, "baseline": None,
            "orders": po_by_equipment.get(equipment_id, []),
            "deliveries": dl_by_equipment.get(equipment_id, []),
            "installed": inst_by_equipment.get(equipment_id, []),
            "changes": [],
        })
    return {
        "project_id": project_id,
        "baseline": ({"id": baseline.id, "version_number": baseline.version_number,
                      "status": baseline.status} if baseline else None),
        "lines": lines,
        "unmatched": orphans,
        "note": "Связи только по устойчивым идентификаторам (equipment_id). "
                "Позиции без доказанной связи помечены UNMATCHED; подстановка по "
                "названию/цене/сумме запрещена. requirements — исходные требования "
                "позиций спецификации по доказанной связи source_requirement_id; "
                "null = исходное требование не подтверждено.",
    }
