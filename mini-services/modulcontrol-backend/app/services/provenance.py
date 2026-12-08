"""Document Provenance Core (W9 W1, Addendum R2 §2–§3 — нормативная реализация).

Единственная точка изменения provenance/file_state document_versions —
record_transition(). Прямые UPDATE этих колонок вне сервиса запрещены
(контрактный тест T1 проверяет grep'ом; append-only audit_logs защищён
триггерами миграции e7f8a9b0c1d2).

Модель (R2 §2.1):
  provenance  — ORIGINAL | SYNTHETIC_DEMO | PLACEHOLDER_BACKFILL | UNKNOWN (NULL = UNKNOWN)
  file_state  — NOT_PROVIDED | NOT_VERIFIED | VERIFIED | FILE_MISSING | FILE_CORRUPTED
  file_expected — ВЫЧИСЛИМОЕ: file_state != NOT_PROVIDED (не колонка; R2 §2.1/D-A2(a))
  effective_classification — производный ярлык §2.3, никогда не единственный источник истины

Переходы (R2 §3.3/§3.4) — fail-closed: любой незаявленный переход отклоняется.

Аудит (R2 §3.1) — append-only audit_logs, action=PROVENANCE_TRANSITION, строгий
JSON-контракт old/new/basis/actor. UPDATE состояния + INSERT аудита — одна
транзакция (§3.6); ошибка записи аудита → полный rollback состояния (§3.7).
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import security_event
from app.models.documents import Document, DocumentVersion
from app.models.system import AuditLog

# --- Оси (R2 §2.1) -----------------------------------------------------------

PROVENANCE_ORIGINAL = "ORIGINAL"
PROVENANCE_SYNTHETIC_DEMO = "SYNTHETIC_DEMO"
PROVENANCE_PLACEHOLDER_BACKFILL = "PLACEHOLDER_BACKFILL"
PROVENANCE_UNKNOWN = "UNKNOWN"
PROVENANCE_VALUES = frozenset({
    PROVENANCE_ORIGINAL, PROVENANCE_SYNTHETIC_DEMO,
    PROVENANCE_PLACEHOLDER_BACKFILL, PROVENANCE_UNKNOWN,
})
# NULL хранится как NULL (UNKNOWN — производный ярлык NULL, R2 §2.1);
# в API/аудите NULL нормализуется к строке UNKNOWN.
NULL_PROVENANCE_LABEL = PROVENANCE_UNKNOWN

FILE_STATE_NOT_PROVIDED = "NOT_PROVIDED"
FILE_STATE_NOT_VERIFIED = "NOT_VERIFIED"
FILE_STATE_VERIFIED = "VERIFIED"
FILE_STATE_FILE_MISSING = "FILE_MISSING"
FILE_STATE_FILE_CORRUPTED = "FILE_CORRUPTED"
FILE_STATE_VALUES = frozenset({
    FILE_STATE_NOT_PROVIDED, FILE_STATE_NOT_VERIFIED, FILE_STATE_VERIFIED,
    FILE_STATE_FILE_MISSING, FILE_STATE_FILE_CORRUPTED,
})

VERIFIED_SOURCE_UPLOAD = "UPLOAD"
VERIFIED_SOURCE_DOWNLOAD = "DOWNLOAD"
VERIFIED_SOURCE_RECONCILIATION = "RECONCILIATION"
VERIFIED_SOURCE_ON_DEMAND = "ON_DEMAND"
VERIFIED_SOURCE_VALUES = frozenset({
    VERIFIED_SOURCE_UPLOAD, VERIFIED_SOURCE_DOWNLOAD,
    VERIFIED_SOURCE_RECONCILIATION, VERIFIED_SOURCE_ON_DEMAND,
})

# basis.kind (R2 §3.1) — закрытый набор оснований
BASIS_KINDS = frozenset({
    "SEED_DETECTION", "SHA_VERIFICATION", "RECONCILIATION", "UPLOAD_VERIFICATION",
    "OWNER_DECISION", "UNEXPECTED_FILE_DETECTED", "SHA_MISMATCH", "VERIFIED_LOST",
    "RECOVERY_VERIFIED",
})

AUDIT_ACTION = "PROVENANCE_TRANSITION"
AUDIT_ENTITY_TYPE = "DOCUMENT_VERSION"

# --- Граф переходов (R2 §3.3/§3.4; §2.4) -------------------------------------
# provenance: NULL(UNKNOWN) → {ORIGINAL, SYNTHETIC_DEMO, PLACEHOLDER_BACKFILL};
# конкретное → конкретное — ТОЛЬКО owner-remediation (OWNER_DECISION, явная
# отдельная авторизация); → UNKNOWN — запрещено всегда (перезапись истории).
_ALLOWED_PROVENANCE_INITIAL = frozenset({
    PROVENANCE_ORIGINAL, PROVENANCE_SYNTHETIC_DEMO, PROVENANCE_PLACEHOLDER_BACKFILL,
})

_ALLOWED_FILE_STATE: dict[str, frozenset[str]] = {
    FILE_STATE_NOT_VERIFIED: frozenset({FILE_STATE_VERIFIED, FILE_STATE_FILE_MISSING, FILE_STATE_FILE_CORRUPTED}),
    FILE_STATE_VERIFIED: frozenset({FILE_STATE_FILE_MISSING, FILE_STATE_FILE_CORRUPTED}),
    FILE_STATE_NOT_PROVIDED: frozenset({FILE_STATE_VERIFIED, FILE_STATE_FILE_CORRUPTED}),
    FILE_STATE_FILE_MISSING: frozenset({FILE_STATE_VERIFIED, FILE_STATE_FILE_CORRUPTED}),
    FILE_STATE_FILE_CORRUPTED: frozenset({FILE_STATE_VERIFIED, FILE_STATE_FILE_MISSING}),
}


class ProvenanceTransitionForbidden(Exception):
    """Fail-closed: незаявленный переход (R2 §3.4). code — машинно-читаемая причина."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class ProvenanceConcurrentModification(Exception):
    """Оптимистическая конкуренция (R2 §3.5.2): строка изменена параллельно —
    перечитать и пересчитать."""


