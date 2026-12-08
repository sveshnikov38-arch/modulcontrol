"""Коммерческий контур: клиенты, поставщики, лиды, RFQ, требования (ТЗ 4.7-4.12, 9.13-9.19)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, SoftDelete, Timestamps, UUIDPk, utcnow
from app.models.types import Confidence, JsonType


class Client(UUIDPk, OrgMixin, Timestamps, SoftDelete, Base):
    __tablename__ = "clients"
    __table_args__ = (
        # C-2 (GAP-007, roadmap кр.3): один лид порождает РОВНО ОДНОГО клиента —
        # жёсткая гарантия конверсии на уровне БД (гонки двух WON-переходов не
        # создают дубль: SQLite сериализует запись, проигравшая транзакция
        # связывается с созданной карточкой). NULL допускается многократно
        # (SQLite/PG: NULL различимы) — обычные карточки не ограничены.
        # metadata_.converted_from_lead сохраняется для совместимости чтения.
        Index("ux_clients_converted_from_lead", "converted_from_lead_id", unique=True),
    )
    name: Mapped[str] = mapped_column(String(255), index=True)
    legal_name: Mapped[str | None] = mapped_column(String(255))
    inn: Mapped[str | None] = mapped_column(String(32), index=True)
    kpp: Mapped[str | None] = mapped_column(String(32))
    ogrn: Mapped[str | None] = mapped_column(String(32))
    website: Mapped[str | None] = mapped_column(String(255))
    industry: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")
    source: Mapped[str | None] = mapped_column(String(64))
    notes: Mapped[str | None] = mapped_column(Text)
    metadata_: Mapped[dict] = mapped_column("metadata", JsonType, default=dict)
    # Идентификатор лида, из которого создан клиент (единственный писатель —
    # lead_conversion_service). Не в write_fields generic CRUD: связь
    # устанавливается только конверсией, а не ручной записью.
    converted_from_lead_id: Mapped[str | None] = mapped_column(String(64))


class ClientContact(UUIDPk, OrgMixin, Timestamps, Base):
    __tablename__ = "client_contacts"
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    position: Mapped[str | None] = mapped_column(String(128))
    email: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(64))
    messenger: Mapped[str | None] = mapped_column(String(128))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text)


class Supplier(UUIDPk, OrgMixin, Timestamps, SoftDelete, Base):
    __tablename__ = "suppliers"
    # W14 Block F (R-04-065, ТЗ 4.56): DB-гарантия UNIQUE(organization_id, name) —
    # раньше только soft-подход (pre-create детекция + merge). Уникальный ИНДЕКС
    # (не constraint): SQLite-совместимо без пересоздания таблицы; soft-удалённые
    # поставщики продолжают занимать имя (осознанно — дедуп-сервис остаётся
    # точкой UX, индекс — точкой целостности).
    __table_args__ = (
        Index("uq_suppliers_org_name", "organization_id", "name", unique=True),
    )
    name: Mapped[str] = mapped_column(String(255), index=True)
    legal_name: Mapped[str | None] = mapped_column(String(255))
    inn: Mapped[str | None] = mapped_column(String(32))
    country: Mapped[str | None] = mapped_column(String(64))
    website: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")
    rating: Mapped[float | None] = mapped_column(Numeric(4, 2))
    payment_terms: Mapped[str | None] = mapped_column(String(128))
    default_currency: Mapped[str] = mapped_column(String(8), default="RUB")
    notes: Mapped[str | None] = mapped_column(Text)
    metadata_: Mapped[dict] = mapped_column("metadata", JsonType, default=dict)


class SupplierContact(UUIDPk, OrgMixin, Timestamps, Base):
    __tablename__ = "supplier_contacts"
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    position: Mapped[str | None] = mapped_column(String(128))
    email: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(64))


class Lead(UUIDPk, OrgMixin, Timestamps, SoftDelete, Base):
    """Лид, статусы NEW..ARCHIVED (ТЗ 7 ч.2)."""
    __tablename__ = "leads"
    # W14-4 (R-09-092, ТЗ 9.100): воронка лидов фильтруется по org+status.
    __table_args__ = (
        Index("ix_leads_org_status", "organization_id", "status"),
    )
    client_id: Mapped[str | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    external_ref: Mapped[str | None] = mapped_column(String(128), index=True)  # id во внешней CRM (битрикс24:123)
    source: Mapped[str | None] = mapped_column(String(64))
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(32), default="NEW", index=True)
    priority: Mapped[str] = mapped_column(String(16), default="NORMAL")
    estimated_value: Mapped[float | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    probability: Mapped[float | None] = mapped_column(Numeric(5, 2))
    expected_close_date: Mapped[date | None] = mapped_column(default=None)


class Rfq(UUIDPk, OrgMixin, Timestamps, SoftDelete, Base):
    """RFQ, статусы NEW..ARCHIVED (ТЗ 9.15-9.16)."""
    __tablename__ = "rfqs"
    # W14-4 (R-09-092, ТЗ 9.100): составные индексы org+status/org+project.
    __table_args__ = (
        UniqueConstraint("organization_id", "number", name="uq_rfq_number"),
        Index("ix_rfqs_org_status", "organization_id", "status"),
        Index("ix_rfqs_org_project", "organization_id", "project_id"),
    )
    lead_id: Mapped[str | None] = mapped_column(ForeignKey("leads.id", ondelete="SET NULL"))
    client_id: Mapped[str | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"), index=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"))
    number: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="NEW", index=True)
    priority: Mapped[str] = mapped_column(String(16), default="NORMAL")
    source_channel: Mapped[str] = mapped_column(String(64), default="MANUAL")  # EMAIL | UPLOAD | LEAD | IMPORT | API
    received_at: Mapped[datetime | None] = mapped_column(default=None)
    deadline: Mapped[datetime | None] = mapped_column(default=None)
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    currency: Mapped[str] = mapped_column(String(8), default="RUB")


class Requirement(UUIDPk, OrgMixin, Timestamps, Base):
    """Требование RFQ; parent_id — иерархия (ТЗ 9.17)."""
    __tablename__ = "requirements"
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("requirements.id", ondelete="SET NULL"))
    line_number: Mapped[int | None] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    manufacturer: Mapped[str | None] = mapped_column(String(128))
    model: Mapped[str | None] = mapped_column(String(128))
    article: Mapped[str | None] = mapped_column(String(128))
    quantity: Mapped[float | None] = mapped_column(Numeric(18, 3))
    unit: Mapped[str | None] = mapped_column(String(32))
    deadline: Mapped[date | None] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(String(32), default="UNKNOWN", index=True)  # UNKNOWN..APPROVED (ТЗ 4.12)
    confidence: Mapped[float | None] = mapped_column(Confidence)
    source_document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    source_document_version_id: Mapped[str | None] = mapped_column(ForeignKey("document_versions.id", ondelete="SET NULL"))
    source_page: Mapped[int | None] = mapped_column(Integer)
    source_fragment: Mapped[str | None] = mapped_column(Text)
    matched_equipment_id: Mapped[str | None] = mapped_column(ForeignKey("equipment.id", ondelete="SET NULL"))
    # MASTER SPEC S7 (группа C, ТЗ 12 ч.2 — матрица требований): приоритет и
    # комментарий ответственного — ручные поля человека (PATCH с аудитом);
    # AI их не заполняет. NULL = не задано человеком (не интерпретируется).
    priority: Mapped[int | None] = mapped_column(Integer)
    owner_comment: Mapped[str | None] = mapped_column(Text)


class RequirementParameter(UUIDPk, Base):
    """Динамические технические параметры требования — отдельная таблица, не JSONB (ТЗ 9.18-9.19)."""
    __tablename__ = "requirement_parameters"
    requirement_id: Mapped[str] = mapped_column(ForeignKey("requirements.id", ondelete="CASCADE"), index=True)
    parameter_name: Mapped[str] = mapped_column(String(128))
    value_text: Mapped[str | None] = mapped_column(String(255))
    value_numeric: Mapped[float | None] = mapped_column(Numeric(18, 4))
    value_unit: Mapped[str | None] = mapped_column(String(32))
    normalized_value: Mapped[str | None] = mapped_column(String(255))
    source: Mapped[str | None] = mapped_column(String(64))
    confidence: Mapped[float | None] = mapped_column(Confidence)
    status: Mapped[str] = mapped_column(String(32), default="EXTRACTED")  # подтверждено | требует уточнения (ТЗ 12 ч.2)


class ClarificationRequest(UUIDPk, OrgMixin, Timestamps, Base):
    """Запрос уточнения клиенту: AI draft → менеджер → отправка (ТЗ 11 ч.2, 10.23)."""
    __tablename__ = "clarification_requests"
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id", ondelete="CASCADE"), index=True)
    requirement_id: Mapped[str | None] = mapped_column(ForeignKey("requirements.id", ondelete="SET NULL"))
    question: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(16), default="NORMAL")
    status: Mapped[str] = mapped_column(String(32), default="DRAFT")  # DRAFT | APPROVED | SENT | ANSWERED | CANCELLED
    draft_text: Mapped[str | None] = mapped_column(Text)  # письмо клиенту
    answer_text: Mapped[str | None] = mapped_column(Text)  # ПОСЛЕДНИЙ ответ (для совместимости; полная история — clarification_answers)
    answer_document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    sent_at: Mapped[datetime | None] = mapped_column(default=None)


class ClarificationAnswer(UUIDPk, OrgMixin, Base):
    """История ответов на уточнение — append-only (ТЗ §5.4: история без потери
    предыдущего ответа; автор, время и источник каждого ответа).

    ClarificationRequest.answer_text хранит ПОСЛЕДНИЙ ответ (обратная
    совместимость UI); каждая смена ответа добавляет строку сюда. Строки
    никогда не редактируются и не удаляются — предыдущие ответы восстанавливы.

    Доказательный источник ответа (C1-a, ТЗ §7: каждое существенное снабжение
    фактом — источником): ответ сохраняется с той провенансной информацией,
    которая ФАКТИЧЕСКИ доступна системе. Если ответ зафиксирован оператором
    без документа/ссылки — источник остаётся MANUAL, недостаток подтверждения
    виден честно (source_ref пуст, документ не привязан); выдумывать источник
    запрещено. dedup_key — идемпотентность повторной обработки одного и того
    же ответа клиентом/каналом (уникален в организации).
    """
    __tablename__ = "clarification_answers"
    __table_args__ = (
        # идемпотентность повторной обработки ответа (C1-d): dedup_key уникален
        # в организации; двойной эффект исключён на уровне БД. Создаётся и
        # create_all (свежая БД), и лёгкой миграцией/alembic (существующая) —
        # ОДНИМ И ТЕМ ЖЕ именем (UNIQUE INDEX — SQLite совместимо)
        Index("ux_clarification_answers_org_dedup", "organization_id", "dedup_key", unique=True),
    )
    clarification_id: Mapped[str] = mapped_column(
        ForeignKey("clarification_requests.id", ondelete="CASCADE"), index=True)
    answer_text: Mapped[str] = mapped_column(Text)
    answered_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(32), default="MANUAL")  # MANUAL | DOCUMENT | IMPORT
    source_document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    source_document_version_id: Mapped[str | None] = mapped_column(ForeignKey("document_versions.id", ondelete="SET NULL"))
    source_ref: Mapped[str | None] = mapped_column(Text)  # ссылка/идентификатор внешнего источника (письмо, сообщение)
    dedup_key: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class RequirementAnswerApplication(UUIDPk, OrgMixin, Timestamps, Base):
    """Применение ответа клиента к каноническому требованию — append-only
    журнал результатов обработки (C1-b/C1-c, ТЗ §5.4, §3: история до/после,
    источник изменения и его основание).

    Одна строка на ПАРУ (ответ × требование) (UNIQUE (answer_id, requirement_id) —
    идемпотентность повторной обработки: повтор того же ответа не создаёт
    двойных эффектов; один ответ может затрагивать несколько требований —
    по строке на каждое). Строки никогда не редактируются и не удаляются.

    Статусы обработки (детерминированные правила clarification_apply_service;
    статус-машина REQUIREMENT/CLARIFICATION не расширяется):
      APPLIED    — значения ответа применены к требованию (аудит old→new);
      PARTIAL    — применены, но по требованию остаются ОТКРЫТЫЕ уточнения —
                   вопрос закрыт не полностью (частичный ответ);
      CONFLICT   — ответ противоречит подтверждённому состоянию (требование
                   APPROVED); молчаливый выбор «истины» запрещён — записано
                   как конфликт, решение за человеком (штатный PATCH требования);
      SUPERSEDED — запоздавший/устаревший ответ: после отправки вопроса
                   затрагиваемые им поля уже изменены более новой записью
                   (другой ответ/ручная правка/подбор) — без явного разрешения
                   (штатный PATCH) не применяется;
      RECORDED   — ответ сохранён без структурированных значений (нечего
                   применять); повторный анализ всё равно запускается.

    Снимки до/после: requirement_before/after (содержимое), matching_before/
    after (детерминированные кандидаты каталога), coverage_before/after
    (покрытие требования версиями КП этого RFQ). reanalysis_job_id связывает
    применение с AI-задачей повторного анализа RFQ_ANALYZER (фактический
    статус повторного анализа читается по job — успешное применение не
    выдаётся за успешный анализ).
    """
    __tablename__ = "requirement_answer_applications"
    __table_args__ = (UniqueConstraint("answer_id", "requirement_id", name="uq_answer_application"),)
    clarification_id: Mapped[str] = mapped_column(
        ForeignKey("clarification_requests.id", ondelete="CASCADE"), index=True)
    answer_id: Mapped[str] = mapped_column(
        ForeignKey("clarification_answers.id", ondelete="CASCADE"), index=True)
    requirement_id: Mapped[str] = mapped_column(
        ForeignKey("requirements.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(32), default="RECORDED", index=True)
    # APPLIED | PARTIAL | CONFLICT | SUPERSEDED | RECORDED
    applied_fields: Mapped[dict] = mapped_column(JsonType, default=dict)
    requirement_before: Mapped[dict] = mapped_column(JsonType, default=dict)
    requirement_after: Mapped[dict] = mapped_column(JsonType, default=dict)
    matching_before: Mapped[list] = mapped_column(JsonType, default=list)
    matching_after: Mapped[list] = mapped_column(JsonType, default=list)
    coverage_before: Mapped[list] = mapped_column(JsonType, default=list)
    coverage_after: Mapped[list] = mapped_column(JsonType, default=list)
    affected_refs: Mapped[list] = mapped_column(JsonType, default=list)
    reason: Mapped[str | None] = mapped_column(Text)
    reanalysis_job_id: Mapped[str | None] = mapped_column(String(36))
    applied_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class RequirementClassification(UUIDPk, OrgMixin, Timestamps, Base):
    """Классификация требования — ОТДЕЛЬНАЯ таблица (аддитивно, без ALTER
    существующей requirements; совместимо с create_all при штатном старте).

    Обязательность/допущение/исключение/конфликт присваиваются ТОЛЬКО человеком
    через PATCH /rfqs/{id}/requirements/{rid} (право requirement.update, аудит
    old→new). Автоматическое присваивание по тексту или AI-интерпретации
    запрещено (ТЗ §4). note — подтверждённое основание (например, причина
    исключения); пустой note при EXCLUSION/CONFLICT — честный «без основания».
    """
    __tablename__ = "requirement_classifications"
    requirement_id: Mapped[str] = mapped_column(
        ForeignKey("requirements.id", ondelete="CASCADE"), index=True, unique=True)
    requirement_class: Mapped[str] = mapped_column(String(32), index=True)
    # MANDATORY | DESIRABLE | ASSUMPTION | EXCLUSION | CONFLICT
    note: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class RequirementExtractLink(UUIDPk, OrgMixin, Timestamps, Base):
    """Журнал сопоставления прежних и новых требований при (повторном) извлечении
    (HARDENING II §3). Новая таблица — аддитивно, без ALTER существующих.

    Для КАЖДОЙ попытки сопоставления сохраняется основание (basis) и результат
    (decision) — связи «просто по похожему названию» не возникает:
      basis:    ARTICLE_EXACT | SOURCE_FRAGMENT_UNIQUE | TUPLE_EXACT_MULTISET |
                NAME_SIMILARITY_CANDIDATE | NO_STABLE_MATCH | EQUIPMENT_TUPLE_MATCH
      decision: AUTO_REUSED | KEPT_APPROVED | SKIPPED_EQUIPMENT_MATCHED |
                CREATED_NEW | SUPERSEDED_NO_COUNTERPART
      status:   AUTO_CONFIRMED | NEEDS_REVIEW | CONFIRMED | REJECTED

    Неоднозначные связи (NAME_SIMILARITY_CANDIDATE) остаются в status=NEEDS_REVIEW
    и НЕ переносят ответы клиента/классификацию на новое требование до явного
    подтверждения человеком (POST /rfqs/extract-links/{id}/review). Строки
    журнала никогда не удаляются и не перезаписываются — история извлечений
    восстанавливаема (ТЗ §3: «для каждой попытки сопоставления сохранять
    основание и результат»).
    """
    __tablename__ = "requirement_extract_links"
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id", ondelete="CASCADE"), index=True)
    source_document_id: Mapped[str | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    source_document_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("document_versions.id", ondelete="SET NULL"))
    old_requirement_id: Mapped[str | None] = mapped_column(
        ForeignKey("requirements.id", ondelete="SET NULL"), index=True)
    new_requirement_id: Mapped[str | None] = mapped_column(
        ForeignKey("requirements.id", ondelete="SET NULL"), index=True)
    basis: Mapped[str] = mapped_column(String(48))
    decision: Mapped[str] = mapped_column(String(48))
    status: Mapped[str] = mapped_column(String(32), default="AUTO_CONFIRMED", index=True)
    detail: Mapped[str | None] = mapped_column(Text)  # JSON: что сравнивалось, что изменилось
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(default=None)
