"""КП: версии, позиции, margin checks (ТЗ 16-19 ч.2, 4.16-4.18)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, SoftDelete, Timestamps, UUIDPk, utcnow
from app.models.types import JsonType, Money, Rate


class Quote(UUIDPk, OrgMixin, Timestamps, SoftDelete, Base):
    """Заголовок КП; суммы — агрегаты последней версии, пересчитываются backend'ом (ТЗ 5.18)."""
    __tablename__ = "quotes"
    # W14-4 (R-09-092, ТЗ 9.100): воронка КП фильтруется по org+status.
    __table_args__ = (
        UniqueConstraint("organization_id", "number", name="uq_quote_number"),
        Index("ix_quotes_org_status", "organization_id", "status"),
    )
    rfq_id: Mapped[str | None] = mapped_column(ForeignKey("rfqs.id", ondelete="SET NULL"), index=True)
    client_id: Mapped[str | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"), index=True)
    number: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", index=True)  # DRAFT..WON/LOST (ТЗ 10.24)
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    valid_until: Mapped[date | None] = mapped_column(default=None)
    subtotal: Mapped[float] = mapped_column(Money, default=0)
    discount: Mapped[float] = mapped_column(Money, default=0)
    cost: Mapped[float] = mapped_column(Money, default=0)
    margin: Mapped[float] = mapped_column(Money, default=0)
    margin_percent: Mapped[float] = mapped_column(Rate, default=0)
    total: Mapped[float] = mapped_column(Money, default=0)
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    loss_reason: Mapped[str | None] = mapped_column(String(64))  # win/loss анализ (ТЗ 47 ч.2)


class QuoteVersion(UUIDPk, OrgMixin, Base):
    """Версии КП: любое изменение — новая версия (ТЗ 19 ч.2, 4.17)."""
    __tablename__ = "quote_versions"
    # W14-4 (R-09-086, ТЗ 9.94): стоимостные агрегаты версии неотрицательны.
    # margin/margin_percent НЕ ограничиваются — отрицательная маржа легальна
    # (сигнал Margin Guard); total — производное поле.
    __table_args__ = (
        UniqueConstraint("quote_id", "version_number", name="uq_quote_version"),
        CheckConstraint("subtotal >= 0", name="subtotal_nonneg"),
        CheckConstraint("discount >= 0", name="discount_nonneg"),
        CheckConstraint("cost >= 0", name="cost_nonneg"),
    )
    quote_id: Mapped[str] = mapped_column(ForeignKey("quotes.id", ondelete="CASCADE"), index=True)
    version_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), default="DRAFT")  # DRAFT | CALCULATED | APPROVAL_REQUIRED | APPROVED | SENT | SUPERSEDED
    subtotal: Mapped[float] = mapped_column(Money, default=0)
    discount: Mapped[float] = mapped_column(Money, default=0)
    cost: Mapped[float] = mapped_column(Money, default=0)
    margin: Mapped[float] = mapped_column(Money, default=0)
    margin_percent: Mapped[float] = mapped_column(Rate, default=0)
    total: Mapped[float] = mapped_column(Money, default=0)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    change_note: Mapped[str | None] = mapped_column(Text)