def normalize_provenance(value: str | None) -> str:
    """NULL → UNKNOWN для API/аудита; в БД хранится NULL (R2 §2.1)."""
    return value if value in PROVENANCE_VALUES else NULL_PROVENANCE_LABEL


def file_expected(file_state: str | None) -> bool:
    """Вычислимое file_expected (R2 §2.1): файл предусматривался ⟺ state != NOT_PROVIDED."""
    return (file_state or FILE_STATE_NOT_VERIFIED) != FILE_STATE_NOT_PROVIDED


def effective_classification(provenance: str | None, file_state: str | None) -> str:
    """Производный ярлык (R2 §2.3, финальный маппинг):
    SYNTHETIC_DEMO → PLACEHOLDER_BACKFILL → FILE_CORRUPTED → FILE_MISSING →
    → NOT_PROVIDED → ORIGINAL(∧VERIFIED) → UNKNOWN."""
    prov = normalize_provenance(provenance)
    state = file_state or FILE_STATE_NOT_VERIFIED
    if prov == PROVENANCE_SYNTHETIC_DEMO:
        return PROVENANCE_SYNTHETIC_DEMO
    if prov == PROVENANCE_PLACEHOLDER_BACKFILL:
        return PROVENANCE_PLACEHOLDER_BACKFILL
    if state == FILE_STATE_FILE_CORRUPTED:
        return FILE_STATE_FILE_CORRUPTED
    if state == FILE_STATE_FILE_MISSING:
        return FILE_STATE_FILE_MISSING
    if state == FILE_STATE_NOT_PROVIDED:
        return FILE_STATE_NOT_PROVIDED
    if prov == PROVENANCE_ORIGINAL and state == FILE_STATE_VERIFIED:
        return PROVENANCE_ORIGINAL
    return NULL_PROVENANCE_LABEL


# --- record_transition (R2 §3, единственная точка записи) ---------------------

