"""Документы, версии, страницы, чанки, evidence, извлечённые строки (ТЗ 4.24-4.28, 9.27-9.31, 54-55 ч.2)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, SoftDelete, Timestamps, UUIDPk, utcnow
from app.models.types import JsonType


class Document(UUIDPk, OrgMixin, Timestamps, SoftDelete, Base):
    """Документ — логическая сущность; файл в Object Storage (ТЗ 4.24, 9.27)."""
    __tablename__ = "documents"
    entity_type: Mapped[str | None] = mapped_column(String(32), index=True)  # RFQ | PROJECT | CONTRACT | PO | DELIVERY ...
    entity_id: Mapped[str | None] = mapped_column(String(64), index=True)
    document_type: Mapped[str] = mapped_column(String(64), default="OTHER")  # SPECIFICATION | CONTRACT | INVOICE | ...
    name: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="UPLOADED", index=True)  # pipeline статусы (ТЗ 5.27)
    current_version_id: Mapped[str | None] = mapped_column(String(64))
    language: Mapped[str | None] = mapped_column(String(8), default="ru")
    classification: Mapped[dict | None] = mapped_column(JsonType)  # {type, confidence, probabilities}
    classification_confidence: Mapped[float | None] = mapped_column(default=None)
    review_required: Mapped[bool] = mapped_column(Boolean, default=False)  # HUMAN REVIEW при низком confidence (ТЗ 8 ч.1)
    source: Mapped[str] = mapped_column(String(32), default="UPLOAD")  # UPLOAD | EMAIL | IMPORT | API | INTEGRATION
    uploaded_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class DocumentVersion(UUIDPk, OrgMixin, Base):
    """Версия документа — immutable, никогда не перезаписывается (ТЗ 4.25, 13.30).

    C-9-R1: UNIQUE (document_id, version_number) — корректная последовательность
    версий защищена на уровне БД (конфликт нумерации при параллельной загрузке
    отклоняется, дубликатов номеров у одного документа не бывает). Уникальный
    INDEX (а не table-constraint) — согласован с миграцией b8c9d0e1f2a3 и
    применим к существующим таблицам SQLite без пересоздания.
    """
    __tablename__ = "document_versions"
    __table_args__ = (
        Index("ux_document_versions_number", "document_id", "version_number", unique=True),
    )
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version_number: Mapped[int] = mapped_column(Integer, default=1)
    storage_key: Mapped[str] = mapped_column(String(512))
    file_name: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str | None] = mapped_column(String(128))
    file_size: Mapped[int | None] = mapped_column(default=None)
    sha256: Mapped[str | None] = mapped_column(String(64), index=True)  # дубликаты/целостность (ТЗ 4.14 ч.1)
    page_count: Mapped[int | None] = mapped_column(Integer)
    ocr_status: Mapped[str] = mapped_column(String(32), default="NOT_STARTED")  # NOT_STARTED|RUNNING|READY|SKIPPED|FAILED
    extraction_status: Mapped[str] = mapped_column(String(32), default="NOT_STARTED")
    uploaded_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    # --- W9 W1: Document Provenance Core (Addendum R2 §2.1; миграция e7f8a9b0c1d2) ---
    # Двойная ось (независимые поля; effective_classification — вычислимое, см.
    # app/services/provenance.py). Изменение — ТОЛЬКО через
    # provenance.record_transition() (append-only аудит, fail-closed переходы).
    provenance: Mapped[str | None] = mapped_column(String(32))  # ORIGINAL|SYNTHETIC_DEMO|PLACEHOLDER_BACKFILL|NULL(=UNKNOWN)
    file_state: Mapped[str] = mapped_column(String(32), default="NOT_VERIFIED", server_default="NOT_VERIFIED")  # NOT_PROVIDED|NOT_VERIFIED|VERIFIED|FILE_MISSING|FILE_CORRUPTED
    verified_at: Mapped[datetime | None] = mapped_column(default=None)
    verified_sha256: Mapped[str | None] = mapped_column(String(64))  # фактический SHA последней сверки (≠ sha256 возможен при FILE_CORRUPTED)
    verified_source: Mapped[str | None] = mapped_column(String(16))  # UPLOAD|DOWNLOAD|RECONCILIATION|ON_DEMAND
    provenance_basis: Mapped[dict | None] = mapped_column(JsonType)  # {kind, summary, evidence_refs, ...} — основание классификации


class DocumentPage(UUIDPk, Base):
    """Страница: текст + превью; опора для evidence-навигации (ТЗ 4.26)."""
    __tablename__ = "document_pages"
    document_version_id: Mapped[str] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), index=True)
    page_number: Mapped[int] = mapped_column(Integer)
    text: Mapped[str | None] = mapped_column(Text)
    image_storage_key: Mapped[str | None] = mapped_column(String(512))
    ocr_status: Mapped[str] = mapped_column(String(32), default="NOT_STARTED")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class DocumentChunk(UUIDPk, OrgMixin, Base):
    """Чанки для RAG (ТЗ 4.27, 9.29); embedding — pgvector/JSON-fallback."""
    __tablename__ = "document_chunks"
    document_version_id: Mapped[str] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), index=True)
    page_id: Mapped[str | None] = mapped_column(ForeignKey("document_pages.id", ondelete="SET NULL"))
    chunk_index: Mapped[int] = mapped_column(Integer, default=0)
    page_number: Mapped[int | None] = mapped_column(Integer)
    section: Mapped[str | None] = mapped_column(String(128))
    text: Mapped[str] = mapped_column(Text)
    embedding_json: Mapped[list | None] = mapped_column(JsonType)  # fallback; pgvector — при PostgreSQL
    metadata_: Mapped[dict] = mapped_column("metadata", JsonType, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class DocumentLink(UUIDPk, OrgMixin, Base):
    """Связь документа с бизнес-сущностями (ТЗ 9.30)."""
    __tablename__ = "document_links"
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    entity_type: Mapped[str] = mapped_column(String(32), index=True)
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    relationship_type: Mapped[str] = mapped_column(String(32), default="RELATED")  # SOURCE | RELATED | ATTACHMENT
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Evidence(UUIDPk, OrgMixin, Base):
    """Доказательная цепочка (ТЗ 15 ч.1, 4.28, 7.48-7.49)."""
    __tablename__ = "evidence"
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    document_version_id: Mapped[str | None] = mapped_column(ForeignKey("document_versions.id", ondelete="SET NULL"))
    page_number: Mapped[int | None] = mapped_column(Integer)
    text_start: Mapped[int | None] = mapped_column(Integer)
    text_end: Mapped[int | None] = mapped_column(Integer)
    quoted_text: Mapped[str | None] = mapped_column(Text)
    bounding_box: Mapped[dict | None] = mapped_column(JsonType)
    entity_type: Mapped[str | None] = mapped_column(String(32), index=True)
    entity_id: Mapped[str | None] = mapped_column(String(64), index=True)
    source_type: Mapped[str] = mapped_column(String(16), default="DIRECT")  # DIRECT|DERIVED|INFERRED|HYPOTHESIS
    source_reference: Mapped[dict | None] = mapped_column(JsonType)  # для не-документных источников (entity, calculation)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class DocumentExtractedRow(UUIDPk, OrgMixin, Base):
    """Извлечённая строка документа — типизированный результат табличного
    извлечения pipeline (ТЗ 12.35, 54-55 ч.2; roadmap §C-9).

    Воркер DOCUMENT_PROCESSING сохраняет позиции (артикул/наименование/
    количество/единица/цена) для КАЖДОЙ версии документа — это основа
    Document Compare View (типизированное сравнение, а не сравнение
    произвольных строк) и Viewer «извлечённые данные» для произвольных
    документов. RFQ-канал Д О П О Л Н И Т Е Л Ь Н О создаёт requirements с
    lineage (extract_requirements_from_items) — новая таблица не заменяет
    требования, а хранит документную проекцию содержимого.

    Идемпотентность: UNIQUE (document_version_id, row_index) — повторная
    обработка той же версии не создаёт дублей.
    """
    __tablename__ = "document_extracted_rows"
    __table_args__ = (
        UniqueConstraint("document_version_id", "row_index", name="ux_document_extracted_rows_version_idx"),
    )
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    document_version_id: Mapped[str] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"), index=True)
    row_index: Mapped[int] = mapped_column(Integer)
    sheet: Mapped[str | None] = mapped_column(String(128))
    page_number: Mapped[int | None] = mapped_column(Integer)
    article: Mapped[str | None] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(300))
    quantity: Mapped[float | None] = mapped_column(Numeric(18, 4))
    unit: Mapped[str | None] = mapped_column(String(32))
    unit_price: Mapped[float | None] = mapped_column(Numeric(18, 2))
    origin: Mapped[str] = mapped_column(String(32), default="TABLE")  # TABLE | TEXT_LETTER
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class DocumentVersionIdempotency(UUIDPk, OrgMixin, Base):
    """Идемпотентность загрузки версий документа (REBUILD W2-12D Этап A; RECREATED).

    Domain-уровень идемпотентности POST /documents/{id}/versions с заголовком
    Idempotency-Key. Не заменяет generic IdempotencyMiddleware (ТЗ 5.48) —
    этот путь ИСКЛЮЧЁН из generic-middleware, потому что тот переигрывает
    сохранённый ответ без проверки содержимого: повтор того же ключа с ДРУГИМ
    файлом обязан вернуть 409, а не чужой ответ.

    Область уникальности: UNIQUE (organization_id, document_id, key_hash) —
    повтор ключа не может вернуть результат из другого документа или
    организации (область скоупа проверяется и при переигрывании — защита
    в глубину). Исходный ключ не хранится — только sha256.

    Уникальный INDEX (а не table-constraint) — согласован с миграцией
    c9d0e1f2a3b4 и применим к существующим таблицам SQLite без пересоздания
    (образец — ux_document_versions_number у DocumentVersion).

    Жизненный цикл: запись создаётся В ОДНОЙ транзакции с версией
    (version_id проставляется до коммита) → атомарность: коммит либо фиксирует
    и запись, и версию, либо не фиксирует ничего. Повтор с тем же ключом:
    - запись + контент совпадают → та же версия (без нового файла);
    - запись + контент другой → 409 IDEMPOTENCY_KEY_CONFLICT;
    - записи нет → транзакция предыдущей попытки не завершилась коммитом —
      повтор безопасен (дублей версий не будет).
    """
    __tablename__ = "document_version_idempotency"
    __table_args__ = (
        Index("ux_document_version_idempotency_scope", "organization_id", "document_id", "key_hash", unique=True),
    )
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    key_hash: Mapped[str] = mapped_column(String(64), index=True)  # sha256(ключ); сам ключ не хранится
    content_sha256: Mapped[str] = mapped_column(String(64))  # sha256 содержимого первой попытки
    file_name: Mapped[str] = mapped_column(String(255))
    version_id: Mapped[str | None] = mapped_column(String(64))  # resolve после успешного создания версии
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