class QuoteItem(UUIDPk, Base):
    """Позиция версии КП: BUY + LOGISTICS + OTHER = REAL COST; SALE − REAL COST = GP (ТЗ 17 ч.2)."""
    __tablename__ = "quote_items"
    # W14-4 (R-09-086, ТЗ 9.94): количество позиции > 0, цены/скидка >= 0.
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_pos"),
        CheckConstraint("unit_price >= 0", name="unit_price_nonneg"),
        CheckConstraint("cost_price >= 0", name="cost_price_nonneg"),
        CheckConstraint("logistics_cost >= 0", name="logistics_cost_nonneg"),
        CheckConstraint("other_cost >= 0", name="other_cost_nonneg"),
        CheckConstraint("discount >= 0", name="discount_nonneg"),
    )
    quote_version_id: Mapped[str] = mapped_column(ForeignKey("quote_versions.id", ondelete="CASCADE"), index=True)
    requirement_id: Mapped[str | None] = mapped_column(ForeignKey("requirements.id", ondelete="SET NULL"))
    equipment_id: Mapped[str | None] = mapped_column(ForeignKey("equipment.id", ondelete="SET NULL"), index=True)
    description: Mapped[str] = mapped_column(String(512))
    quantity: Mapped[float] = mapped_column(Numeric(18, 3), default=1)
    unit: Mapped[str] = mapped_column(String(16), default="шт")
    cost_price: Mapped[float] = mapped_column(Money, default=0)  # закупочная
    logistics_cost: Mapped[float] = mapped_column(Money, default=0)
    other_cost: Mapped[float] = mapped_column(Money, default=0)
    markup_percent: Mapped[float] = mapped_column(Rate, default=0)
    unit_price: Mapped[float] = mapped_column(Money, default=0)  # продажная за ед.
    discount: Mapped[float] = mapped_column(Money, default=0)
    total: Mapped[float] = mapped_column(Money, default=0)  # цена позиции с учётом скидки
    supplier_id: Mapped[str | None] = mapped_column(ForeignKey("suppliers.id", ondelete="SET NULL"))
    is_alternative: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class MarginCheck(UUIDPk, OrgMixin, Base):
    """Margin Guard: история проверок порога (ТЗ 18 ч.2, 4.18, 10.11)."""
    __tablename__ = "margin_checks"
    quote_version_id: Mapped[str] = mapped_column(ForeignKey("quote_versions.id", ondelete="CASCADE"), index=True)
    calculated_margin: Mapped[float] = mapped_column(Rate)
    required_margin: Mapped[float] = mapped_column(Rate)
    status: Mapped[str] = mapped_column(String(32))  # OK | WARNING | APPROVAL_REQUIRED | BLOCKED
    reason: Mapped[str | None] = mapped_column(Text)
    # W2-4 (roadmap B-4, ТЗ 10.26): вычисленная полоса согласования
    # NO_APPROVAL | MANAGER | DIRECTOR | BLOCKED. Nullable: legacy-строки журнала
    # (до W2-4) без полосы не переписываются (журнал append-only).
    band: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class OverrideRecord(UUIDPk, OrgMixin, Base):
    """Журнал override Margin Guard (P0-2): осознанное продолжение процесса
    уполномоченным пользователем при выявленном нарушении.

    Override НЕ отменяет нарушение: запись навсегда сохраняет, что КП было
    проведено с нарушением порога (кто, когда, что нарушено, до/после,
    порог/факт, финансовое и сроковое влияние, причина, обоснование, результат).

    Override ограничен: entity + entity_id + quote_version_id + violation_type +
    конкретный переход. Глобальные настройки организации не меняет.
    """
    __tablename__ = "override_records"
    entity: Mapped[str] = mapped_column(String(32), index=True)          # "quote"
    entity_id: Mapped[str] = mapped_column(String(36), index=True)       # id КП
    entity_version_id: Mapped[str | None] = mapped_column(String(36), index=True)  # версия КП с нарушением
    entity_version_number: Mapped[int | None]
    violation_type: Mapped[str] = mapped_column(String(64))              # MARGIN_BELOW_CRITICAL
    violation_snapshot: Mapped[dict] = mapped_column(JsonType, default=dict)  # доказательство: маржа/порог/сообщение Guard
    before_state: Mapped[str] = mapped_column(String(32))                # статус КП до
    after_state: Mapped[str] = mapped_column(String(32))                 # статус КП после
    threshold: Mapped[float] = mapped_column(Rate)                       # критический порог, %
    actual_value: Mapped[float] = mapped_column(Rate)                    # фактическая маржа, %
    financial_impact: Mapped[str | None] = mapped_column(Text)           # финансовое влияние (обязательное поле запроса)
    schedule_impact: Mapped[str | None] = mapped_column(Text)            # влияние на сроки (опционально)
    reason: Mapped[str] = mapped_column(Text)                            # причина (обязательное)
    justification: Mapped[str] = mapped_column(Text)                     # обоснование/доказательства (обязательное)
    actor: Mapped[str | None] = mapped_column(String(36))                # кто (user_id)
    actor_role: Mapped[str | None] = mapped_column(String(255))          # роль актора
    result: Mapped[str] = mapped_column(String(32), default="EXECUTED")  # EXECUTED | FAILED | REJECTED
    created_at: Mapped[datetime] = mapped_column(default=utcnow)         # timestamp


class QuoteSendCheck(UUIDPk, OrgMixin, Base):
    """Pre-send Quote Checklist (P0-3): снимок проверки КП перед отправкой клиенту.

    Пишется на КАЖДУЮ попытку отправки (успешную и заблокированную) по всем путям,
    которые выпускают КП к клиенту: POST /quotes/{id}/send, /transition -> SENT,
    generic PATCH status->SENT. Даёт доказуемую историю: что проверялось, что
    было блокером, кто и когда пытался отправить.
    """
    __tablename__ = "quote_send_checks"
    quote_id: Mapped[str] = mapped_column(String(36), index=True)        # КП
    version_id: Mapped[str | None] = mapped_column(String(36), index=True)  # версия на момент проверки
    result: Mapped[str] = mapped_column(String(16))                      # PASSED | BLOCKED
    items: Mapped[list] = mapped_column(JsonType, default=list)          # [{code,title,status,detail,blocker}]
    actor: Mapped[str | None] = mapped_column(String(36))                # кто инициировал отправку
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