def _assert_transition_allowed(
    old_provenance: str | None, new_provenance: str | None,
    old_file_state: str, new_file_state: str, *,
    owner_decision: bool,
) -> None:
    """Fail-closed валидация перехода (R2 §3.4). Бросает ProvenanceTransitionForbidden."""
    old_label = normalize_provenance(old_provenance)
    new_label = normalize_provenance(new_provenance)
    # provenance-ось
    if old_provenance is None:
        # NULL → конкретное — уточнение; NULL → NULL бессмысленно (no-op раньше)
        if new_provenance is not None and new_provenance not in _ALLOWED_PROVENANCE_INITIAL:
            raise ProvenanceTransitionForbidden(
                "PROVENANCE_INITIAL_VALUE_FORBIDDEN",
                f"NULL-provenance может уточняться только в {sorted(_ALLOWED_PROVENANCE_INITIAL)}")
    else:
        if new_provenance is None or new_label == NULL_PROVENANCE_LABEL:
            raise ProvenanceTransitionForbidden(
                "PROVENANCE_TO_UNKNOWN_FORBIDDEN",
                "Переход конкретного provenance → UNKNOWN запрещён (перезапись истории)")
        if new_provenance != old_provenance and not owner_decision:
            raise ProvenanceTransitionForbidden(
                "PROVENANCE_CHANGE_FORBIDDEN",
                "Изменение между конкретными provenance — только owner-remediation "
                "(basis.kind=OWNER_DECISION + явная отдельная авторизация)")
    # file_state-ось
    if new_file_state not in FILE_STATE_VALUES:
        raise ProvenanceTransitionForbidden(
            "FILE_STATE_VALUE_INVALID", f"Неизвестное file_state: {new_file_state!r}")
    if new_file_state == old_file_state:
        return  # no-op по state не запрещается (skip выше)
    if old_file_state == FILE_STATE_NOT_PROVIDED and new_file_state == FILE_STATE_FILE_MISSING:
        raise ProvenanceTransitionForbidden(
            "NOT_PROVIDED_TO_FILE_MISSING_FORBIDDEN",
            "NOT_PROVIDED → FILE_MISSING запрещён (R2 §2.4: отсутствие байтов "
            "согласовано с NOT_PROVIDED)")
    allowed = _ALLOWED_FILE_STATE.get(old_file_state, frozenset())
    if new_file_state not in allowed:
        raise ProvenanceTransitionForbidden(
            "FILE_STATE_TRANSITION_FORBIDDEN",
            f"Переход file_state {old_file_state} → {new_file_state} не разрешён "
            f"(разрешено: {sorted(allowed)})")


def _event_payload(
    version: DocumentVersion,
    new_provenance: str | None, new_file_state: str, *,
    basis_kind: str, basis_summary: str, evidence_refs: list[Any],
    actor_type: str, actor_user_id: str | None,
    verified_sha256: str | None, verified_source: str | None, verified_at: datetime | None,
    provenance_basis: dict | None,
) -> dict:
    """Строгий JSON-контракт события (R2 §3.1)."""
    if basis_kind not in BASIS_KINDS:
        raise ValueError(f"basis.kind вне закрытого набора R2: {basis_kind!r}")
    return {
        "old": {
            "provenance": normalize_provenance(version.provenance),
            "file_state": version.file_state,
            "verified_source": version.verified_source,
            "verified_sha256": version.verified_sha256,
        },
        "new": {
            "provenance": normalize_provenance(new_provenance),
            "file_state": new_file_state,
            "verified_source": verified_source,
            "verified_sha256": verified_sha256,
            "basis": {
                "kind": basis_kind,
                "summary": basis_summary,
                "evidence_refs": evidence_refs,
            },
            "actor": {"type": actor_type, "user_id": actor_user_id},
        },
        "provenance_basis": provenance_basis,
    }


