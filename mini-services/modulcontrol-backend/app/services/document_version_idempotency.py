"""Domain-идемпотентность загрузки версий документа (REBUILD W2-12D Этап A; RECREATED
на базе подтверждённого W2-12B 4e5d738).

Постановка (§4.1-§4.3):
- опциональный заголовок Idempotency-Key; один ключ на одну логическую операцию;
- тот же ключ + то же содержимое → та же версия, без нового файла;
- тот же ключ + другое содержимое → 409 с машинно-читаемым кодом;
- новый ключ → новая намеренная версия, даже если байты совпадают;
- legacy без ключа — прежний контракт, идемпотентность не заявляется;
- область уникальности: организация + документ (запись не может выдать
  результат другого документа/организации);
- конкурентные запросы не создают две версии одной операции;
- компенсация storage идемпотентна, ошибки удаления не замалчиваются.

Механика: запись DocumentVersionIdempotency создаётся В ОДНОЙ транзакции с
версией; уникальность (organization_id, document_id, key_hash) защищает
от гонки вставки. Проигравший конкурент откатывается, перечитывает победителя
и переигрывает его результат (или получает 409, если контент разный).

Этот путь исключён из generic IdempotencyMiddleware (app/core/idempotency.py):
generic-middleware переигрывает сохранённый ответ без сверки содержимого и
привязывает ключ к строке Authorization (нестабильно между токенами).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import SessionLocal
from app.core.errors import AppError
from app.core.db_errors import is_unique_violation
from app.models.documents import Document, DocumentVersion, DocumentVersionIdempotency
from app.services.storage import get_storage, sha256_hex

logger = logging.getLogger("modulcontrol.document_version_idempotency")

# Ограничения ключа (постановка §4.1: опциональный, непустой, разумной длины)
KEY_MAX_LEN = 128
# Повторные перечитывания записи победителя после проигранной гонки вставки
_RACE_REREAD_ATTEMPTS = 4
_RACE_REREAD_DELAY_S = 0.2

_VERSION_NUMBER_COLUMNS = ("document_id", "version_number")


class IdempotencyKeyInvalid(AppError):
    """Заголовок Idempotency-Key присутствует, но пуст/некорректен (постановка §4.1)."""
    status_code, code = 422, "IDEMPOTENCY_KEY_INVALID"


class IdempotencyKeyReused(AppError):
    """Тот же ключ с ДРУГИМ содержимым — одна операция на ключ (409, машинно-читаемо)."""
    status_code, code = 409, "IDEMPOTENCY_KEY_CONFLICT"


class IdempotencyRequestInProgress(AppError):
    """Конкурентный запрос с тем же ключом ещё выполняется — повторить позже (409, retryable)."""
    status_code, code = 409, "IDEMPOTENCY_REQUEST_IN_PROGRESS"


class VersionNumberConflict(AppError):
    """Конфликт нумерации версий при гонке (UNIQUE document_id+version_number) — 409."""
    status_code, code = 409, "VERSION_NUMBER_CONFLICT"


class VersionUploadFailed(AppError):
    """Сбой создания версии после записи файла — компенсация выполнена/зафиксирована."""
    status_code, code = 500, "VERSION_UPLOAD_FAILED"


@dataclass
class UploadVersionResult:
    """Результат загрузки: версия, признак переигрывания, ключ файла для компенсации."""
    version: DocumentVersion
    replayed: bool
    storage_key: str | None = None


def _key_hash(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def normalize_key(idempotency_key: str | None) -> str | None:
    """None/отсутствие → None (legacy). Пустой после strip → ошибка 422.
    Слишком длинный → ошибка 422. Иначе — stripped ключ."""
    if idempotency_key is None:
        return None
    key = idempotency_key.strip()
    if not key:
        raise IdempotencyKeyInvalid("Idempotency-Key пуст — передайте непустой ключ или не передавайте заголовок")
    if len(key) > KEY_MAX_LEN:
        raise IdempotencyKeyInvalid(f"Idempotency-Key длиннее {KEY_MAX_LEN} символов")
    return key


async def _find_record(session: AsyncSession, document: Document, kh: str) -> DocumentVersionIdempotency | None:
    """Поиск записи СТРОГО в своей области: организация + документ + ключ."""
    return (await session.execute(
        select(DocumentVersionIdempotency).where(
            DocumentVersionIdempotency.organization_id == document.organization_id,
            DocumentVersionIdempotency.document_id == document.id,
            DocumentVersionIdempotency.key_hash == kh,
        ))).scalars().first()


async def _resolve_version(session: AsyncSession, document: Document,
                           record: DocumentVersionIdempotency) -> DocumentVersion | None:
    """Версия записи с защитой в глубину: даже повреждённая запись не может
    выдать версию другого документа или организации (постановка §4.1)."""
    if not record.version_id:
        return None
    return (await session.execute(
        select(DocumentVersion).where(
            DocumentVersion.id == record.version_id,
            DocumentVersion.document_id == document.id,
            DocumentVersion.organization_id == document.organization_id,
        ))).scalars().first()


async def compensate_orphan_storage(storage_key: str | None) -> str | None:
    """Компенсация storage (постановка §4.3): удаляет файл, на который НЕ ссылается
    ни одна строка document_versions. Идемпотентна (повторный вызов безопасен).
    Возвращает None при успехе/отсутствии файла/живой ссылке или ТЕКСТ ОШИБКИ,
    если удаление не удалось — вызывающий обязан включить её в отчёт/лог
    (ошибки удаления не замалчиваются)."""
    if not storage_key:
        return None
    try:
        async with SessionLocal() as probe:
            live = (await probe.execute(
                select(DocumentVersion.id).where(
                    DocumentVersion.storage_key == storage_key))).first()
        if live is not None:
            # на файл есть живая ссылка — НЕ компенсируем (защита действующих версий)
            logger.info("storage_compensation_skipped_live_reference",
                        extra={"props": {"storage_key": storage_key[:128]}})
            return None
        await get_storage().delete(storage_key)
        logger.warning("storage_compensation_deleted",
                       extra={"props": {"storage_key": storage_key[:128]}})
        return None
    except Exception as exc:  # noqa: BLE001 — ошибка компенсации возвращается, не глотается
        logger.exception("storage_compensation_failed",
                         extra={"props": {"storage_key": storage_key[:128]}})
        return f"{type(exc).__name__}: {exc}"


async def _replay_or_none(session: AsyncSession, document: Document,
                          record: DocumentVersionIdempotency, content_sha: str) -> UploadVersionResult | None:
    """Переигрывание существующей записи: None — запись не пригодна для переигрывания."""
    if record.content_sha256 != content_sha:
        raise IdempotencyKeyReused(
            "Idempotency-Key уже использован для этого документа с другим содержимым",
            details={
                "expected_content_sha256": record.content_sha256,
                "received_content_sha256": content_sha,
                "scope": "organization_id+document_id+key",
            })
    version = await _resolve_version(session, document, record)
    if version is None:
        return None  # запись без версии: попытка не завершилась коммитом — повтор безопасен
    return UploadVersionResult(version=version, replayed=True, storage_key=version.storage_key)


async def _create_version_with_classification(
    session: AsyncSession, *, document: Document, uploaded_by: str | None,
    file_name: str, data: bytes,
) -> UploadVersionResult:
    """Создание версии + классификация конфликтов БД + компенсация storage.

    - UNIQUE (document_id, version_number) → 409 VERSION_NUMBER_CONFLICT
      (классификация по коду драйвера/структуре, не по имени индекса);
    - прочий сбой после записи файла → rollback + компенсация файла
      (идемпотентно; ошибка компенсации — в details, не замалчивается);
    - прочий IntegrityError НЕ превращается в 409 (постановка §4.2).
    """
    from app.services.document_service import create_document_version

    try:
        version = await create_document_version(
            session, document=document, uploaded_by=uploaded_by,
            file_name=file_name, data=data)
    except AppError:
        # доменные ошибки валидации (422 ValidationFailed и др.) — прежний
        # контракт: откат без превращения в 500 (регрессия найдена тестом c9r1)
        await session.rollback()
        raise
    except IntegrityError as exc:
        await session.rollback()
        if is_unique_violation(exc, table="document_versions",
                               columns=_VERSION_NUMBER_COLUMNS):
            raise VersionNumberConflict(
                "Конфликт нумерации версий (параллельная загрузка) — повторите запрос") from exc
        raise
    except Exception as exc:  # noqa: BLE001 — сбой сохранения/аудита/события/job
        await session.rollback()
        saved_key = getattr(exc, "storage_recovery_key", None)
        compensation_error = await compensate_orphan_storage(saved_key) if saved_key else None
        raise VersionUploadFailed(
            "Не удалось сохранить версию документа; состояние согласовано "
            "(компенсация storage выполнена)",
            details={"compensation_error": compensation_error}) from exc
    return UploadVersionResult(version=version, replayed=False, storage_key=version.storage_key)


async def verify_version_committed(organization_id: str, document_id: str,
                                   version_id: str) -> bool | None:
    """Проверка в НОВОЙ сессии: версия существует? (для классификации исхода
    COMMIT — Этап B/F1-1). True — коммит применился; False — строки нет;
    None — проверить не удалось (БД недоступна: отсутствие строки при
    недоступности проверки доказательством не является)."""
    if not version_id:
        return False
    try:
        async with SessionLocal() as probe:
            row = (await probe.execute(
                select(DocumentVersion.id).where(
                    DocumentVersion.id == version_id,
                    DocumentVersion.document_id == document_id,
                    DocumentVersion.organization_id == organization_id,
                ))).first()
            return row is not None
    except Exception:  # noqa: BLE001 — БД недоступна: исход не установить
        logger.warning("version_commit_verification_unavailable",
                       extra={"props": {"version_id": version_id}})
        return None


async def upload_version_idempotent(
    session: AsyncSession, *, document: Document, uploaded_by: str | None,
    file_name: str, data: bytes, idempotency_key: str | None,
) -> UploadVersionResult:
    """Точка входа: идемпотентная загрузка версии (ключ опционален).

    Возвращает UploadVersionResult; для legacy (без ключа) — replayed=False,
    прежний контракт «каждый POST — новое действие» сохранён.
    """
    key = normalize_key(idempotency_key)
    if key is None:  # legacy-контракт без ключа
        return await _create_version_with_classification(
            session, document=document, uploaded_by=uploaded_by,
            file_name=file_name, data=data)

    kh = _key_hash(key)
    content_sha = sha256_hex(data)

    existing = await _find_record(session, document, kh)
    if existing is not None:
        replay = await _replay_or_none(session, document, existing, content_sha)
        if replay is not None:
            return replay
        # запись есть, версии нет: транзакция попытки не завершилась коммитом
        # (нет ни версии, ни файла-зависимостей) — начинаем заново атомарно
        await session.delete(existing)
        await session.flush()

    record = DocumentVersionIdempotency(
        organization_id=document.organization_id, document_id=document.id,
        key_hash=kh, content_sha256=content_sha, file_name=file_name or "document",
    )
    session.add(record)
    try:
        await session.flush()
    except IntegrityError:
        # проиграли гонку вставки — победитель уже создаёт версию (постановка §4.1)
        await session.rollback()
        for _ in range(_RACE_REREAD_ATTEMPTS):
            await asyncio.sleep(_RACE_REREAD_DELAY_S)
            winner = await _find_record(session, document, kh)
            if winner is not None:
                replay = await _replay_or_none(session, document, winner, content_sha)
                if replay is not None:
                    return replay
                # запись победителя видима, но версии ещё нет — не должно происходить
                # (атомарный коммит); короткое ожидание и перечитывание
                continue
        raise IdempotencyRequestInProgress(
            "Запрос с этим Idempotency-Key ещё выполняется — повторите тот же запрос",
            details={"retryable": True, "scope": "organization_id+document_id+key"})

    result = await _create_version_with_classification(
        session, document=document, uploaded_by=uploaded_by,
        file_name=file_name, data=data)
    # связь запись→версия ДО коммита: атомарность «запись+версия» (постановка §4.1)
    record.version_id = result.version.id
    return result
