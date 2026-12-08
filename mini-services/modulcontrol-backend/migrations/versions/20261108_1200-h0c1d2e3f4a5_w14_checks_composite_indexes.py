"""W14-4 (R-09-086/R-09-092, ТЗ 9.94/9.100): CHECK-констрейнты позиций + составные индексы.

Требования реестра W14:
  R-09-086 (ТЗ 9.94): позиционные количества > 0 и цены >= 0 — на уровне СХЕМЫ,
    а не только сервисной валидации. NULL проходит CHECK сознательно:
    nullable-цена «неизвестна» (audit даёт UNKNOWN) — легальное состояние.
    received_quantity/delivered_quantity НЕ ограничиваются: 0 = «пока ничего
    не принято» — легальное начальное состояние позиции до приёмки.
  R-09-092 (ТЗ 9.100): систематические составные индексы горячих выборок
    org+status (списки с фильтром статуса) и org+project (карточка проекта).

Проверка живой БД ПЕРЕД применением (ro, 2026-11-08): счётчики нарушений по
всем вводимым CHECK = 0 (specification_items 82, procurement_request_items 1107,
purchase_order_items 1123, supplier_quote_items 24, quote_items 706, quote_versions 671 строк).
Пересоздание таблиц — batch (SQLite); существующие данные сохраняются.

Revision ID: h0c1d2e3f4a5
Revises: g9b0c1d2e3f4
Create Date: 2026-11-08 12:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "h0c1d2e3f4a5"
down_revision: Union[str, Sequence[str], None] = "g9b0c1d2e3f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# --- составные индексы (R-09-092): (таблица, имя, колонки) ---
COMPOSITE_INDEXES: list[tuple[str, str, list[str]]] = [
    ("leads", "ix_leads_org_status", ["organization_id", "status"]),
    ("rfqs", "ix_rfqs_org_status", ["organization_id", "status"]),
    ("rfqs", "ix_rfqs_org_project", ["organization_id", "project_id"]),
    ("quotes", "ix_quotes_org_status", ["organization_id", "status"]),
    ("contracts", "ix_contracts_org_status", ["organization_id", "status"]),
    ("contracts", "ix_contracts_org_project", ["organization_id", "project_id"]),
    ("issues", "ix_issues_org_status", ["organization_id", "status"]),
    ("issues", "ix_issues_org_project", ["organization_id", "project_id"]),
    ("procurement_requests", "ix_procurement_requests_org_status", ["organization_id", "status"]),
    ("procurement_requests", "ix_procurement_requests_org_project", ["organization_id", "project_id"]),
    ("purchase_orders", "ix_purchase_orders_org_status", ["organization_id", "status"]),
    ("purchase_orders", "ix_purchase_orders_org_project", ["organization_id", "project_id"]),
    ("deliveries", "ix_deliveries_org_status", ["organization_id", "status"]),
    ("deliveries", "ix_deliveries_org_project", ["organization_id", "project_id"]),
    ("jobs", "ix_jobs_org_status", ["organization_id", "status"]),
]

# --- CHECK-констрейнты (R-09-086): таблица -> [(имя, SQL)] ---
CHECK_CONSTRAINTS: dict[str, list[tuple[str, str]]] = {
    "specification_items": [
        ("quantity_pos", "quantity > 0"),
        ("unit_price_nonneg", "unit_price >= 0"),
    ],
    "procurement_request_items": [
        ("quantity_pos", "quantity > 0"),
        ("planned_price_nonneg", "planned_price >= 0"),
    ],
    "purchase_order_items": [
        ("quantity_pos", "quantity > 0"),
        ("unit_price_nonneg", "unit_price >= 0"),
    ],
    "supplier_quote_items": [
        ("quantity_pos", "quantity > 0"),
        ("unit_price_nonneg", "unit_price >= 0"),
    ],
    "quote_items": [
        ("quantity_pos", "quantity > 0"),
        ("unit_price_nonneg", "unit_price >= 0"),
        ("cost_price_nonneg", "cost_price >= 0"),
        ("logistics_cost_nonneg", "logistics_cost >= 0"),
        ("other_cost_nonneg", "other_cost >= 0"),
        ("discount_nonneg", "discount >= 0"),
    ],
    "quote_versions": [
        ("subtotal_nonneg", "subtotal >= 0"),
        ("discount_nonneg", "discount >= 0"),
        ("cost_nonneg", "cost >= 0"),
    ],
}


def _add_check_constraints() -> None:
    """SQLite: CHECK добавляется только пересозданием таблицы — batch-режим.

    Таблица отражается (существующие индексы/UNIQUE/FK сохраняются alembic'ом),
    затем в копию добавляются именованные CHECK.
    """
    for table, constraints in CHECK_CONSTRAINTS.items():
        with op.batch_alter_table(table) as batch_op:
            for name, sql in constraints:
                batch_op.create_check_constraint(name, sa.text(sql))


def _drop_check_constraints() -> None:
    """Downgrade: отражение не возвращает CHECK (ограничение SQLite-рефлексии),
    поэтому источником копии служит ТЕКУЩАЯ SQLAlchemy-модель (CHECK в ней
    объявлены), из которой констрейнты убираются drop_constraint по имени."""
    from app.models.procurement import (
        ProcurementRequestItem, PurchaseOrderItem, SupplierQuoteItem)
    from app.models.projects import SpecificationItem
    from app.models.quotes import QuoteItem, QuoteVersion

    models = {
        "specification_items": SpecificationItem,
        "procurement_request_items": ProcurementRequestItem,
        "purchase_order_items": PurchaseOrderItem,
        "supplier_quote_items": SupplierQuoteItem,
        "quote_items": QuoteItem,
        "quote_versions": QuoteVersion,
    }
    for table, constraints in CHECK_CONSTRAINTS.items():
        with op.batch_alter_table(table, copy_from=models[table].__table__) as batch_op:
            for name, _sql in constraints:
                batch_op.drop_constraint(name, type_="check")


def upgrade() -> None:
    """Upgrade schema: индексы (дешёвые) до пересоздания таблиц (batch)."""
    for table, name, columns in COMPOSITE_INDEXES:
        op.create_index(name, table, columns)
    _add_check_constraints()


def downgrade() -> None:
    """Downgrade schema: снимаем CHECK, затем составные индексы."""
    _drop_check_constraints()
    for table, name, _columns in COMPOSITE_INDEXES:
        op.drop_index(name, table_name=table)