async def record_transition(
    session: AsyncSession,
    *,
    version: DocumentVersion,
    new_provenance: str | None,
    new_file_state: str,
    basis_kind: str,
    basis_summary: str,
    evidence_refs: list[Any] | None = None,
    actor_type: str = "SYSTEM",
    actor_user_id: str | None = None,
    verified_sha256: str | None = None,
    verified_source: str | None = None,
    verified_at: datetime | None = None,
    provenance_basis: dict | None = None,
    source: str | None = None,
    owner_decision: bool = False,
    request_id: str | None = None,
) -> dict:
    """Единственная точка изменения provenance/file_state (R2 §3.2–§3.7).

    Контракт:
      - fail-closed валидация перехода (§3.4) ДО любых записей;
      - no-op skip: целевое состояние == текущее → событие НЕ пишется (§3.5.1),
        возвращается {"transitioned": False, ...};
      - UPDATE + INSERT audit_logs — ОДНА транзакция (§3.6); commit выполняет
        ВЫЗЫВАЮЩИЙ (сервис не отнимает управление транзакцией у операции);
      - оптимистическая конкуренция (§3.5.2): UPDATE ... WHERE id AND
        file_state=:old AND provenance IS NOT DISTINCT FROM :old; rowcount=0 →
        ProvenanceConcurrentModification (перечитать/пересчитать);
      - ошибка записи аудита поднимает исключение → вызывающий откатывает
        транзакцию целиком: состояние не меняется (§3.7);
      - organization_id аудит-строки = org СУЩНОСТИ (§3.10), не из запроса.

    verified_* фиксируются только вместе с VERIFIED-исходом; при деградации
    (FILE_MISSING/FILE_CORRUPTED) проверочные поля очищаются/заменяются
    фактическими (verified_sha256 = фактический SHA при несоответствии).
    """
    # R2 §3.5.2: переход валидируется по АКТУАЛЬНОМУ состоянию строки. Если
    # объект устарел (expired после commit/rollback в этой сессии) — перечитываем
    # асинхронно (sync-доступ к expired-атрибутам в async-контексте невозможен).
    if sa_inspect(version).expired:
        await session.refresh(version)
    old_file_state = version.file_state or FILE_STATE_NOT_VERIFIED
    _assert_transition_allowed(
        version.provenance, new_provenance, old_file_state, new_file_state,
        owner_decision=owner_decision)

    # no-op skip (§3.5.1): и provenance, и state не меняются
    same_prov = (new_provenance or None) == (version.provenance or None)
    same_state = new_file_state == old_file_state
    if same_prov and same_state:
        return {"transitioned": False, "version_id": version.id,
                "provenance": version.provenance, "file_state": version.file_state,
                "effective_classification": effective_classification(
                    version.provenance, version.file_state)}

    old_snapshot = _event_payload(
        version, new_provenance, new_file_state,
        basis_kind=basis_kind, basis_summary=basis_summary,
        evidence_refs=evidence_refs or [], actor_type=actor_type,
        actor_user_id=actor_user_id, verified_sha256=verified_sha256,
        verified_source=verified_source, verified_at=verified_at,
        provenance_basis=provenance_basis)

    # проверочные поля: VERIFIED — фиксируем сверку; FILE_MISSING — сверка не существует;
    # FILE_CORRUPTED — фактический SHA ≠ заявленному сохраняется как свидетельство.
    if new_file_state == FILE_STATE_VERIFIED:
        v_sha = verified_sha256 if verified_sha256 is not None else version.sha256
        v_source = verified_source or VERIFIED_SOURCE_RECONCILIATION
        v_at = verified_at
    else:
        v_sha = verified_sha256
        v_source = verified_source
        v_at = verified_at

    # Оптимистическая конкуренция (§3.5.2): условие по старому состоянию
    result = await session.execute(
        update(DocumentVersion)
        .where(
            DocumentVersion.id == version.id,
            DocumentVersion.file_state == old_file_state,
            DocumentVersion.provenance.is_(None) if version.provenance is None
            else DocumentVersion.provenance == version.provenance,
        )
        .values(
            provenance=new_provenance,
            file_state=new_file_state,
            verified_sha256=v_sha,
            verified_source=v_source,
            verified_at=v_at,
            provenance_basis=provenance_basis,
        ))
    if result.rowcount == 0:
        await session.rollback()
        raise ProvenanceConcurrentModification(
            f"document_versions row {version.id} изменён параллельно — "
            "перечитать и пересчитать (R2 §3.5.2)")

    # Синхронизируем ORM-объект с фактическим состоянием строки
    version.provenance = new_provenance
    version.file_state = new_file_state
    version.verified_sha256 = v_sha
    version.verified_source = v_source
    version.verified_at = v_at
    version.provenance_basis = provenance_basis

    # INSERT аудита — та же транзакция (§3.6); organization_id из сущности (§3.10)
    new_block = old_snapshot["new"]
    session.add(AuditLog(
        organization_id=version.organization_id,
        user_id=actor_user_id,
        actor_type=actor_type,
        entity_type=AUDIT_ENTITY_TYPE,
        entity_id=version.id,
        action=AUDIT_ACTION,
        old_value=old_snapshot["old"],
        new_value=new_block,
        source=source,
        request_id=request_id,
    ))
    return {"transitioned": True, "version_id": version.id,
            "provenance": new_provenance, "file_state": new_file_state,
            "effective_classification": effective_classification(
                new_provenance, new_file_state),
            "event": old_snapshot}


