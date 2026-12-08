"""Document Intelligence: pipeline загрузки и обработки документов (ТЗ 8 ч.1, 5.26-5.28, 14.51-14.52).

UPLOAD → VALIDATE → SAVE → CLASSIFY → OCR/TEXT → EXTRACT → VALIDATE → MATCH → EVIDENCE → INDEX → READY
Каждый этап имеет отдельный статус (ТЗ 5.27).
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
from datetime import datetime
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit, events, jobs
from app.core.config import settings
from app.core.errors import DocumentProcessingError, ValidationFailed
from app.core.db import utcnow
from app.models.documents import Document, DocumentChunk, DocumentLink, DocumentPage, DocumentVersion
from app.services.storage import get_storage, guess_mime, sha256_hex
from app.services import antivirus  # W17 Block E (R-03-043): AV-конвейер

ALLOWED_MIME_PREFIXES = ("application/pdf", "application/vnd.openxmlformats", "application/vnd.ms-excel",
                         "application/msword", "text/", "image/", "application/json", "application/xml",
                         "application/zip", "message/rfc822")

# P1-7: магические байты — контент должен соответствовать заявленному формату
# (имя файла/Content-Type от клиента не доверие, ТЗ 8.48, 13.27-13.28)
_MAGIC_SIGNATURES: tuple[tuple[str, bytes], ...] = (
    (".pdf", b"%PDF-"),
    (".png", b"\x89PNG\r\n\x1a\n"),
    (".jpg", b"\xff\xd8\xff"),
    (".jpeg", b"\xff\xd8\xff"),
    (".gif", b"GIF8"),
    (".zip", b"PK\x03\x04"),
    (".docx", b"PK\x03\x04"),  # OOXML = zip-контейнер
    (".xlsx", b"PK\x03\x04"),
    (".doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),  # W15-F: OLE2 (legacy doc/xls)
    (".xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),
    (".eml", None),  # текстовый формат — магии нет
)


def validate_upload(file_name: str, data: bytes) -> str:
    """Валидация: размер, расширение, MIME, магические байты (P1-7).
    Не доверяем имени/Content-Type (ТЗ 8.48, 13.27-13.28)."""
    if len(data) > settings.upload_max_bytes:
        raise ValidationFailed(f"Файл слишком большой (максимум {settings.upload_max_bytes // (1024 * 1024)} МБ)")
    ext = ("." + file_name.rsplit(".", 1)[-1].lower()) if "." in file_name else ""
    if ext and ext not in settings.allowed_extensions:
        raise ValidationFailed(f"Неподдерживаемый формат файла: {ext}")
    mime = guess_mime(file_name)
    if mime and not mime.startswith(ALLOWED_MIME_PREFIXES):
        raise ValidationFailed(f"Неподдерживаемый тип содержимого: {mime}")
    # P1-7: исполняемый контент запрещён всегда (вне зависимости от расширения)
    if data[:2] == b"MZ" or data[:4] == b"\x7fELF":
        raise ValidationFailed("Загружен исполняемый файл — запрещено")
    # Контент должен соответствовать заявленному формату (когда формат имеет магию)
    if ext:
        expected = next((sig for name, sig in _MAGIC_SIGNATURES if name == ext and sig is not None), None)
        if expected is not None and not data.startswith(expected):
            raise ValidationFailed(
                f"Содержимое не соответствует заявленному формату {ext} "
                "(проверка магических байтов)")
    # W15-F (R-08-043, ТЗ 8.48): MIME ПО СОДЕРЖИМОМУ — sniff-таблица не доверяет
    # ни расширению, ни Content-Type клиента; распознанные бинарные форматы
    # обязаны совпадать с расширением, опасные форматы запрещены всегда.
    sniffed = sniff_mime(data)
    if sniffed in _SNIFF_FORBIDDEN:
        raise ValidationFailed(f"Содержимое файла распознано как {sniffed} — запрещено")
    if sniffed is not None and sniffed != "text/plain":
        allowed_ext = _SNIFF_ALLOWED_EXT.get(sniffed)
        if not ext or allowed_ext is None or ext not in allowed_ext:
            raise ValidationFailed(
                f"Содержимое файла ({sniffed}) не соответствует формату "
                f"{ext or '(без расширения)'} (проверка MIME по содержимому)")
    elif sniffed == "text/plain" and ext in _BINARY_EXTS:
        raise ValidationFailed(
            f"Содержимое файла (текст) не соответствует формату {ext} "
            "(проверка MIME по содержимому)")
    return mime


# W15-F (R-08-043): sniff-семейства → допустимые расширения; опасные форматы —
# вне whitelist всегда (исполняемые/упакованные контейнеры не принимаются)
_SNIFF_ALLOWED_EXT: dict[str, set[str]] = {
    "application/pdf": {".pdf"},
    "image/png": {".png"},
    "image/jpeg": {".jpg", ".jpeg"},
    "image/gif": {".gif"},
    "application/zip": {".zip", ".docx", ".xlsx"},  # zip-контейнер
    "application/vnd.openxmlformats-officedocument": {".docx", ".xlsx"},  # OOXML
    "application/msword": {".doc", ".xls"},  # OLE2 (legacy office)
    "text/plain": {".txt", ".csv", ".json", ".xml", ".eml"},
}
_SNIFF_FORBIDDEN = {"application/x-msdownload", "application/x-elf", "application/gzip"}
_BINARY_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".zip", ".docx", ".xlsx", ".doc", ".xls"}


def sniff_mime(data: bytes) -> str | None:
    """MIME по содержимому — минимальная таблица магических байтов (ТЗ 8.48, R-08-043):
    pdf/zip/png/jpeg/gif/office (OOXML через zip+[Content_Types].xml, OLE2), плюс
    явные опасные форматы (MZ/ELF/gzip). Имя файла и Content-Type НЕ используются.
    None — формат не распознан (текст/неизвестно); решение принимает validate_upload."""
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:2] == b"MZ":
        return "application/x-msdownload"
    if data[:4] == b"\x7fELF":
        return "application/x-elf"
    if data.startswith(b"\x1f\x8b"):
        return "application/gzip"
    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "application/msword"  # OLE2-контейнер (legacy .doc/.xls)
    if data.startswith(b"PK\x03\x04"):
        try:
            import zipfile

            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                if "[Content_Types].xml" in set(zf.namelist()):
                    return "application/vnd.openxmlformats-officedocument"  # OOXML
        except Exception:  # noqa: BLE001 — битый zip распознаём как обычный zip
            pass
        return "application/zip"
    try:
        data[:4096].decode("utf-8")
        return "text/plain"
    except UnicodeDecodeError:
        return None


async def _record_upload_provenance(session, version, data: bytes, uploaded_by: str | None) -> None:
    """W17-FINAL S5 (§9): фиксация provenance ОРИГИНАЛЬНОЙ загрузки.

    Единственная точка изменения — provenance.record_transition (контрактный
    тест T1 запрещает прямые UPDATE этих колонок). Переход NULL→ORIGINAL —
    разрешённое _ALLOWED_PROVENANCE_INITIAL уточнение; NOT_VERIFIED→VERIFIED —
    штатный верифицированный переход (verified_source=UPLOAD). Ошибка перехода
    НЕ глушится: fail-closed (загрузка без доказанного происхождения недопустима).
    """
    from app.core.db import utcnow
    from app.services.provenance import (
        FILE_STATE_VERIFIED,
        PROVENANCE_ORIGINAL,
        VERIFIED_SOURCE_UPLOAD,
        record_transition,
    )

    await record_transition(
        session, version=version, new_provenance=PROVENANCE_ORIGINAL,
        new_file_state=FILE_STATE_VERIFIED,
        basis_kind="SHA_VERIFICATION",
        basis_summary="Upload: байты записаны в storage, SHA-256 вычислен при записи",
        evidence_refs=[version.storage_key],
        actor_type="SYSTEM" if not uploaded_by else "USER",
        actor_user_id=uploaded_by,
        verified_sha256=version.sha256,
        verified_source=VERIFIED_SOURCE_UPLOAD,
        verified_at=utcnow(),
    )


async def create_document(
    session: AsyncSession, *, organization_id: str, uploaded_by: str | None, file_name: str,
    data: bytes, document_type: str = "OTHER", entity_type: str | None = None,
    entity_id: str | None = None, name: str | None = None, source: str = "UPLOAD",
) -> Document:
    """Создание документа + первой immutable версии + очередь обработки (ТЗ 5.26)."""
    mime = validate_upload(file_name, data)
    # W17 Block E (R-03-043): антивирусный конвейер — реальный clamd INSTREAM /
    # ICAP-клиент, archive-bomb guard, MIME-подписи, карантин. Policy gate
    # antivirus_enabled=False → no-op passthrough; блокировка → 422 AV_QUARANTINED/
    # AV_REJECTED ДО записи файла и до pluggable hook ниже.
    av_verdict = await antivirus.scan_and_gate(data, file_name, organization_id)
    antivirus.enforce(av_verdict)
    # W15-F (ТЗ 13.27/R-08-043): malware scan — pluggable hook до записи файла;
    # вердикт INFECTED отклоняет загрузку (SKIPPED — честно в метаданных, не блокирует)
    scan = await malware_scan(data, file_name)
    if scan.get("status") == MALWARE_SCAN_FAILED:
        raise ValidationFailed("Malware scan отклонил файл — загрузка запрещена",
                               details={"malware_scan": scan})
    storage = get_storage()
    doc = Document(
        organization_id=organization_id, entity_type=entity_type, entity_id=entity_id,
        document_type=document_type, name=name or file_name, status="UPLOADED",
        source=source, uploaded_by=uploaded_by,
    )
    session.add(doc)
    await session.flush()

    version = DocumentVersion(
        organization_id=organization_id, document_id=doc.id, version_number=1,
        storage_key="", file_name=file_name, mime_type=mime, file_size=len(data),
        sha256=sha256_hex(data), uploaded_by=uploaded_by,
    )
    session.add(version)
    await session.flush()
    version.storage_key = f"org-{organization_id}/doc-{doc.id}/v{version.version_number}-{file_name}"
    doc.current_version_id = version.id
    # W9 W2 / W17-FINAL S5 (§9): подтверждение РЕАЛЬНОЙ загрузки — provenance
    # ORIGINAL + file_state VERIFIED (basis: SHA вычислен по фактическим байтам
    # при записи). R2 §2.1: байты прямого API-загрузчика — ORIGINAL;
    # VERIFIED_SOURCE_UPLOAD (константа существовала, но никогда не применялась —
    # свежие загрузки застревали в UNKNOWN и download-ворота 403 их не выдавали).
    await _record_upload_provenance(session, version, data, uploaded_by)
    if entity_type and entity_id:
        session.add(DocumentLink(organization_id=organization_id, document_id=doc.id,
                                 entity_type=entity_type, entity_id=entity_id, relationship_type="RELATED"))
    await storage.save(version.storage_key, data)
    setattr(doc, "_upload_meta", {"malware_scan": scan})  # request-scoped метаданные (не колонка)
    await audit.audit(session, entity_type="document", entity_id=doc.id, action="UPLOAD",
                      new_value={"name": doc.name, "sha256": version.sha256, "size": len(data),
                                 "malware_scan": scan},
                      organization_id=organization_id)
    await events.emit_event(session, event_type="DOCUMENT_UPLOADED", entity_type="document", entity_id=doc.id,
                            payload={"document_id": doc.id}, organization_id=organization_id)
    await jobs.enqueue(session, job_type="DOCUMENT_PROCESSING", queue="document",
                       payload={"document_id": doc.id}, organization_id=organization_id,
                       idempotency_key=f"doc-process:{doc.id}:v{version.version_number}")
    return doc


async def create_document_version(
    session: AsyncSession, *, document: Document, uploaded_by: str | None,
    file_name: str, data: bytes,
) -> DocumentVersion:
    """Загрузка НОВОЙ версии существующего логического документа (roadmap §C-9-R1, REQ-008).

    Контракт:
    - исходный Document НЕ пересоздаётся: связи (entity_type/entity_id),
      организация и имя логического документа наследуются/сохраняются;
    - новая immutable DocumentVersion с version_number = MAX(существующих)+1
      (уникальность пары защищена UNIQUE-индексом ux_document_versions_number —
      конфликт нумерации при гонке отклоняется БД, целостность не нарушается);
    - оригинал и предыдущие версии не изменяются: файл версии пишется в НОВЫЙ
      storage_key (v{N}-...), sha256 новой версии вычисляется по содержимому;
    - порядок записи при частичном отказе: валидация (P1-7) → flush версии →
      storage.save → обновление doc.current_version_id → аудит/событие → job.
      Коммит выполняет вызывающий обработчик; сбой storage.save до коммита
      откатывает транзакцию целиком — предыдущая версия остаётся текущей,
      бесхозных строк БД не остаётся (файл при упавшем save не записан);
    - повторный HTTP-запрос — НОВОЕ действие (согласно контракту upload:
      дедупликации по sha256 нет, каждая осознанная загрузка = новая версия);
      идемпотентность обработки обеспечивает job-ключ по номеру версии и
      UNIQUE (document_version_id, row_index) в воркере;
    - повторный pipeline: воркер DOCUMENT_PROCESSING обрабатывает
      doc.current_version_id — подтверждённая человеком классификация
      переживает переобработку (confirmed приоритетна, W2-11).

    Право document.upload проверяет API (новых разрешений не вводится).
    """
    mime = validate_upload(file_name, data)
    # W17 Block E (R-03-043): антивирусный конвейер для новых версий (та же
    # цепочка, что и upload): policy gate → size/MIME/archive-guard → сканер →
    # карантин/отказ ДО записи версии; antivirus_enabled=False → passthrough.
    av_verdict = await antivirus.scan_and_gate(data, file_name, document.organization_id)
    antivirus.enforce(av_verdict)
    # W15-F (ТЗ 13.27/R-08-043): malware scan до записи версии (вердикт FAILED → 422)
    scan = await malware_scan(data, file_name)
    if scan.get("status") == MALWARE_SCAN_FAILED:
        raise ValidationFailed("Malware scan отклонил файл — загрузка запрещена",
                               details={"malware_scan": scan})
    storage = get_storage()
    last_number = (await session.execute(
        select(DocumentVersion.version_number).where(DocumentVersion.document_id == document.id)
        .order_by(DocumentVersion.version_number.desc()).limit(1))).scalar_one_or_none()
    next_number = (last_number or 0) + 1
    version = DocumentVersion(
        organization_id=document.organization_id, document_id=document.id,
        version_number=next_number, storage_key="", file_name=file_name,
        mime_type=mime, file_size=len(data), sha256=sha256_hex(data),
        uploaded_by=uploaded_by,
    )
    session.add(version)
    await session.flush()
    version.storage_key = f"org-{document.organization_id}/doc-{document.id}/v{next_number}-{file_name}"
    # файл ДО обновления указателя: сбой сохранения не должен переключить
    # текущую версию (транзакция при этом будет откачена вызывающим);
    # файл при упавшем save не записан — компенсация не требуется
    await storage.save(version.storage_key, data)
    document.current_version_id = version.id
    # W9 W2 / W17-FINAL S5 (§9): та же фиксация provenance для НОВОЙ версии
    # (см. комментарий в create_document)
    await _record_upload_provenance(session, version, data, uploaded_by)
    # REBUILD W2-12D Этап A (компенсация storage §4.3): если сбой произошёл ПОСЛЕ
    # записи файла (аудит/событие/job) — файл может остаться бесхозным после
    # rollback. Помечаем исключение ключом файла: вызывающий (идемпотентный
    # сервис) выполняет идемпотентную компенсацию; ошибки удаления не
    # замалчиваются. Без сбоев атрибут ни на что не влияет.
    setattr(version, "_upload_meta", {"malware_scan": scan})  # request-scoped метаданные
    try:
        await audit.audit(session, entity_type="document", entity_id=document.id, action="VERSION_UPLOADED",
                          old_value={"current_version_number": last_number or 0},
                          new_value={"version_number": next_number, "version_id": version.id,
                                     "sha256": version.sha256, "size": len(data),
                                     "malware_scan": scan},
                          organization_id=document.organization_id)
        await events.emit_event(session, event_type="DOCUMENT_VERSION_UPLOADED", entity_type="document",
                                entity_id=document.id,
                                payload={"document_id": document.id, "version_number": next_number,
                                         "version_id": version.id},
                                organization_id=document.organization_id)
        await jobs.enqueue(session, job_type="DOCUMENT_PROCESSING", queue="document",
                           payload={"document_id": document.id},
                           organization_id=document.organization_id,
                           idempotency_key=f"doc-process:{document.id}:v{next_number}")
    except Exception as exc:
        setattr(exc, "storage_recovery_key", version.storage_key)
        raise
    return version


def extract_text_and_pages(file_name: str, data: bytes) -> tuple[list[tuple[int, str]], list[dict]]:
    """Извлечение текста по страницам + таблицы. Форматы: PDF, DOCX, XLSX, CSV, TXT, EML (ТЗ 8 ч.1)."""
    lower = file_name.lower()
    pages: list[tuple[int, str]] = []
    tables: list[dict] = []

    if lower.endswith(".pdf"):
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            for i, page in enumerate(reader.pages, start=1):
                pages.append((i, page.extract_text() or ""))
        except Exception as exc:  # повреждённый PDF (ТЗ 3.78)
            raise DocumentProcessingError(f"Не удалось прочитать PDF: {exc}") from exc
    elif lower.endswith(".docx"):
        try:
            import docx

            document = docx.Document(io.BytesIO(data))
            text = "\n".join(p.text for p in document.paragraphs if p.text.strip())
            pages = [(1, text)]
            for t_idx, table in enumerate(document.tables, start=1):
                rows = [[c.text.strip() for c in row.cells] for row in table.rows]
                tables.append({"sheet": f"table{t_idx}", "rows": rows})
        except Exception as exc:
            raise DocumentProcessingError(f"Не удалось прочитать DOCX: {exc}") from exc
    elif lower.endswith((".xlsx", ".xls")):
        try:
            import openpyxl

            wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
            page_no = 0
            for ws in wb.worksheets:
                page_no += 1
                rows = [[("" if c is None else str(c)) for c in row] for row in ws.iter_rows(values_only=True)]
                rows = [r for r in rows if any(cell.strip() for cell in r)]
                text = "\n".join(" | ".join(cells) for cells in rows)
                pages.append((page_no, text))
                tables.append({"sheet": ws.title, "rows": rows})
        except Exception as exc:
            raise DocumentProcessingError(f"Не удалось прочитать Excel: {exc}") from exc
    elif lower.endswith(".csv"):
        text = data.decode("utf-8", errors="replace")
        try:
            rows = list(csv.reader(io.StringIO(text)))
            tables.append({"sheet": "csv", "rows": rows})
        except Exception:
            pass
        pages = [(1, text)]
    elif lower.endswith(".eml"):
        import email
        from email import policy

        msg = email.message_from_bytes(data, policy=policy.default)
        body = msg.get_body(preferencelist=("plain",))
        text = body.get_content() if body else (msg.get_payload() or "")
        pages = [(1, f"From: {msg.get('From')}\nSubject: {msg.get('Subject')}\n\n{text}")]
    else:
        # TXT/JSON/XML/прочее — как текст; изображения: OCR-провайдер (абстракция, ТЗ 3.82)
        try:
            pages = [(1, data.decode("utf-8", errors="replace"))]
        except Exception:
            pages = [(1, "")]
    return pages, tables


CLASSIFICATION_SCHEMA_VERSION = 2

# Валидные типы классификации/исправления (объединение типов эвристики
# classify_document и типов реестра UI; CORRECT принимает только этот список)
DOCUMENT_CLASSIFICATION_TYPES = [
    "SPECIFICATION", "COMMERCIAL_OFFER", "CONTRACT", "INVOICE", "WAYBILL", "RFQ",
    "RFQ_LETTER", "QUOTE", "ACT", "TECHNICAL_TASK", "AS_BUILT", "OTHER",
]

CLASSIFICATION_KEYWORDS = {
    "SPECIFICATION": ["спецификац", "specification", "перечень оборудования", "ведомость"],
    "COMMERCIAL_OFFER": ["коммерческое предложение", "кп", "commercial offer", "цена предложения"],
    "CONTRACT": ["договор", "contract", "стороны обязуются", "предмет договора"],
    "INVOICE": ["счет на оплату", "invoice", "счёт на оплату", "к оплате"],
    "WAYBILL": ["накладная", "ттн", "waybill", "товарная накладная"],
    "RFQ": ["запрос", "запрос цен", "rfq", "просим предоставить", "прошу подготовить"],
    "ACT": ["акт выполненных работ", "акт приема", "акт приёма", " ks-2", "акт "],
    "TECHNICAL_TASK": ["техническое задание", "тз", "техзадание", "требования к системе"],
}


def classify_document(text: str, file_name: str) -> dict:
    """Эвристическая классификация + confidence + ОСНОВАНИЕ результата.

    Roadmap §C-9 (кр.1): правила; результат и confidence фиксируются; источник
    и основание доступны для аудита. C-9: в результат добавляются
    origin="RULES", basis.keywords_matched (какие маркеры сработали) и
    schema_version — правило-основание проверяемо в Viewer, а подтверждённый
    человеком результат (review) остаётся отличимым (doc.classification.confirmed).

    При низкой уверенности → HUMAN REVIEW (ТЗ 8 ч.1, 7.9). Порог 0.3/0.6 —
    существующая политика эвристики (не вводим самодельных новых порогов).
    """
    t = (text or "").lower()
    name = file_name.lower()
    scores = {
        "SPECIFICATION": 0.0, "COMMERCIAL_OFFER": 0.0, "CONTRACT": 0.0, "INVOICE": 0.0,
        "WAYBILL": 0.0, "RFQ": 0.0, "ACT": 0.0, "TECHNICAL_TASK": 0.0, "OTHER": 0.05,
    }
    keyword_map = CLASSIFICATION_KEYWORDS
    matched: dict[str, list[str]] = {}
    for dtype, words in keyword_map.items():
        for w in words:
            if w in t or w in name:
                scores[dtype] += 0.3
                matched.setdefault(dtype, []).append(w)
    best = max(scores, key=scores.get)
    best_score = scores[best]
    if best_score < 0.3:
        return {"type": "UNKNOWN", "confidence": best_score, "probabilities": scores,
                "review_required": True, "origin": "RULES",
                "basis": {"keywords_matched": matched.get(best, []), "schema_version": CLASSIFICATION_SCHEMA_VERSION}}
    return {"type": best, "confidence": min(best_score, 0.97), "probabilities": scores,
            "review_required": best_score < 0.6, "origin": "RULES",
            "basis": {"keywords_matched": matched.get(best, []), "schema_version": CLASSIFICATION_SCHEMA_VERSION}}


# --- Entity detection (roadmap §C-9: предполагаемая связь с бизнес-сущностью) ---
# Детерминированные правила: номерные шаблоны существующих сущностей
# (number_field из generic CRUD) ищутся в тексте, кандидаты подтверждаются
# запросом к СВОЕЙ организации. Результат — ПРЕДЛОЖЕНИЕ (origin=RULES),
# не привязка: связь документа с сущностью по-прежнему создаёт человек.

_ENTITY_NUMBER_PATTERNS: tuple[tuple[str, str], ...] = (
    # (entity_type, regex) — типы из валидатора привязок upload/generic
    ("project", r"PRJ-\d{3,}"),
    ("contract", r"CTR-\d{3,}"),
    ("purchase_order", r"PO-\d{3,}"),
    ("delivery", r"DLV-\d{3,}"),
    ("act", r"ACT-\d{3,}"),
    ("rfq", r"RFQ-\d{3,}"),
    ("quote", r"KP-\d{3,}"),
)


async def detect_entity_candidates(session: AsyncSession, organization_id: str, text: str) -> list[dict]:
    """Кандидаты привязки документа к бизнес-сущности по номерным шаблонам текста.

    Правило детерминировано, подтверждается существованием сущности В ОРГАНИЗАЦИИ
    (чужие/несуществующие номера не предлагаются — org-изоляция). Результат —
    подсказка origin=RULES; не изменяет entity_type/entity_id документа.
    """
    if not text:
        return []
    from app.models.execution import Act
    from app.models.procurement import PurchaseOrder
    from app.models.projects import Contract, Project
    from app.models.quotes import Quote
    from app.models.supply import Delivery
    from app.models.commercial import Rfq

    models = {
        "project": Project, "contract": Contract, "purchase_order": PurchaseOrder,
        "delivery": Delivery, "act": Act, "rfq": Rfq, "quote": Quote,
    }
    found: dict[str, set[str]] = {}
    for etype, pattern in _ENTITY_NUMBER_PATTERNS:
        hits = set(re.findall(pattern, text or "", flags=re.IGNORECASE))
        if hits:
            found[etype] = hits
    candidates: list[dict] = []
    for etype, numbers in found.items():
        model = models[etype]
        rows = (await session.execute(select(model).where(
            model.number.in_([n.upper() for n in numbers]),
            model.organization_id == organization_id))).scalars().all()
        for r in rows:
            candidates.append({"entity_type": etype, "entity_id": r.id, "number": r.number,
                               "origin": "RULES"})
    return candidates[:10]


def chunk_text(pages: list[tuple[int, str]], chunk_size: int = 1200) -> list[dict]:
    """Разбиение на чанки для RAG (ТЗ 4.27)."""
    chunks = []
    for page_no, text in pages:
        text = re.sub(r"\n{3,}", "\n\n", text or "").strip()
        for i in range(0, len(text), chunk_size):
            part = text[i:i + chunk_size]
            if part.strip():
                chunks.append({"page_number": page_no, "chunk_index": len(chunks), "text": part})
    return chunks


def extract_rows_from_tables(tables: list[dict]) -> list[dict]:
    """Извлечение табличных позиций: артикул/наименование/количество/цена (ТЗ 12.35)."""
    items = []
    for table in tables:
        rows = table.get("rows") or []
        if not rows:
            continue
        header_idx = None
        for i, row in enumerate(rows[:5]):
            joined = " ".join(str(c).lower() for c in row)
            if any(k in joined for k in ("артикул", "наименование", "кол-во", "количество", "цена")):
                header_idx = i
                break
        if header_idx is None:
            continue
        header = [str(c).strip().lower() for c in rows[header_idx]]
        def col(*names: str) -> int | None:
            for n in names:
                for idx, h in enumerate(header):
                    if n in h:
                        return idx
            return None
        c_art, c_name, c_qty, c_price = col("артикул", "код", "article"), col("наименование", "описание"), col("кол-во", "кол", "количество", "qty"), col("цена", "стоимость", "price")
        for row in rows[header_idx + 1:]:
            def val(idx: int | None) -> str:
                if idx is None or idx >= len(row):
                    return ""
                return str(row[idx]).strip()
            name_v = val(c_name)
            if not name_v:
                continue
            qty_v = val(c_qty).replace(",", ".").replace(" ", "")
            price_v = val(c_price).replace(",", ".").replace(" ", "")
            try:
                qty_f = float(qty_v) if qty_v else None
            except ValueError:
                qty_f = None
            try:
                price_f = float(price_v) if price_v else None
            except ValueError:
                price_f = None
            items.append({
                "article": val(c_art) or None, "name": name_v, "quantity": qty_f,
                "unit_price": price_f, "sheet": table.get("sheet"),
            })
    return items


# Свободный текст писем-запросов: «Поз. 1. Название … — 4 шт.» (ТЗ 12.35, письма без таблиц)
_POS_SPLIT_RE = re.compile(r"(?=(?:^|\n)\s*(?:поз\.\s*\d+|позиция\s+\d+))", re.IGNORECASE)
_POS_HEAD_RE = re.compile(r"^\s*(?:поз|позиция)\s*\.?\s*(\d+)\s*[.:)\-—]?\s*", re.IGNORECASE)
_QTY_RE = re.compile(r"[—–-]\s*(\d+(?:[.,]\d+)?)\s*(шт|м|пог\.?\s*м|компл|комплект|ед|упак|л|кг)\b", re.IGNORECASE)


def extract_items_from_text(text: str) -> list[dict]:
    """Извлечение позиций из текстового письма: маркеры «Поз. N»/«Позиция N»,
    количество в конце строки «— N ед.» (шт/м/компл/…)."""
    items: list[dict] = []
    for block in _POS_SPLIT_RE.split(text or ""):
        if not _POS_HEAD_RE.match(block):
            continue
        flat = " ".join(line.strip() for line in block.splitlines() if line.strip())
        flat = re.sub(r"\s+", " ", flat)
        head = _POS_HEAD_RE.match(flat)
        if not head:
            continue
        body = flat[head.end():].strip()
        qty_f: float | None = None
        unit: str | None = None
        qm = _QTY_RE.search(body)
        if qm:
            qty_f = float(qm.group(1).replace(",", "."))
            unit = re.sub(r"\s+", " ", qm.group(2).lower().replace(".", "")).strip() or "шт"
            # название — только текст до количества; хвост блока (условия, аналоги) отбрасываем
            body = body[:qm.start()].strip("—–- ").strip()
        body = re.sub(r"\s+", " ", body).rstrip(",;.").strip()
        if not body:
            continue
        items.append({"article": None, "name": body[:300], "quantity": qty_f, "unit": unit,
                      "unit_price": None, "sheet": "текст"})
    return items


# ============================================================================
# W15-F (R-13-019 / R-08-043, ТЗ 13.27, 8.48): malware scan hook — pluggable
# интерфейс без новых зависимостей (httpx уже в стеке).
# ============================================================================

MALWARE_SCAN_PASSED = "PASSED"
MALWARE_SCAN_SKIPPED = "SKIPPED"
MALWARE_SCAN_FAILED = "FAILED"


def _malware_scan_config() -> tuple[str, float]:
    """Операторская конфигурация сканера (env, НЕ пользовательский ввод)."""
    url = (os.environ.get("MC_MALWARE_SCAN_URL") or "").strip()
    try:
        timeout = float(os.environ.get("MC_MALWARE_SCAN_TIMEOUT_SECONDS") or 5)
    except ValueError:
        timeout = 5.0
    return url, max(1.0, min(timeout, 30.0))


def _malware_verdict(resp) -> str | None:
    """Вердикт сканера: CLEAN | INFECTED | None (не распознан).

    Поддерживаемые форматы ответа: JSON {infected: bool} | {clean: bool} |
    {status|verdict: clean/ok/passed/benign/infected/malicious/...}; текст
    «clean…»/«ok» / «infected|threat|virus»."""
    try:
        payload = resp.json()
    except Exception:  # noqa: BLE001
        payload = None
    if isinstance(payload, dict):
        if isinstance(payload.get("infected"), bool):
            return "INFECTED" if payload["infected"] else "CLEAN"
        if isinstance(payload.get("clean"), bool):
            return "CLEAN" if payload["clean"] else "INFECTED"
        status = str(payload.get("status") or payload.get("verdict") or "").strip().lower()
        if status in ("clean", "ok", "passed", "benign"):
            return "CLEAN"
        if status in ("infected", "malicious", "dirty", "threat"):
            return "INFECTED"
        return None
    text = (resp.text or "").strip().lower()
    if text.startswith(("clean", "ok")):
        return "CLEAN"
    if any(marker in text for marker in ("infected", "threat", "virus")):
        return "INFECTED"
    return None


async def malware_scan(data: bytes, file_name: str) -> dict:
    """Malware scan (ТЗ 13.27: MIME+extension+size+MALWARE SCAN+hash+storage).

    Честный контракт W15-F (pluggable, без имитации успеха):
    - MC_MALWARE_SCAN_URL не настроен → {"status": "SKIPPED", "reason":
      "not_configured"}: загрузка НЕ блокируется, статус фиксируется в
      метаданных (audit UPLOAD/VERSION_UPLOADED, meta ответа);
    - сканер недоступен (транспорт/таймаут/HTTP 5xx/нераспознанный вердикт) →
      SKIPPED с причиной (fail-open с журналируемым честным статусом:
      доступность внешнего сканера не останавливает документный контур);
    - вердикт INFECTED → {"status": "FAILED"} → create_document/create_document_version
      отклоняют загрузку 422 ДО записи файла;
    - URL — операторская конфигурация (env): разрешены только http/https
      (иначе SKIPPED/invalid_config); пользовательский ввод сюда не попадает.
    """
    url, timeout = _malware_scan_config()
    if not url:
        return {"status": MALWARE_SCAN_SKIPPED, "reason": "not_configured"}
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return {"status": MALWARE_SCAN_SKIPPED, "reason": "invalid_config",
                "detail": "scheme_not_http"}
    import httpx

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, content=data,
                                     headers={"Content-Type": "application/octet-stream",
                                              "X-File-Name": (file_name or "document")[:128]})
    except Exception as exc:  # noqa: BLE001 — транспорт/таймаут: сканер недоступен
        return {"status": MALWARE_SCAN_SKIPPED, "reason": "unavailable",
                "detail": type(exc).__name__}
    if resp.status_code >= 500:
        return {"status": MALWARE_SCAN_SKIPPED, "reason": "unavailable",
                "detail": f"HTTP {resp.status_code}"}
    verdict = _malware_verdict(resp)
    if verdict == "INFECTED":
        return {"status": MALWARE_SCAN_FAILED, "reason": "infected",
                "detail": f"HTTP {resp.status_code}"}
    if verdict is None:
        return {"status": MALWARE_SCAN_SKIPPED, "reason": "unparseable_response",
                "detail": f"HTTP {resp.status_code}"}
    return {"status": MALWARE_SCAN_PASSED, "scanner": parsed.netloc[:120]}


# ============================================================================
# W15-F (R-13-017, ТЗ 13.23-13.24): Document ACL — наследование от проекта
# и ужесточение на документе.
#
# Хранилище БЕЗ миграций (задание W15-F: «project ACL/настройки — введи в org
# settings БЕЗ миграций»; app/models/documents.py в блоке read-only):
#   Organization.settings["document_acl"] = {
#     "projects":  {<project_id>:  {"allowed_roles": [...], "allowed_users": [...]}},
#     "documents": {<document_id>: {...}},
#   }
# Семантика (ТЗ 13.23-13.24):
#   - документ БЕЗ собственных ограничений наследует ACL проекта
#     (Project permission → Document permission);
#   - явные allowed_roles/users на документе СУЖАЮТ (не расширяют): каждый
#     пропускной блок (проект → документ) обязан быть пройден;
#   - владелец документа (uploaded_by) всегда имеет доступ (owner-bypass);
#   - изоляция организаций — существующие org-фильтры (ACL только внутри org).
# ============================================================================

ACL_SETTINGS_KEY = "document_acl"


def _normalize_acl_entry(entry: dict | None) -> dict:
    entry = entry if isinstance(entry, dict) else {}
    roles = [str(r).strip().upper() for r in (entry.get("allowed_roles") or []) if str(r).strip()]
    users = [str(u).strip() for u in (entry.get("allowed_users") or []) if str(u).strip()]
    # W16-C ABAC (R-13-076, ТЗ 13.93): атрибутное условие по классификации
    # документа (allowed_classifications) — block проходится только при
    # совпадении атрибута (или users/roles); отсутствие условия = не применяется
    classifications = [str(c).strip().upper() for c in (entry.get("allowed_classifications") or [])
                       if str(c).strip()]
    return {"allowed_roles": list(dict.fromkeys(roles)),
            "allowed_users": list(dict.fromkeys(users)),
            "allowed_classifications": list(dict.fromkeys(classifications))}


def normalize_acl_map(raw) -> dict:
    """Нормализация org.settings["document_acl"] (защита от мусора в JSON)."""
    raw = raw if isinstance(raw, dict) else {}
    projects = raw.get("projects") if isinstance(raw.get("projects"), dict) else {}
    documents = raw.get("documents") if isinstance(raw.get("documents"), dict) else {}
    return {"projects": {str(k): _normalize_acl_entry(v) for k, v in projects.items()},
            "documents": {str(k): _normalize_acl_entry(v) for k, v in documents.items()}}


async def load_acl_map(session: AsyncSession, organization_id: str) -> dict:
    """ACL-карта организации (org.settings — единственный источник, без кэша)."""
    from app.models.tenancy import Organization

    org = (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()
    if not org:
        return {"projects": {}, "documents": {}}
    return normalize_acl_map((org.settings or {}).get(ACL_SETTINGS_KEY))


def document_acl_blocks(acl_map: dict, doc) -> list[dict]:
    """Пропускные блоки документа: [проект (наследование), документ (ужесточение)].

    Блок без непустых списков ограничений не добавляется; документ без
    собственного блока наследует только проект (ТЗ 13.24)."""
    blocks: list[dict] = []
    project_id = doc.entity_id if (doc.entity_type or "").strip().lower() == "project" else None
    if project_id:
        project_entry = (acl_map.get("projects") or {}).get(str(project_id))
        if project_entry and (project_entry.get("allowed_roles") or project_entry.get("allowed_users")
                              or project_entry.get("allowed_classifications")):
            blocks.append(project_entry)
    doc_entry = (acl_map.get("documents") or {}).get(str(doc.id))
    if doc_entry and (doc_entry.get("allowed_roles") or doc_entry.get("allowed_users")
                      or doc_entry.get("allowed_classifications")):
        blocks.append(doc_entry)
    return blocks


def acl_passes(blocks: list[dict], *, user_id: str, roles: list[str], is_owner: bool,
               doc=None) -> bool:
    """Принадлежность: каждый блок пройден (user в allowed_users ИЛИ пересечение
    ролей с allowed_roles); owner-bypass; отсутствие блоков = доступ открыт."""
    if is_owner:
        return True
    user_roles = {str(r).upper() for r in (roles or [])}
    for block in blocks:
        allowed_users = set(block.get("allowed_users") or [])
        allowed_roles = {str(r).upper() for r in (block.get("allowed_roles") or [])}
        allowed_cls = {str(c).upper() for c in (block.get("allowed_classifications") or [])}
        ok_user = bool(allowed_users) and user_id in allowed_users
        ok_role = bool(allowed_roles) and bool(user_roles & allowed_roles)
        # ABAC: атрибут классификации документа (documents.classification JSON)
        doc_cls = (getattr(doc, "classification", None) or {}) if doc is not None else {}
        doc_cls_values = {str(v).upper() for v in
                          (doc_cls.values() if isinstance(doc_cls, dict) else [])}
        ok_attr = bool(allowed_cls) and bool(doc_cls_values & allowed_cls)
        if allowed_cls and not ok_attr and not ok_user and not ok_role:
            return False
        if not allowed_cls and not (ok_user or ok_role):
            return False
    return True


def document_is_owner(doc, user_id: str | None) -> bool:
    return bool(user_id) and getattr(doc, "uploaded_by", None) == user_id


async def assert_document_readable(session: AsyncSession, auth, doc) -> None:
    """ACL-ворота чтения/скачивания (ТЗ 13.23-13.24). Отказ — 403 без деталей
    содержимого (код DOCUMENT_ACL_DENIED; security-контур не раскрывает ACL)."""
    acl_map = await load_acl_map(session, auth.organization_id)
    if not acl_passes(document_acl_blocks(acl_map, doc), user_id=auth.user_id,
                      roles=auth.roles, doc=doc,
                      is_owner=document_is_owner(doc, auth.user_id)):
        from app.core.errors import Forbidden

        raise Forbidden("Доступ к документу ограничен политикой доступа (ACL)",
                        code="DOCUMENT_ACL_DENIED")


def filter_documents_by_acl(acl_map: dict, docs, *, user_id: str, roles: list[str]) -> list:
    """ACL-фильтр списка (пагинация выполняется ПОСЛЕ фильтра)."""
    return [d for d in docs
            if acl_passes(document_acl_blocks(acl_map, d), user_id=user_id, roles=roles,
                          doc=d, is_owner=document_is_owner(d, user_id))]


async def set_document_acl(session: AsyncSession, *, organization_id: str, scope: str,
                           entity_id: str, allowed_roles: list[str] | None,
                           allowed_users: list[str] | None) -> tuple[dict, dict]:
    """Upsert/сброс ACL в Organization.settings (merge; БЕЗ миграций).

    scope: "document" | "project". Оба списка пустые → ACL снят (наследование).
    Валидация: roles должны существовать в реестре ролей, users — состоять в
    организации (чужие user_id/роли отклоняются — ACL не может «выдать» доступ
    несуществующему принципалу). Возвращает (old_entry, new_entry) для аудита."""
    from app.models.tenancy import Organization, OrganizationMember, Role

    if scope not in ("document", "project"):
        raise ValidationFailed("scope: document | project")
    entry = _normalize_acl_entry({"allowed_roles": allowed_roles or [],
                                  "allowed_users": allowed_users or []})
    if entry["allowed_roles"]:
        known = set((await session.execute(select(Role.name))).scalars().all())
        unknown = [r for r in entry["allowed_roles"] if r not in {str(k).upper() for k in known}]
        if unknown:
            raise ValidationFailed("allowed_roles: неизвестные роли",
                                   details={"unknown_roles": unknown[:10]})
    if entry["allowed_users"]:
        rows = (await session.execute(select(OrganizationMember.user_id).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id.in_(entry["allowed_users"])))).scalars().all()
        found = set(rows)
        unknown = [u for u in entry["allowed_users"] if u not in found]
        if unknown:
            raise ValidationFailed(
                "allowed_users: пользователь не состоит в организации",
                details={"unknown_users": unknown[:10]})
    org = (await session.execute(select(Organization).where(
        Organization.id == organization_id))).scalars().first()
    if not org:
        from app.core.errors import NotFound

        raise NotFound("Организация не найдена")
    settings_obj = dict(org.settings or {})
    acl_map = normalize_acl_map(settings_obj.get(ACL_SETTINGS_KEY))
    bucket = "documents" if scope == "document" else "projects"
    old_entry = (acl_map.get(bucket) or {}).get(str(entity_id)) or {}
    inner = dict(acl_map.get(bucket) or {})
    if not entry["allowed_roles"] and not entry["allowed_users"]:
        inner.pop(str(entity_id), None)
    else:
        inner[str(entity_id)] = entry
    acl_map[bucket] = inner
    settings_obj[ACL_SETTINGS_KEY] = acl_map
    org.settings = settings_obj  # переприсваивание — change detection JSON-колонки
    await session.flush()
    return old_entry, entry