async def record_integrity_violation(
    session: AsyncSession, *, version: DocumentVersion,
    expected_sha256: str | None, actual_sha256: str, actual_size: int | None,
    context: str, ip_address: str | None = None,
) -> None:
    """security_event FILE_INTEGRITY_VIOLATION (R2 §2.2 случай B/E; W2).
    Пишется в той же транзакции, что и переход в FILE_CORRUPTED."""
    await security_event(
        session, event_type="FILE_INTEGRITY_VIOLATION",
        details={
            "document_version_id": version.id, "storage_key": (version.storage_key or "")[:256],
            "expected_sha256": expected_sha256, "actual_sha256": actual_sha256,
            "expected_size": version.file_size, "actual_size": actual_size,
            "context": context,
        },
        organization_id=version.organization_id, ip_address=ip_address)


# --- classify_version_provenance (R2 §2.2 матрица A–F; W2) --------------------

SEED_STORAGE_PREFIX = "seed/"
_KNOWN_INGESTION_SOURCES = frozenset({"UPLOAD", "EMAIL", "IMPORT", "API", "INTEGRATION"})


class PhysicalCheck:
    """Результат физической сверки версии (выполняет storage-слой W2)."""

    def __init__(self, *, present: bool, actual_sha256: str | None = None,
                 actual_size: int | None = None, note: str = ""):
        self.present = present
        self.actual_sha256 = actual_sha256
        self.actual_size = actual_size
        self.note = note


def classify_version_provenance(
    version: DocumentVersion, document: Document | None, physical: PhysicalCheck,
) -> dict:
    """Детерминированная классификация версии (R2 §2.2, случаи A–F).

    НЕ пишет в БД — возвращает предложение классификации (provenance, file_state,
    basis, verified_*). Запись выполняет ТОЛЬКО record_transition().

    Правила:
      - seed-версии (storage_key seed/*): SYNTHETIC_DEMO. Заглушка присутствует →
        FILE_CORRUPTED относительно оригинального документа (случай B; SHA заглушки —
        forensic-свидетельство в basis, НЕ в verified_sha256); заглушки нет →
        NOT_PROVIDED (случай A).
      - прочие: физика есть и SHA+размер совпадают → VERIFIED; происхождение
        доказуемо источником регистрации документа → ORIGINAL, иначе UNKNOWN (F);
        файла нет → FILE_MISSING (C); SHA/размер не совпадают → FILE_CORRUPTED (E).
    """
    prov = version.provenance
    state = version.file_state or FILE_STATE_NOT_VERIFIED
    declared_sha = version.sha256
    declared_size = version.file_size
    is_seed = (version.storage_key or "").startswith(SEED_STORAGE_PREFIX)
    doc_source = (document.source if document is not None else None) or ""
    origin_channel = doc_source.strip().upper() in _KNOWN_INGESTION_SOURCES

    if is_seed:
        if physical.present:
            return {
                "provenance": PROVENANCE_SYNTHETIC_DEMO, "file_state": FILE_STATE_FILE_CORRUPTED,
                "basis_kind": "SEED_DETECTION",
                "basis_summary": (
                    "Seed-версия: физически обнаружена 638-байтная заглушка; sha256 в БД "
                    "вычислен от имени файла (известный дефект seed); физические байты — "
                    "forensic-свидетельство, оригинальный документ не предоставлен"),
                "evidence_refs": [
                    {"kind": "PHYSICAL_STUB_SHA256", "value": physical.actual_sha256},
                    {"kind": "PHYSICAL_STUB_SIZE", "value": physical.actual_size},
                    {"kind": "DECLARED_SHA256_FILE_NAME_HASH", "value": declared_sha},
                ],
                "verified_sha256": None, "verified_source": None, "verified_at": None,
                "provenance_basis": {
                    "kind": "SEED_DETECTION",
                    "summary": "SYNTHETIC_DEMO + физическая заглушка (R2 §2.2 случай B)",
                    "physical_stub_sha256": physical.actual_sha256,
                    "physical_stub_size": physical.actual_size,
                    "declared_sha256_is_filename_hash": True,
                },
            }
        return {
            "provenance": PROVENANCE_SYNTHETIC_DEMO, "file_state": FILE_STATE_NOT_PROVIDED,
            "basis_kind": "SEED_DETECTION",
            "basis_summary": "Seed-версия: файл не предусматривался при создании (R2 §2.2 случай A)",
            "evidence_refs": [{"kind": "SEED_STORAGE_KEY", "value": version.storage_key}],
            "verified_sha256": None, "verified_source": None, "verified_at": None,
            "provenance_basis": {
                "kind": "SEED_DETECTION",
                "summary": "SYNTHETIC_DEMO, файл не предусматривался (R2 §2.2 случай A)",
                "declared_sha256_is_filename_hash": True,
            },
        }

    # обычные версии
    if not physical.present:
        return {
            "provenance": (PROVENANCE_ORIGINAL if origin_channel else PROVENANCE_UNKNOWN),
            "file_state": FILE_STATE_FILE_MISSING,
            "basis_kind": "VERIFIED_LOST" if state == FILE_STATE_VERIFIED else "RECONCILIATION",
            "basis_summary": (
                f"Физический файл отсутствует в storage ({physical.note or 'путь не найден'})"),
            "evidence_refs": [{"kind": "STORAGE_KEY", "value": version.storage_key}],
            "verified_sha256": None, "verified_source": None, "verified_at": None,
            "provenance_basis": {
                "kind": "RECONCILIATION", "summary": "FILE_MISSING при сверке",
                "origin_channel": doc_source.strip().upper() or None,
            },
        }
    sha_ok = (declared_sha is not None and physical.actual_sha256 == declared_sha)
    size_ok = (declared_size is None or physical.actual_size == declared_size)
    if sha_ok and size_ok:
        return {
            "provenance": (PROVENANCE_ORIGINAL if origin_channel else PROVENANCE_UNKNOWN),
            "file_state": FILE_STATE_VERIFIED,
            "basis_kind": "RECONCILIATION",
            "basis_summary": (
                "Физическая сверка: SHA-256 и размер совпадают с заявленными; "
                f"происхождение — канал регистрации документа {doc_source.strip().upper() or 'n/a'}"
                + ("" if origin_channel else " (недостаточно для ORIGINAL → UNKNOWN)")),
            "evidence_refs": [
                {"kind": "ACTUAL_SHA256", "value": physical.actual_sha256},
                {"kind": "ACTUAL_SIZE", "value": physical.actual_size},
            ],
            "verified_sha256": physical.actual_sha256,
            "verified_source": VERIFIED_SOURCE_RECONCILIATION,
            "verified_at": None,  # проставит record_transition вызывающий (момент записи)
            "provenance_basis": {
                "kind": "RECONCILIATION", "summary": "SHA+size match при сверке",
                "origin_channel": doc_source.strip().upper() or None,
            },
        }
    return {
        "provenance": (PROVENANCE_ORIGINAL if origin_channel else PROVENANCE_UNKNOWN),
        "file_state": FILE_STATE_FILE_CORRUPTED,
        "basis_kind": "SHA_MISMATCH",
        "basis_summary": (
            f"Физическая сверка не пройдена: sha_ok={sha_ok}, size_ok={size_ok}; "
            "фактические байты не соответствуют заявленным"),
        "evidence_refs": [
            {"kind": "EXPECTED_SHA256", "value": declared_sha},
            {"kind": "ACTUAL_SHA256", "value": physical.actual_sha256},
            {"kind": "EXPECTED_SIZE", "value": declared_size},
            {"kind": "ACTUAL_SIZE", "value": physical.actual_size},
        ],
        "verified_sha256": physical.actual_sha256,
        "verified_source": VERIFIED_SOURCE_RECONCILIATION,
        "verified_at": None,
        "provenance_basis": {
            "kind": "SHA_MISMATCH", "summary": "Физические байты ≠ заявленным",
            "sha_ok": sha_ok, "size_ok": size_ok,
        },
    }


# --- Чтение истории/сводки (R2 §3.10 tenant isolation) ------------------------

async def provenance_history(
    session: AsyncSession, *, organization_id: str, version_ids: list[str],
) -> list[dict]:
    """История provenance версий документа (append-only audit_logs).

    Выборка строго по organization_id СУЩНОСТИ (§3.10): события чужой org
    невидимы даже при ошибке вызова. Сортировка — порядок создания событий."""
    if not version_ids:
        return []
    rows = (await session.execute(
        select(AuditLog)
        .where(
            AuditLog.organization_id == organization_id,
            AuditLog.entity_type == AUDIT_ENTITY_TYPE,
            AuditLog.entity_id.in_(version_ids),
            AuditLog.action == AUDIT_ACTION,
        )
        .order_by(AuditLog.created_at.asc(), AuditLog.id.asc()))).scalars().all()
    return [{
        "id": r.id, "version_id": r.entity_id, "action": r.action,
        "old_value": r.old_value, "new_value": r.new_value,
        "actor_type": r.actor_type, "user_id": r.user_id, "source": r.source,
        "request_id": r.request_id, "created_at": r.created_at.isoformat() if r.created_at else None,
    } for r in rows]


async def provenance_summary(
    session: AsyncSession, *, organization_id: str,
) -> dict:
    """Организационная сводка provenance (GET /documents/provenance-summary).

    Counts: (a) по effective_classification; (b) матрица provenance × file_state.
    Tenant isolation — фильтр по organization_id версий."""
    rows = (await session.execute(
        select(DocumentVersion)
        .where(DocumentVersion.organization_id == organization_id))).scalars().all()
    by_effective: dict[str, int] = {}
    matrix: dict[str, dict[str, int]] = {}
    file_expected_count = 0
    for v in rows:
        eff = effective_classification(v.provenance, v.file_state)
        by_effective[eff] = by_effective.get(eff, 0) + 1
        prov_label = normalize_provenance(v.provenance)
        matrix.setdefault(prov_label, {})
        matrix[prov_label][v.file_state] = matrix[prov_label].get(v.file_state, 0) + 1
        if file_expected(v.file_state):
            file_expected_count += 1
    return {
        "organization_id": organization_id,
        "total_versions": len(rows),
        "by_effective_classification": dict(sorted(by_effective.items())),
        "by_provenance_x_file_state": matrix,
        "file_expected": file_expected_count,
    }


def new_transition_request_id() -> str:
    """request_id/idempotency-маркер события (R2 §3.1: idempotency key события —
    производная от (version_id, old_state, new_state, basis); дубли предотвращаются
    no-op skip §3.5.1; UUID связывает событие с запросом."""
    return uuid.uuid4().hex
